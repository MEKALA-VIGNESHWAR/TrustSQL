"""CLI script to train, compare, and calibrate the TrustSQL confidence model."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from app.core.confidence import (
    compare_confidence_models_cv,
    save_confidence_model,
    train_platt_confidence_artifact,
)


def build_training_matrix_from_records(
    records: list[dict[str, float | int]],
) -> tuple[np.ndarray, np.ndarray]:
    """Build (X, y) arrays from labeled ground-truth evaluation records."""
    rows: list[list[float]] = []
    labels: list[int] = []
    for rec in records:
        rows.append(
            [
                float(rec.get("candidate_agreement_ratio", 0.0)),
                float(rec.get("validation_checks_passed", 0.0)),
                float(rec.get("semantic_metric_used", 0.0)),
                float(rec.get("assumptions_inverse", 1.0)),
                float(rec.get("retrieval_top_score", 0.5)),
                float(rec.get("repair_loop_used", 0.0)),
                float(rec.get("sanity_flags_penalty", 0.0)),
                float(rec.get("verified_example_similarity", 0.0)),
            ]
        )
        labels.append(int(rec["correct"]))
    return np.asarray(rows, dtype=float), np.asarray(labels, dtype=int)


def main() -> None:
    """Train and compare rule-based, logistic regression, and Platt-scaled models."""
    parser = argparse.ArgumentParser(description="Train TrustSQL calibrated confidence model.")
    parser.add_argument("--input", type=Path, required=True, help="JSONL file of labeled runs.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/confidence_model.pkl"),
        help="Output pickle path for the calibrated model artifact.",
    )
    args = parser.parse_args()

    records = [
        json.loads(line)
        for line in args.input.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    x_mat, y_vec = build_training_matrix_from_records(records)
    comparison = compare_confidence_models_cv(x_mat, y_vec)
    artifact = train_platt_confidence_artifact(x_mat, y_vec)
    save_confidence_model(artifact, args.output)
    print(json.dumps({"model_version": artifact.version, "comparison": comparison}, indent=2))


if __name__ == "__main__":
    main()
