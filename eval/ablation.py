"""Ablation configurations A-F controlled by explicit feature flags."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AblationConfig:
    """Feature flags for evaluation configurations A through F."""

    name: str
    use_retrieval: bool = False
    use_semantic_layer: bool = False
    use_validation_repair: bool = False
    use_multi_candidate: bool = False
    use_confidence_abstain: bool = False


ABLATION_CONFIGS: dict[str, AblationConfig] = {
    "A": AblationConfig(name="A_raw_llm"),
    "B": AblationConfig(name="B_plus_retrieval", use_retrieval=True),
    "C": AblationConfig(
        name="C_plus_semantic", use_retrieval=True, use_semantic_layer=True
    ),
    "D": AblationConfig(
        name="D_plus_validation_repair",
        use_retrieval=True,
        use_semantic_layer=True,
        use_validation_repair=True,
    ),
    "E": AblationConfig(
        name="E_plus_multi_candidate",
        use_retrieval=True,
        use_semantic_layer=True,
        use_validation_repair=True,
        use_multi_candidate=True,
    ),
    "F": AblationConfig(
        name="F_full_confidence_abstain",
        use_retrieval=True,
        use_semantic_layer=True,
        use_validation_repair=True,
        use_multi_candidate=True,
        use_confidence_abstain=True,
    ),
}


def get_ablation_config(config_key: str) -> AblationConfig:
    """Return AblationConfig for key A-F (defaults to F)."""
    return ABLATION_CONFIGS.get(config_key.upper(), ABLATION_CONFIGS["F"])
