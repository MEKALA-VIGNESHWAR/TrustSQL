"""CLI script to train, compare, and calibrate the TrustSQL confidence model with strict split isolation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from app.core.confidence import (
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


def main() -> None:
    """Train and compare rule-based, logistic regression, and Platt-scaled models on calibration split only."""
    parser = argparse.ArgumentParser(description="Train TrustSQL calibrated confidence model.")
    parser.add_argument("--input", type=Path, required=True, help="JSONL file of labeled runs with split metadata.")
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
    raw_records = [
        json.loads(line)
        for line in args.input.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # Filter out dev/test records ONLY if --filter-to-allowed is NOT bypassed?
    # Per Phase 4.2: Reject test-split examples during confidence model training!
    x_mat, y_vec, ds_hash = build_training_matrix_from_records(
        raw_records,
        allowed_splits=allowed,
    )
    comparison = compare_confidence_models_cv(x_mat, y_vec)
    artifact = train_platt_confidence_artifact(
        x_mat,
        y_vec,
        dataset_hash=ds_hash,
        calibration_split=",".join(allowed),
    )
    save_confidence_model(artifact, args.output)
    print(
        json.dumps(
            {
                "model_version": artifact.version,
                "model_type": artifact.model_type,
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
