"""Calibrated confidence scoring, calibration metrics, bootstrap CIs, and model training."""

from __future__ import annotations

import pickle
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.calibration import CalibratedClassifierCV  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from sklearn.model_selection import StratifiedKFold  # type: ignore[import-untyped]

from app.schemas.ask import AskConfidence, ConfidenceFactor

CONFIDENCE_MODEL_VERSION = "2026-12-09.v1"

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


@dataclass(frozen=True)
class ConfidenceModelArtifact:
    """Versioned calibrated confidence model persisted on disk."""

    version: str
    model_type: str
    estimator: Any
    feature_names: tuple[str, ...] = FEATURE_NAMES


def confidence_label(score: float) -> str:
    """Map numeric confidence score to high/medium/low label."""
    if score >= 0.80:
        return "high"
    if score >= 0.50:
        return "medium"
    return "low"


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
    sem_clamped = max(0.0, min(1.0, semantic_verification_score))
    combined_validation = (0.40 + 0.60 * sem_clamped) if validation_passed else 0.0
    return ConfidenceFeatures(
        candidate_agreement_ratio=max(0.0, min(1.0, agreement_ratio)),
        validation_checks_passed=round(combined_validation, 4),
        semantic_metric_used=1.0 if uses_approved_metric else 0.0,
        assumptions_inverse=max(0.0, min(1.0, 1.0 / (1.0 + max(0, assumptions_count)))),
        retrieval_top_score=max(0.0, min(1.0, retrieval_top_score)),
        repair_loop_used=1.0 if repair_used else 0.0,
        sanity_flags_penalty=max(0.0, min(1.0, 0.5 * max(0, sanity_flag_count))),
        verified_example_similarity=max(0.0, min(1.0, verified_example_similarity)),
    )


def hand_weighted_score(features: ConfidenceFeatures) -> float:
    """Compute fallback hand-weighted 0-1 confidence score when no trained model exists."""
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


def load_confidence_model(path: str | Path) -> ConfidenceModelArtifact | None:
    """Load a versioned confidence model artifact if present; return None if absent."""
    model_path = Path(path)
    if not model_path.exists():
        return None
    with model_path.open("rb") as fh:
        artifact = pickle.load(fh)  # nosec B301 — local server-owned calibration artifact
    if isinstance(artifact, ConfidenceModelArtifact):
        return artifact
    return None


def save_confidence_model(artifact: ConfidenceModelArtifact, path: str | Path) -> None:
    """Persist a versioned confidence model artifact to disk."""
    model_path = Path(path)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    with model_path.open("wb") as fh:
        pickle.dump(artifact, fh)


def score_confidence(
    features: ConfidenceFeatures,
    *,
    artifact: ConfidenceModelArtifact | None = None,
) -> tuple[AskConfidence, list[ConfidenceFactor]]:
    """Predict calibrated confidence score (or hand-weighted fallback) and factor breakdown."""
    if artifact is not None:
        vec = np.asarray([features.to_vector()], dtype=float)
        prob = float(artifact.estimator.predict_proba(vec)[0, 1])
        score = round(max(0.0, min(1.0, prob)), 4)
    else:
        score = hand_weighted_score(features)

    label = confidence_label(score)
    return AskConfidence(score=score, label=label), explain_confidence_factors(features)  # type: ignore[arg-type]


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
    return round(float(np.mean((p - y) ** 2)), 6)


def compute_reliability_diagram(
    probs: list[float] | np.ndarray,
    labels: list[int] | np.ndarray,
    *,
    n_bins: int = 10,
) -> list[dict[str, float | int]]:
    """Build reliability diagram bin statistics (avg_confidence, accuracy, count)."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    out: list[dict[str, float | int]] = []
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (p >= lo) & (p <= hi if i == n_bins - 1 else p < hi)
        cnt = int(np.sum(mask))
        out.append(
            {
                "bin_low": round(float(lo), 2),
                "bin_high": round(float(hi), 2),
                "count": cnt,
                "avg_confidence": round(float(np.mean(p[mask])), 4) if cnt else 0.0,
                "accuracy": round(float(np.mean(y[mask])), 4) if cnt else 0.0,
            }
        )
    return out


def compute_coverage_accuracy_curve(
    probs: list[float] | np.ndarray,
    labels: list[int] | np.ndarray,
    *,
    thresholds: list[float] | None = None,
) -> list[dict[str, float]]:
    """Compute coverage vs accuracy and risk vs coverage across abstain thresholds."""
    p = np.asarray(probs, dtype=float)
    y = np.asarray(labels, dtype=float)
    if thresholds is None:
        thresholds = [round(t, 2) for t in np.linspace(0.0, 0.95, 20)]
    curve: list[dict[str, float]] = []
    n = max(len(p), 1)
    for thr in thresholds:
        mask = p >= thr
        covered = int(np.sum(mask))
        cov = covered / n
        acc = float(np.mean(y[mask])) if covered > 0 else 1.0
        risk = 1.0 - acc
        curve.append(
            {
                "threshold": float(thr),
                "coverage": round(cov, 4),
                "accuracy": round(acc, 4),
                "risk": round(risk, 4),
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


def compare_confidence_models_cv(
    x_matrix: np.ndarray,
    y_labels: np.ndarray,
    *,
    n_splits: int = 5,
    seed: int = 42,
) -> dict[str, dict[str, Any]]:
    """Compare rule-based, logistic regression, and Platt-scaled logistic regression via CV."""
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

        lr = LogisticRegression(max_iter=1000, random_state=seed)
        lr.fit(x_tr, y_tr)
        lr_probs[test_idx] = lr.predict_proba(x_te)[:, 1]

        platt = CalibratedClassifierCV(
            LogisticRegression(max_iter=1000, random_state=seed),
            method="sigmoid",
            cv=3,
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
) -> ConfidenceModelArtifact:
    """Fit final Platt-scaled logistic regression artifact for startup loading."""
    platt = CalibratedClassifierCV(
        LogisticRegression(max_iter=1000, random_state=seed),
        method="sigmoid",
        cv=3,
    )
    platt.fit(x_matrix, y_labels)
    return ConfidenceModelArtifact(
        version=CONFIDENCE_MODEL_VERSION,
        model_type="logistic_regression_platt",
        estimator=platt,
    )
