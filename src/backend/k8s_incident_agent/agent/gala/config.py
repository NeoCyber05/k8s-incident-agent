"""Validated, immutable settings for the GALA+ investigation pipeline."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if TYPE_CHECKING:
    from k8s_incident_agent.platform_kernel.config import Settings


class _FrozenWeights(dict[str, float]):
    """A dict-compatible immutable copy for the public weight mapping."""

    def _immutable(self, *args: object, **kwargs: object) -> None:
        raise TypeError("modality_weights is immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable


class GalaConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", validate_default=True)

    top_k: int = Field(default=3, ge=1, le=3)
    pruning_threshold: float = Field(default=0.6, ge=0, le=1, allow_inf_nan=False)
    neighbor_batch_size: int = Field(default=2, ge=1)
    agent_concurrency: int = Field(default=3, ge=1, le=3)
    rwr_alpha: float = Field(default=0.15, gt=0, le=1, allow_inf_nan=False)
    rwr_tolerance: float = Field(default=1e-8, gt=0, allow_inf_nan=False)
    rwr_max_iterations: int = Field(default=100, ge=1)
    rwr_mass_tolerance: float = Field(default=1e-12, gt=0, allow_inf_nan=False)
    rrf_epsilon: float = Field(default=60, gt=0, allow_inf_nan=False)
    investigation_mode: Literal["direct_synthesis", "graph_investigator"] = "direct_synthesis"
    max_null_ratio: float = Field(default=0.2, ge=0.0, le=1.0, allow_inf_nan=False)
    # Add |mean shift| to the FC-ADL restart vector; needs baseline-scaled series (ITS field), off for Cloud.
    fcadl_level_shift: bool = False
    modality_weights: dict[str, float] = Field(
        default_factory=lambda: {"fcadl": 0.5, "strix": 0.5}
    )
    graph_depth: int = Field(default=2, ge=0, le=5)
    graph_depth_max: int = Field(default=5, ge=1, le=5)
    graph_freshness_seconds: int = Field(default=300, ge=1)
    graph_node_cap: int = Field(default=200, ge=3)
    graph_edge_cap: int = Field(default=1_000, ge=1)
    max_investigated_nodes: int = Field(default=12, ge=1)
    latency_floor_ms: float = Field(default=0.001, gt=0, allow_inf_nan=False)
    strix_min_samples: int = Field(default=5, ge=1)
    pagerank_damping: float = Field(default=0.85, gt=0, lt=1, allow_inf_nan=False)
    pagerank_tolerance: float = Field(default=1e-8, gt=0, allow_inf_nan=False)
    pagerank_max_iterations: int = Field(default=100, ge=1)
    diagnostic_delta_seconds: int = Field(default=600, ge=1)
    trace_span_cap_per_service: int = Field(default=100, ge=1)
    diagnostic_prompt_token_cap: int = Field(default=4_000, ge=1)
    investigator_attempts: int = Field(default=2, ge=1)
    synthesis_attempts: int = Field(default=2, ge=1)
    remediation_attempts: int = Field(default=2, ge=1)
    llm_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    per_branch_timeout_seconds: float = Field(default=120, gt=0, allow_inf_nan=False)
    whole_run_timeout_seconds: float = Field(default=240, gt=0, le=300, allow_inf_nan=False)
    max_total_tokens: int = Field(default=80_000, ge=1)
    production_temperature: float = Field(default=0.0, ge=0, le=2, allow_inf_nan=False)
    agent_max_steps_per_service: int = Field(default=4, ge=1, le=10)
    agent_tool_timeout_seconds: float = Field(default=20, gt=0, allow_inf_nan=False)
    agent_recursion_limit: int = Field(default=200, ge=10)

    @field_validator("modality_weights")
    @classmethod
    def validate_modality_weights(cls, value: dict[str, float]) -> dict[str, float]:
        valid_sets = ({"fcadl", "strix"}, {"fcadl"})
        if set(value) not in valid_sets:
            raise ValueError("modality_weights must contain {'fcadl', 'strix'} or {'fcadl'}; baro is no longer supported")
        if any(not math.isfinite(weight) or weight <= 0 for weight in value.values()):
            raise ValueError("modality_weights values must be finite and positive")
        return _FrozenWeights(sorted(value.items()))

    @model_validator(mode="after")
    def validate_cross_field_bounds(self) -> GalaConfig:
        if self.graph_depth > self.graph_depth_max:
            raise ValueError("graph_depth must be <= graph_depth_max")
        if self.per_branch_timeout_seconds > self.whole_run_timeout_seconds:
            raise ValueError("per_branch_timeout_seconds must be <= whole_run_timeout_seconds")
        if self.graph_node_cap < self.top_k or self.graph_edge_cap < self.top_k:
            raise ValueError("graph caps must be >= top_k")
        return self

    @classmethod
    def from_settings(cls, settings: Settings) -> GalaConfig:
        values = {}
        for field_name, f_info in cls.model_fields.items():
            attr = f"GALA_{field_name.upper()}"
            if hasattr(settings, attr):
                val = getattr(settings, attr)
                if val is not None:
                    values[field_name] = val
        if "modality_weights" in values and isinstance(values["modality_weights"], dict):
            values["modality_weights"] = dict(values["modality_weights"])
        return cls(**values)
