"""IoT challenge set v2 (iot2): 25/35/40 easy/medium/hard with cascades and concurrent roots.

Spec: iot_benchmark_redesign_plan.md §4. Hardness is structural (alert storms,
late root evidence, silent common causes, concurrent roots) and fixed before
any system runs; families are never tuned against a system's score.
Ground truth stays in BenchmarkCase; systems and agents see telemetry only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
import random

import yaml

from aiops_its.benchmarks.its.catalog import BenchmarkConfigError
from aiops_its.benchmarks.its.iot import intervention_fingerprint
from aiops_its.benchmarks.its.models import BenchmarkCase, ExpectedMitigation, ExpectedRoot, TelemetryGap
from aiops_its.benchmarks.its.taxonomy import WORK_ORDER
from aiops_its.its.fleet import expand_fleet
from aiops_its.its.simulator.scenarios import ScenarioStep
from aiops_its.its.topology import Topology, TopologyNode, default_topology_path, parse_topology

QUOTA = {"easy": 75, "medium": 105, "hard": 120}
CRITICAL = "ITSDeviceMetricCritical"


def iot2_topology(n_sites: int = 40, backup_every: int = 2) -> Topology:
    """Build a type-balanced benchmark layout from city-fleet device definitions.

    The production city prefix has one switch per generated site and its early
    sites lack enough sensors for this challenge. This benchmark-only layout
    uses two independent switch branches and one device of each type per site;
    production fleet/configuration remain untouched. Every ``backup_every``-th
    site has an idle LTE backup without downstream dependencies.
    """
    for name, value in (("n_sites", n_sites), ("backup_every", backup_every)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise BenchmarkConfigError(f"iot2 {name} must be a positive integer")
    with default_topology_path().open(encoding="utf-8") as stream:
        document = yaml.safe_load(stream) or {}
    fleet = expand_fleet(document, "city")
    by_type = {
        kind: sorted(key for key, device in fleet["devices"].items() if device["type"] == kind)
        for kind in sorted(fleet["device_types"])
    }
    for kind, pool in by_type.items():
        _need(pool, n_sites, f"{kind} devices for the benchmark layout")
    sites, devices = {}, {}
    for index in range(n_sites):
        suffix = f"{index:03d}"
        site_id, cabinet_id, uplink_id = (f"IOT2-{kind}-{suffix}" for kind in ("SITE", "CB", "UP"))
        switches = {
            f"IOT2-SW-{suffix}-{branch}": {"uplink": uplink_id, "ports": {}}
            for branch in range(2)
        }
        for offset, pool in enumerate(by_type.values()):
            device_id = pool[index]
            branch = switches[f"IOT2-SW-{suffix}-{offset % 2}"]["ports"]
            branch[str(len(branch) + 1)] = device_id
            devices[device_id] = fleet["devices"][device_id]
        uplinks = {uplink_id: {"kind": "fiber", "provider": "simulator"}}
        if index % backup_every == 0:
            uplinks[f"IOT2-LTE-{suffix}"] = {"kind": "lte", "provider": "simulator"}
        sites[site_id] = {
            "display_name": f"IoT2 simulated site {suffix}", "telemetry_source": "simulator",
            "uplinks": uplinks, "cabinets": {cabinet_id: {"switches": switches}},
        }
    return parse_topology({"device_types": fleet["device_types"], "sites": sites, "devices": devices})


def affected_devices(case: BenchmarkCase, topology: Topology) -> frozenset[str]:
    """Devices that must be healthy again for the incident to count as mitigated."""
    found: set[str] = set()
    for root in case.roots:
        if topology.node(root.node).kind == "device":
            found.add(root.node)
        found.update(n for n in topology.descendants(root.node) if topology.node(n).kind == "device")
    return frozenset(found)


def stratified_sample(cases: Sequence[BenchmarkCase], per_family: int, seed: int) -> list[BenchmarkCase]:
    if isinstance(per_family, bool) or not isinstance(per_family, int) or per_family < 0:
        raise BenchmarkConfigError("iot2 per_family must be a nonnegative integer")
    rng = random.Random(seed)
    sample: list[BenchmarkCase] = []
    for family in sorted({c.family or "" for c in cases}):
        members = [c for c in cases if (c.family or "") == family]
        sample.extend(sorted(rng.sample(members, min(per_family, len(members))), key=lambda c: c.case_id))
    return sample


def _one_per_device(pairs):
    seen: set[str] = set()
    out = []
    for node, metric in pairs:
        if node.id not in seen:
            seen.add(node.id)
            out.append((node, metric))
    return out


def _offline_alert(node: TopologyNode) -> str:
    return "ITSCameraOffline" if node.family == "ip_camera" else "ITSDeviceOffline"


def _drift_rate(metric) -> float:
    # Same slope as iot v1 sensor_reference_drift: crosses the reference-error limit within the horizon.
    return max(abs(sum(metric.sim_normal) / 2), 1) * 0.25 / 600


def _need(items: Sequence, count: int, what: str) -> None:
    if len(items) < count:
        raise BenchmarkConfigError(f"iot2 needs {count} distinct {what}, topology has {len(items)}")


def generate_iot2_cases(topology: Topology, seed: int) -> list[BenchmarkCase]:
    rng = random.Random(seed)
    devices = sorted(topology.devices(), key=lambda n: n.id)

    def devices_under(node_id: str) -> list[str]:
        return [n for n in topology.descendants(node_id) if topology.node(n).kind == "device"]

    sensors = _one_per_device([
        (n, m) for n in devices for m in n.type_spec.metrics
        if m.sim_normal and m.key not in ("data_age_seconds", "reference_error_pct")
        and n.type_spec.metric("data_age_seconds") and n.type_spec.metric("reference_error_pct")
    ])
    hazards = _one_per_device([(n, m) for n in devices for m in n.type_spec.metrics
                               if m.sim_normal and m.sim_fault and m.meaning == "environment"])
    thresholds = _one_per_device([(n, m) for n in devices for m in n.type_spec.metrics
                                  if m.sim_normal and m.meaning == "environment"
                                  and (m.warning is not None or m.critical is not None)])
    poe = [n for n in devices if n.type_spec.poe_watts > 0 and "reset_poe_port" in n.type_spec.allowed_actions]
    cabinets = [c for c in sorted(topology.nodes("cabinet"), key=lambda n: n.id) if len(devices_under(c.id)) >= 8]
    uplinks = [u for u in sorted(topology.nodes("uplink"), key=lambda n: n.id) if devices_under(u.id)]
    switches = [s for s in sorted(topology.nodes("switch"), key=lambda n: n.id) if len(topology.children(s.id)) >= 4]
    for pool in (sensors, hazards, thresholds, poe, cabinets, uplinks, switches):
        rng.shuffle(pool)
    _need(sensors, 110, "sensor metrics")
    _need(thresholds, 25, "threshold metrics")
    _need(hazards, 15, "hazard metrics")
    _need(poe, 33, "PoE devices")
    _need(cabinets, 30, "cabinets with >=8 devices")
    _need(switches, 45, "switches with >=4 devices")

    cases: list[BenchmarkCase] = []

    def step(at, action, node=None, **params):
        return ScenarioStep(float(at), action, node, params)

    def root(node_id, alerts, layer, fault, *, at=0.0, metric=None):
        return ExpectedRoot(node_id, frozenset(alerts), topology.site_of(node_id), fault_start_s=float(at),
                            metric=metric, layer=layer, fault_type=fault)

    def add(family, difficulty, steps, roots=(), *, kind="fault", mitigation=None, horizon=900.0,
            gaps=(), category="metric"):
        negative = kind in ("normal", "insufficient_data")
        index = sum(c.family == family for c in cases)
        cases.append(BenchmarkCase(
            case_id=f"iot2/{family}/{index:03d}", title=f"{family} · {index:03d}", source="generated",
            category="negative" if negative else category, difficulty=difficulty, steps=tuple(steps),
            roots=tuple(roots), expect_alerts=frozenset().union(*(r.alerts for r in roots)),
            expect_incidents=0 if negative else None, negative_control=negative, observation_kind=kind,
            seed=rng.randrange(1, 2**31), horizon_s=float(horizon), min_duration_s=float(horizon),
            telemetry_gaps=tuple(gaps), family=family, mitigation=mitigation,
        ))

    # -- easy: negative controls ------------------------------------------------
    for i in range(25):
        node, metric = sensors[i]
        add("normal_daynight", "easy", [step(0, "metric_profile", node.id, metric=metric.key, mode="seasonal",
                                             period_seconds=300 + i * 11)], kind="normal", horizon=600)
    for i in range(25):
        node, metric = thresholds[i]
        limit = metric.critical if metric.critical is not None else metric.warning
        width = max(abs(limit) * 0.02, 0.01)
        add("near_threshold_blip", "easy", [
            step(0, "metric_profile", node.id, metric=metric.key, mode="noisy", base_value=limit,
                 amplitude=width, noise_std=width / 3, period_seconds=40 + i),
            step(10, "metric_profile", node.id, metric=metric.key, mode="clear"),
        ], kind="normal", horizon=400)
    for i in range(25):
        hold = (10, 20, 25)[(i // 2) % 3]  # shorter than every 30s `for:` window
        if i % 2 == 0:
            node = poe[20 + i // 2]
            add("short_link_blip", "easy", [step(0, "device_fail", node.id, mode="poe_hang"),
                                            step(hold, "reset_poe_port", node.id)], kind="normal", horizon=400)
        else:
            node, metric = sensors[85 + i]
            add("short_link_blip", "easy", [step(0, "metric_profile", node.id, metric=metric.key, mode="missing"),
                                            step(hold, "metric_profile", node.id, metric=metric.key, mode="clear")],
                kind="insufficient_data", horizon=400)

    # -- medium: single faults that need time series or cross-sensor evidence ---
    for i in range(20):
        node, metric = sensors[i]
        at = (i % 4) * 15
        add("sensor_slow_drift", "medium", [step(at, "metric_profile", node.id, metric=metric.key, mode="drift",
                                                 rate_per_second=_drift_rate(metric))],
            [root(node.id, [CRITICAL], "device_hardware", "SensorDrift", at=at, metric="reference_error_pct")],
            mitigation=ExpectedMitigation(WORK_ORDER, node.id))
    for i in range(20):
        node, metric = sensors[20 + i]
        neighbour = next(((n, m) for n, m in sensors if n.site_id == node.site_id and n.id != node.id), None)
        if neighbour is None:
            raise BenchmarkConfigError(f"iot2 stuck case needs a second sensor at {node.site_id}")
        other, other_metric = neighbour
        add("stuck_with_moving_neighbours", "medium", [
            step(0, "metric_profile", other.id, metric=other_metric.key, mode="seasonal", period_seconds=240 + i * 7),
            step(30, "metric_profile", node.id, metric=metric.key, mode="stuck"),
        ], [root(node.id, [CRITICAL], "device_hardware", "StuckValue", at=30, metric="data_age_seconds")],
            mitigation=ExpectedMitigation(WORK_ORDER, node.id))
    for i in range(20):
        node, at = poe[i], (i % 4) * 10
        add("rtsp_hang_ping_ok", "medium", [step(at, "device_fail", node.id, mode="poe_hang")],
            [root(node.id, [_offline_alert(node)], "device_hardware", "HardwareFreeze", at=at)],
            mitigation=ExpectedMitigation("reset_poe_port", node.id), category="device")
    spare = [n for n in devices if n.id not in {p.id for p in poe[:33]}]
    rng.shuffle(spare)
    _need(spare, 15, "spare devices")
    for i in range(15):
        node = spare[i]
        add("hardware_dead", "medium", [step(0, "device_fail", node.id, mode="hardware")],
            [root(node.id, [_offline_alert(node)], "device_hardware", "HardwareFreeze")],
            mitigation=ExpectedMitigation(WORK_ORDER, node.id), category="device")
    flappers = [n for n in spare[15:] if "reboot_device" in n.type_spec.allowed_actions]
    _need(flappers, 15, "rebootable devices")
    for i in range(15):
        node = flappers[i]
        # Down half-periods of >=60s outlast the 30s offline `for:` window.
        add("device_port_flapping", "medium", [step(0, "flap", node.id, period_s=60.0 + (i % 3) * 30)],
            [root(node.id, [_offline_alert(node)], "network_link", "PortFlapping")],
            mitigation=ExpectedMitigation("reboot_device", node.id), category="network")
    for i in range(15):
        node, metric = hazards[i]
        add("environment_hazard", "medium", [step(0, "metric_fault", node.id, metric=metric.key)],
            [root(node.id, ["ITSDeviceMetricWarning", CRITICAL], "environment_physical", "EnvironmentalExceedance",
                  metric=metric.key)],
            kind="environment", mitigation=ExpectedMitigation(WORK_ORDER, node.id))

    # -- hard: storms, late root evidence, silent common causes, concurrent roots
    for i in range(30):
        cabinet = cabinets[i]
        gaps = [TelemetryGap(cabinet.id, 0, 90 + (i % 3) * 45, "its_cabinet_power_supply_ok", "cabinet_id")] if i % 2 == 0 else []
        add("cabinet_power_cascade", "hard", [step(0, "grid_off", cabinet.id, ups_remaining_ratio=0.0)],
            [root(cabinet.id, ["ITSCabinetPowerFailure"], "power_electrical", "PowerLoss")],
            mitigation=ExpectedMitigation(WORK_ORDER, cabinet.id), gaps=gaps, category="power")

    def has_spare_uplink(uplink: TopologyNode) -> bool:
        return any(u.site_id == uplink.site_id and u.id != uplink.id for u in topology.nodes("uplink"))

    capable = [u for u in uplinks if has_spare_uplink(u)]
    single = [u for u in uplinks if not has_spare_uplink(u)]
    _need(capable, 15, "uplinks with a backup")
    _need(single, 15, "uplinks without a backup")
    for i in range(30):
        uplink = (capable if i % 2 == 0 else single)[i // 2]
        mitigation = (ExpectedMitigation("switch_uplink_failover", uplink.site_id) if i % 2 == 0
                      else ExpectedMitigation(WORK_ORDER, uplink.id))
        gaps = [TelemetryGap(uplink.id, 0, 120 + (i % 3) * 60)] if i % 4 < 2 else []
        add("uplink_storm", "hard", [step(0, "uplink_down", uplink.id)],
            [root(uplink.id, ["ITSUplinkDown"], "network_link", "LinkDown")],
            mitigation=mitigation, gaps=gaps, category="network")
    for i in range(15):
        switch = switches[i]
        add("switch_down_cascade", "hard", [step(0, "switch_fail", switch.id)],
            [root(switch.id, ["ITSSwitchDown"], "network_link", "LinkDown")],
            mitigation=ExpectedMitigation(WORK_ORDER, switch.id),
            gaps=[TelemetryGap(switch.id, 0, 90 + (i % 3) * 45, "its_switch_up", "switch_id")], category="network")
    drift_pool = list(sensors[40:85])
    for i in range(30):
        switch = switches[15 + i]
        other, metric = next((n, m) for n, m in drift_pool if n.site_id != switch.site_id)
        drift_pool.remove((other, metric))
        at, period = 60 + (i % 4) * 15, 60.0 + (i % 3) * 30
        # PoE budget brownout: every port flaps in step; the switch itself raises no alert.
        steps = [step(0, "flap", kid, period_s=period) for kid in sorted(topology.children(switch.id))]
        steps.append(step(at, "metric_profile", other.id, metric=metric.key, mode="drift", rate_per_second=_drift_rate(metric)))
        add("poe_brownout_plus_drift", "hard", steps, [
            root(switch.id, [], "power_electrical", "PortFlapping"),
            root(other.id, [CRITICAL], "device_hardware", "SensorDrift", at=at, metric="reference_error_pct"),
        ], mitigation=ExpectedMitigation(WORK_ORDER, switch.id), category="power")
    pairs = []
    for node, metric in sensors[110:] + sensors[45:85]:
        options = [s for s in switches if s.site_id == node.site_id and not topology.is_ancestor(s.id, node.id)
                   and s.id not in {p[0].id for p in pairs}]
        if options:
            pairs.append((options[0], node, metric))
        if len(pairs) == 15:
            break
    _need(pairs, 15, "switch/sensor pairs sharing a site")
    for i, (switch, node, metric) in enumerate(pairs):
        at = 20 + (i % 4) * 15
        gaps = [TelemetryGap(switch.id, 0, 120, "its_switch_up", "switch_id")] if i % 2 == 0 else []
        add("switch_plus_independent_sensor", "hard", [
            step(0, "switch_fail", switch.id),
            step(at, "metric_profile", node.id, metric=metric.key, mode="stuck"),
        ], [
            root(switch.id, ["ITSSwitchDown"], "network_link", "LinkDown"),
            root(node.id, [CRITICAL], "device_hardware", "StuckValue", at=at, metric="data_age_seconds"),
        ], mitigation=ExpectedMitigation(WORK_ORDER, switch.id), gaps=gaps, category="network")

    if len({intervention_fingerprint(c) for c in cases}) != len(cases):
        raise BenchmarkConfigError("iot2 contains duplicated interventions; enlarge the topology")
    counts = Counter(c.difficulty for c in cases)
    if counts != QUOTA:
        raise BenchmarkConfigError(f"iot2 quota mismatch: {dict(counts)} != {QUOTA}")
    return cases
