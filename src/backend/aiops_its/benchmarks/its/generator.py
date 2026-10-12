"""Generated benchmark cases: templates expanded over the simulated topology.

Deterministic for a given seed: each template draws from its own
``random.Random(f"{seed}:{template}")`` so adding a template never reshuffles
the others. Cases are validated against the topology and the rule mirror;
anything that cannot be observed offline is dropped and reported.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
import random
from typing import Any

from aiops_its.benchmarks.its.catalog import BenchmarkConfig, BenchmarkConfigError
from aiops_its.benchmarks.its.models import BenchmarkCase, ExpectedRoot, Remediation
from aiops_its.benchmarks.its.rules import UNSUPPORTED_RULES
from aiops_its.its.simulator.scenarios import ScenarioStep
from aiops_its.its.topology import Topology, TopologyNode

POWER = frozenset({"ITSCabinetPowerFailure"})
UPS = frozenset({"ITSCabinetPowerFailure", "ITSCabinetUpsExhaustionPredicted"})
OVERHEAT = frozenset({"ITSCabinetOverheating", "ITSCabinetOverheatingCritical", "ITSCabinetOverheatPredicted"})
UPLINK = frozenset({"ITSUplinkDown"})
SWITCH = frozenset({"ITSSwitchDown"})
LENS = frozenset({"ITSCameraLensDegradationPredicted"})
COLLECTOR = frozenset({"ITSCollectorDown"})
METRIC_BY_LEVEL = {
    "critical": frozenset({"ITSDeviceMetricCritical"}),
    "warning": frozenset({"ITSDeviceMetricWarning"}),
}


def offline_alert(node: TopologyNode) -> frozenset[str]:
    """ITSCameraOffline covers device_type=camera only; every other type raises ITSDeviceOffline."""
    return frozenset({"ITSCameraOffline" if node.device_type == "camera" else "ITSDeviceOffline"})


def _step(at: float, action: str, target: str | None = None, **params: Any) -> ScenarioStep:
    return ScenarioStep(at=float(at), action=action, target=target, params=params)


@dataclass
class GeneratedSuite:
    cases: list[BenchmarkCase] = field(default_factory=list)
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (case_id, reason)


class _Context:
    def __init__(self, template: str, topology: Topology, config: BenchmarkConfig, seed: int) -> None:
        self.template = template
        self.topology = topology
        self.config = config
        self.n = config.sample_per_template
        self.rng = random.Random(f"{seed}:{template}")
        self.dropped: list[tuple[str, str]] = []

    # -- topology helpers -------------------------------------------------

    def devices_of_cabinet(self, cabinet_id: str) -> list[TopologyNode]:
        return [node for node in self.topology.devices() if self.topology.cabinet_of(node.id) == cabinet_id]

    def devices_of_site(self, site_id: str) -> list[TopologyNode]:
        return [node for node in self.topology.devices() if node.site_id == site_id]

    def downstream(self, node_id: str) -> int:
        return sum(1 for item in self.topology.descendants(node_id) if self.topology.node(item).kind != "site")

    def uplinks_with_traffic(self, site_id: str | None = None) -> list[TopologyNode]:
        return [
            node
            for node in self.topology.nodes("uplink")
            if self.topology.children(node.id) and (site_id is None or node.site_id == site_id)
        ]

    def ups_capacity_s(self, cabinet: TopologyNode) -> float:
        return float(cabinet.attributes.get("ups_capacity_min", 20)) * 60.0

    def stratified(self, nodes: Sequence[TopologyNode], count: int) -> list[TopologyNode]:
        """Round-robin over device types so every type appears once count >= number of types."""
        groups: dict[str, list[TopologyNode]] = {}
        for node in sorted(nodes, key=lambda item: item.id):
            groups.setdefault(node.device_type or "unknown", []).append(node)
        for members in groups.values():
            self.rng.shuffle(members)
        picked: list[TopologyNode] = []
        while len(picked) < count and any(groups.values()):
            for kind in sorted(groups):
                if groups[kind] and len(picked) < count:
                    picked.append(groups[kind].pop())
        return picked

    def faultable_metrics(self, node: TopologyNode) -> list[Any]:
        return [metric for metric in (node.type_spec.metrics if node.type_spec else ()) if metric.sim_fault]

    # -- case construction ------------------------------------------------

    def root(self, node_id: str, alerts: frozenset[str]) -> ExpectedRoot:
        return ExpectedRoot(node=node_id, alerts=alerts, site=self.topology.site_of(node_id))

    def case(
        self,
        suffix: str,
        category: str,
        difficulty: str,
        steps: Sequence[ScenarioStep],
        roots: Sequence[ExpectedRoot] = (),
        *,
        expect_alerts: frozenset[str] | None = None,
        **kwargs: Any,
    ) -> BenchmarkCase:
        alerts = expect_alerts if expect_alerts is not None else frozenset().union(*(root.alerts for root in roots))
        return BenchmarkCase(
            case_id=f"gen/{self.template}/{suffix}",
            title=f"{self.template}: {suffix}",
            source="generated",
            category=category,  # type: ignore[arg-type]
            difficulty=difficulty,  # type: ignore[arg-type]
            steps=tuple(sorted(steps, key=lambda step: step.at)),
            roots=tuple(roots),
            expect_alerts=alerts,
            seed=self.rng.randrange(1, 2**31),
            horizon_s=float(kwargs.pop("horizon_s", self.config.horizon_seconds)),
            **kwargs,
        )


Template = Callable[[_Context], Iterator[BenchmarkCase]]


def _cabinet_power_cascade(ctx: _Context) -> Iterator[BenchmarkCase]:
    for cabinet in ctx.topology.nodes("cabinet"):
        for ratio in (0.0, 0.05):
            yield ctx.case(
                f"{cabinet.id}/ups{int(ratio * 100):02d}",
                "power",
                "medium",
                [_step(0, "grid_off", cabinet.id, ups_remaining_ratio=ratio)],
                [ctx.root(cabinet.id, POWER)],
                expect_incidents=1,
                symptoms_min=min(2, ctx.downstream(cabinet.id)),
                min_duration_s=ratio * ctx.ups_capacity_s(cabinet) + 60,
            )


def _ups_drain(ctx: _Context) -> Iterator[BenchmarkCase]:
    for cabinet in ctx.topology.nodes("cabinet"):
        for ratio in (0.2, 0.4):
            drain = ratio * ctx.ups_capacity_s(cabinet) + 90
            yield ctx.case(
                f"{cabinet.id}/ups{int(ratio * 100):02d}",
                "power",
                "medium",
                [_step(0, "grid_off", cabinet.id, ups_remaining_ratio=ratio)],
                [ctx.root(cabinet.id, UPS)],
                expect_incidents=1,
                symptoms_min=min(2, ctx.downstream(cabinet.id)),
                min_duration_s=drain,
                horizon_s=max(ctx.config.horizon_seconds, drain + 300),
            )


def _cabinet_overheat(ctx: _Context) -> Iterator[BenchmarkCase]:
    for cabinet in ctx.topology.nodes("cabinet"):
        yield ctx.case(
            cabinet.id, "thermal", "easy", [_step(0, "fan_fail", cabinet.id)], [ctx.root(cabinet.id, OVERHEAT)],
            expect_incidents=1,
        )


def _uplink_cut(ctx: _Context) -> Iterator[BenchmarkCase]:
    for uplink in ctx.uplinks_with_traffic():
        yield ctx.case(
            uplink.id, "network", "medium", [_step(0, "uplink_down", uplink.id)], [ctx.root(uplink.id, UPLINK)],
            expect_incidents=1,
            symptoms_min=min(2, ctx.downstream(uplink.id)),
        )


def _switch_fail(ctx: _Context) -> Iterator[BenchmarkCase]:
    for switch in ctx.topology.nodes("switch"):
        yield ctx.case(
            switch.id, "network", "medium", [_step(0, "switch_fail", switch.id)], [ctx.root(switch.id, SWITCH)],
            expect_incidents=1,
            symptoms_min=min(2, ctx.downstream(switch.id)),
        )


def _device_fault(ctx: _Context, mode: str, expect_recovered: bool) -> Iterator[BenchmarkCase]:
    devices = ctx.topology.devices()
    if mode == "poe_hang":
        devices = [d for d in devices if d.type_spec and d.type_spec.poe_watts > 0 and "reset_poe_port" in d.type_spec.allowed_actions]
    for device in ctx.stratified(devices, ctx.n):
        yield ctx.case(
            device.id,
            "device",
            "easy",
            [_step(0, "device_fail", device.id, mode=mode)],
            [ctx.root(device.id, offline_alert(device))],
            expect_incidents=1,
            remediation=Remediation(action="reset_poe_port" if expect_recovered else "work_order", target=device.id, expect_recovered=expect_recovered, approve=expect_recovered),
        )


def _device_poe_hang(ctx: _Context) -> Iterator[BenchmarkCase]:
    yield from _device_fault(ctx, "poe_hang", True)


def _device_hardware_fault(ctx: _Context) -> Iterator[BenchmarkCase]:
    yield from _device_fault(ctx, "hardware", False)


def _metric_fault(ctx: _Context) -> Iterator[BenchmarkCase]:
    by_type: dict[str, list[TopologyNode]] = {}
    for device in ctx.topology.devices():
        if ctx.faultable_metrics(device):
            by_type.setdefault(device.device_type or "unknown", []).append(device)
    for kind in sorted(by_type):
        candidates = by_type[kind]
        for metric in ctx.faultable_metrics(candidates[0]):
            device = ctx.rng.choice(candidates)
            suffix = f"{device.id}/{metric.key}"
            level = metric.level(sum(metric.sim_fault) / 2)
            if level not in METRIC_BY_LEVEL:
                ctx.dropped.append((f"gen/{ctx.template}/{suffix}", "sim_fault range breaches no threshold"))
                continue
            yield ctx.case(
                suffix,
                "metric",
                "easy",
                [_step(0, "metric_fault", device.id, metric=metric.key)],
                [ctx.root(device.id, METRIC_BY_LEVEL[level])],
                expect_incidents=1,
            )


def _lens_degrade(ctx: _Context) -> Iterator[BenchmarkCase]:
    cameras = [node for node in ctx.topology.devices() if node.device_type == "camera"]
    for camera in sorted(ctx.rng.sample(cameras, min(len(cameras), max(1, ctx.n // 2))), key=lambda node: node.id):
        for drop in (0.02, 0.05):
            yield ctx.case(
                f"{camera.id}/drop{int(drop * 100):02d}",
                "device",
                "medium",
                [_step(0, "lens_degrade", camera.id, drop_per_minute=drop)],
                [ctx.root(camera.id, LENS)],
                expect_incidents=1,
                horizon_s=1800,
            )


def _out_of_order(ctx: _Context) -> Iterator[BenchmarkCase]:
    for cabinet in ctx.topology.nodes("cabinet"):
        devices = ctx.devices_of_cabinet(cabinet.id)
        if len(devices) < 2:
            continue
        for delay in (30, 45, 90):
            first, second = sorted(ctx.rng.sample(devices, 2), key=lambda node: node.id)
            yield ctx.case(
                f"{cabinet.id}/delay{delay}",
                "timing",
                "hard",
                [
                    _step(0, "device_fail", first.id, mode="hardware"),
                    _step(0, "device_fail", second.id, mode="hardware"),
                    _step(delay, "grid_off", cabinet.id, ups_remaining_ratio=0.0),
                ],
                [ctx.root(cabinet.id, POWER)],
                expect_incidents=1,
                symptoms_min=2,
            )


def _upstream_fault(ctx: _Context, site_id: str) -> tuple[list[ScenarioStep], ExpectedRoot]:
    cabinets = [node for node in ctx.topology.nodes("cabinet") if node.site_id == site_id]
    uplinks = ctx.uplinks_with_traffic(site_id)
    if uplinks and ctx.rng.random() < 0.5:
        uplink = ctx.rng.choice(uplinks)
        return [_step(0, "uplink_down", uplink.id)], ctx.root(uplink.id, UPLINK)
    cabinet = ctx.rng.choice(cabinets)
    return [_step(0, "grid_off", cabinet.id, ups_remaining_ratio=0.0)], ctx.root(cabinet.id, POWER)


def _site_pairs(ctx: _Context) -> Iterator[tuple[int, str, str]]:
    sites = [node.id for node in ctx.topology.nodes("site") if ctx.devices_of_site(node.id)]
    for index in range(ctx.n):
        first, second = ctx.rng.sample(sites, 2)
        yield index, first, second


def _concurrent_sites(ctx: _Context) -> Iterator[BenchmarkCase]:
    for index, site_a, site_b in _site_pairs(ctx):
        steps, upstream = _upstream_fault(ctx, site_a)
        device = ctx.rng.choice(ctx.devices_of_site(site_b))
        yield ctx.case(
            f"{index:02d}-{upstream.node}+{device.id}",
            "timing",
            "hard",
            [*steps, _step(10, "device_fail", device.id, mode="poe_hang")],
            [upstream, ctx.root(device.id, offline_alert(device))],
            expect_incidents=2,
        )


def _same_cabinet_independent(ctx: _Context) -> Iterator[BenchmarkCase]:
    for cabinet in ctx.topology.nodes("cabinet"):
        devices = ctx.devices_of_cabinet(cabinet.id)
        if len(devices) < 2:
            continue
        first, second = sorted(ctx.rng.sample(devices, 2), key=lambda node: node.id)
        yield ctx.case(
            f"{cabinet.id}/{first.id}+{second.id}",
            "negative",
            "hard",
            [_step(0, "device_fail", first.id, mode="poe_hang"), _step(10, "device_fail", second.id, mode="poe_hang")],
            [ctx.root(first.id, offline_alert(first)), ctx.root(second.id, offline_alert(second))],
            expect_incidents=1,
        )


def _same_site_independent(ctx: _Context) -> Iterator[BenchmarkCase]:
    """Uplink cut plus an unrelated device fault behind the site's other uplink (static equal:[site] over-suppresses)."""
    for site in ctx.topology.nodes("site"):
        uplinks = ctx.uplinks_with_traffic(site.id)
        if len(uplinks) < 2:
            continue
        for uplink in uplinks:
            others = [node for node in ctx.devices_of_site(site.id) if uplink.id not in ctx.topology.ancestors(node.id)]
            if not others:
                continue
            device = ctx.rng.choice(others)
            yield ctx.case(
                f"{uplink.id}+{device.id}",
                "negative",
                "hard",
                [_step(0, "uplink_down", uplink.id), _step(15, "device_fail", device.id, mode="poe_hang")],
                [ctx.root(uplink.id, UPLINK), ctx.root(device.id, offline_alert(device))],
                expect_incidents=1,
            )


def _cascade_with_noise(ctx: _Context) -> Iterator[BenchmarkCase]:
    """Power cascade at A next to an unrelated metric fault at B (catalog fault ranges are all critical)."""
    for index, site_a, site_b in _site_pairs(ctx):
        cabinet = ctx.rng.choice([node for node in ctx.topology.nodes("cabinet") if node.site_id == site_a])
        noisy = [node for node in ctx.devices_of_site(site_b) if ctx.faultable_metrics(node)]
        if not noisy:
            ctx.dropped.append((f"gen/{ctx.template}/{index:02d}", f"no metric-capable device in {site_b}"))
            continue
        device = ctx.rng.choice(noisy)
        metric = ctx.rng.choice(ctx.faultable_metrics(device))
        level = metric.level(sum(metric.sim_fault) / 2)
        if level not in METRIC_BY_LEVEL:
            ctx.dropped.append((f"gen/{ctx.template}/{index:02d}", "sim_fault range breaches no threshold"))
            continue
        yield ctx.case(
            f"{index:02d}-{cabinet.id}+{device.id}",
            "negative",
            "hard",
            [_step(0, "grid_off", cabinet.id, ups_remaining_ratio=0.0), _step(20, "metric_fault", device.id, metric=metric.key)],
            [ctx.root(cabinet.id, POWER), ctx.root(device.id, METRIC_BY_LEVEL[level])],
            expect_incidents=2,
        )


def _transient_blip(ctx: _Context) -> Iterator[BenchmarkCase]:
    devices = [d for d in ctx.topology.devices() if d.type_spec and d.type_spec.poe_watts > 0 and "reset_poe_port" in d.type_spec.allowed_actions]
    for device in ctx.stratified(devices, ctx.n):
        back = ctx.rng.choice((10, 15, 20))
        yield ctx.case(
            device.id,
            "negative",
            "medium",
            [_step(0, "device_fail", device.id, mode="poe_hang"), _step(back, "reset_poe_port", device.id)],
            expect_incidents=0,
            horizon_s=300,
        )


def _flapping(ctx: _Context) -> Iterator[BenchmarkCase]:
    """Down for 10-20 s at a time never satisfies the 30 s ``for:``: expect no root and at most one incident."""
    for device in ctx.stratified(ctx.topology.devices(), ctx.n):
        period = ctx.rng.choice((10, 20))
        yield ctx.case(
            f"{device.id}/p{period}",
            "negative",
            "medium",
            [_step(0, "flap", device.id, period_s=period)],
            max_incidents=1,
            horizon_s=300,
        )


def _collector_stall(ctx: _Context) -> Iterator[BenchmarkCase]:
    yield ctx.case(
        "collector", "platform", "easy", [_step(0, "collector_stall")], expect_alerts=COLLECTOR, horizon_s=300
    )


TEMPLATES: dict[str, Template] = {
    "cabinet_power_cascade": _cabinet_power_cascade,
    "ups_drain": _ups_drain,
    "cabinet_overheat": _cabinet_overheat,
    "uplink_cut": _uplink_cut,
    "switch_fail": _switch_fail,
    "device_poe_hang": _device_poe_hang,
    "device_hardware_fault": _device_hardware_fault,
    "metric_fault": _metric_fault,
    "lens_degrade": _lens_degrade,
    "out_of_order": _out_of_order,
    "concurrent_sites": _concurrent_sites,
    "same_cabinet_independent": _same_cabinet_independent,
    "same_site_independent": _same_site_independent,
    "cascade_with_noise": _cascade_with_noise,
    "transient_blip": _transient_blip,
    "flapping": _flapping,
    "collector_stall": _collector_stall,
}


def _unobservable(case: BenchmarkCase, topology: Topology) -> str | None:
    for step in case.steps:
        if step.target and step.target not in topology:
            return f"step target {step.target} not in topology"
    for root in case.roots:
        if root.alerts and root.alerts <= UNSUPPORTED_RULES:
            return f"root alerts {sorted(root.alerts)} are not mirrored offline"
    if case.expect_alerts and case.expect_alerts <= UNSUPPORTED_RULES:
        return "expected alerts are not mirrored offline"
    return None


def generate_cases(config: BenchmarkConfig, topology: Topology, seed: int | None = None) -> GeneratedSuite:
    seed = config.seed if seed is None else seed
    unknown = sorted(set(config.templates) - set(TEMPLATES))
    if unknown:
        raise BenchmarkConfigError(f"unknown templates in its_benchmark.yaml: {unknown}")
    suite = GeneratedSuite()
    seen: set[str] = set()
    for name in config.templates:
        ctx = _Context(name, topology, config, seed)
        for case in TEMPLATES[name](ctx):
            if case.case_id in seen:
                raise BenchmarkConfigError(f"duplicate generated case id {case.case_id}")
            seen.add(case.case_id)
            reason = _unobservable(case, topology)
            if reason:
                suite.dropped.append((case.case_id, reason))
            else:
                suite.cases.append(case)
        suite.dropped.extend(ctx.dropped)
    return suite
