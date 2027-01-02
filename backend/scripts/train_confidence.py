"""CLI script to train, compare, and calibrate the TrustSQL confidence model with strict split isolation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from app.core.confidence import (
    ConfidenceModelArtifact,
    compare_confidence_models_cv,
    save_confidence_model,
    train_platt_confidence_artifact,
    validate_calibration_records,
)


def build_training_matrix_from_records(
    records: list[dict[str, Any]],
    *,
    allowed_splits: tuple[str, ...] = ("calibration",),
    min_samples: int = 12,
) -> tuple[np.ndarray, np.ndarray, str]:
    """Validate split isolation (hard-rejecting 'test' or missing split) and build (X, y, dataset_hash)."""
    return validate_calibration_records(
        records,
        allowed_splits=allowed_splits,
        min_samples=min_samples,
    )


def train_and_save_confidence_model(
    records: list[dict[str, Any]],
    *,
    output_path: Path,
    allowed_splits: tuple[str, ...] = ("calibration",),
    min_samples: int = 12,
    seed: int = 42,
) -> tuple[ConfidenceModelArtifact, dict[str, dict[str, Any]]]:
    """Validate records, fit Platt-calibrated model, and atomically write artifact.

    If validation or fitting fails, any previously valid artifact at `output_path` is left untouched.
    """
    x_mat, y_vec, ds_hash = build_training_matrix_from_records(
        records,
        allowed_splits=allowed_splits,
        min_samples=min_samples,
    )
    comparison = compare_confidence_models_cv(x_mat, y_vec, n_splits=3, seed=seed)
    artifact = train_platt_confidence_artifact(
        x_mat,
        y_vec,
        seed=seed,
        dataset_hash=ds_hash,
        calibration_split=",".join(allowed_splits),
    )
    save_confidence_model(artifact, output_path)
    return artifact, comparison


def _load_records_file(path: Path) -> list[dict[str, Any]]:
    """Load calibration records from either JSONL or a JSON array file."""
    raw_text = path.read_text(encoding="utf-8").strip()
    if not raw_text:
        return []
    if raw_text.startswith("["):
        parsed = json.loads(raw_text)
        if not isinstance(parsed, list):
            raise ValueError("Calibration JSON file must contain a JSON array of records.")
        return [r for r in parsed if isinstance(r, dict)]
    return [json.loads(line) for line in raw_text.splitlines() if line.strip()]


def main() -> None:
    """Train and compare rule-based, logistic regression, and Platt-scaled models on calibration split only."""
    parser = argparse.ArgumentParser(description="Train TrustSQL calibrated confidence model.")
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="JSONL or JSON file of labeled runs with split metadata.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/confidence_model.pkl"),
        help="Output pickle path for the calibrated model artifact.",
    )
    parser.add_argument(
        "--allowed-splits",
        default="calibration",
        help="Comma-separated allowed splits for fitting (default: calibration; 'test' is always rejected).",
    )
    args = parser.parse_args()

    allowed = tuple(s.strip() for s in args.allowed_splits.split(",") if s.strip())
    raw_records = _load_records_file(args.input)
    artifact, comparison = train_and_save_confidence_model(
        raw_records,
        output_path=args.output,
        allowed_splits=allowed,
    )
    print(
        json.dumps(
            {
                "artifact_format_version": artifact.artifact_format_version,
                "model_version": artifact.version,
                "model_type": artifact.model_type,
                "calibration_method": artifact.calibration_method,
                "estimator_type": artifact.estimator_type,
                "class_labels": list(artifact.class_labels),
                "feature_schema_version": artifact.feature_schema_version,
                "calibration_split": artifact.calibration_split,
                "dataset_hash": artifact.dataset_hash,
                "sample_count": artifact.sample_count,
                "positive_count": artifact.positive_count,
                "negative_count": artifact.negative_count,
                "trained_at_utc": artifact.trained_at_utc,
                "comparison": comparison,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
