"""Safe CSV/XLSX sniffing, zip-bomb checks, formula sanitization, and staging import."""

import io
import re
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd  # type: ignore[import-untyped]
from openpyxl import load_workbook  # type: ignore[import-untyped]
from openpyxl.utils.exceptions import InvalidFileException  # type: ignore[import-untyped]
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.errors import AppError
from app.schemas.uploads import DatasetQualityProfile, UploadColumnProfile

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_NUMERIC_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_BINARY_MAGIC = (b"PK\x03\x04", b"MZ", b"\x7fELF", b"%PDF-")


def sanitize_identifier(raw: str, fallback: str = "col") -> str:
    """Sanitize a filename, sheet, or column header into a safe SQL identifier."""
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw.strip().lower()).strip("_")
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"t_{cleaned}"
    return cleaned[:60]


def deduplicate_columns(raw_names: list[str]) -> list[str]:
    """Sanitize and deduplicate a list of column headers."""
    seen: dict[str, int] = {}
    result: list[str] = []
    for idx, raw in enumerate(raw_names):
        base = sanitize_identifier(str(raw), fallback=f"col_{idx + 1}")
        count = seen.get(base, 0) + 1
        seen[base] = count
        result.append(base if count == 1 else f"{base}_{count}")
    return result


def sanitize_cell_value(value: Any) -> Any:
    """Neutralize spreadsheet formula-injection strings while keeping real numbers."""
    if not isinstance(value, str):
        return value
    stripped = value.lstrip()
    if stripped and stripped[0] in _FORMULA_PREFIXES and not _NUMERIC_RE.match(stripped):
        return f"'{value}"
    return value


def sniff_and_validate_upload(
    filename: str,
    raw_bytes: bytes,
    max_upload_mb: int = 25,
    max_zip_uncompressed_mb: int = 100,
) -> tuple[str, list[str]]:
    """Validate upload size, extension, magic bytes, and zip-bomb bounds.

    Returns (file_type, sheet_names).
    """
    max_bytes = max_upload_mb * 1024 * 1024
    if len(raw_bytes) == 0:
        raise AppError(code="EMPTY_FILE", message="Uploaded file is empty.", status_code=400)
    if len(raw_bytes) > max_bytes:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File exceeds the {max_upload_mb} MB upload limit.",
            status_code=413,
        )

    ext = Path(filename).suffix.lower()
    if ext not in {".csv", ".xlsx"}:
        raise AppError(
            code="UNSUPPORTED_FILE_TYPE",
            message="Only .csv and .xlsx files are supported.",
            status_code=400,
        )

    if ext == ".xlsx":
        if not raw_bytes.startswith(b"PK\x03\x04"):
            raise AppError(
                code="INVALID_FILE_CONTENT",
                message="File extension is .xlsx but content is not a valid OOXML archive.",
                status_code=400,
            )
        _validate_xlsx_archive(raw_bytes, max_zip_uncompressed_mb=max_zip_uncompressed_mb)
        sheets = _read_xlsx_sheet_names(raw_bytes)
        return "xlsx", sheets

    # CSV content sniffing: reject binary headers or NUL bytes
    if b"\x00" in raw_bytes[:8192] or any(raw_bytes.startswith(sig) for sig in _BINARY_MAGIC):
        raise AppError(
            code="INVALID_FILE_CONTENT",
            message="File extension is .csv but content appears to be binary.",
            status_code=400,
        )
    return "csv", []


def _validate_xlsx_archive(raw_bytes: bytes, max_zip_uncompressed_mb: int) -> None:
    """Guard against malformed archives, macros, and zip bombs before openpyxl parses."""
    max_uncompressed = max_zip_uncompressed_mb * 1024 * 1024
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            infos = zf.infolist()
            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names:
                raise AppError(
                    code="INVALID_FILE_CONTENT",
                    message="Archive is missing [Content_Types].xml.",
                    status_code=400,
                )
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise AppError(
                    code="MACROS_NOT_ALLOWED",
                    message="Macro-enabled workbooks are not permitted.",
                    status_code=400,
                )
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > max_uncompressed:
                raise AppError(
                    code="ZIP_BOMB_DETECTED",
                    message="Archive uncompressed size exceeds safety limit.",
                    status_code=400,
                )
            compressed_size = max(len(raw_bytes), 1)
            if total_uncompressed > 5 * 1024 * 1024 and (total_uncompressed / compressed_size) > 100:
                raise AppError(
                    code="ZIP_BOMB_DETECTED",
                    message="Archive compression ratio exceeds safety threshold.",
                    status_code=400,
                )
    except zipfile.BadZipFile as exc:
        raise AppError(
            code="MALFORMED_FILE",
            message="Uploaded .xlsx file is corrupt or malformed.",
            status_code=400,
        ) from exc


def _read_xlsx_sheet_names(raw_bytes: bytes) -> list[str]:
    """Read sheet names from an xlsx workbook in read-only, data-only mode."""
    try:
        wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            sheets = list(wb.sheetnames)
        finally:
            wb.close()
    except (InvalidFileException, zipfile.BadZipFile, OSError, KeyError, ValueError) as exc:
        raise AppError(
            code="MALFORMED_FILE",
            message="Failed to inspect .xlsx workbook.",
            status_code=400,
        ) from exc
    if not sheets:
        raise AppError(code="EMPTY_FILE", message="Workbook contains no sheets.", status_code=400)
    return sheets


def parse_upload_dataframe(
    file_path: Path,
    file_type: str,
    sheet_name: str | None = None,
) -> pd.DataFrame:
    """Parse CSV or XLSX into a sanitized pandas DataFrame without executing formulas."""
    if file_type == "csv":
        df = _parse_csv_with_encoding_fallback(file_path)
    elif file_type == "xlsx":
        df = _parse_xlsx_values_only(file_path, sheet_name=sheet_name)
    else:
        raise AppError(code="UNSUPPORTED_FILE_TYPE", message="Unsupported file type.", status_code=400)

    if df.empty or len(df.columns) == 0:
        raise AppError(code="EMPTY_FILE", message="Dataset contains no rows or columns.", status_code=400)

    # Neutralize formula-injection strings in object/string columns
    for col in df.columns:
        if df[col].dtype == object or str(df[col].dtype) == "string":
            df[col] = df[col].map(sanitize_cell_value)
    return df


def _parse_csv_with_encoding_fallback(file_path: Path) -> pd.DataFrame:
    """Decode CSV across common encodings (utf-8-sig, utf-8, cp1252, latin-1)."""
    raw = file_path.read_bytes()
    text_data: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text_data = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text_data is None:
        raise AppError(
            code="ENCODING_ERROR",
            message="Unable to decode CSV file text encoding.",
            status_code=400,
        )
    try:
        return pd.read_csv(io.StringIO(text_data))
    except (pd.errors.ParserError, pd.errors.EmptyDataError, ValueError) as exc:
        raise AppError(
            code="MALFORMED_FILE",
            message="Failed to parse CSV file.",
            status_code=400,
        ) from exc


def _parse_xlsx_values_only(file_path: Path, sheet_name: str | None) -> pd.DataFrame:
    """Read XLSX values only (data_only=True, read_only=True) without macro execution."""
    try:
        wb = load_workbook(file_path, read_only=True, data_only=True)
        try:
            target = sheet_name or wb.sheetnames[0]
            if target not in wb.sheetnames:
                raise AppError(
                    code="SHEET_NOT_FOUND",
                    message=f"Sheet '{target}' does not exist in workbook.",
                    status_code=400,
                )
            ws = wb[target]
            rows = list(ws.iter_rows(values_only=True))
        finally:
            wb.close()
    except AppError:
        raise
    except (InvalidFileException, zipfile.BadZipFile, OSError, KeyError, ValueError) as exc:
        raise AppError(
            code="MALFORMED_FILE",
            message="Failed to read .xlsx workbook.",
            status_code=400,
        ) from exc

    if len(rows) < 2:
        raise AppError(
            code="EMPTY_FILE",
            message="Selected sheet must contain a header row and at least one data row.",
            status_code=400,
        )
    headers = [str(h) if h is not None else f"col_{i + 1}" for i, h in enumerate(rows[0])]
    return pd.DataFrame(rows[1:], columns=headers)


def build_quality_profile(df: pd.DataFrame) -> DatasetQualityProfile:
    """Compute column types, null counts/percentages, and duplicate row count."""
    sanitized_cols = deduplicate_columns([str(c) for c in df.columns])
    row_count = len(df)
    duplicate_rows = int(df.duplicated().sum()) if row_count > 0 else 0

    col_profiles: list[UploadColumnProfile] = []
    for orig, clean in zip(df.columns, sanitized_cols, strict=False):
        series = df[orig]
        null_count = int(series.isna().sum())
        null_pct = round((null_count / row_count) * 100.0, 2) if row_count > 0 else 0.0
        col_profiles.append(
            UploadColumnProfile(
                name=clean,
                original_name=str(orig),
                inferred_type=str(series.dtype),
                null_count=null_count,
                null_pct=null_pct,
            )
        )
    return DatasetQualityProfile(
        row_count=row_count,
        duplicate_rows=duplicate_rows,
        columns=col_profiles,
    )


def import_dataframe_to_staging(
    df: pd.DataFrame,
    engine: Engine,
    table_name: str,
    staging_schema: str | None = None,
) -> str:
    """Write sanitized DataFrame into an isolated staging schema/table."""
    clean_table = sanitize_identifier(table_name, fallback="uploaded_data")
    clean_df = df.copy()
    clean_df.columns = deduplicate_columns([str(c) for c in df.columns])

    if staging_schema and engine.dialect.name == "postgresql":
        clean_schema = sanitize_identifier(staging_schema, fallback="staging")
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{clean_schema}"'))
        clean_df.to_sql(
            clean_table,
            con=engine,
            schema=clean_schema,
            if_exists="replace",
            index=False,
        )
        return clean_table

    clean_df.to_sql(clean_table, con=engine, if_exists="replace", index=False)
    return clean_table


def drop_staging_table(
    engine: Engine,
    table_name: str,
    staging_schema: str | None = None,
) -> None:
    """Drop a staged dataset table safely during dataset deletion."""
    clean_table = sanitize_identifier(table_name, fallback="uploaded_data")
    with engine.begin() as conn:
        if staging_schema and engine.dialect.name == "postgresql":
            clean_schema = sanitize_identifier(staging_schema, fallback="staging")
            conn.execute(text(f'DROP TABLE IF EXISTS "{clean_schema}"."{clean_table}"'))
        else:
            conn.execute(text(f'DROP TABLE IF EXISTS "{clean_table}"'))
