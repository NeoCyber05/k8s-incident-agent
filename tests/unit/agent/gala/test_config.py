import pytest
from pydantic import ValidationError

from aiops_its.agent.gala.config import GalaConfig
from aiops_its.platform_kernel.config import Settings


def test_gala_defaults_match_approved_spec() -> None:
    cfg = GalaConfig()

    assert cfg.top_k == 3
    assert cfg.rwr_alpha == 0.15
    assert cfg.graph_depth == 2
    assert cfg.graph_depth_max == 5
    assert cfg.max_investigated_nodes == 12
    assert cfg.whole_run_timeout_seconds == 240
    assert cfg.max_total_tokens == 80_000


def test_from_settings_copies_algorithm_values_and_weights() -> None:
    settings = Settings(
        _env_file=None,
        GALA_TOP_K=2,
        GALA_PRUNING_THRESHOLD=0.7,
        GALA_GRAPH_DEPTH=4,
        GALA_MODALITY_WEIGHTS={"baro": 0.2, "fcadl": 0.3, "strix": 0.5},
    )

    cfg = GalaConfig.from_settings(settings)
    settings.GALA_MODALITY_WEIGHTS["baro"] = 0.9

    assert cfg.top_k == 2
    assert cfg.pruning_threshold == 0.7
    assert cfg.graph_depth == 4
    assert cfg.modality_weights == {"baro": 0.2, "fcadl": 0.3, "strix": 0.5}
    with pytest.raises((ValidationError, TypeError)):
        cfg.top_k = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    "overrides",
    [
        {"graph_depth": 3, "graph_depth_max": 2},
        {"per_branch_timeout_seconds": 121, "whole_run_timeout_seconds": 120},
        {"top_k": 3, "graph_edge_cap": 2},
        {"modality_weights": {"baro": 1.0, "fcadl": 1.0}},
        {"modality_weights": {"baro": 0.0, "fcadl": 1.0, "strix": 1.0}},
        {"modality_weights": {"baro": float("inf"), "fcadl": 1.0, "strix": 1.0}},
    ],
)
def test_gala_config_rejects_invalid_cross_field_bounds(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        GalaConfig(**overrides)


def test_shadow_mode_requires_flag_and_canonical_target_allowlist() -> None:
    disabled = Settings(
        _env_file=None,
        GALA_SHADOW_TARGET_IDS="service-a,service-b",
    )
    enabled = Settings(
        _env_file=None,
        GALA_SHADOW_ENABLED=True,
        GALA_SHADOW_TARGET_IDS=" service-a, service-b ",
    )

    assert disabled.gala_shadow_enabled_for("service-a") is False
    assert enabled.gala_shadow_enabled_for("service-a") is True
    assert enabled.gala_shadow_enabled_for("service-alias") is False

