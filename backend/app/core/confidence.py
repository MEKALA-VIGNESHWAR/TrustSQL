"""Confidence scoring, explicit provenance modes, split-isolated calibration, and bootstrap CIs."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import pickle
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.calibration import CalibratedClassifierCV  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from sklearn.model_selection import StratifiedKFold  # type: ignore[import-untyped]

from app.schemas.ask import AskConfidence, ConfidenceFactor, ConfidenceMode

logger = logging.getLogger("trustsql.confidence")

CONFIDENCE_MODEL_VERSION = "2026-12-09.v2"
FEATURE_SCHEMA_VERSION = "v1.8features"
CONFIDENCE_FEATURE_SCHEMA_VERSION = FEATURE_SCHEMA_VERSION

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
    """Versioned calibrated confidence model persisted on disk with full split provenance."""

    version: str
    model_type: str
    estimator: Any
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


def is_valid_confidence_artifact(artifact: Any) -> bool:
    """Verify loaded artifact matches expected class, feature schema, and estimator contract."""
    if not isinstance(artifact, ConfidenceModelArtifact):
        return False
    if tuple(artifact.feature_names) != FEATURE_NAMES:
        return False
    if getattr(artifact, "feature_schema_version", FEATURE_SCHEMA_VERSION) != FEATURE_SCHEMA_VERSION:
        return False
    return artifact.estimator is not None and hasattr(artifact.estimator, "predict_proba")


def load_confidence_model(path: str | Path) -> ConfidenceModelArtifact | None:
    """Load a versioned confidence model artifact safely; reject corrupt or incompatible files."""
    model_path = Path(path)
    if not model_path.exists():
        return None
    try:
        with model_path.open("rb") as fh:
            artifact = pickle.load(fh)  # nosec B301 — local server-owned calibration artifact
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Rejected corrupt confidence artifact at %s (%s); falling back to heuristic mode.",
            model_path,
            type(exc).__name__,
        )
        return None

    if not is_valid_confidence_artifact(artifact):
        logger.warning(
            "Rejected incompatible confidence artifact at %s; falling back to heuristic mode.",
            model_path,
        )
        return None
    return artifact


def save_confidence_model(artifact: ConfidenceModelArtifact, path: str | Path) -> None:
    """Persist a validated confidence model artifact to disk."""
    if not is_valid_confidence_artifact(artifact):
        raise ValueError("Refused to save invalid ConfidenceModelArtifact.")
    model_path = Path(path)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    with model_path.open("wb") as fh:
        pickle.dump(artifact, fh)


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
            probs = artifact.estimator.predict_proba(vec)
            raw_prob = float(probs[0, 1])
            if not math.isfinite(raw_prob) or raw_prob < -1e-6 or raw_prob > 1.0 + 1e-6:
                raise ValueError(f"Estimator returned invalid probability: {raw_prob}")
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
        lbl = int(bool(rec["correct"]))
        feat_src = rec["features"] if isinstance(rec.get("features"), dict) else rec
        vec = [
            _clamp01(float(feat_src.get("candidate_agreement_ratio", 0.0))),
            _clamp01(float(feat_src.get("validation_checks_passed", 0.0))),
            _clamp01(float(feat_src.get("semantic_metric_used", 0.0))),
            _clamp01(float(feat_src.get("assumptions_inverse", 1.0))),
            _clamp01(float(feat_src.get("retrieval_top_score", 0.0))),
            _clamp01(float(feat_src.get("repair_loop_used", 0.0))),
            _clamp01(float(feat_src.get("sanity_flags_penalty", 0.0))),
            _clamp01(float(feat_src.get("verified_example_similarity", 0.0))),
        ]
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
    if calibration_split.strip().lower() == "test":
        raise ValueError("Refused to fit confidence artifact on held-out 'test' split.")
    pos_count, neg_count = _validate_training_arrays(
        x_matrix, y_labels, min_samples=10, min_class_count=3
    )
    inner_cv = max(2, min(3, pos_count, neg_count))
    platt = CalibratedClassifierCV(
        LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed),
        method="sigmoid",
        cv=inner_cv,
    )
    platt.fit(x_matrix, y_labels)
    return ConfidenceModelArtifact(
        version=CONFIDENCE_MODEL_VERSION,
        model_type="logistic_regression_platt",
        estimator=platt,
        feature_names=FEATURE_NAMES,
        feature_schema_version=FEATURE_SCHEMA_VERSION,
        calibration_split=calibration_split,
        dataset_hash=dataset_hash,
        trained_at_utc=datetime.now(UTC).isoformat(),
        sample_count=len(y_labels),
        positive_count=pos_count,
        negative_count=neg_count,
    )
