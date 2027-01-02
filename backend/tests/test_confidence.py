"""Comprehensive tests for strict confidence artifact validation, atomic writes, split isolation, and fallback."""

from __future__ import annotations

import logging
import pickle
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sklearn.calibration import CalibratedClassifierCV  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.confidence import (
    ARTIFACT_FORMAT_VERSION,
    CONFIDENCE_FEATURE_SCHEMA_VERSION,
    CONFIDENCE_MODEL_VERSION,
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
    """Unapproved estimator type used to verify runtime type enforcement."""

    def __init__(self, probs: Any, classes: tuple[int, ...] | None = (0, 1)) -> None:
        self._probs = probs
        if classes is not None:
            self.classes_ = np.array(classes)

    def predict_proba(self, x_mat: np.ndarray) -> np.ndarray:
        return np.tile(np.asarray(self._probs, dtype=float), (len(x_mat), 1))


class _SpoofedCalibratedSubclass(CalibratedClassifierCV):
    """Subclass of CalibratedClassifierCV to verify exact runtime class check rejects spoofed subclasses."""


def _fit_real_calibrated(method: str = "sigmoid", seed: int = 42) -> CalibratedClassifierCV:
    """Return a real fitted sklearn CalibratedClassifierCV on synthetic binary data."""
    rng = np.random.default_rng(seed)
    x_mat = rng.uniform(0.0, 1.0, size=(30, len(FEATURE_NAMES)))
    y_vec = (x_mat[:, 0] + x_mat[:, 1] > 1.0).astype(int)
    est = CalibratedClassifierCV(
        LogisticRegression(max_iter=1000, random_state=seed),
        method=method,
        cv=3,
    )
    est.fit(x_mat, y_vec)
    return est


def _fit_real_logreg(seed: int = 42) -> LogisticRegression:
    """Return a real fitted sklearn LogisticRegression on synthetic binary data."""
    rng = np.random.default_rng(seed)
    x_mat = rng.uniform(0.0, 1.0, size=(30, len(FEATURE_NAMES)))
    y_vec = (x_mat[:, 0] + x_mat[:, 1] > 1.0).astype(int)
    est = LogisticRegression(max_iter=1000, random_state=seed)
    est.fit(x_mat, y_vec)
    return est


def _valid_artifact_kwargs(**overrides: Any) -> dict[str, Any]:
    """Return baseline valid ConfidenceModelArtifact fields backed by a real fitted estimator."""
    base: dict[str, Any] = {
        "version": CONFIDENCE_MODEL_VERSION,
        "model_type": "logistic_regression_platt",
        "estimator": _fit_real_calibrated("sigmoid"),
        "artifact_format_version": ARTIFACT_FORMAT_VERSION,
        "calibration_method": "sigmoid",
        "estimator_type": "CalibratedClassifierCV",
        "class_labels": (0, 1),
        "feature_names": FEATURE_NAMES,
        "feature_schema_version": CONFIDENCE_FEATURE_SCHEMA_VERSION,
        "calibration_split": "calibration",
        "dataset_hash": "deadbeef" * 8,
        "trained_at_utc": "2027-01-01T00:00:00+00:00",
        "sample_count": 30,
        "positive_count": 15,
        "negative_count": 15,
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


def test_valid_platt_and_logreg_artifacts_roundtrip_and_score_calibrated(tmp_path: Path) -> None:
    """Both valid Platt-calibrated and LogisticRegression artifacts pass strict contract and reload atomically."""
    rng = np.random.default_rng(42)
    n = 60
    x_mat = rng.uniform(0.0, 1.0, size=(n, len(FEATURE_NAMES)))
    logits = 2.5 * x_mat[:, 0] + 1.5 * x_mat[:, 2] - 2.0 * x_mat[:, 5] - 1.0
    y_vec = (logits > 0.0).astype(int)

    comp = compare_confidence_models_cv(x_mat, y_vec, n_splits=3, seed=42)
    assert set(comp.keys()) == {"rule_based", "logistic_regression", "logistic_regression_platt"}

    # 1. Valid CalibratedClassifierCV (sigmoid) artifact
    platt_art = train_platt_confidence_artifact(
        x_mat,
        y_vec,
        seed=42,
        calibration_split="calibration",
        dataset_hash="abcdef0123456789abcdef0123456789",
    )
    ok, reason = validate_confidence_artifact(platt_art)
    assert ok is True and reason == "ok"

    out_path = tmp_path / "confidence_platt.pkl"
    save_confidence_model(platt_art, out_path)
    loaded = load_confidence_model(out_path)
    assert loaded is not None
    assert loaded.artifact_format_version == ARTIFACT_FORMAT_VERSION
    assert loaded.version == CONFIDENCE_MODEL_VERSION
    assert loaded.estimator_type == "CalibratedClassifierCV"
    assert loaded.calibration_method == "sigmoid"
    assert loaded.class_labels == (0, 1)
    assert loaded.sample_count == n

    # 2. Valid LogisticRegression (calibration_method="none") artifact
    lr_art = ConfidenceModelArtifact(
        **_valid_artifact_kwargs(
            model_type="logistic_regression",
            calibration_method="none",
            estimator_type="LogisticRegression",
            estimator=_fit_real_logreg(),
        )
    )
    ok_lr, reason_lr = validate_confidence_artifact(lr_art)
    assert ok_lr is True and reason_lr == "ok"

    feats = build_confidence_features(
        agreement_ratio=1.0,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )
    conf, _ = score_confidence(feats, artifact=loaded)
    assert 0.0 <= conf.score <= 1.0
    assert conf.mode == "calibrated_model"


def test_strict_artifact_contract_rejects_metadata_type_version_and_class_violations(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reject corrupt files, wrong versions, mismatched estimator runtime type, missing classes_, bad splits, and bad metadata."""
    # Corrupt pickle file must not crash startup and must log rejection reason
    corrupt_path = tmp_path / "corrupt.pkl"
    corrupt_path.write_bytes(b"corrupted-not-a-pickle")
    with caplog.at_level(logging.WARNING, logger="trustsql.confidence"):
        assert load_confidence_model(corrupt_path) is None
    assert any("Rejected corrupt confidence artifact" in rec.message for rec in caplog.records)

    # Non-artifact pickled payload (e.g., plain dict)
    dict_path = tmp_path / "dict_payload.pkl"
    with dict_path.open("wb") as fh:
        pickle.dump({"not": "an artifact"}, fh)
    assert load_confidence_model(dict_path) is None

    # Real estimator whose classes_ is mutated to wrong ordering (1, 0), multiclass, or deleted
    est_reversed_classes = _fit_real_calibrated("sigmoid")
    est_reversed_classes.classes_ = np.array([1, 0])

    est_multiclass = _fit_real_calibrated("sigmoid")
    est_multiclass.classes_ = np.array([0, 1, 2])

    est_bool_classes = _fit_real_calibrated("sigmoid")
    est_bool_classes.classes_ = np.array([False, True])

    est_missing_classes = _fit_real_calibrated("sigmoid")
    delattr(est_missing_classes, "classes_")

    spoofed_est = _SpoofedCalibratedSubclass(LogisticRegression(max_iter=1000), method="sigmoid", cv=3)
    rng = np.random.default_rng(7)
    sx = rng.uniform(0.0, 1.0, size=(24, len(FEATURE_NAMES)))
    sy = (sx[:, 0] > 0.5).astype(int)
    spoofed_est.fit(sx, sy)

    invalid_variants: list[tuple[str, ConfidenceModelArtifact]] = [
        # Version & format allowlists
        ("unsupported_format_version", ConfidenceModelArtifact(**_valid_artifact_kwargs(artifact_format_version="v0.legacy"))),
        ("unsupported_model_version", ConfidenceModelArtifact(**_valid_artifact_kwargs(version="2020-01-01.v0"))),
        ("empty_model_version", ConfidenceModelArtifact(**_valid_artifact_kwargs(version=""))),
        # Model type, estimator_type, calibration_method & runtime compatibility
        ("unsupported_model_type", ConfidenceModelArtifact(**_valid_artifact_kwargs(model_type="xgboost_unapproved"))),
        ("unsupported_calibration_method", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_method="magic"))),
        ("unsupported_estimator_type_meta", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator_type="RandomForestClassifier"))),
        ("runtime_vs_declared_estimator_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_fit_real_logreg(), estimator_type="CalibratedClassifierCV"))),
        ("unapproved_custom_stub_estimator", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_StubEstimator([[0.25, 0.75]]), estimator_type="CalibratedClassifierCV"))),
        ("spoofed_subclass_estimator", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=spoofed_est, estimator_type="CalibratedClassifierCV"))),
        ("platt_model_with_none_calibration", ConfidenceModelArtifact(**_valid_artifact_kwargs(model_type="logistic_regression_platt", calibration_method="none"))),
        ("logreg_model_with_calibrated_estimator", ConfidenceModelArtifact(**_valid_artifact_kwargs(model_type="logistic_regression", calibration_method="none", estimator_type="CalibratedClassifierCV"))),
        ("calibrator_runtime_method_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=_fit_real_calibrated("isotonic"), calibration_method="sigmoid"))),
        # Feature schema & exact ordering
        ("feature_name_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(feature_names=("wrong_col",)))),
        ("feature_ordering_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(feature_names=tuple(reversed(FEATURE_NAMES))))),
        ("feature_schema_mismatch", ConfidenceModelArtifact(**_valid_artifact_kwargs(feature_schema_version="v0.old"))),
        # Required classes_ attribute & exact binary (0, 1) labels
        ("invalid_class_labels_meta", ConfidenceModelArtifact(**_valid_artifact_kwargs(class_labels=(1, 0)))),  # type: ignore[arg-type]
        ("bool_class_labels_meta", ConfidenceModelArtifact(**_valid_artifact_kwargs(class_labels=(False, True)))),  # type: ignore[arg-type]
        ("estimator_missing_classes_attr", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=est_missing_classes))),
        ("estimator_reversed_classes", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=est_reversed_classes))),
        ("estimator_multiclass_classes", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=est_multiclass))),
        ("estimator_bool_classes", ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=est_bool_classes))),
        # Calibration split allowlist (reject test & arbitrary strings)
        ("test_split_in_artifact", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_split="test"))),
        ("mixed_test_split_in_artifact", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_split="calibration,test"))),
        ("arbitrary_split_in_artifact", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_split="production_dump"))),
        ("empty_split_in_artifact", ConfidenceModelArtifact(**_valid_artifact_kwargs(calibration_split=""))),
        # Required provenance metadata
        ("missing_dataset_hash", ConfidenceModelArtifact(**_valid_artifact_kwargs(dataset_hash=""))),
        ("non_hex_dataset_hash", ConfidenceModelArtifact(**_valid_artifact_kwargs(dataset_hash="not-a-valid-hex-digest!!"))),
        ("short_dataset_hash", ConfidenceModelArtifact(**_valid_artifact_kwargs(dataset_hash="abcd1234"))),
        ("missing_timestamp", ConfidenceModelArtifact(**_valid_artifact_kwargs(trained_at_utc=""))),
        ("malformed_timestamp", ConfidenceModelArtifact(**_valid_artifact_kwargs(trained_at_utc="yesterday"))),
        ("naive_timestamp_without_tz", ConfidenceModelArtifact(**_valid_artifact_kwargs(trained_at_utc="2027-01-01T00:00:00"))),
        ("insufficient_sample_metadata", ConfidenceModelArtifact(**_valid_artifact_kwargs(sample_count=4, positive_count=2, negative_count=2))),
        ("mismatched_sample_sum_metadata", ConfidenceModelArtifact(**_valid_artifact_kwargs(sample_count=30, positive_count=10, negative_count=10))),
        ("bool_sample_count_metadata", ConfidenceModelArtifact(**_valid_artifact_kwargs(sample_count=True))),  # type: ignore[arg-type]
    ]

    feats = build_confidence_features(
        agreement_ratio=0.8,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )

    for tag, bad_artifact in invalid_variants:
        ok, reason = validate_confidence_artifact(bad_artifact)
        assert ok is False and reason, f"Variant '{tag}' should have been rejected"

        p = tmp_path / f"{tag}.pkl"
        with p.open("wb") as fh:
            pickle.dump(bad_artifact, fh)
        assert load_confidence_model(p) is None, f"Variant '{tag}' should be rejected by load_confidence_model"

        conf, _ = score_confidence(feats, artifact=bad_artifact)
        assert conf.mode == "heuristic_fallback"
        assert 0.0 <= conf.score <= 1.0

        with pytest.raises(ValueError):
            save_confidence_model(bad_artifact, tmp_path / f"refused_{tag}.pkl")


def test_invalid_probability_outputs_rejected_during_validation_and_runtime_scoring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject bad shapes, NaN, Inf, out-of-range, and unnormalized probabilities on real estimators."""
    feats = build_confidence_features(
        agreement_ratio=0.8,
        validation_passed=True,
        uses_approved_metric=True,
        assumptions_count=0,
    )

    bad_outputs: list[tuple[str, Any]] = [
        ("shape_3_cols", lambda x: np.tile([0.2, 0.3, 0.5], (len(x), 1))),
        ("shape_1d", lambda x: np.full((len(x),), 0.7)),
        ("nan_proba", lambda x: np.tile([float("nan"), float("nan")], (len(x), 1))),
        ("inf_proba", lambda x: np.tile([float("inf"), 0.0], (len(x), 1))),
        ("negative_proba", lambda x: np.tile([-0.1, 1.1], (len(x), 1))),
        ("above_one_proba", lambda x: np.tile([0.0, 1.5], (len(x), 1))),
        ("unnormalized_sum", lambda x: np.tile([0.3, 0.3], (len(x), 1))),
    ]

    for tag, bad_fn in bad_outputs:
        est = _fit_real_calibrated("sigmoid")
        monkeypatch.setattr(est, "predict_proba", bad_fn)
        art = ConfidenceModelArtifact(**_valid_artifact_kwargs(estimator=est))
        ok, reason = validate_confidence_artifact(art)
        assert ok is False and reason, f"Bad probability case '{tag}' must be rejected"

        conf, _ = score_confidence(feats, artifact=art)
        assert conf.mode == "heuristic_fallback"
        assert 0.0 <= conf.score <= 1.0


def test_calibration_split_isolation_and_failed_retraining_preserves_prior_valid_artifact(
    tmp_path: Path,
) -> None:
    """Reject test-split, arbitrary/missing splits, missing features, tiny/single-class data; preserve prior valid model."""
    model_path = tmp_path / "confidence_model.pkl"
    valid_records = _make_calibration_records(18, split="calibration")
    art1, _ = train_and_save_confidence_model(valid_records, output_path=model_path)
    original_bytes = model_path.read_bytes()
    assert load_confidence_model(model_path) is not None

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
        assert model_path.read_bytes() == original_bytes, f"Failed batch '{label}' corrupted existing model!"
        reloaded = load_confidence_model(model_path)
        assert reloaded is not None and reloaded.dataset_hash == art1.dataset_hash
