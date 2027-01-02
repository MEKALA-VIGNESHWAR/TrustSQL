"""Unit tests for confidence modes, split isolation, artifact validation, and calibration metrics."""

from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from app.core.confidence import (
    CONFIDENCE_FEATURE_SCHEMA_VERSION,
    FEATURE_NAMES,
    ConfidenceModelArtifact,
    bootstrap_ci,
    build_confidence_features,
    compare_confidence_models_cv,
    compute_brier_score,
    compute_coverage_accuracy_curve,
    compute_ece,
    compute_reliability_diagram,
    hand_weighted_score,
    load_confidence_model,
    save_confidence_model,
    score_confidence,
    train_platt_confidence_artifact,
    validate_calibration_records,
)


class _OutOfRangeEstimator:
    """Stub estimator returning invalid NaN probability to test safe fallback."""

    def predict_proba(self, x_mat: np.ndarray) -> np.ndarray:
        return np.array([[float("nan"), float("nan")] for _ in range(len(x_mat))])


def test_confidence_features_modes_and_hand_weighted_fallback(tmp_path: Path) -> None:
    """Features scale to [0, 1] and score_confidence labels heuristic fallback explicitly."""
    assert load_confidence_model(tmp_path / "missing.pkl") is None

    high_feats = build_confidence_features(
        agreement_ratio=1.0,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
        retrieval_top_score=0.9,
        repair_used=False,
        sanity_flag_count=0,
        verified_example_similarity=0.8,
        semantic_verification_score=1.0,
    )
    high_score = hand_weighted_score(high_feats)
    assert high_score >= 0.80

    low_feats = build_confidence_features(
        agreement_ratio=0.0,
        validation_passed=True,
        uses_approved_metric=False,
        assumptions_count=3,
        retrieval_top_score=0.2,
        repair_used=True,
        sanity_flag_count=2,
        semantic_verification_score=0.3,
    )
    conf, factors = score_confidence(low_feats, artifact=None)
    assert conf.score < 0.35
    assert conf.label == "low"
    assert conf.mode == "heuristic_fallback"
    assert len(factors) == 5


def test_calibration_metrics_curves_and_bootstrap_ci() -> None:
    """ECE, Brier, reliability diagram, coverage-accuracy, and bootstrap CI behave properly."""
    probs = [0.9, 0.85, 0.2, 0.1, 0.75, 0.65, 0.3, 0.95]
    labels = [1, 1, 0, 0, 1, 0, 0, 1]

    ece = compute_ece(probs, labels, n_bins=5)
    brier = compute_brier_score(probs, labels)
    assert 0.0 <= ece <= 1.0
    assert 0.0 <= brier <= 1.0

    rel = compute_reliability_diagram(probs, labels, n_bins=5)
    assert len(rel) == 5
    assert sum(int(b["count"]) for b in rel) == len(probs)

    curve = compute_coverage_accuracy_curve(probs, labels, thresholds=[0.0, 0.5, 0.8])
    assert curve[0]["coverage"] == 1.0
    assert curve[-1]["accuracy"] >= curve[0]["accuracy"]
    assert round(curve[-1]["accuracy"] + curve[-1]["risk"], 4) == 1.0

    pt, lo, hi = bootstrap_ci([1.0, 1.0, 0.0, 1.0, 1.0, 0.0], n_boot=200, seed=42)
    assert lo <= pt <= hi


def test_cv_comparison_and_platt_artifact_roundtrip(tmp_path: Path) -> None:
    """Compare rule-based, logistic regression, and Platt scaling, then save/load calibrated artifact."""
    rng = np.random.default_rng(42)
    n = 60
    x_mat = rng.uniform(0.0, 1.0, size=(n, len(FEATURE_NAMES)))
    logits = 2.5 * x_mat[:, 0] + 1.5 * x_mat[:, 2] - 2.0 * x_mat[:, 5] - 1.0
    y_vec = (logits > 0.0).astype(int)

    comp = compare_confidence_models_cv(x_mat, y_vec, n_splits=3, seed=42)
    assert set(comp.keys()) == {"rule_based", "logistic_regression", "logistic_regression_platt"}
    for model_metrics in comp.values():
        assert 0.0 <= model_metrics["ece"] <= 1.0
        assert 0.0 <= model_metrics["brier"] <= 1.0

    artifact = train_platt_confidence_artifact(
        x_mat,
        y_vec,
        seed=42,
        calibration_split="calibration",
        dataset_hash="abc123hash",
    )
    out_path = tmp_path / "confidence_model.pkl"
    save_confidence_model(artifact, out_path)
    loaded = load_confidence_model(out_path)
    assert loaded is not None
    assert loaded.version == artifact.version
    assert loaded.feature_schema_version == CONFIDENCE_FEATURE_SCHEMA_VERSION
    assert loaded.calibration_split == "calibration"
    assert loaded.sample_count == n
    assert loaded.positive_count + loaded.negative_count == n

    feats = build_confidence_features(
        agreement_ratio=1.0,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )
    conf, _ = score_confidence(feats, artifact=loaded)
    assert 0.0 <= conf.score <= 1.0
    assert conf.mode == "calibrated_model"


def test_corrupt_incompatible_and_out_of_range_artifacts_rejected_safely(tmp_path: Path) -> None:
    """Corrupted pickle, wrong feature schema, and NaN estimator outputs degrade safely without crashing."""
    corrupt_path = tmp_path / "corrupt.pkl"
    corrupt_path.write_bytes(b"not-a-valid-pickle-stream")
    assert load_confidence_model(corrupt_path) is None

    bad_schema_path = tmp_path / "bad_schema.pkl"
    bad_art = ConfidenceModelArtifact(
        version="v1",
        model_type="logistic_regression_platt",
        feature_names=("wrong_feature",),
        estimator=_OutOfRangeEstimator(),
    )
    with bad_schema_path.open("wb") as fh:
        pickle.dump(bad_art, fh)
    assert load_confidence_model(bad_schema_path) is None

    bad_ver_path = tmp_path / "bad_ver.pkl"
    bad_ver_art = ConfidenceModelArtifact(
        version="v1",
        model_type="logistic_regression_platt",
        feature_names=FEATURE_NAMES,
        estimator=_OutOfRangeEstimator(),
        feature_schema_version="legacy_v0",
    )
    with bad_ver_path.open("wb") as fh:
        pickle.dump(bad_ver_art, fh)
    assert load_confidence_model(bad_ver_path) is None

    nan_art = ConfidenceModelArtifact(
        version="v1",
        model_type="logistic_regression_platt",
        feature_names=FEATURE_NAMES,
        estimator=_OutOfRangeEstimator(),
    )
    feats = build_confidence_features(
        agreement_ratio=0.8,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )
    conf, _ = score_confidence(feats, artifact=nan_art)
    assert 0.0 <= conf.score <= 1.0
    assert conf.mode == "heuristic_fallback"


def test_calibration_split_isolation_rejects_test_split_missing_split_and_small_samples() -> None:
    """validate_calibration_records hard-rejects test-split leakage, missing splits, single-class, and tiny data."""
    base_feats = build_confidence_features(
        agreement_ratio=1.0,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    ).as_dict()

    def _make_records(n: int, *, split: str | None = "calibration", single_class: bool = False) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for idx in range(n):
            rec: dict[str, Any] = {
                "question_id": f"q_{idx}",
                "features": dict(base_feats),
                "correct": True if single_class else (idx % 2 == 0),
            }
            if split is not None:
                rec["split"] = split
            rows.append(rec)
        return rows

    # 1. Valid calibration split succeeds
    x_mat, y_vec, ds_hash = validate_calibration_records(_make_records(16, split="calibration"))
    assert x_mat.shape == (16, len(FEATURE_NAMES))
    assert len(y_vec) == 16 and len(ds_hash) == 64

    # 2. Held-out test split in records MUST be hard-rejected
    leaked = _make_records(15, split="calibration") + _make_records(1, split="test")
    with pytest.raises(ValueError, match="test"):
        validate_calibration_records(leaked)

    # 3. Explicitly requesting 'test' in allowed_splits MUST still be hard-rejected
    with pytest.raises(ValueError, match=r"(?i)test"):
        validate_calibration_records(_make_records(16, split="test"), allowed_splits=("test",))

    # 4. Missing split metadata MUST be rejected
    with pytest.raises(ValueError, match="split"):
        validate_calibration_records(_make_records(16, split=None))

    # 5. Too few samples (< 12) MUST be rejected
    with pytest.raises(ValueError, match="12"):
        validate_calibration_records(_make_records(8, split="calibration"))

    # 6. Single-class labels MUST be rejected
    with pytest.raises(ValueError, match="class"):
        validate_calibration_records(_make_records(16, split="calibration", single_class=True))
