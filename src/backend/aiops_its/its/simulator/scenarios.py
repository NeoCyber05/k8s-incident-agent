"""Declarative chaos scenario catalog and runner for the ITS simulator."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError

# Allow-listed simulator operations a scenario step may invoke.
STEP_ACTIONS: dict[str, tuple[str, bool]] = {
    # action: (engine method, requires target)
    "grid_off": ("grid_off", True),
    "grid_on": ("grid_on", True),
    "fan_fail": ("fan_fail", True),
    "thermal_ramp": ("thermal_ramp", True),
    "uplink_down": ("uplink_down", True),
    "switch_fail": ("switch_fail", True),
    "device_fail": ("device_fail", True),
    "lens_degrade": ("lens_degrade", True),
    "flap": ("flap", True),
    "metric_fault": ("metric_fault", True),
    "metric_profile": ("metric_profile", True),
    "reboot_device": ("reboot_device", True),
    # Per-device recovery used by transient-blip benchmark cases; clears a poe_hang only.
    "reset_poe_port": ("reset_poe_port", True),
    "collector_stall": ("collector_stall", False),
    "recover": ("recover", False),
}


class ScenarioConfigurationError(ValueError):
    """Raised when the scenario catalog is invalid."""


@dataclass(frozen=True)
class ScenarioStep:
    at: float
    action: str
    target: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Scenario:
    name: str
    title: str
    steps: tuple[ScenarioStep, ...]
    seed: int | None = None
    expect: Mapping[str, Any] = field(default_factory=dict)


def parse_scenarios(document: Any) -> dict[str, Scenario]:
    if not isinstance(document, Mapping):
        raise ScenarioConfigurationError("scenario catalog must be a mapping")
    raw = document.get("scenarios") or {}
    if not isinstance(raw, Mapping):
        raise ScenarioConfigurationError("scenarios must be a mapping")
    catalog: dict[str, Scenario] = {}
    for name, body in raw.items():
        if not isinstance(body, Mapping):
            raise ScenarioConfigurationError(f"scenario {name} must be a mapping")
        steps = []
        for index, item in enumerate(body.get("steps") or []):
            if not isinstance(item, Mapping):
                raise ScenarioConfigurationError(f"scenario {name}.steps[{index}] must be a mapping")
            action = str(item.get("action") or "")
            if action not in STEP_ACTIONS:
                raise ScenarioConfigurationError(f"scenario {name}.steps[{index}] has unknown action {action!r}")
            target = item.get("target")
            if STEP_ACTIONS[action][1] and not target:
                raise ScenarioConfigurationError(f"scenario {name}.steps[{index}] requires a target")
            at = float(item.get("at", 0))
            if at < 0:
                raise ScenarioConfigurationError(f"scenario {name}.steps[{index}].at must be >= 0")
            steps.append(
                ScenarioStep(
                    at=at,
                    action=action,
                    target=str(target) if target else None,
                    params=dict(item.get("params") or {}),
                )
            )
        if not steps:
            raise ScenarioConfigurationError(f"scenario {name} has no steps")
        catalog[str(name)] = Scenario(
            name=str(name),
            title=str(body.get("title") or name),
            steps=tuple(sorted(steps, key=lambda step: step.at)),
            seed=int(body["seed"]) if body.get("seed") is not None else None,
            expect=dict(body.get("expect") or {}),
        )
    return catalog


def load_scenarios(path: str | Path) -> dict[str, Scenario]:
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ScenarioConfigurationError(f"Invalid scenario catalog {path}: {exc}") from exc
    return parse_scenarios(document)


def default_scenarios_path() -> Path:
    return Path(__file__).resolve().parents[5] / "config" / "its_scenarios.yaml"


def validate_against_topology(catalog: Mapping[str, Scenario], simulator: FieldSimulator) -> None:
    for scenario in catalog.values():
        for step in scenario.steps:
            if step.target and step.target not in simulator.topology:
                raise ScenarioConfigurationError(
                    f"scenario {scenario.name} targets unknown node {step.target!r}"
                )


class ScenarioRunner:
    """Applies due scenario steps as simulated time advances."""

    def __init__(self, simulator: FieldSimulator, catalog: Mapping[str, Scenario]) -> None:
        self.simulator = simulator
        self.catalog = dict(catalog)
        self.active: list[tuple[Scenario, float, list[ScenarioStep]]] = []
        self.history: list[dict[str, Any]] = []

    def start(self, name: str) -> Scenario:
        scenario = self.catalog.get(name)
        if scenario is None:
            raise SimulatorError(f"unknown scenario {name!r}")
        if scenario.seed is not None:
            self.simulator.reseed(scenario.seed)
        self.active.append((scenario, self.simulator.sim_seconds, list(scenario.steps)))
        self.tick()
        return scenario

    def recover(self) -> None:
        self.active.clear()
        self.simulator.recover()
        self.history.append({"sim_seconds": self.simulator.sim_seconds, "action": "recover"})

    def tick(self) -> list[ScenarioStep]:
        applied: list[ScenarioStep] = []
        still_active = []
        for scenario, started_at, pending in self.active:
            elapsed = self.simulator.sim_seconds - started_at
            while pending and pending[0].at <= elapsed:
                step = pending.pop(0)
                entry = {
                    "sim_seconds": self.simulator.sim_seconds,
                    "scenario": scenario.name,
                    "action": step.action,
                    "target": step.target,
                }
                try:
                    self.apply(step)
                except SimulatorError as exc:
                    # The inventory may have changed under a running scenario; never kill the tick loop.
                    entry["error"] = str(exc)
                else:
                    applied.append(step)
                self.history.append(entry)
            if pending:
                still_active.append((scenario, started_at, pending))
        self.active = still_active
        return applied

    def apply(self, step: ScenarioStep) -> None:
        method_name, needs_target = STEP_ACTIONS[step.action]
        method = getattr(self.simulator, method_name)
        args = [step.target] if needs_target else []
        method(*args, **dict(step.params))
