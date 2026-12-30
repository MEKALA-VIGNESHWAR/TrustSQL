"""Statistical, categorical, correlation, and streaming preview analytics for uploaded datasets."""

from __future__ import annotations

import math
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from app.core.errors import AppError
from app.core.uploads import (
    MAX_UPLOAD_ROWS,
    deduplicate_columns,
    parse_upload_dataframe,
    sanitize_cell_value,
)
from app.schemas.uploads import (
    CategoricalColumnStats,
    CategoryFrequency,
    CorrelationMatrix,
    DatasetAnalytics,
    DatasetColumnOverview,
    DatasetPreviewResponse,
    HistogramBin,
    NumericColumnStats,
)

_CHUNK_THRESHOLD_BYTES = 5 * 1024 * 1024
_CHUNK_ROWS = 25_000
_SAMPLE_CAP_FOR_DISTRIBUTION = 50_000


def _detect_csv_encoding(file_path: Path) -> str:
    """Detect readable text encoding across common CSV encodings."""
    sample = file_path.read_bytes()[:65536]
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            sample.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    raise AppError(
        code="ENCODING_ERROR",
        message="Unable to decode CSV file text encoding.",
        status_code=400,
    )


def _format_cell(value: Any) -> Any:
    """Convert pandas/numpy scalar to JSON-safe primitive."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if pd.isna(value):
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        val = float(value)
        return None if math.isnan(val) or math.isinf(val) else round(val, 6)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return value


def _build_histogram(values: np.ndarray, *, bins: int = 10) -> list[HistogramBin]:
    """Build up to `bins` histogram buckets for a 1D numeric array."""
    if len(values) == 0:
        return []
    vmin = float(np.min(values))
    vmax = float(np.max(values))
    if vmin == vmax:
        return [
            HistogramBin(
                label=f"{vmin:.2f}",
                low=round(vmin, 4),
                high=round(vmax, 4),
                count=len(values),
            )
        ]
    counts, edges = np.histogram(values, bins=min(bins, max(1, len(np.unique(values)))))
    out: list[HistogramBin] = []
    for i, cnt in enumerate(counts):
        lo = float(edges[i])
        hi = float(edges[i + 1])
        out.append(
            HistogramBin(
                label=f"{lo:.2f}–{hi:.2f}",
                low=round(lo, 4),
                high=round(hi, 4),
                count=int(cnt),
            )
        )
    return out


def _compute_numeric_stats(col_name: str, series: pd.Series) -> NumericColumnStats:
    """Compute summary statistics, IQR outlier count, and histogram for a numeric series."""
    clean = pd.to_numeric(series, errors="coerce").dropna()
    if len(clean) == 0:
        return NumericColumnStats(column=col_name, count=0)

    arr = clean.to_numpy(dtype=float)
    q1 = float(np.percentile(arr, 25))
    q3 = float(np.percentile(arr, 75))
    iqr = q3 - q1
    lo_fence = q1 - 1.5 * iqr
    hi_fence = q3 + 1.5 * iqr
    outliers = int(np.sum((arr < lo_fence) | (arr > hi_fence)))
    std_val = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0

    return NumericColumnStats(
        column=col_name,
        count=len(arr),
        min=round(float(np.min(arr)), 4),
        max=round(float(np.max(arr)), 4),
        mean=round(float(np.mean(arr)), 4),
        median=round(float(np.median(arr)), 4),
        std=round(std_val, 4),
        q1=round(q1, 4),
        q3=round(q3, 4),
        outlier_count=outliers,
        histogram=_build_histogram(arr),
    )


def _compute_categorical_stats(col_name: str, series: pd.Series) -> CategoricalColumnStats:
    """Compute unique count and top-10 frequencies/percentages for a categorical series."""
    clean = series.dropna().astype(str)
    total = len(clean)
    unique_count = int(clean.nunique())
    if total == 0:
        return CategoricalColumnStats(column=col_name, unique_count=0)

    vc = clean.value_counts().head(10)
    top_values = [
        CategoryFrequency(
            value=str(val),
            count=int(cnt),
            pct=round((int(cnt) / total) * 100.0, 2),
        )
        for val, cnt in vc.items()
    ]
    return CategoricalColumnStats(
        column=col_name,
        unique_count=unique_count,
        top_values=top_values,
    )


def _compute_correlation(df: pd.DataFrame, numeric_cols: list[str]) -> CorrelationMatrix | None:
    """Compute Pearson correlation matrix for up to 12 numerical columns."""
    cols = numeric_cols[:12]
    if len(cols) < 2:
        return None
    sub = df[cols].apply(pd.to_numeric, errors="coerce")
    corr = sub.corr(method="pearson").fillna(0.0)
    matrix = [[round(float(corr.iloc[i, j]), 4) for j in range(len(cols))] for i in range(len(cols))]
    return CorrelationMatrix(columns=cols, matrix=matrix)


def _compute_from_dataframe(
    df: pd.DataFrame,
    *,
    file_name: str,
    file_size_bytes: int,
    chunked_streaming: bool = False,
) -> DatasetAnalytics:
    """Compute full DatasetAnalytics from an in-memory DataFrame."""
    sanitized_cols = deduplicate_columns([str(c) for c in df.columns])
    work = df.copy()
    orig_cols = [str(c) for c in df.columns]
    work.columns = sanitized_cols

    row_count = len(work)
    col_count = len(sanitized_cols)
    duplicate_rows = int(work.duplicated().sum()) if row_count > 0 else 0

    overviews: list[DatasetColumnOverview] = []
    numeric_stats: list[NumericColumnStats] = []
    categorical_stats: list[CategoricalColumnStats] = []
    numeric_cols: list[str] = []
    total_nulls = 0

    for orig, clean in zip(orig_cols, sanitized_cols, strict=False):
        series = work[clean]
        null_cnt = int(series.isna().sum())
        total_nulls += null_cnt
        null_pct = round((null_cnt / row_count) * 100.0, 2) if row_count > 0 else 0.0
        unique_cnt = int(series.dropna().nunique())
        non_null = max(row_count - null_cnt, 0)
        unique_pct = round((unique_cnt / non_null) * 100.0, 2) if non_null > 0 else 0.0

        is_bool = pd.api.types.is_bool_dtype(series)
        is_num = not is_bool and pd.api.types.is_numeric_dtype(series)
        dtype_label = str(series.dtype)

        overviews.append(
            DatasetColumnOverview(
                name=clean,
                original_name=orig,
                data_type=dtype_label,
                null_count=null_cnt,
                null_pct=null_pct,
                unique_count=unique_cnt,
                unique_pct=unique_pct,
            )
        )

        if is_num:
            numeric_cols.append(clean)
            numeric_stats.append(_compute_numeric_stats(clean, series))
        else:
            categorical_stats.append(_compute_categorical_stats(clean, series))

    correlation = _compute_correlation(work, numeric_cols)
    return DatasetAnalytics(
        file_name=file_name,
        file_size_bytes=file_size_bytes,
        row_count=row_count,
        column_count=col_count,
        duplicate_rows=duplicate_rows,
        total_null_cells=total_nulls,
        chunked_streaming=chunked_streaming,
        columns=overviews,
        numeric_stats=numeric_stats,
        categorical_stats=categorical_stats,
        correlation=correlation,
        computed_at=datetime.now(UTC),
    )


def _compute_large_csv_streaming(
    file_path: Path,
    *,
    file_name: str,
    file_size_bytes: int,
) -> DatasetAnalytics:
    """Stream large CSVs in bounded chunks without loading the entire file into RAM."""
    enc = _detect_csv_encoding(file_path)
    reader = pd.read_csv(file_path, encoding=enc, chunksize=_CHUNK_ROWS, low_memory=True)

    total_rows = 0
    null_counts: Counter[str] = Counter()
    col_names: list[str] = []
    orig_names: list[str] = []
    sample_chunks: list[pd.DataFrame] = []
    sampled_rows = 0
    seen_hashes: set[int] = set()
    dup_rows = 0

    for chunk in reader:
        if not col_names:
            orig_names = [str(c) for c in chunk.columns]
            col_names = deduplicate_columns(orig_names)
        chunk.columns = col_names
        total_rows += len(chunk)
        if total_rows > MAX_UPLOAD_ROWS:
            raise AppError(
                code="ROW_LIMIT_EXCEEDED",
                message=f"File has more than {MAX_UPLOAD_ROWS} rows (the supported limit).",
                status_code=413,
            )
        for col in col_names:
            null_counts[col] += int(chunk[col].isna().sum())

        row_hashes = pd.util.hash_pandas_object(chunk, index=False).tolist()
        for h in row_hashes:
            if h in seen_hashes:
                dup_rows += 1
            elif len(seen_hashes) < 250_000:
                seen_hashes.add(h)

        if sampled_rows < _SAMPLE_CAP_FOR_DISTRIBUTION:
            take = min(len(chunk), _SAMPLE_CAP_FOR_DISTRIBUTION - sampled_rows)
            sample_chunks.append(chunk.iloc[:take].copy())
            sampled_rows += take

    if not sample_chunks:
        raise AppError(code="EMPTY_FILE", message="Dataset contains no rows.", status_code=400)

    sample_df = pd.concat(sample_chunks, ignore_index=True)
    sample_analytics = _compute_from_dataframe(
        sample_df,
        file_name=file_name,
        file_size_bytes=file_size_bytes,
        chunked_streaming=True,
    )

    # Patch exact streaming totals into the overview
    total_nulls = sum(null_counts.values())
    updated_cols: list[DatasetColumnOverview] = []
    for ov in sample_analytics.columns:
        nc = int(null_counts.get(ov.name, ov.null_count))
        npct = round((nc / total_rows) * 100.0, 2) if total_rows > 0 else 0.0
        updated_cols.append(
            ov.model_copy(
                update={
                    "null_count": nc,
                    "null_pct": npct,
                }
            )
        )

    return sample_analytics.model_copy(
        update={
            "row_count": total_rows,
            "duplicate_rows": dup_rows,
            "total_null_cells": total_nulls,
            "columns": updated_cols,
            "chunked_streaming": True,
        }
    )


def compute_dataset_analytics(
    file_path: Path,
    *,
    file_type: str,
    original_filename: str,
    file_size_bytes: int | None = None,
    sheet_name: str | None = None,
    chunk_threshold_bytes: int = _CHUNK_THRESHOLD_BYTES,
) -> DatasetAnalytics:
    """Compute complete dataset analytics, using chunked streaming for large CSVs."""
    size_bytes = file_size_bytes if file_size_bytes is not None else file_path.stat().st_size
    if file_type == "csv" and size_bytes > chunk_threshold_bytes:
        return _compute_large_csv_streaming(
            file_path,
            file_name=original_filename,
            file_size_bytes=size_bytes,
        )

    df = parse_upload_dataframe(file_path, file_type, sheet_name=sheet_name)
    return _compute_from_dataframe(
        df,
        file_name=original_filename,
        file_size_bytes=size_bytes,
        chunked_streaming=False,
    )


def query_dataset_preview(
    file_path: Path,
    *,
    file_type: str,
    dataset_id: str,
    sheet_name: str | None = None,
    search: str = "",
    page: int = 1,
    page_size: int = 25,
) -> DatasetPreviewResponse:
    """Return searchable, paginated preview rows without loading huge CSVs fully into RAM."""
    q = search.strip().lower()
    offset = (max(1, page) - 1) * page_size
    end_idx = offset + page_size

    if file_type == "csv" and file_path.stat().st_size > _CHUNK_THRESHOLD_BYTES:
        enc = _detect_csv_encoding(file_path)
        reader = pd.read_csv(file_path, encoding=enc, chunksize=_CHUNK_ROWS, low_memory=True)
        cols: list[str] = []
        matched_total = 0
        collected: list[dict[str, Any]] = []
        for chunk in reader:
            if not cols:
                cols = deduplicate_columns([str(c) for c in chunk.columns])
            chunk.columns = cols
            if q:
                mask = chunk.astype(str).apply(
                    lambda s: s.str.lower().str.contains(q, regex=False)
                ).any(axis=1)
                filtered = chunk[mask]
            else:
                filtered = chunk
            for _, row in filtered.iterrows():
                if offset <= matched_total < end_idx:
                    collected.append(
                        {c: sanitize_cell_value(_format_cell(row[c])) for c in cols}
                    )
                matched_total += 1
        return DatasetPreviewResponse(
            dataset_id=dataset_id,
            columns=cols,
            rows=collected,
            total_rows=matched_total,
            page=page,
            page_size=page_size,
        )

    df = parse_upload_dataframe(file_path, file_type, sheet_name=sheet_name)
    cols = deduplicate_columns([str(c) for c in df.columns])
    df = df.copy()
    df.columns = cols
    if q:
        mask = df.astype(str).apply(
            lambda s: s.str.lower().str.contains(q, regex=False)
        ).any(axis=1)
        df = df[mask]

    total_rows = len(df)
    page_df = df.iloc[offset:end_idx]
    rows: list[dict[str, Any]] = [
        {c: sanitize_cell_value(_format_cell(row[c])) for c in cols}
        for _, row in page_df.iterrows()
    ]
    return DatasetPreviewResponse(
        dataset_id=dataset_id,
        columns=cols,
        rows=rows,
        total_rows=total_rows,
        page=page,
        page_size=page_size,
    )
