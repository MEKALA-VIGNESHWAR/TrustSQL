"""Secure ZIP dataset extraction, multi-file parsing, and unified staging helper."""

from __future__ import annotations

import contextlib
import io
import stat
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from sqlalchemy.engine import Engine

from app.core.errors import AppError
from app.core.uploads import (
    MAX_UPLOAD_ROWS,
    drop_staging_table,
    import_dataframe_to_staging,
    parse_upload_dataframe,
    sanitize_identifier,
    sniff_and_validate_upload,
)
from app.schemas.uploads import (
    DatasetQualityProfile,
    ZipFileSummary,
    ZipSkippedFile,
)

SUPPORTED_ZIP_EXTENSIONS = {".csv", ".xlsx", ".json"}
_NESTED_ARCHIVE_EXTENSIONS = {
    ".zip",
    ".tar",
    ".gz",
    ".tgz",
    ".bz2",
    ".xz",
    ".7z",
    ".rar",
}
_IGNORED_NAMES = {".ds_store", "thumbs.db"}
_MAX_ZIP_FILES_DEFAULT = 50
_MAX_PROCESSING_S_DEFAULT = 30.0


@dataclass
class ExtractedZipEntry:
    """Validated data file extracted from a ZIP archive."""

    archive_name: str
    disk_path: Path
    file_type: Literal["csv", "xlsx", "json"]
    sheet_names: list[str] = field(default_factory=list)


@dataclass
class ZipExtractionResult:
    """Outcome of securely extracting a ZIP archive into an isolated directory."""

    entries: list[ExtractedZipEntry] = field(default_factory=list)
    skipped: list[ZipSkippedFile] = field(default_factory=list)


def _is_unsafe_zip_member(info: zipfile.ZipInfo) -> str | None:
    """Return an error reason if a ZIP member attempts path traversal or is a symlink."""
    raw_name = info.filename
    if "\\" in raw_name or raw_name.startswith("/"):
        return f"Unsafe path in archive: '{raw_name}'."
    if len(raw_name) >= 2 and raw_name[1] == ":":
        return f"Drive-letter path in archive is forbidden: '{raw_name}'."
    parts = PurePosixPath(raw_name).parts
    if ".." in parts:
        return f"Path traversal ('..') detected in archive entry: '{raw_name}'."

    unix_mode = info.external_attr >> 16
    if unix_mode and stat.S_ISLNK(unix_mode):
        return f"Symbolic link entry is forbidden: '{raw_name}'."
    return None


def _is_os_metadata(name: str) -> bool:
    """Return True for macOS/Windows archive metadata entries."""
    lower = name.lower()
    if lower.startswith("__macosx/") or "/__macosx/" in lower:
        return True
    base = PurePosixPath(lower).name
    return base in _IGNORED_NAMES or base.startswith("._")


def extract_zip_bundle_securely(
    raw_bytes: bytes,
    extract_dir: Path,
    *,
    max_upload_mb: int = 25,
    max_uncompressed_mb: int = 100,
    max_files: int = _MAX_ZIP_FILES_DEFAULT,
    max_processing_s: float = _MAX_PROCESSING_S_DEFAULT,
) -> ZipExtractionResult:
    """Validate and extract supported datasets from a ZIP archive into `extract_dir`."""
    started = time.monotonic()
    max_upload_bytes = max_upload_mb * 1024 * 1024
    max_uncompressed_bytes = max_uncompressed_mb * 1024 * 1024

    if len(raw_bytes) == 0:
        raise AppError(code="EMPTY_FILE", message="Uploaded ZIP file is empty.", status_code=400)
    if len(raw_bytes) > max_upload_bytes:
        raise AppError(
            code="FILE_TOO_LARGE",
            message=f"ZIP upload exceeds the {max_upload_mb} MB limit.",
            status_code=413,
        )
    if not raw_bytes.startswith(b"PK\x03\x04"):
        raise AppError(
            code="INVALID_FILE_CONTENT",
            message="File extension is .zip but content is not a valid ZIP archive.",
            status_code=400,
        )

    extract_dir.mkdir(parents=True, exist_ok=True)
    result = ZipExtractionResult()
    total_extracted_bytes = 0
    compressed_size = max(len(raw_bytes), 1)
    seen_dest_names: set[str] = set()

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            infos = zf.infolist()
            file_infos = [i for i in infos if not i.is_dir() and not _is_os_metadata(i.filename)]
            if not file_infos:
                raise AppError(
                    code="EMPTY_FILE",
                    message="ZIP archive contains no data files.",
                    status_code=400,
                )
            if len(file_infos) > max_files:
                raise AppError(
                    code="TOO_MANY_FILES",
                    message=f"ZIP archive contains {len(file_infos)} files (limit is {max_files}).",
                    status_code=400,
                )

            declared_total = sum(max(0, i.file_size) for i in file_infos)
            if declared_total > max_uncompressed_bytes:
                raise AppError(
                    code="ZIP_BOMB_DETECTED",
                    message="ZIP uncompressed size exceeds safety limit.",
                    status_code=400,
                )
            if declared_total > 1 * 1024 * 1024 and (declared_total / compressed_size) > 100:
                raise AppError(
                    code="ZIP_BOMB_DETECTED",
                    message="ZIP compression ratio exceeds safety threshold.",
                    status_code=400,
                )

            for info in file_infos:
                if (time.monotonic() - started) > max_processing_s:
                    raise AppError(
                        code="PROCESSING_TIMEOUT",
                        message="ZIP extraction exceeded processing time limit.",
                        status_code=408,
                    )

                unsafe_reason = _is_unsafe_zip_member(info)
                if unsafe_reason is not None:
                    raise AppError(
                        code="UNSAFE_ZIP_PATH",
                        message=unsafe_reason,
                        status_code=400,
                    )

                ext = PurePosixPath(info.filename).suffix.lower()
                lower_member = info.filename.lower()
                if ext in _NESTED_ARCHIVE_EXTENSIONS or lower_member.endswith(".tar.gz"):
                    raise AppError(
                        code="NESTED_ARCHIVE_NOT_ALLOWED",
                        message=f"Nested archive '{info.filename}' is not permitted inside a ZIP upload.",
                        status_code=400,
                    )
                if ext not in SUPPORTED_ZIP_EXTENSIONS:
                    result.skipped.append(
                        ZipSkippedFile(
                            filename=info.filename,
                            reason=f"Unsupported file type '{ext or 'none'}'.",
                        )
                    )
                    continue

                # Stream-read with hard byte cap to defeat spoofed ZipInfo.file_size
                buf = bytearray()
                with zf.open(info, "r") as member_fp:
                    while True:
                        chunk = member_fp.read(65536)
                        if not chunk:
                            break
                        total_extracted_bytes += len(chunk)
                        if total_extracted_bytes > max_uncompressed_bytes:
                            raise AppError(
                                code="ZIP_BOMB_DETECTED",
                                message="ZIP uncompressed stream exceeded safety limit.",
                                status_code=400,
                            )
                        if (
                            total_extracted_bytes > 1 * 1024 * 1024
                            and (total_extracted_bytes / compressed_size) > 100
                        ):
                            raise AppError(
                                code="ZIP_BOMB_DETECTED",
                                message="ZIP compression ratio exceeded safety threshold.",
                                status_code=400,
                            )
                        buf.extend(chunk)

                entry_bytes = bytes(buf)
                try:
                    ftype, sheets = sniff_and_validate_upload(
                        PurePosixPath(info.filename).name,
                        entry_bytes,
                        max_upload_mb=max_upload_mb,
                        max_zip_uncompressed_mb=max_uncompressed_mb,
                    )
                except AppError as exc:
                    result.skipped.append(
                        ZipSkippedFile(filename=info.filename, reason=exc.message)
                    )
                    continue

                base_name = PurePosixPath(info.filename).stem
                safe_stem = sanitize_identifier(base_name, fallback="table")
                dest_name = f"{safe_stem}{ext}"
                idx = 2
                while dest_name in seen_dest_names:
                    dest_name = f"{safe_stem}_{idx}{ext}"
                    idx += 1
                seen_dest_names.add(dest_name)

                dest_path = (extract_dir / dest_name).resolve()
                if extract_dir.resolve() not in dest_path.parents:
                    raise AppError(
                        code="UNSAFE_ZIP_PATH",
                        message="Resolved extraction path escaped sandbox.",
                        status_code=400,
                    )
                dest_path.write_bytes(entry_bytes)
                result.entries.append(
                    ExtractedZipEntry(
                        archive_name=info.filename,
                        disk_path=dest_path,
                        file_type=ftype,  # type: ignore[arg-type]
                        sheet_names=sheets,
                    )
                )
    except zipfile.BadZipFile as exc:
        raise AppError(
            code="MALFORMED_FILE",
            message="Uploaded .zip file is corrupted or malformed.",
            status_code=400,
        ) from exc

    if not result.entries:
        raise AppError(
            code="NO_VALID_FILES",
            message="ZIP archive contained no valid CSV, XLSX, or JSON datasets.",
            status_code=400,
        )
    return result


def stage_zip_entries(
    entries: list[ExtractedZipEntry],
    *,
    rw_engine: Engine,
    staging_schema: str | None,
    max_processing_s: float = _MAX_PROCESSING_S_DEFAULT,
    max_total_rows: int = MAX_UPLOAD_ROWS,
) -> tuple[list[ZipFileSummary], list[ZipSkippedFile], list[str], DatasetQualityProfile | None]:
    """Parse, sanitize, and transactionally import each extracted file into one unified staging DB/schema."""
    started = time.monotonic()
    summaries: list[ZipFileSummary] = []
    skipped: list[ZipSkippedFile] = []
    staged_tables: list[str] = []
    used_table_names: set[str] = set()
    first_profile: DatasetQualityProfile | None = None
    cumulative_rows = 0

    try:
        for entry in entries:
            if (time.monotonic() - started) > max_processing_s:
                raise AppError(
                    code="PROCESSING_TIMEOUT",
                    message="Multi-file ZIP processing exceeded time limit.",
                    status_code=408,
                )

            sheets: list[str | None] = (
                list(entry.sheet_names) if entry.file_type == "xlsx" and entry.sheet_names else [None]
            )
            for sheet in sheets:
                try:
                    df = parse_upload_dataframe(
                        entry.disk_path,
                        entry.file_type,
                        sheet_name=sheet,
                        max_rows=max_total_rows,
                    )
                except AppError as exc:
                    if exc.code == "ROW_LIMIT_EXCEEDED":
                        raise
                    label = f"{entry.archive_name} ({sheet})" if sheet else entry.archive_name
                    skipped.append(ZipSkippedFile(filename=label, reason=exc.message))
                    continue

                from app.core.uploads import build_quality_profile

                q_profile = build_quality_profile(df)
                cumulative_rows += q_profile.row_count
                if cumulative_rows > max_total_rows:
                    raise AppError(
                        code="ROW_LIMIT_EXCEEDED",
                        message=f"ZIP dataset exceeds the {max_total_rows} total row limit.",
                        status_code=413,
                    )
                if first_profile is None:
                    first_profile = q_profile

                raw_stem = (
                    f"{PurePosixPath(entry.archive_name).stem}_{sheet}"
                    if sheet and len(sheets) > 1
                    else PurePosixPath(entry.archive_name).stem
                )
                base_table = sanitize_identifier(raw_stem, fallback="uploaded_table")
                target_table = base_table
                warnings: list[str] = []
                if target_table in used_table_names:
                    suffix = 2
                    while f"{base_table}_{suffix}" in used_table_names:
                        suffix += 1
                    target_table = f"{base_table}_{suffix}"
                    warnings.append(
                        f"Duplicate table name resolved to '{target_table}'."
                    )
                used_table_names.add(target_table)

                clean_table = import_dataframe_to_staging(
                    df=df,
                    engine=rw_engine,
                    table_name=target_table,
                    staging_schema=staging_schema or None,
                )
                staged_tables.append(clean_table)
                summaries.append(
                    ZipFileSummary(
                        filename=(
                            f"{entry.archive_name}:{sheet}" if sheet else entry.archive_name
                        ),
                        table_name=clean_table,
                        file_type=entry.file_type,
                        row_count=q_profile.row_count,
                        column_count=len(q_profile.columns),
                        warnings=warnings,
                    )
                )

        if not summaries:
            raise AppError(
                code="NO_VALID_FILES",
                message="No files in the ZIP archive could be parsed into valid tables.",
                status_code=400,
            )
        return summaries, skipped, staged_tables, first_profile
    except Exception:
        for tbl in staged_tables:
            with contextlib.suppress(Exception):
                drop_staging_table(rw_engine, tbl, staging_schema=staging_schema or None)
        raise
