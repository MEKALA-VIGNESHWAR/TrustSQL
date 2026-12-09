"""Unit tests for confidence features, calibration metrics, CV comparison, and artifact loading."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from app.core.confidence import (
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
)


def test_confidence_features_and_hand_weighted_fallback(tmp_path: Path) -> None:
    """Features scale to [0, 1] and fallback works when model artifact is absent."""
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
    )
    conf, factors = score_confidence(low_feats, artifact=None)
    assert conf.score < 0.35
    assert conf.label == "low"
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
    """Compare rule-based, logistic regression, and Platt scaling, then save/load artifact."""
    rng = np.random.default_rng(42)
    n = 60
    x_mat = rng.uniform(0.0, 1.0, size=(n, 8))
    logits = 2.5 * x_mat[:, 0] + 1.5 * x_mat[:, 2] - 2.0 * x_mat[:, 5] - 1.0
    y_vec = (logits > 0.0).astype(int)

    comp = compare_confidence_models_cv(x_mat, y_vec, n_splits=3, seed=42)
    assert set(comp.keys()) == {"rule_based", "logistic_regression", "logistic_regression_platt"}
    for model_metrics in comp.values():
        assert 0.0 <= model_metrics["ece"] <= 1.0
        assert 0.0 <= model_metrics["brier"] <= 1.0

    artifact = train_platt_confidence_artifact(x_mat, y_vec, seed=42)
    out_path = tmp_path / "confidence_model.pkl"
    save_confidence_model(artifact, out_path)
    loaded = load_confidence_model(out_path)
    assert loaded is not None
    assert loaded.version == artifact.version

    feats = build_confidence_features(
        agreement_ratio=1.0,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )
    conf, _ = score_confidence(feats, artifact=loaded)
    assert 0.0 <= conf.score <= 1.0
