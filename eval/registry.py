"""Centralized evaluation dataset registry, validation, and per-case database path resolver.

Shared by both the CLI (`eval/harness.py`) and the FastAPI evaluation router
(`backend/app/api/eval.py`) so dataset selection, split validation, and
database routing behave identically across every entry point.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal


class EvalDatasetError(ValueError):
    """Structured error raised when a dataset, split, or database is invalid or unavailable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DatasetSpec:
    """Declarative specification for a supported evaluation benchmark dataset."""

    name: str
    description: str
    supported_splits: tuple[str, ...]
    default_rel_path: str
    loader_kind: Literal["demo_shop", "benchmark_json"]
    db_format: str = "sqlite"
    requires_external_files: bool = False


@dataclass(frozen=True)
class ResolvedDataset:
    """Validated dataset resolution result ready for evaluation execution."""

    spec: DatasetSpec
    dataset_name: str
    split: str | None
    dataset_path: Path
    items: list[Any]  # list[EvalItem]
    db_paths_by_id: dict[str, str]
    uses_demo_shop_seed: bool


DATASET_REGISTRY: dict[str, DatasetSpec] = {
    "demo_shop": DatasetSpec(
        name="demo_shop",
        description="TrustSQL custom 180-item multi-category retail benchmark (SQLite).",
        supported_splits=("dev", "calibration", "test"),
        default_rel_path="eval/datasets/custom/demo_shop_eval.json",
        loader_kind="demo_shop",
        db_format="sqlite",
        requires_external_files=False,
    ),
    "bird_dev": DatasetSpec(
        name="bird_dev",
        description="External BIRD dev benchmark (dev.json + dev_databases/<db_id>/<db_id>.sqlite).",
        supported_splits=("dev",),
        default_rel_path="eval/datasets/bird_dev",
        loader_kind="benchmark_json",
        db_format="sqlite",
        requires_external_files=True,
    ),
    "spider_dev": DatasetSpec(
        name="spider_dev",
        description="External Spider dev benchmark (dev.json + database/<db_id>/<db_id>.sqlite).",
        supported_splits=("dev",),
        default_rel_path="eval/datasets/spider_dev",
        loader_kind="benchmark_json",
        db_format="sqlite",
        requires_external_files=True,
    ),
}


def list_registered_datasets(
    registry: dict[str, DatasetSpec] | None = None,
) -> list[str]:
    """Return sorted names of all registered datasets."""
    reg = registry if registry is not None else DATASET_REGISTRY
    return sorted(reg.keys())


def resolve_benchmark_db_path(base_dir: Path, db_id: str) -> Path | None:
    """Locate the SQLite database file for `db_id` under a BIRD/Spider-style directory."""
    clean_id = db_id.strip()
    if not clean_id:
        return None
    candidates = (
        base_dir / "dev_databases" / clean_id / f"{clean_id}.sqlite",
        base_dir / "database" / clean_id / f"{clean_id}.sqlite",
        base_dir / "databases" / clean_id / f"{clean_id}.sqlite",
        base_dir / clean_id / f"{clean_id}.sqlite",
        base_dir / f"{clean_id}.sqlite",
    )
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand.resolve()
    return None


def resolve_dataset(
    dataset_name: str,
    *,
    split: str | None = None,
    root_dir: Path | None = None,
    dataset_path_override: Path | None = None,
    registry: dict[str, DatasetSpec] | None = None,
    require_databases: bool = True,
) -> ResolvedDataset:
    """Validate dataset name, split, files, and per-case SQLite DB availability with zero silent fallbacks."""
    from eval.harness import EvalItem, classify_sql_family, load_demo_shop_dataset

    reg = registry if registry is not None else DATASET_REGISTRY
    norm_name = dataset_name.strip()
    spec = reg.get(norm_name)
    if spec is None:
        supported = ", ".join(sorted(reg.keys()))
        raise EvalDatasetError(
            "UNKNOWN_DATASET",
            f"Unknown evaluation dataset '{dataset_name}'. Supported datasets: {supported}.",
        )

    norm_split = split.strip().lower() if split else None
    if norm_split is not None and norm_split not in spec.supported_splits:
        allowed = ", ".join(spec.supported_splits)
        raise EvalDatasetError(
            "INVALID_SPLIT",
            f"Invalid split '{split}' for dataset '{spec.name}'. Supported splits: {allowed}.",
        )

    repo_root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    ds_path = (
        dataset_path_override
        if dataset_path_override is not None
        else (repo_root / spec.default_rel_path)
    )

    if spec.loader_kind == "demo_shop":
        if not ds_path.exists():
            raise EvalDatasetError(
                "DATASET_NOT_AVAILABLE",
                f"Dataset '{spec.name}' file not found at '{ds_path}'.",
            )
        items = load_demo_shop_dataset(ds_path, split=norm_split)
        if not items:
            raise EvalDatasetError(
                "DATASET_NOT_AVAILABLE",
                f"Dataset '{spec.name}' (split={norm_split or 'all'}) contains no evaluation items.",
            )
        return ResolvedDataset(
            spec=spec,
            dataset_name=spec.name,
            split=norm_split,
            dataset_path=ds_path,
            items=items,
            db_paths_by_id={},
            uses_demo_shop_seed=True,
        )

    # External / multi-DB benchmark JSON dataset (BIRD / Spider / custom multi-DB)
    if not ds_path.exists():
        raise EvalDatasetError(
            "DATASET_NOT_AVAILABLE",
            f"Dataset '{spec.name}' directory not found at '{ds_path}'. "
            "Place the benchmark JSON and SQLite database files in that directory before running evaluation.",
        )

    json_candidates = (
        [ds_path]
        if ds_path.is_file()
        else [ds_path / "dev.json", ds_path / f"{spec.name}.json", ds_path / "eval.json"]
    )
    json_path = next((p for p in json_candidates if p.exists() and p.is_file()), None)
    if json_path is None:
        raise EvalDatasetError(
            "DATASET_NOT_AVAILABLE",
            f"Dataset '{spec.name}' is not configured: missing dev.json or {spec.name}.json in '{ds_path}'.",
        )

    base_dir = ds_path.parent if ds_path.is_file() else ds_path
    raw_rows = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(raw_rows, list) or not raw_rows:
        raise EvalDatasetError(
            "DATASET_NOT_AVAILABLE",
            f"Dataset '{spec.name}' JSON at '{json_path}' is empty or invalid.",
        )

    items_out: list[EvalItem] = []
    db_paths_by_id: dict[str, str] = {}
    missing_dbs: list[str] = []

    for idx, row in enumerate(raw_rows):
        row_split = str(row.get("split", "dev")).strip().lower()
        if norm_split is not None and row_split != norm_split:
            continue
        db_id = str(row.get("db_id", "")).strip()
        sql = str(row.get("SQL") or row.get("query") or row.get("gold_sql") or "")
        category = str(row.get("category", "clear")).strip()
        explicit_db = str(row.get("db_path", "")).strip()

        resolved_db: Path | None = None
        if explicit_db:
            cand = Path(explicit_db)
            if not cand.is_absolute():
                cand = base_dir / cand
            if cand.exists() and cand.is_file():
                resolved_db = cand.resolve()
        elif db_id:
            resolved_db = resolve_benchmark_db_path(base_dir, db_id)

        if resolved_db is not None:
            db_key = db_id or resolved_db.stem
            db_paths_by_id[db_key] = str(resolved_db)
        elif require_databases and (category in ("clear", "sql_answerable") or sql.strip()):
            missing_dbs.append(db_id or f"item#{idx}")

        items_out.append(
            EvalItem(
                id=str(row.get("question_id") or row.get("id") or f"{spec.name}_{idx:04d}"),
                dataset=spec.name,
                category=category,
                split=row_split,
                question=str(row.get("question", "")),
                gold_sql=sql,
                db_id=db_id,
                db_path=str(resolved_db) if resolved_db is not None else "",
                sub_category=str(row.get("sub_category", "")),
                group_id=str(row.get("group_id", "")),
                sql_family=str(row.get("sql_family") or classify_sql_family(sql)),
            )
        )

    if not items_out:
        raise EvalDatasetError(
            "DATASET_NOT_AVAILABLE",
            f"Dataset '{spec.name}' has no items for split '{norm_split}'.",
        )

    if missing_dbs:
        sample_missing = ", ".join(sorted(set(missing_dbs))[:5])
        raise EvalDatasetError(
            "MISSING_DATABASE",
            f"Dataset '{spec.name}' is missing required SQLite database file(s) for db_id(s): "
            f"{sample_missing} under '{base_dir}'. Refusing to fall back to demo_shop.",
        )

    return ResolvedDataset(
        spec=spec,
        dataset_name=spec.name,
        split=norm_split,
        dataset_path=json_path,
        items=items_out,
        db_paths_by_id=db_paths_by_id,
        uses_demo_shop_seed=False,
    )
