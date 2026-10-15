"""Data model shared by the ITS benchmark catalog, drivers, metrics and report."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from aiops_its.its.simulator.scenarios import ScenarioStep

Source = Literal["named", "generated", "hardware", "twin"]
Category = Literal["power", "thermal", "network", "device", "metric", "timing", "negative", "platform"]
Difficulty = Literal["easy", "medium", "hard"]
Mode = Literal["offline", "live", "hardware"]
Status = Literal["valid", "invalid", "skipped"]

CATEGORIES: tuple[str, ...] = ("power", "thermal", "network", "device", "metric", "timing", "negative", "platform")
DIFFICULTIES: tuple[str, ...] = ("easy", "medium", "hard")

BASELINE = "baseline_alertmanager"
RULE_BASED = "rule_correlation"
AIOPS = "aiops_its"
AIOPS_LLM = "aiops_its_llm"
SYSTEM_ORDER: tuple[str, ...] = (BASELINE, RULE_BASED, AIOPS, AIOPS_LLM)


@dataclass(frozen=True)
class ExpectedRoot:
    node: str
    alerts: frozenset[str]
    site: str
    fault_start_s: float = 0.0
    metric: str | None = None
    meaning: str | None = None
    layer: str | None = None  # taxonomy.LAYERS
    fault_type: str | None = None  # taxonomy.FAULT_TYPES


@dataclass(frozen=True)
class ExpectedMitigation:
    """Primary-root mitigation ground truth, never shown to systems or agents."""

    action: str  # taxonomy.MITIGATION_ACTIONS
    target: str  # device id, site id (failover), or the node a work order is for


@dataclass(frozen=True)
class Remediation:
    action: str  # reset_poe_port | reboot_device | work_order
    target: str
    expect_recovered: bool = True
    approve: bool = True


@dataclass(frozen=True)
class HardwareInjection:
    method: Literal["mqtt", "manual"]
    instruction: str
    restore: str
    mqtt_fault: str | None = None
    mqtt_target: str | None = None


@dataclass(frozen=True)
class TelemetryGap:
    """Observer transport outage; physical fault timing is unchanged."""
    node: str
    at: float
    duration_s: float
    metric: str = "its_uplink_up"
    label: str = "uplink_id"


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    title: str
    source: Source
    category: Category
    difficulty: Difficulty
    steps: tuple[ScenarioStep, ...]
    roots: tuple[ExpectedRoot, ...] = ()
    expect_alerts: frozenset[str] = frozenset()
    expect_incidents: int | None = None
    max_incidents: int | None = None
    symptoms_min: int = 0
    remediation: Remediation | None = None
    seed: int = 0
    horizon_s: float = 900.0
    min_duration_s: float = 0.0
    scenario_name: str | None = None
    injection: HardwareInjection | None = None
    twin_of: str | None = None
    negative_control: bool = False
    observation_kind: Literal["fault", "environment", "normal", "insufficient_data"] = "fault"
    telemetry_gaps: tuple[TelemetryGap, ...] = ()
    family: str | None = None
    mitigation: ExpectedMitigation | None = None


@dataclass(frozen=True)
class FiredAlert:
    alert_id: str
    name: str
    labels: Mapping[str, str]
    node_id: str | None
    site: str | None
    active_at: float
    fired_at: float
    resolved_at: float | None = None


@dataclass(frozen=True)
class SystemVerdict:
    system: str
    notifications: int
    notified_nodes: tuple[str, ...]
    incidents: int
    symptoms: int
    ranking: Mapping[str, tuple[str, ...]]  # site -> node ids, most likely root first
    detected_at: float | None
    symptom_nodes: tuple[str, ...] = ()  # nodes classified as downstream effects
    notified_alert_ids: tuple[str, ...] | None = None  # None for legacy captures without alert identity


@dataclass
class RemediationOutcome:
    action: str
    target: str
    proposed: bool
    approved_at: float | None = None
    verified_at: float | None = None
    recovered: bool | None = None
    verdict_correct: bool | None = None
    evidence: list[str] = field(default_factory=list)


@dataclass
class LlmUsage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0
    calls: int = 0

    def add(self, other: "LlmUsage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.latency_s += other.latency_s
        self.calls += other.calls


@dataclass
class RunResult:
    case: BenchmarkCase
    mode: Mode
    repeat: int
    status: Status = "valid"
    reason: str | None = None
    fault_at: float = 0.0
    alerts: list[FiredAlert] = field(default_factory=list)
    verdicts: dict[str, SystemVerdict] = field(default_factory=dict)
    remediation: RemediationOutcome | None = None
    llm: LlmUsage | None = None
    initial_rankings: dict[str, dict[str, tuple[str, ...]]] = field(default_factory=dict)
    decision_at: dict[str, dict[str, float]] = field(default_factory=dict)
    localization_at_first_decision: bool = False


# -- iot2 four-task predictions ----------------------------------------------


@dataclass(frozen=True)
class Finding:
    node: str
    layer: str | None
    fault_type: str | None


@dataclass
class MitigationOutcome:
    actions: tuple[tuple[str, str], ...] = ()  # (action, target) in execution order
    executed_at: float | None = None
    verified_at: float | None = None
    verified_healthy: bool | None = None
    side_effect_nodes: tuple[str, ...] = ()
    invalid: bool = False


@dataclass
class Operations:
    turns: int = 0
    tool_calls: int = 0
    valid_tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    wall_s: float = 0.0

    @property
    def valid_action_ratio(self) -> float | None:
        return self.valid_tool_calls / self.tool_calls if self.tool_calls else None


@dataclass(frozen=True)
class JudgeScore:
    scores: Mapping[str, int]
    overall: float
    rationale: str
    model: str


@dataclass
class TaskPrediction:
    system: str
    detected: bool | None = None
    detected_at: float | None = None
    ranking_by_site: dict[str, tuple[str, ...]] = field(default_factory=dict)
    symptoms: tuple[str, ...] = ()
    localized_at: float | None = None
    findings: tuple[Finding, ...] = ()
    analysed_at: float | None = None
    reasoning: str | None = None
    mitigation: MitigationOutcome | None = None
    operations: Operations = field(default_factory=Operations)
    judge: JudgeScore | None = None
