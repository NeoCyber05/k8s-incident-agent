"""Benchmark settings and case catalog: named scenarios, hardware cases and lab twins."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from aiops_its.benchmarks.its.models import (
    CATEGORIES,
    DIFFICULTIES,
    BenchmarkCase,
    ExpectedRoot,
    HardwareInjection,
    Remediation,
)
from aiops_its.its.simulator.scenarios import (
    Scenario,
    ScenarioStep,
    default_scenarios_path,
    load_scenarios,
    parse_scenarios,
)
from aiops_its.its.topology import Topology, default_topology_path, parse_topology

REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "its_benchmark.yaml"


class BenchmarkConfigError(ValueError):
    """Raised when config/its_benchmark.yaml is inconsistent with the catalog or topology."""


@dataclass(frozen=True)
class BenchmarkConfig:
    repeats: int
    step_seconds: float
    horizon_seconds: float
    warmup_seconds: float
    seed: int
    sample_per_template: int
    pricing: Mapping[str, Mapping[str, float]]
    smoke: tuple[str, ...]
    named: Mapping[str, Mapping[str, Any]]
    templates: tuple[str, ...]
    hardware_cases: Mapping[str, Mapping[str, Any]]
    hardware_default: tuple[str, ...]
    lab_inventory: Path


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        return yaml.safe_load(stream) or {}


def load_benchmark_config(path: str | Path | None = None) -> BenchmarkConfig:
    doc = _read_yaml(Path(path) if path else DEFAULT_CONFIG_PATH)
    defaults = doc.get("defaults") or {}
    hardware = doc.get("hardware") or {}
    return BenchmarkConfig(
        repeats=int(defaults.get("repeats", 3)),
        step_seconds=float(defaults.get("step_seconds", 5)),
        horizon_seconds=float(defaults.get("horizon_seconds", 900)),
        warmup_seconds=float(defaults.get("warmup_seconds", 300)),
        seed=int(defaults.get("seed", 2026)),
        sample_per_template=int(defaults.get("sample_per_template", 8)),
        pricing={
            str(model): {"input": float(price["input"]), "output": float(price["output"])}
            for model, price in (doc.get("pricing") or {}).items()
        },
        smoke=tuple(str(item) for item in doc.get("smoke") or ()),
        named=dict(doc.get("named") or {}),
        templates=tuple(str(item) for item in doc.get("templates") or ()),
        hardware_cases=dict(hardware.get("cases") or {}),
        hardware_default=tuple(str(item) for item in hardware.get("default_cases") or ()),
        lab_inventory=REPO_ROOT / str(hardware.get("lab_inventory") or "config/inventory/lab-vdt.yaml"),
    )


def parse_remediation(raw: Mapping[str, Any] | None) -> Remediation | None:
    if not raw:
        return None
    return Remediation(
        action=str(raw["action"]),
        target=str(raw["target"]),
        expect_recovered=bool(raw.get("expect_recovered", True)),
        approve=bool(raw.get("approve", True)),
    )


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _root_alert_names(expect: Mapping[str, Any]) -> frozenset[str]:
    names = [str(item) for item in expect.get("root_alerts") or ()]
    if expect.get("root_alert"):
        names.append(str(expect["root_alert"]))
    return frozenset(names)


def _roots(expect: Mapping[str, Any], topology: Topology, where: str) -> tuple[ExpectedRoot, ...]:
    node = expect.get("root_node")
    if not node:
        return ()
    if str(node) not in topology:
        raise BenchmarkConfigError(f"{where}: root_node {node!r} is not in the topology")
    return (ExpectedRoot(node=str(node), alerts=_root_alert_names(expect), site=topology.site_of(str(node))),)


def _check_meta(meta: Mapping[str, Any], where: str) -> None:
    if meta.get("category") not in CATEGORIES:
        raise BenchmarkConfigError(f"{where}: category must be one of {CATEGORIES}")
    if meta.get("difficulty") not in DIFFICULTIES:
        raise BenchmarkConfigError(f"{where}: difficulty must be one of {DIFFICULTIES}")


def _check_targets(steps: Sequence[ScenarioStep], topology: Topology, where: str) -> None:
    for step in steps:
        if step.target and step.target not in topology:
            raise BenchmarkConfigError(f"{where}: step target {step.target!r} is not in the topology")


def named_cases(
    config: BenchmarkConfig,
    topology: Topology,
    catalog: Mapping[str, Scenario] | None = None,
) -> list[BenchmarkCase]:
    catalog = catalog if catalog is not None else load_scenarios(default_scenarios_path())
    missing = sorted(set(catalog) - set(config.named))
    unknown = sorted(set(config.named) - set(catalog))
    if missing or unknown:
        raise BenchmarkConfigError(f"named metadata mismatch: missing={missing} unknown={unknown}")
    cases = []
    for name, scenario in catalog.items():
        meta = config.named[name]
        _check_meta(meta, name)
        _check_targets(scenario.steps, topology, name)
        expect = scenario.expect
        cases.append(
            BenchmarkCase(
                case_id=name,
                title=scenario.title,
                source="named",
                category=meta["category"],
                difficulty=meta["difficulty"],
                steps=scenario.steps,
                roots=_roots(expect, topology, name),
                expect_alerts=_root_alert_names(expect),
                expect_incidents=_opt_int(expect.get("incidents")),
                max_incidents=_opt_int(expect.get("max_incidents")),
                symptoms_min=int(expect.get("symptoms_min", 0)),
                remediation=parse_remediation(meta.get("remediation")),
                seed=int(scenario.seed or 0),
                horizon_s=float(meta.get("horizon_s", config.horizon_seconds)),
                min_duration_s=float(meta.get("min_duration_s", 0.0)),
                scenario_name=name,
                negative_control=bool(meta.get("negative_control", False)),
            )
        )
    return cases


def lab_twin_topology(config: BenchmarkConfig, base_path: str | Path | None = None) -> Topology:
    """The lab-vdt site re-marked as simulated so the simulator can play its digital twin."""
    base = _read_yaml(Path(base_path) if base_path else default_topology_path())
    lab = _read_yaml(config.lab_inventory)
    sites = {}
    for site_id, body in (lab.get("sites") or {}).items():
        body = dict(body)
        body.pop("telemetry_source", None)
        sites[site_id] = body
    return parse_topology(
        {
            "version": base.get("version", 1),
            "device_types": base.get("device_types") or {},
            "sites": sites,
            "devices": lab.get("devices") or {},
        }
    )


def _hardware_case(name: str, raw: Mapping[str, Any], topology: Topology, *, twin: bool) -> BenchmarkCase:
    where = f"hardware.{name}"
    _check_meta(raw, where)
    steps = parse_scenarios({"scenarios": {name: {"steps": raw.get("twin_steps") or []}}})[name].steps
    _check_targets(steps, topology, where)
    expect = raw.get("expect") or {}
    inject = raw.get("inject") or {}
    injection = None
    if not twin:
        injection = HardwareInjection(
            method=inject["method"],
            instruction=str(inject["instruction"]),
            restore=str(inject["restore"]),
            mqtt_fault=inject.get("fault"),
            mqtt_target=inject.get("target"),
        )
    return BenchmarkCase(
        case_id=f"twin/{name}" if twin else f"hw/{name}",
        title=str(raw.get("title") or name),
        source="twin" if twin else "hardware",
        category=raw["category"],
        difficulty=raw["difficulty"],
        steps=steps,
        roots=_roots(expect, topology, where),
        expect_alerts=_root_alert_names(expect),
        expect_incidents=_opt_int(expect.get("incidents")),
        max_incidents=_opt_int(expect.get("max_incidents")),
        symptoms_min=int(expect.get("symptoms_min", 0)),
        remediation=parse_remediation(raw.get("remediation")),
        seed=int(raw.get("seed", 900)),
        horizon_s=float(raw.get("timeout_s", 240)),
        injection=injection,
        twin_of=name if twin else None,
    )


def hardware_cases(config: BenchmarkConfig, lab_topology: Topology, names: Sequence[str] | None = None) -> list[BenchmarkCase]:
    selected = list(names) if names else list(config.hardware_default)
    unknown = sorted(set(selected) - set(config.hardware_cases))
    if unknown:
        raise BenchmarkConfigError(f"unknown hardware cases: {unknown}")
    return [_hardware_case(name, config.hardware_cases[name], lab_topology, twin=False) for name in selected]


def twin_cases(config: BenchmarkConfig, lab_topology: Topology) -> list[BenchmarkCase]:
    return [
        _hardware_case(name, raw, lab_topology, twin=True) for name, raw in config.hardware_cases.items()
    ]


SUITES: tuple[str, ...] = ("smoke", "named", "full", "iot", "hardware")


@dataclass(frozen=True)
class Selection:
    cases: list[BenchmarkCase]
    dropped: list[tuple[str, str]]
    repeats: int


def _matches(case: BenchmarkCase, wanted: Sequence[str]) -> bool:
    for item in wanted:
        prefix = item.rstrip("/")
        if case.case_id == prefix or case.case_id.startswith(prefix + "/") or case.scenario_name == prefix:
            return True
    return False


def select_cases(
    config: BenchmarkConfig,
    topology: Topology,
    suite: str,
    *,
    scenarios: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    hardware_names: Sequence[str] | None = None,
    seed: int | None = None,
    repeats: int | None = None,
) -> Selection:
    """Cases of one suite, filtered; generated cases are imported lazily (generator imports this module)."""
    if suite not in SUITES:
        raise BenchmarkConfigError(f"unknown suite {suite!r}; choose one of {SUITES}")
    dropped: list[tuple[str, str]] = []
    if suite == "iot":
        from aiops_its.benchmarks.its.iot import generate_iot_cases

        cases = generate_iot_cases(topology, config.seed if seed is None else seed)
    elif suite == "hardware":
        cases = hardware_cases(config, lab_twin_topology(config), hardware_names)
    else:
        named = named_cases(config, topology)
        if suite == "smoke":
            by_id = {case.case_id: case for case in named}
            cases = [by_id[name] for name in config.smoke]
        elif suite == "named":
            cases = named
        else:
            from aiops_its.benchmarks.its.generator import generate_cases

            generated = generate_cases(config, topology, seed)
            dropped = list(generated.dropped)
            cases = [*named, *generated.cases, *twin_cases(config, lab_twin_topology(config))]
    if scenarios:
        cases = [case for case in cases if _matches(case, scenarios)]
    if categories:
        cases = [case for case in cases if case.category in set(categories)]
    if not cases:
        raise BenchmarkConfigError(f"no cases left in suite {suite!r} after filters")
    if repeats is not None and repeats < 1:
        raise BenchmarkConfigError("repeats must be positive")
    default_repeats = 1 if suite in ("iot", "smoke", "hardware") else config.repeats
    return Selection(cases=cases, dropped=dropped, repeats=repeats or default_repeats)
