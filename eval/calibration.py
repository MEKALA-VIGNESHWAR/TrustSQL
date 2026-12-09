"""Calibration & ablation PNG chart generation using matplotlib (Agg backend)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def plot_ablation_chart(
    ablation_summaries: dict[str, dict[str, Any]],
    output_path: Path,
) -> Path:
    """Save an ablation execution-accuracy bar chart across configs A-F."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    names = list(ablation_summaries.keys())
    accs = [float(ablation_summaries[k].get("execution_accuracy", 0.0)) for k in names]

    fig, ax = plt.subplots(figsize=(7, 4))
    ax.bar(names, accs)
    ax.set_ylim(0.0, 1.05)
    ax.set_ylabel("Execution Accuracy")
    ax.set_title("TrustSQL Ablation (Configs A-F)")
    fig.tight_layout()
    fig.savefig(output_path, dpi=140)
    plt.close(fig)
    return output_path


def plot_reliability_diagram(
    bins: list[dict[str, float | int]],
    output_path: Path,
) -> Path:
    """Save a calibration reliability diagram PNG."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    confs = [float(b["avg_confidence"]) for b in bins if int(b["count"]) > 0]
    accs = [float(b["accuracy"]) for b in bins if int(b["count"]) > 0]

    fig, ax = plt.subplots(figsize=(5, 5))
    ax.plot([0, 1], [0, 1], "--", label="Perfect calibration")
    if confs:
        ax.plot(confs, accs, "o-", label="Model")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xlabel("Confidence")
    ax.set_ylabel("Accuracy")
    ax.set_title("Reliability Diagram")
    ax.legend()
    fig.tight_layout()
    fig.savefig(output_path, dpi=140)
    plt.close(fig)
    return output_path
