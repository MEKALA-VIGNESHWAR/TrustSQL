"""Tests for the 54-case semantic verifier benchmark runner, JSON artifact, and threshold gate."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eval.semantic_verifier_benchmark import (
    BENCHMARK_NAME,
    BENCHMARK_VERSION,
    SEMANTIC_VERIFIER_BENCHMARK_CASES,
    run_semantic_verifier_benchmark,
)
from eval.semantic_verifier_benchmark import (
    main as run_benchmark_cli,
)


def test_semantic_verifier_54_case_benchmark_metrics_and_artifact_generation(
    tmp_path: Path,
) -> None:
    """Verify the standalone benchmark runner computes all metrics, writes JSON artifact, and enforces thresholds."""
    assert len(SEMANTIC_VERIFIER_BENCHMARK_CASES) == 54
    out_file = tmp_path / "semantic_verifier_latest.json"

    rc = run_benchmark_cli(["--output", str(out_file)])
    assert rc == 0
    assert out_file.exists()

    report = json.loads(out_file.read_text(encoding="utf-8"))
    assert report["benchmark_name"] == BENCHMARK_NAME
    assert report["benchmark_version"] == BENCHMARK_VERSION
    assert report["total_cases"] == 54
    assert report["categories"] == 8
    assert report["executed_at_utc"]
    assert report["git_commit"]
    assert report["duration_ms"] >= 0.0
    assert report["thresholds_passed"] is True
    assert report["threshold_violations"] == []

    cm = report["confusion_matrix"]
    assert (
        cm["true_positive"]
        + cm["true_negative"]
        + cm["false_positive"]
        + cm["false_negative"]
        == 54
    )
    assert cm["false_negative"] == 0

    metrics = report["metrics"]
    assert metrics["recall"] == 1.0
    assert metrics["false_negative_rate"] == 0.0
    assert metrics["accuracy"] >= 0.90
    assert metrics["precision"] >= 0.88
    assert metrics["f1"] >= 0.92
    assert metrics["false_positive_rate"] <= 0.15

    # Verify zero-denominator per-category metrics return null (never invented 0.0 or 1.0)
    assert report["per_category"]["sql_structure"]["metrics"]["false_positive_rate"] is None
    assert report["per_category"]["coincidental_execution_equality"]["metrics"]["recall"] is None
    assert (
        report["per_category"]["coincidental_execution_equality"]["metrics"]["false_negative_rate"]
        is None
    )

    # Verify impossible threshold causes explicit threshold violation (non-passing gate)
    strict_report = run_semantic_verifier_benchmark(
        thresholds={
            "min_accuracy": 1.0,
            "min_precision": 1.0,
            "min_recall": 1.0,
            "min_f1": 1.0,
            "max_false_positive_rate": 0.0,
            "max_false_negative_rate": 0.0,
        }
    )
    assert strict_report["thresholds_passed"] is False
    assert strict_report["threshold_violations"]
