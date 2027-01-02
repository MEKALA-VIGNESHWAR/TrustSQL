"""Comprehensive tests for confidence artifact contract, validation, atomic writes, split isolation, and fallback."""

from __future__ import annotations

import pickle
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.confidence import (
    ARTIFACT_FORMAT_VERSION,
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
    validate_confidence_artifact,
)
from scripts.train_confidence import train_and_save_confidence_model


class _StubEstimator:
    """Configurable test estimator for validating artifact contract rejection paths."""

    def __init__(
        self,
        probs: Any,
        classes: tuple[int, ...] | None = (0, 1),
    ) -> None:
        self._probs = probs
        if classes is not None:
            self.classes_ = np.array(classes)

    def predict_proba(self, x_mat: np.ndarray) -> np.ndarray:
        del x_mat
        return np.asarray(self._probs, dtype=float)


def _valid_artifact_kwargs(**overrides: Any) -> dict[str, Any]:
    """Return baseline valid ConfidenceModelArtifact fields for targeted mutation tests."""
    base: dict[str, Any] = {
        "version": "2026-12-09.v2",
        "model_type": "logistic_regression_platt",
        "estimator": _StubEstimator([[0.25, 0.75]]),
        "artifact_format_version": ARTIFACT_FORMAT_VERSION,
        "calibration_method": "sigmoid",
        "estimator_type": "_StubEstimator",
        "class_labels": (0, 1),
        "feature_names": FEATURE_NAMES,
        "feature_schema_version": CONFIDENCE_FEATURE_SCHEMA_VERSION,
        "calibration_split": "calibration",
        "dataset_hash": "deadbeef" * 8,
        "trained_at_utc": "2027-01-01T00:00:00+00:00",
        "sample_count": 24,
        "positive_count": 12,
        "negative_count": 12,
    }
    base.update(overrides)
    return base


def _make_calibration_records(
    n: int = 18,
    *,
    split: str | None = "calibration",
    single_class: bool = False,
) -> list[dict[str, Any]]:
    """Generate deterministic labeled calibration records."""
    rows: list[dict[str, Any]] = []
    for idx in range(n):
        is_pos = True if single_class else (idx % 2 == 0)
        feats = build_confidence_features(
            agreement_ratio=0.95 if is_pos else 0.25,
            validation_passed=True,
            uses_approved_metric=is_pos,
            assumptions_count=0 if is_pos else 3,
            retrieval_top_score=0.9 if is_pos else 0.2,
            repair_used=not is_pos,
            sanity_flag_count=0 if is_pos else 1,
            verified_example_similarity=0.8 if is_pos else 0.1,
        ).as_dict()
        rec: dict[str, Any] = {
            "question_id": f"q_{idx}",
            "features": feats,
            "correct": is_pos,
        }
        if split is not None:
            rec["split"] = split
        rows.append(rec)
    return rows


def test_confidence_features_modes_and_hand_weighted_fallback(tmp_path: Path) -> None:
    """Features scale to [0, 1] and missing artifact explicitly enters heuristic_fallback mode."""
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
    assert hand_weighted_score(high_feats) >= 0.80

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
    """Trained Platt artifact satisfies full contract, saves atomically, reloads, and scores calibrated_model."""
    rng = np.random.default_rng(42)
    n = 60
    x_mat = rng.uniform(0.0, 1.0, size=(n, len(FEATURE_NAMES)))
    logits = 2.5 * x_mat[:, 0] + 1.5 * x_mat[:, 2] - 2.0 * x_mat[:, 5] - 1.0
    y_vec = (logits > 0.0).astype(int)

    comp = compare_confidence_models_cv(x_mat, y_vec, n_splits=3, seed=42)
    assert set(comp.keys()) == {"rule_based", "logistic_regression", "logistic_regression_platt"}

    artifact = train_platt_confidence_artifact(
        x_mat,
        y_vec,
        seed=42,
        calibration_split="calibration",
        dataset_hash="abc123hash",
    )
    ok, reason = validate_confidence_artifact(artifact)
    assert ok is True and reason == "ok"

    out_path = tmp_path / "confidence_model.pkl"
    save_confidence_model(artifact, out_path)
    loaded = load_confidence_model(out_path)
    assert loaded is not None
    assert loaded.artifact_format_version == ARTIFACT_FORMAT_VERSION
    assert loaded.version == artifact.version
    assert loaded.calibration_method == "sigmoid"
    assert loaded.class_labels == (0, 1)
    assert loaded.sample_count == n

    feats = build_confidence_features(
        agreement_ratio=1.0,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )
    conf, _ = score_confidence(feats, artifact=loaded)
    assert 0.0 <= conf.score <= 1.0
    assert conf.mode == "calibrated_model"


def test_strict_artifact_contract_rejects_every_malformed_and_incompatible_variant(
    tmp_path: Path,
) -> None:
    """Reject corrupt files, bad versions, feature/order mismatches, bad classes, bad shapes, NaN/Inf/OOB, and missing metadata."""
    # 1. Corrupt pickle file
    corrupt_path = tmp_path / "corrupt.pkl"
    corrupt_path.write_bytes(b"corrupted-not-a-pickle")
    assert load_confidence_model(corrupt_path) is None

    invalid_variants: list[tuple[str, ConfidenceModelArtifact]] = [
        ("unsupported_format_version", ConfidenceModelArtifact(**_valid_artifact_kwargs(artifact_format_version="v0.legacy"))),
        ("feature_name_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(feature_names=("wrong_col",)))),
        ("feature_ordering_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(feature_names=tuple(reversed(FEATURE_NAMES))))),
        ("feature_schema_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(feature_schema_version="v0.old"))),
        ("unsupported_model_type", ConfidenceModelArtifact(**_valid_artifact_kwargs(model_type="xgboost_unapproved"))),
        ("unsupported_calibration_method", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_method="magic"))),
        ("missing_dataset_hash", ConfidenceModelArtifact(**_valid_artifact_kwargs(dataset_hash=""))),
        ("missing_timestamp", ConfidenceModelArtifact(**_valid_artifact_kwargs(trained_at_utc=""))),
        ("test_split_in_artifact", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_split="test"))),
        ("invalid_class_labels_meta", ConfidenceModelArtifact(**_valid_artifact_kwargs(class_labels=(1, 0)))),  # type: ignore[arg-type]
        ("invalid_estimator_classes_order", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_StubEstimator([[0.3, 0.7]], classes=(1, 0))))),
        ("estimator_missing_predict_proba", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=object()))),
        ("invalid_probability_shape", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_StubEstimator([[0.2, 0.3, 0.5]])))),
        ("nan_probabilities", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_StubEstimator([[float("nan"), float("nan")]])))),
        ("inf_probabilities", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_StubEstimator([[float("inf"), 0.0]])))),
        ("out_of_range_probabilities", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_StubEstimator([[-0.5, 1.5]])))),
        ("insufficient_sample_metadata", ConfidenceModelArtifact(**_valid_artifact_kwargs(sample_count=4, positive_count=2, negative_count=2))),
    ]

    feats = build_confidence_features(
        agreement_ratio=0.8,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )

    for tag, bad_artifact in invalid_variants:
        ok, _ = validate_confidence_artifact(bad_artifact)
        assert ok is False, f"Variant '{tag}' should have been rejected by validate_confidence_artifact"

        p = tmp_path / f"{tag}.pkl"
        with p.open("wb") as fh:
            pickle.dump(bad_artifact, fh)
        assert load_confidence_model(p) is None, f"Variant '{tag}' should be rejected by load_confidence_model"

        # Scoring directly with a rejected artifact MUST fall back to heuristic_fallback
        conf, _ = score_confidence(feats, artifact=bad_artifact)
        assert conf.mode == "heuristic_fallback"
        assert 0.0 <= conf.score <= 1.0

        # save_confidence_model MUST refuse to write invalid artifacts
        with pytest.raises(ValueError):
            save_confidence_model(bad_artifact, tmp_path / f"refused_{tag}.pkl")


def test_calibration_split_isolation_and_failed_retraining_preserves_prior_valid_artifact(
    tmp_path: Path,
) -> None:
    """Reject test-split, missing split, missing feature, tiny/single-class data; failed retrain keeps prior model intact."""
    # 1. Valid calibration training succeeds and writes artifact atomically
    model_path = tmp_path / "confidence_model.pkl"
    valid_records = _make_calibration_records(18, split="calibration")
    art1, _ = train_and_save_confidence_model(valid_records, output_path=model_path)
    original_bytes = model_path.read_bytes()
    assert load_confidence_model(model_path) is not None

    # 2. Failed retraining attempts (test split, single class, <12 samples, missing split, missing feature)
    #    MUST all raise ValueError AND preserve the exact previously valid artifact on disk!
    bad_batches: list[tuple[str, list[dict[str, Any]], tuple[str, ...]]] = [
        ("test_split_present", _make_calibration_records(15, split="calibration") + _make_calibration_records(1, split="test"), ("calibration",)),
        ("test_in_allowed_splits", _make_calibration_records(16, split="test"), ("test",)),
        ("missing_split", _make_calibration_records(16, split=None), ("calibration",)),
        ("insufficient_samples", _make_calibration_records(8, split="calibration"), ("calibration",)),
        ("single_class", _make_calibration_records(16, split="calibration", single_class=True), ("calibration",)),
    ]
    missing_feat_batch = _make_calibration_records(16, split="calibration")
    del missing_feat_batch[0]["features"]["retrieval_top_score"]
    bad_batches.append(("missing_feature", missing_feat_batch, ("calibration",)))

    for label, batch, allowed in bad_batches:
        with pytest.raises(ValueError):
            validate_calibration_records(batch, allowed_splits=allowed)
        with pytest.raises(ValueError):
            train_and_save_confidence_model(batch, output_path=model_path, allowed_splits=allowed)
        # Previously valid artifact MUST remain completely intact and loadable
        assert model_path.read_bytes() == original_bytes, f"Failed batch '{label}' corrupted existing model!"
        reloaded = load_confidence_model(model_path)
        assert reloaded is not None and reloaded.dataset_hash == art1.dataset_hash
