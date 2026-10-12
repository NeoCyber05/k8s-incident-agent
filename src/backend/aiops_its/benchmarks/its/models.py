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
