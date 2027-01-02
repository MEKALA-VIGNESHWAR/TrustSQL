"""Confidence scoring, explicit provenance modes, split-isolated calibration, and bootstrap CIs."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import pickle
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeGuard

import numpy as np
from sklearn.calibration import CalibratedClassifierCV  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from sklearn.model_selection import StratifiedKFold  # type: ignore[import-untyped]

from app.schemas.ask import AskConfidence, ConfidenceFactor, ConfidenceMode

logger = logging.getLogger("trustsql.confidence")

CONFIDENCE_MODEL_VERSION = "2026-12-09.v2"
ARTIFACT_FORMAT_VERSION = "confidence_artifact.v2"
FEATURE_SCHEMA_VERSION = "v1.8features"
CONFIDENCE_FEATURE_SCHEMA_VERSION = FEATURE_SCHEMA_VERSION

SUPPORTED_MODEL_VERSIONS: frozenset[str] = frozenset({CONFIDENCE_MODEL_VERSION})
SUPPORTED_ARTIFACT_FORMAT_VERSIONS: frozenset[str] = frozenset({ARTIFACT_FORMAT_VERSION})
APPROVED_MODEL_TYPES: frozenset[str] = frozenset(
    {"logistic_regression_platt", "logistic_regression"}
)
APPROVED_CALIBRATION_METHODS: frozenset[str] = frozenset({"sigmoid", "isotonic", "none"})
APPROVED_ESTIMATOR_CLASSES: dict[str, type[Any]] = {
    "CalibratedClassifierCV": CalibratedClassifierCV,
    "LogisticRegression": LogisticRegression,
}
MODEL_TYPE_COMPATIBILITY: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "logistic_regression_platt": (
        frozenset({"CalibratedClassifierCV"}),
        frozenset({"sigmoid", "isotonic"}),
    ),
    "logistic_regression": (
        frozenset({"LogisticRegression"}),
        frozenset({"none"}),
    ),
}
ALLOWED_CALIBRATION_SPLITS: frozenset[str] = frozenset({"calibration", "dev"})
EXPECTED_CLASS_LABELS: tuple[int, int] = (0, 1)
MIN_ARTIFACT_SAMPLES = 10
MIN_ARTIFACT_CLASS_COUNT = 3
PROBABILITY_SUM_TOLERANCE = 1e-4
PROBABILITY_BOUND_TOLERANCE = 1e-9
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")

FEATURE_NAMES: tuple[str, ...] = (
    "candidate_agreement_ratio",
    "validation_checks_passed",
    "semantic_metric_used",
    "assumptions_inverse",
    "retrieval_top_score",
    "repair_loop_used",
    "sanity_flags_penalty",
    "verified_example_similarity",
)


@dataclass(frozen=True)
class ConfidenceFeatures:
    """Eight 0-1 scaled features per Plan §8.7."""

    candidate_agreement_ratio: float
    validation_checks_passed: float
    semantic_metric_used: float
    assumptions_inverse: float
    retrieval_top_score: float
    repair_loop_used: float
    sanity_flags_penalty: float
    verified_example_similarity: float

    def to_vector(self) -> list[float]:
        """Return features in canonical model order."""
        return [
            self.candidate_agreement_ratio,
            self.validation_checks_passed,
            self.semantic_metric_used,
            self.assumptions_inverse,
            self.retrieval_top_score,
            self.repair_loop_used,
            self.sanity_flags_penalty,
            self.verified_example_similarity,
        ]

    def as_dict(self) -> dict[str, float]:
        """Return features as a name-keyed dictionary."""
        return dict(zip(FEATURE_NAMES, self.to_vector(), strict=True))


@dataclass(frozen=True)
class ConfidenceModelArtifact:
    """Versioned calibrated confidence model persisted on disk with full split provenance.

    Security trust boundary:
    Pickle-serialized ConfidenceModelArtifact files MUST only be loaded from trusted,
    application-controlled server paths (CONFIDENCE_MODEL_PATH). Never pass user-uploaded
    or untrusted file paths to `load_confidence_model()`.
    """

    version: str
    model_type: str
    estimator: Any
    artifact_format_version: str = ARTIFACT_FORMAT_VERSION
    calibration_method: str = "sigmoid"
    estimator_type: str = "CalibratedClassifierCV"
    class_labels: tuple[int, int] = (0, 1)
    feature_names: tuple[str, ...] = FEATURE_NAMES
    feature_schema_version: str = FEATURE_SCHEMA_VERSION
    calibration_split: str = "calibration"
    dataset_hash: str = ""
    trained_at_utc: str = ""
    sample_count: int = 0
    positive_count: int = 0
    negative_count: int = 0


def confidence_label(score: float) -> str:
    """Map numeric confidence score to high/medium/low label."""
    if score >= 0.80:
        return "high"
    if score >= 0.50:
        return "medium"
    return "low"


def _clamp01(val: float) -> float:
    """Clamp a finite numeric value into [0.0, 1.0]; raise ValueError on NaN/Inf."""
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"Non-finite confidence value: {val}")
    return max(0.0, min(1.0, fval))


def build_confidence_features(
    *,
    agreement_ratio: float,
    validation_passed: bool,
    uses_approved_metric: bool,
    assumptions_count: int,
    retrieval_top_score: float = 0.0,
    repair_used: bool = False,
    sanity_flag_count: int = 0,
    verified_example_similarity: float = 0.0,
    semantic_verification_score: float = 1.0,
) -> ConfidenceFeatures:
    """Scale raw pipeline signals (including semantic verification) into [0, 1] confidence features."""
    sem_clamped = _clamp01(semantic_verification_score)
    combined_validation = (0.40 + 0.60 * sem_clamped) if validation_passed else 0.0
    return ConfidenceFeatures(
        candidate_agreement_ratio=_clamp01(agreement_ratio),
        validation_checks_passed=round(combined_validation, 4),
        semantic_metric_used=1.0 if uses_approved_metric else 0.0,
        assumptions_inverse=_clamp01(1.0 / (1.0 + max(0, assumptions_count))),
        retrieval_top_score=_clamp01(retrieval_top_score),
        repair_loop_used=1.0 if repair_used else 0.0,
        sanity_flags_penalty=_clamp01(0.5 * max(0, sanity_flag_count)),
        verified_example_similarity=_clamp01(verified_example_similarity),
    )


def hand_weighted_score(features: ConfidenceFeatures) -> float:
    """Compute fallback heuristic 0-1 confidence score when no trained model exists."""
    score = 0.30
    score += 0.25 * features.candidate_agreement_ratio
    score += 0.15 * features.validation_checks_passed
    score += 0.15 * features.semantic_metric_used
    score += 0.10 * features.assumptions_inverse
    score += 0.05 * features.retrieval_top_score
    score += 0.05 * features.verified_example_similarity
    score -= 0.20 * features.repair_loop_used
    score -= 0.25 * features.sanity_flags_penalty
    return round(max(0.0, min(1.0, score)), 4)


def explain_confidence_factors(features: ConfidenceFeatures) -> list[ConfidenceFactor]:
    """Return human-readable factor contributions for UI display."""
    return [
        ConfidenceFactor(
            name="candidate_agreement",
            value=round(features.candidate_agreement_ratio, 3),
            effect="+0.25 max" if features.candidate_agreement_ratio > 0.5 else "mixed",
        ),
        ConfidenceFactor(
            name="approved_metric",
            value=features.semantic_metric_used,
            effect="+0.15" if features.semantic_metric_used > 0.5 else "0.00",
        ),
        ConfidenceFactor(
            name="assumptions_inverse",
            value=round(features.assumptions_inverse, 3),
            effect="+0.10 max",
        ),
        ConfidenceFactor(
            name="repair_loop_used",
            value=features.repair_loop_used,
            effect="-0.20" if features.repair_loop_used > 0.5 else "0.00",
        ),
        ConfidenceFactor(
            name="sanity_flags_penalty",
            value=round(features.sanity_flags_penalty, 3),
            effect=f"-{0.25 * features.sanity_flags_penalty:.2f}",
        ),
    ]


def _is_strict_int(value: Any) -> TypeGuard[int]:
    """Return True only for plain integers (excluding bool, which subclasses int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_probability_matrix(probs_raw: Any, *, expected_rows: int) -> tuple[bool, str]:
    """Validate predict_proba output shape, finiteness, [0, 1] bounds, and row normalization."""
    try:
        probs = np.asarray(probs_raw, dtype=float)
    except Exception as exc:  # noqa: BLE001
        return False, f"Estimator probability output is not numeric: {type(exc).__name__}."
    if probs.ndim != 2 or probs.shape != (expected_rows, 2):
        return (
            False,
            f"Estimator predict_proba returned invalid shape {probs.shape}; expected ({expected_rows}, 2).",
        )
    if not bool(np.all(np.isfinite(probs))):
        return False, "Estimator predict_proba returned non-finite (NaN/Inf) probability."
    if bool(np.any(probs < -PROBABILITY_BOUND_TOLERANCE)) or bool(
        np.any(probs > 1.0 + PROBABILITY_BOUND_TOLERANCE)
    ):
        return False, "Estimator predict_proba returned out-of-range probability outside [0, 1]."
    row_sums = np.sum(probs, axis=1)
    if bool(np.any(np.abs(row_sums - 1.0) > PROBABILITY_SUM_TOLERANCE)):
        return False, "Estimator predict_proba row probabilities are not normalized to sum to 1."
    return True, "ok"


def _validate_calibration_split_metadata(raw_split: Any) -> tuple[bool, str]:
    """Validate calibration_split contains only approved non-test split names."""
    if not isinstance(raw_split, str) or not raw_split.strip():
        return False, "Missing required calibration_split metadata."
    tokens = [s.strip().lower() for s in raw_split.split(",") if s.strip()]
    if not tokens:
        return False, "Empty calibration_split metadata."
    if "test" in tokens:
        return False, "Held-out 'test' split is forbidden in calibration_split metadata."
    invalid = [t for t in tokens if t not in ALLOWED_CALIBRATION_SPLITS]
    if invalid:
        return (
            False,
            f"Unsupported calibration_split value(s) {invalid}; allowed: {sorted(ALLOWED_CALIBRATION_SPLITS)}.",
        )
    return True, "ok"


def validate_confidence_artifact(artifact: Any) -> tuple[bool, str]:
    """Validate structure, versions, estimator runtime type, feature order, classes, metadata, and probabilities."""
    if not isinstance(artifact, ConfidenceModelArtifact):
        return False, "Artifact is not a ConfidenceModelArtifact instance."

    fmt_ver = getattr(artifact, "artifact_format_version", None)
    if fmt_ver not in SUPPORTED_ARTIFACT_FORMAT_VERSIONS:
        return False, f"Unsupported artifact_format_version '{fmt_ver}'."

    model_ver = getattr(artifact, "version", None)
    if not isinstance(model_ver, str) or model_ver not in SUPPORTED_MODEL_VERSIONS:
        return False, f"Unsupported model version '{model_ver}'."

    model_type = getattr(artifact, "model_type", None)
    if model_type not in APPROVED_MODEL_TYPES:
        return False, f"Unsupported model_type '{model_type}'."

    cal_method = getattr(artifact, "calibration_method", None)
    if cal_method not in APPROVED_CALIBRATION_METHODS:
        return False, f"Unsupported calibration_method '{cal_method}'."

    est_type_name = getattr(artifact, "estimator_type", None)
    if not isinstance(est_type_name, str) or est_type_name not in APPROVED_ESTIMATOR_CLASSES:
        return False, f"Unsupported estimator_type '{est_type_name}'."

    allowed_estimators, allowed_cal_methods = MODEL_TYPE_COMPATIBILITY[model_type]
    if est_type_name not in allowed_estimators:
        return (
            False,
            f"Estimator type '{est_type_name}' is incompatible with model_type '{model_type}'.",
        )
    if cal_method not in allowed_cal_methods:
        return (
            False,
            f"Calibration method '{cal_method}' is incompatible with model_type '{model_type}'.",
        )

    feat_names = getattr(artifact, "feature_names", None)
    if not isinstance(feat_names, (tuple, list)) or tuple(feat_names) != FEATURE_NAMES:
        return False, "Feature names or exact feature ordering do not match FEATURE_NAMES."

    feat_schema_ver = getattr(artifact, "feature_schema_version", None)
    if feat_schema_ver != FEATURE_SCHEMA_VERSION:
        return False, f"Incompatible feature_schema_version '{feat_schema_ver}'."

    class_labels = getattr(artifact, "class_labels", None)
    if (
        not isinstance(class_labels, (tuple, list))
        or len(class_labels) != 2
        or not all(_is_strict_int(c) for c in class_labels)
        or tuple(class_labels) != EXPECTED_CLASS_LABELS
    ):
        return False, f"Invalid class_labels ordering: {class_labels!r}; expected {EXPECTED_CLASS_LABELS}."

    split_ok, split_reason = _validate_calibration_split_metadata(
        getattr(artifact, "calibration_split", None)
    )
    if not split_ok:
        return False, split_reason

    ds_hash = getattr(artifact, "dataset_hash", None)
    if (
        not isinstance(ds_hash, str)
        or len(ds_hash.strip()) < 16
        or not all(ch in _HEX_CHARS for ch in ds_hash.strip())
    ):
        return False, "Missing or malformed hex dataset_hash provenance."

    trained_at = getattr(artifact, "trained_at_utc", None)
    if not isinstance(trained_at, str) or not trained_at.strip():
        return False, "Missing required trained_at_utc provenance."
    try:
        parsed_ts = datetime.fromisoformat(trained_at.strip())
    except ValueError:
        return False, "Malformed ISO-8601 trained_at_utc timestamp."
    if parsed_ts.tzinfo is None:
        return False, "trained_at_utc timestamp must include timezone information."

    sample_cnt = getattr(artifact, "sample_count", None)
    pos_cnt = getattr(artifact, "positive_count", None)
    neg_cnt = getattr(artifact, "negative_count", None)
    if (
        not _is_strict_int(sample_cnt)
        or not _is_strict_int(pos_cnt)
        or not _is_strict_int(neg_cnt)
        or sample_cnt < MIN_ARTIFACT_SAMPLES
        or pos_cnt < MIN_ARTIFACT_CLASS_COUNT
        or neg_cnt < MIN_ARTIFACT_CLASS_COUNT
        or (pos_cnt + neg_cnt) != sample_cnt
    ):
        return False, "Invalid sample/class count provenance metadata."

    est = getattr(artifact, "estimator", None)
    expected_cls = APPROVED_ESTIMATOR_CLASSES[est_type_name]
    if est is None or type(est) is not expected_cls:
        return (
            False,
            f"Actual estimator runtime type '{type(est).__name__}' does not match declared estimator_type '{est_type_name}'.",
        )
    if not callable(getattr(est, "predict_proba", None)):
        return False, "Estimator does not implement callable predict_proba()."

    if isinstance(est, CalibratedClassifierCV):
        est_method = getattr(est, "method", None)
        if est_method != cal_method:
            return (
                False,
                f"CalibratedClassifierCV method '{est_method}' does not match artifact calibration_method '{cal_method}'.",
            )

    est_classes = getattr(est, "classes_", None)
    if est_classes is None:
        return False, "Estimator is missing required classes_ attribute."
    try:
        cls_list = list(est_classes)
        if len(cls_list) != 2 or any(isinstance(c, (bool, np.bool_)) for c in cls_list):
            return False, f"Estimator classes_ must be exact binary integers {EXPECTED_CLASS_LABELS}."
        cls_tuple = tuple(int(c) for c in cls_list)
    except Exception:  # noqa: BLE001
        return False, "Estimator classes_ could not be converted to binary integer labels."
    if cls_tuple != EXPECTED_CLASS_LABELS:
        return False, f"Estimator classes_ ordering must be {EXPECTED_CLASS_LABELS}, got {cls_tuple}."

    # Probe estimator probability output across boundary & neutral feature vectors
    try:
        probe_mat = np.array(
            [
                [0.5] * len(FEATURE_NAMES),
                [0.0] * len(FEATURE_NAMES),
                [1.0] * len(FEATURE_NAMES),
            ],
            dtype=float,
        )
        probs_raw = est.predict_proba(probe_mat)
    except Exception as exc:  # noqa: BLE001
        return False, f"Estimator probe predict_proba failed: {type(exc).__name__}."

    probs_ok, probs_reason = _validate_probability_matrix(probs_raw, expected_rows=3)
    if not probs_ok:
        return False, probs_reason

    return True, "ok"


def is_valid_confidence_artifact(artifact: Any) -> bool:
    """Verify loaded artifact satisfies the strict confidence artifact contract."""
    ok, _ = validate_confidence_artifact(artifact)
    return ok


def load_confidence_model(path: str | Path) -> ConfidenceModelArtifact | None:
    """Load a versioned confidence model artifact safely from a trusted server-owned path."""
    model_path = Path(path)
    if not model_path.exists():
        return None
    try:
        with model_path.open("rb") as fh:
            artifact = pickle.load(fh)  # nosec B301 — trusted server-owned CONFIDENCE_MODEL_PATH only
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Rejected corrupt confidence artifact at %s (%s); falling back to heuristic mode.",
            model_path,
            type(exc).__name__,
        )
        return None

    ok, reason = validate_confidence_artifact(artifact)
    if not ok:
        logger.warning(
            "Rejected incompatible confidence artifact at %s (%s); falling back to heuristic mode.",
            model_path,
            reason,
        )
        return None
    return artifact


def save_confidence_model(artifact: ConfidenceModelArtifact, path: str | Path) -> None:
    """Atomically persist a validated confidence model artifact without corrupting any prior file."""
    ok, reason = validate_confidence_artifact(artifact)
    if not ok:
        raise ValueError(f"Refused to save invalid ConfidenceModelArtifact: {reason}")
    model_path = Path(path)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(model_path.parent),
            prefix=".confidence_tmp_",
            suffix=".pkl",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            pickle.dump(artifact, fh)
            fh.flush()
            os.fsync(fh.fileno())
        # Verify the written temporary file passes strict reload validation before replacing destination
        verified = load_confidence_model(tmp_path)
        if verified is None:
            raise ValueError("Newly written confidence artifact failed reload verification.")
        os.replace(tmp_path, model_path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def score_confidence(
    features: ConfidenceFeatures,
    *,
    artifact: ConfidenceModelArtifact | None = None,
) -> tuple[AskConfidence, list[ConfidenceFactor]]:
    """Predict confidence score with explicit mode ('calibrated_model' vs 'heuristic_fallback')."""
    mode: ConfidenceMode = "heuristic_fallback"
    score: float

    if artifact is not None and is_valid_confidence_artifact(artifact):
        try:
            vec = np.asarray([features.to_vector()], dtype=float)
            probs_raw = artifact.estimator.predict_proba(vec)
            probs_ok, probs_reason = _validate_probability_matrix(probs_raw, expected_rows=1)
            if not probs_ok:
                raise ValueError(probs_reason)
            raw_prob = float(np.asarray(probs_raw, dtype=float)[0, 1])
            score = round(max(0.0, min(1.0, raw_prob)), 4)
            mode = "calibrated_model"
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Calibrated estimator failed (%s); falling back to heuristic score.",
                type(exc).__name__,
            )
            score = hand_weighted_score(features)
            mode = "heuristic_fallback"
    else:
        score = hand_weighted_score(features)
        mode = "heuristic_fallback"

    label = confidence_label(score)
    return (
        AskConfidence(score=score, label=label, mode=mode),  # type: ignore[arg-type]
        explain_confidence_factors(features),
    )


def compute_ece(
    probs: list[float] | np.ndarray,
    labels: list[int] | np.ndarray,
    *,
    n_bins: int = 10,
) -> float:
    """Compute Expected Calibration Error (ECE) across uniform probability bins."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    if len(p) == 0:
        return 0.0
    if np.any(~np.isfinite(p)) or np.any((p < 0.0) | (p > 1.0)):
        raise ValueError("Predicted probabilities for ECE must be finite and in [0, 1].")
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (p >= lo) & (p <= hi if i == n_bins - 1 else p < hi)
        if np.any(mask):
            acc = float(np.mean(y[mask]))
            conf = float(np.mean(p[mask]))
            ece += (float(np.sum(mask)) / len(p)) * abs(acc - conf)
    return round(float(ece), 6)


def compute_brier_score(
    probs: list[float] | np.ndarray,
    labels: list[int] | np.ndarray,
) -> float:
    """Compute Brier score (mean squared error of predicted probabilities)."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    if len(p) == 0:
        return 0.0
    if np.any(~np.isfinite(p)) or np.any((p < 0.0) | (p > 1.0)):
        raise ValueError("Predicted probabilities for Brier score must be finite and in [0, 1].")
    return round(float(np.mean((p - y) ** 2)), 6)


def compute_reliability_diagram(
    probs: list[float] | np.ndarray,
    labels: list[int] | np.ndarray,
    *,
    n_bins: int = 10,
) -> list[dict[str, float | int | None]]:
    """Build reliability diagram bin statistics (None for empty bins, never 0.0)."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    out: list[dict[str, float | int | None]] = []
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (p >= lo) & (p <= hi if i == n_bins - 1 else p < hi)
        cnt = int(np.sum(mask))
        out.append(
            {
                "bin_low": round(float(lo), 2),
                "bin_high": round(float(hi), 2),
                "count": cnt,
                "avg_confidence": round(float(np.mean(p[mask])), 4) if cnt else None,
                "accuracy": round(float(np.mean(y[mask])), 4) if cnt else None,
            }
        )
    return out


def compute_coverage_accuracy_curve(
    probs: list[float] | np.ndarray,
    labels: list[int] | np.ndarray,
    *,
    thresholds: list[float] | None = None,
) -> list[dict[str, float | None]]:
    """Compute coverage vs accuracy and risk vs coverage across abstain thresholds."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    if thresholds is None:
        thresholds = [round(t, 2) for t in np.linspace(0.0, 0.95, 20)]
    curve: list[dict[str, float | None]] = []
    n = len(p)
    for thr in thresholds:
        if n == 0:
            curve.append({"threshold": float(thr), "coverage": None, "accuracy": None, "risk": None})
            continue
        mask = p >= thr
        covered = int(np.sum(mask))
        cov = round(covered / n, 4)
        acc = round(float(np.mean(y[mask])), 4) if covered > 0 else None
        risk = round(1.0 - acc, 4) if acc is not None else None
        curve.append(
            {
                "threshold": float(thr),
                "coverage": cov,
                "accuracy": acc,
                "risk": risk,
            }
        )
    return curve


def bootstrap_ci(
    values: list[float] | np.ndarray,
    stat_fn: Callable[[np.ndarray], float] = lambda arr: float(np.mean(arr)),
    *,
    n_boot: int = 500,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Compute (point_estimate, lower_ci, upper_ci) via deterministic bootstrap."""
    arr = np.asarray(values, dtype=float)
    if len(arr) == 0:
        return 0.0, 0.0, 0.0
    rng = np.random.default_rng(seed)
    point = stat_fn(arr)
    boot_stats = np.empty(n_boot, dtype=float)
    for i in range(n_boot):
        sample = rng.choice(arr, size=len(arr), replace=True)
        boot_stats[i] = stat_fn(sample)
    lo = float(np.quantile(boot_stats, alpha / 2.0))
    hi = float(np.quantile(boot_stats, 1.0 - alpha / 2.0))
    return round(point, 4), round(lo, 4), round(hi, 4)


def validate_calibration_records(
    records: Sequence[dict[str, Any]],
    *,
    allowed_splits: tuple[str, ...] = ("calibration",),
    min_samples: int = 12,
    min_class_count: int = 3,
) -> tuple[np.ndarray, np.ndarray, str]:
    """Validate strict split isolation (rejecting test/missing splits), sample size, and class balance."""
    if not records:
        raise ValueError("Calibration training input is empty.")

    allowed_set = {s.strip().lower() for s in allowed_splits}
    if "test" in allowed_set:
        raise ValueError("Test split can never be included in allowed_splits for calibration training.")

    rows: list[list[float]] = []
    labels: list[int] = []

    for idx, rec in enumerate(records):
        raw_split = rec.get("split")
        if not isinstance(raw_split, str) or not raw_split.strip():
            raise ValueError(
                f"Record #{idx} is missing required 'split' metadata; split validation cannot be bypassed."
            )
        norm_split = raw_split.strip().lower()
        if norm_split == "test":
            raise ValueError(
                f"Record #{idx} belongs to the held-out 'test' split; test data is strictly forbidden in calibration training."
            )
        if norm_split not in allowed_set:
            raise ValueError(
                f"Record #{idx} has split='{norm_split}', which is not in allowed calibration splits {sorted(allowed_set)}."
            )
        if "correct" not in rec:
            raise ValueError(f"Record #{idx} is missing required 'correct' ground-truth label.")
        lbl_raw = rec["correct"]
        if not isinstance(lbl_raw, (bool, int)) or lbl_raw not in (0, 1, True, False):
            raise ValueError(f"Record #{idx} has invalid binary 'correct' label: {lbl_raw!r}.")
        lbl = int(bool(lbl_raw))
        feat_src = rec["features"] if isinstance(rec.get("features"), dict) else rec
        vec: list[float] = []
        for fname in FEATURE_NAMES:
            if fname not in feat_src or feat_src[fname] is None:
                raise ValueError(f"Record #{idx} is missing required feature '{fname}'.")
            try:
                fval = float(feat_src[fname])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Record #{idx} has non-numeric feature '{fname}'.") from exc
            if not math.isfinite(fval) or fval < 0.0 or fval > 1.0:
                raise ValueError(
                    f"Record #{idx} feature '{fname}'={fval} is outside valid [0, 1] range."
                )
            vec.append(fval)
        rows.append(vec)
        labels.append(lbl)

    if len(rows) < min_samples:
        raise ValueError(
            f"Insufficient calibration examples ({len(rows)} < {min_samples}); refusing to fit unreliable calibration model."
        )

    pos_count = sum(1 for y in labels if y == 1)
    neg_count = len(labels) - pos_count
    if pos_count == 0 or neg_count == 0:
        raise ValueError(
            f"Single-class calibration data detected (pos={pos_count}, neg={neg_count}); both classes are required."
        )
    if pos_count < min_class_count or neg_count < min_class_count:
        raise ValueError(
            f"Severe class imbalance: minority class has < {min_class_count} examples (pos={pos_count}, neg={neg_count})."
        )

    canonical_json = json.dumps(list(records), sort_keys=True, separators=(",", ":"), default=str)
    dataset_hash = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
    return np.asarray(rows, dtype=float), np.asarray(labels, dtype=int), dataset_hash


def _validate_training_arrays(
    x_matrix: np.ndarray,
    y_labels: np.ndarray,
    *,
    min_samples: int = 10,
    min_class_count: int = 3,
) -> tuple[int, int]:
    """Validate array shape, finiteness, [0, 1] bounds, sample size, and class counts."""
    if x_matrix.ndim != 2 or x_matrix.shape[1] != len(FEATURE_NAMES):
        raise ValueError(
            f"Expected feature matrix of shape (N, {len(FEATURE_NAMES)}), got {x_matrix.shape}."
        )
    if len(x_matrix) != len(y_labels):
        raise ValueError("Feature matrix and label vector length mismatch.")
    if len(x_matrix) < min_samples:
        raise ValueError(
            f"Insufficient calibration examples ({len(x_matrix)} < {min_samples})."
        )
    if np.any(~np.isfinite(x_matrix)) or np.any((x_matrix < 0.0) | (x_matrix > 1.0)):
        raise ValueError("All confidence training features must be finite and in [0, 1].")
    unique_vals = set(np.unique(y_labels).tolist())
    if not unique_vals.issubset({0, 1}):
        raise ValueError(f"Labels must be binary 0/1, got {sorted(unique_vals)}.")
    pos_count = int(np.sum(y_labels == 1))
    neg_count = int(np.sum(y_labels == 0))
    if pos_count == 0 or neg_count == 0:
        raise ValueError(
            f"Single-class calibration data detected (pos={pos_count}, neg={neg_count})."
        )
    if pos_count < min_class_count or neg_count < min_class_count:
        raise ValueError(
            f"Minority class count too small for stratified calibration (pos={pos_count}, neg={neg_count}, min={min_class_count})."
        )
    return pos_count, neg_count


def compare_confidence_models_cv(
    x_matrix: np.ndarray,
    y_labels: np.ndarray,
    *,
    n_splits: int = 5,
    seed: int = 42,
) -> dict[str, dict[str, Any]]:
    """Compare rule-based, logistic regression, and Platt-scaled logistic regression via CV."""
    pos_count, neg_count = _validate_training_arrays(
        x_matrix, y_labels, min_samples=max(10, n_splits * 2), min_class_count=max(2, n_splits)
    )
    del pos_count, neg_count
    skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=seed)

    rule_probs = np.zeros(len(y_labels), dtype=float)
    lr_probs = np.zeros(len(y_labels), dtype=float)
    platt_probs = np.zeros(len(y_labels), dtype=float)

    for idx, row in enumerate(x_matrix):
        feats = ConfidenceFeatures(*[float(v) for v in row])
        rule_probs[idx] = hand_weighted_score(feats)

    for train_idx, test_idx in skf.split(x_matrix, y_labels):
        x_tr, y_tr = x_matrix[train_idx], y_labels[train_idx]
        x_te = x_matrix[test_idx]

        lr = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed)
        lr.fit(x_tr, y_tr)
        lr_probs[test_idx] = lr.predict_proba(x_te)[:, 1]

        min_tr_class = min(int(np.sum(y_tr == 1)), int(np.sum(y_tr == 0)))
        inner_cv = max(2, min(3, min_tr_class))
        platt = CalibratedClassifierCV(
            LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed),
            method="sigmoid",
            cv=inner_cv,
        )
        platt.fit(x_tr, y_tr)
        platt_probs[test_idx] = platt.predict_proba(x_te)[:, 1]

    results: dict[str, dict[str, Any]] = {}
    for name, probs in (
        ("rule_based", rule_probs),
        ("logistic_regression", lr_probs),
        ("logistic_regression_platt", platt_probs),
    ):
        results[name] = {
            "ece": compute_ece(probs, y_labels),
            "brier": compute_brier_score(probs, y_labels),
            "reliability_diagram": compute_reliability_diagram(probs, y_labels),
            "coverage_accuracy": compute_coverage_accuracy_curve(probs, y_labels),
        }
    return results


def train_platt_confidence_artifact(
    x_matrix: np.ndarray,
    y_labels: np.ndarray,
    *,
    seed: int = 42,
    dataset_hash: str = "",
    calibration_split: str = "calibration",
) -> ConfidenceModelArtifact:
    """Fit Platt-scaled logistic regression (preferred over isotonic for N < 1,000) with provenance."""
    split_ok, split_reason = _validate_calibration_split_metadata(calibration_split)
    if not split_ok:
        raise ValueError(f"Refused to fit confidence artifact: {split_reason}")
    pos_count, neg_count = _validate_training_arrays(
        x_matrix, y_labels, min_samples=MIN_ARTIFACT_SAMPLES, min_class_count=MIN_ARTIFACT_CLASS_COUNT
    )
    inner_cv = max(2, min(3, pos_count, neg_count))
    platt = CalibratedClassifierCV(
        LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed),
        method="sigmoid",
        cv=inner_cv,
    )
    platt.fit(x_matrix, y_labels)
    resolved_hash = dataset_hash.strip() or hashlib.sha256(
        np.ascontiguousarray(x_matrix, dtype=float).tobytes()
        + np.ascontiguousarray(y_labels, dtype=int).tobytes()
    ).hexdigest()
    return ConfidenceModelArtifact(
        version=CONFIDENCE_MODEL_VERSION,
        model_type="logistic_regression_platt",
        estimator=platt,
        artifact_format_version=ARTIFACT_FORMAT_VERSION,
        calibration_method="sigmoid",
        estimator_type=type(platt).__name__,
        class_labels=(0, 1),
        feature_names=FEATURE_NAMES,
        feature_schema_version=FEATURE_SCHEMA_VERSION,
        calibration_split=calibration_split,
        dataset_hash=resolved_hash,
        trained_at_utc=datetime.now(UTC).isoformat(),
        sample_count=len(y_labels),
        positive_count=pos_count,
        negative_count=neg_count,
    )
