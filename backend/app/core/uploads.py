"""Safe CSV/XLSX sniffing, zip-bomb checks, formula sanitization, and staging import."""

import io
import json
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

MAX_UPLOAD_ROWS = 1_000_000
_NULL_TOKENS = {"", "n/a", "na", "n\\a", "-", "null", "none", "nil", "#n/a"}
_BOOL_TRUE = {"y", "yes", "true"}
_BOOL_FALSE = {"n", "no", "false"}
_CURRENCY_SYMBOLS = ("₹", "$", "€", "£", "Rs.", "Rs")
_SLASH_DATE_RE = re.compile(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})$")


def detect_header_row(rows: list[list[Any]], scan_rows: int = 5) -> int:
    """Pick the most header-like row index within the first rows.

    Scores rows by distinct non-empty string cells; ties go to the earliest
    row so ordinary files (header in row 0) are unaffected.
    """
    def _label_like(cell: Any) -> bool:
        text = str(cell).strip()
        if not text or len(text) > 60:
            return False
        if _NUMERIC_RE.match(text.replace(",", "")):
            return False
        if _SLASH_DATE_RE.match(text):
            return False
        return any(ch.isalpha() for ch in text)

    best_idx, best_score = 0, -1.0
    for idx, row in enumerate(rows[:scan_rows]):
        cells = [c for c in row if c is not None and str(c).strip() != ""]
        if not cells:
            continue
        labels = sum(1 for c in cells if _label_like(c))
        distinct = len({str(c).strip().lower() for c in cells})
        score = labels * 2 + distinct
        if score > best_score:
            best_idx, best_score = idx, score
    return best_idx


def _is_text_series(series: pd.Series) -> bool:
    """Return True for object/string dtypes (incl. pandas' new ``str`` dtype)."""
    return series.dtype == object or str(series.dtype) in ("string", "str")


def _is_null_token(value: Any) -> bool:
    """Return True for spreadsheet null spellings (N/A, -, empty, ...)."""
    return value is None or (isinstance(value, str) and value.strip().lower() in _NULL_TOKENS)


def _clean_numeric_token(value: Any) -> str | None:
    """Normalize a currency/percent-formatted token to a plain number string."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    for symbol in _CURRENCY_SYMBOLS:
        text = text.replace(symbol, "")
    text = text.strip()
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    text = text.replace(",", "").replace(" ", "")
    if not _NUMERIC_RE.match(text):
        return None
    return f"-{text[1:]}" if negative and not text.startswith("-") else text


def infer_and_coerce_types(df: pd.DataFrame) -> dict[int, dict[str, Any]]:
    """Infer and apply safe column conversions; never silently coerce.

    Returns per-column coercion reports keyed by column name. Columns whose
    values do not overwhelmingly match a target type are left untouched.
    """
    report: dict[int, dict[str, Any]] = {}
    for pos, col in enumerate(df.columns):
        series = df.iloc[:, pos]
        if not _is_text_series(series):
            continue
        # Work in object dtype so converted numbers/dates/bools can be stored.
        if str(series.dtype) != "object":
            series = series.astype(object)
            df.isetitem(pos, series)
        # Normalize null spellings (empty, N/A, ...) to None for every text
        # column so null counts and downstream types are consistent.
        normalized = series.map(lambda v: None if _is_null_token(v) else v)
        if not normalized.equals(series):
            df.isetitem(pos, normalized)
            series = df.iloc[:, pos]
        values = [v for v in series.tolist() if not _is_null_token(v)]
        if not values:
            continue
        info: dict[str, Any] = {
            "converted_type": "",
            "conversion_failures": 0,
            "date_ambiguous": False,
        }
        lowered = [str(v).strip().lower() for v in values]
        # Booleans: Y/N, Yes/No, true/false (only when near-total coverage).
        bool_hits = sum(1 for v in lowered if v in _BOOL_TRUE or v in _BOOL_FALSE)
        if bool_hits / len(values) >= 0.9:
            df.isetitem(pos, series.map(
                lambda v: None
                if _is_null_token(v)
                else str(v).strip().lower() in _BOOL_TRUE
            ))
            info["converted_type"] = "boolean"
            report[pos] = info
            continue
        # Percentages and currency/plain numbers (per-cell map, aligned).
        def _to_number(v: Any) -> float | None:
            if _is_null_token(v):
                return None
            if isinstance(v, bool):
                return None
            if isinstance(v, (int, float)):
                return float(v)
            if isinstance(v, str) and v.strip().endswith("%"):
                parsed = _clean_numeric_token(v.strip()[:-1])
                return float(parsed) / 100.0 if parsed is not None else None
            parsed = _clean_numeric_token(v) if isinstance(v, str) else None
            return float(parsed) if parsed is not None else None

        numeric_ok = sum(1 for v in values if _to_number(v) is not None)
        if numeric_ok / len(values) >= 0.9:
            failures = sum(
                1 for v in values if not _is_null_token(v) and _to_number(v) is None
            )
            coerced = series.map(_to_number)
            non_null_nums = [x for x in coerced.tolist() if x is not None and not pd.isna(x)]
            if non_null_nums and all(float(x).is_integer() for x in non_null_nums):
                coerced = coerced.map(
                    lambda x: int(x) if x is not None and not pd.isna(x) else pd.NA
                ).astype("Int64")
            df.isetitem(pos, coerced)
            info["converted_type"] = "number"
            info["conversion_failures"] = failures
            report[pos] = info
            continue
        # Dates with day-first/month-first evidence detection.
        dayfirst_evidence = monthfirst_evidence = False
        for v in values:
            match = _SLASH_DATE_RE.match(str(v).strip())
            if match:
                first, second = int(match.group(1)), int(match.group(2))
                if first > 12:
                    dayfirst_evidence = True
                elif second > 12:
                    monthfirst_evidence = True
        parsed_dates = pd.to_datetime(
            series.map(lambda v: None if _is_null_token(v) else v),
            errors="coerce",
            dayfirst=dayfirst_evidence and not monthfirst_evidence,
            format="mixed",
        )
        date_ok = int(parsed_dates.notna().sum())
        non_null = int(series.map(lambda v: not _is_null_token(v)).sum())
        if non_null and date_ok / non_null >= 0.9:
            df.isetitem(pos, parsed_dates)
            info["converted_type"] = "date"
            info["conversion_failures"] = non_null - date_ok
            info["date_ambiguous"] = dayfirst_evidence and monthfirst_evidence
            report[pos] = info
    return report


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
    if ext not in {".csv", ".xlsx", ".json"}:
        raise AppError(
            code="UNSUPPORTED_FILE_TYPE",
            message="Only .csv, .xlsx, and .json files are supported.",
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

    if ext == ".json":
        if b"\x00" in raw_bytes[:8192] or any(raw_bytes.startswith(sig) for sig in _BINARY_MAGIC):
            raise AppError(
                code="INVALID_FILE_CONTENT",
                message="File extension is .json but content appears to be binary.",
                status_code=400,
            )
        return "json", []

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
    elif file_type == "json":
        df = _parse_json_records(file_path)
    else:
        raise AppError(code="UNSUPPORTED_FILE_TYPE", message="Unsupported file type.", status_code=400)

    if df.empty or len(df.columns) == 0:
        raise AppError(code="EMPTY_FILE", message="Dataset contains no rows or columns.", status_code=400)
    if len(df) > MAX_UPLOAD_ROWS:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File has more than {MAX_UPLOAD_ROWS} rows (the supported limit).",
            status_code=413,
        )

    # Neutralize formula-injection strings in object/string columns
    for pos in range(len(df.columns)):
        if _is_text_series(df.iloc[:, pos]):
            df.iloc[:, pos] = df.iloc[:, pos].map(sanitize_cell_value)

    # Type inference/coercion (currency, %, dates, booleans, N/A -> NULL),
    # with per-column failure counts reported to the user — never silent.
    df.attrs["coercion"] = infer_and_coerce_types(df)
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
        # Stdlib csv reader: tolerant of ragged rows (common in messy exports),
        # streamed with a hard row cap instead of loading via the C parser.
        import csv as _csv

        rows: list[list[Any]] = []
        for row in _csv.reader(io.StringIO(text_data)):
            rows.append(row)
            if len(rows) > MAX_UPLOAD_ROWS + 5:
                raise AppError(
                    code="FILE_TOO_LARGE",
                    message=f"File has more than {MAX_UPLOAD_ROWS} rows (the supported limit).",
                    status_code=413,
                )
        if not rows:
            raise AppError(code="EMPTY_FILE", message="Dataset contains no rows.", status_code=400)
        width = max(len(r) for r in rows)
        padded = [list(r) + [""] * (width - len(r)) for r in rows]
        header_idx = detect_header_row(padded)
        frame = pd.DataFrame(padded[header_idx + 1 :], columns=padded[header_idx])
        return frame
    except AppError:
        raise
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

    if len(rows) > MAX_UPLOAD_ROWS + 5:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File has more than {MAX_UPLOAD_ROWS} rows (the supported limit).",
            status_code=413,
        )
    header_idx = detect_header_row([list(r) for r in rows])
    data_rows = rows[header_idx + 1 :]
    if not data_rows:
        raise AppError(
            code="EMPTY_FILE",
            message="Selected sheet must contain a header row and at least one data row.",
            status_code=400,
        )
    headers = [
        str(h) if h is not None else f"col_{i + 1}" for i, h in enumerate(rows[header_idx])
    ]
    return pd.DataFrame(data_rows, columns=headers)


def _parse_json_records(file_path: Path) -> pd.DataFrame:
    """Parse a JSON array of objects or NDJSON into a DataFrame safely."""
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
            message="Unable to decode JSON file text encoding.",
            status_code=400,
        )

    stripped = text_data.strip()
    if not stripped:
        raise AppError(code="EMPTY_FILE", message="JSON file is empty.", status_code=400)

    records: list[dict[str, Any]] = []
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, list):
            records = [r for r in parsed if isinstance(r, dict)]
        elif isinstance(parsed, dict):
            # Support {"data": [...]} or single-record object
            list_val = next((v for v in parsed.values() if isinstance(v, list)), None)
            if list_val is not None:
                records = [r for r in list_val if isinstance(r, dict)]
            else:
                records = [parsed]
        else:
            raise AppError(
                code="MALFORMED_FILE",
                message="JSON dataset must be an array of objects or NDJSON.",
                status_code=400,
            )
    except json.JSONDecodeError:
        # Try newline-delimited JSON
        for line in stripped.splitlines():
            line_s = line.strip()
            if not line_s:
                continue
            try:
                obj = json.loads(line_s)
            except json.JSONDecodeError as exc:
                raise AppError(
                    code="MALFORMED_FILE",
                    message="Failed to parse JSON or NDJSON dataset.",
                    status_code=400,
                ) from exc
            if isinstance(obj, dict):
                records.append(obj)

    if not records:
        raise AppError(
            code="EMPTY_FILE",
            message="JSON dataset contains no object records.",
            status_code=400,
        )
    if len(records) > MAX_UPLOAD_ROWS:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"File has more than {MAX_UPLOAD_ROWS} rows (the supported limit).",
            status_code=413,
        )

    normalized = [
        {
            str(k): json.dumps(v) if isinstance(v, (dict, list)) else v
            for k, v in rec.items()
        }
        for rec in records
    ]
    return pd.DataFrame(normalized)


def build_quality_profile(df: pd.DataFrame) -> DatasetQualityProfile:
    """Compute column types, null counts/percentages, and duplicate row count."""
    sanitized_cols = deduplicate_columns([str(c) for c in df.columns])
    row_count = len(df)
    duplicate_rows = int(df.duplicated().sum()) if row_count > 0 else 0

    coercion: dict[Any, dict[str, Any]] = df.attrs.get("coercion", {})
    col_profiles: list[UploadColumnProfile] = []
    for pos, (orig, clean) in enumerate(zip(df.columns, sanitized_cols, strict=False)):
        series = df.iloc[:, pos]
        null_count = int(series.isna().sum())
        null_pct = round((null_count / row_count) * 100.0, 2) if row_count > 0 else 0.0
        info = coercion.get(pos, {})
        col_profiles.append(
            UploadColumnProfile(
                name=clean,
                original_name=str(orig),
                inferred_type=str(series.dtype),
                null_count=null_count,
                null_pct=null_pct,
                converted_type=str(info.get("converted_type", "")),
                conversion_failures=int(info.get("conversion_failures", 0)),
                date_ambiguous=bool(info.get("date_ambiguous", False)),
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
