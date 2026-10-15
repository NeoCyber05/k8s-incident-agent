"""Stratified IoT challenge set: 300 unique interventions, never 300 seed aliases.

Difficulty is defined by the evidence problem (multiple roots, delayed/stale
measurements, gradual drift), not by renamed copies of a threshold test.
Ground truth stays in BenchmarkCase; only observed telemetry reaches systems.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import replace

from aiops_its.benchmarks.its.catalog import BenchmarkConfigError
from aiops_its.benchmarks.its.models import BenchmarkCase, ExpectedRoot, TelemetryGap
from aiops_its.its.simulator.scenarios import ScenarioStep
from aiops_its.its.topology import Topology

REQUIRED_TYPES = frozenset({
    "camera", "traffic_camera", "controller", "vms", "temperature_humidity",
    "water_level", "water_flow", "wind_sensor", "rain_gauge",
    "visibility_sensor", "air_quality", "light_sensor",
})
IOT_SEEDS = (7, 23, 101, 2026, 7919)


def intervention_fingerprint(case: BenchmarkCase) -> str:
    return json.dumps([(s.at, s.action, s.target, dict(s.params)) for s in case.steps], sort_keys=True)


def generate_iot_cases(topology: Topology, seed: int) -> list[BenchmarkCase]:
    devices = sorted(topology.devices(), key=lambda n: n.id)
    missing = REQUIRED_TYPES - {n.device_type for n in devices}
    if missing:
        raise BenchmarkConfigError(f"IoT coverage missing device types: {sorted(missing)}")
    measurements = [(n, m) for n in devices for m in n.type_spec.metrics if m.sim_normal and m.meaning == "environment"]
    faultable = [(n, m) for n in devices for m in n.type_spec.metrics if m.sim_fault and m.meaning == "device_health"]
    sensors = [(n, m) for n in devices for m in n.type_spec.metrics
               if m.sim_normal and m.key not in ("data_age_seconds", "reference_error_pct")
               and n.type_spec.metric("data_age_seconds") and n.type_spec.metric("reference_error_pct")]
    if len(sensors) < 30 or len(devices) < 30:
        raise BenchmarkConfigError("IoT 300-case quota requires diverse sensor/device coverage")
    rng = random.Random(seed)
    rng.shuffle(sensors)
    rng.shuffle(measurements)
    rng.shuffle(faultable)
    # Stratify device faults so camera streams, controller phases and VMS pixels
    # are guaranteed coverage rather than crowded out by sensor diagnostics.
    fault_groups = {kind: [(n, m) for n, m in faultable if n.device_type == kind]
                    for kind in sorted({n.device_type for n, _ in faultable})}
    faultable = [members[i] for i in range(max(map(len, fault_groups.values())))
                 for members in fault_groups.values() if i < len(members)]
    cases: list[BenchmarkCase] = []

    def step(at, action, node=None, **params):
        return ScenarioStep(float(at), action, node, params)

    def root(node, alerts):
        return ExpectedRoot(node, frozenset(alerts), topology.site_of(node))

    def add(family, index, difficulty, steps, roots=(), *, kind="fault", incidents=1, horizon=900, gaps=()):
        labelled = []
        for r in roots:
            source = next((s for s in steps if s.target == r.node), None)
            metric_key = None
            if source and source.action in ('metric_fault', 'metric_profile'):
                mode = source.params.get('mode')
                metric_key = ('data_age_seconds' if mode in ('missing', 'stuck') else
                              'reference_error_pct' if mode == 'drift' else source.params.get('metric'))
            spec = topology.node(r.node).type_spec
            metric = spec.metric(metric_key) if spec and metric_key else None
            labelled.append(replace(r, fault_start_s=source.at if source else 0,
                                    metric=metric_key, meaning=metric.meaning if metric else None))
        roots = tuple(labelled)
        cases.append(BenchmarkCase(
            case_id=f"iot/{family}/{index:03d}", title=f"{family} · {index:03d}", source="generated",
            category="negative" if kind in ("normal", "insufficient_data") else "metric",
            difficulty=difficulty, steps=tuple(steps), roots=tuple(roots),
            expect_alerts=frozenset().union(*(r.alerts for r in roots)),
            expect_incidents=incidents, negative_control=kind in ("normal", "insufficient_data"),
            observation_kind=kind, seed=rng.randrange(1, 2**31), horizon_s=horizon,
            # Do not stop before delayed faults or fresh recovery observations.
            min_duration_s=horizon,
            telemetry_gaps=tuple(gaps),
        ))

    # Healthy cyclic data and short communication gaps: no device or hazard incident.
    for i in range(40):
        node, metric = sensors[i % len(sensors)]
        if i < 20:
            add("normal_daynight", i, "easy", [step(0, "metric_profile", node.id, metric=metric.key, mode="seasonal", period_seconds=300 + i * 11)], kind="normal", incidents=0, horizon=600)
        else:
            # Brief threshold excursions must respect the rule's persistence
            # window. No permanent separation of normal/fault distributions.
            node, metric = measurements[i % len(measurements)]
            limit = metric.critical if metric.critical is not None else metric.warning
            width = max(abs(limit) * 0.02, 0.01)
            add("near_threshold_blip", i, "easy", [
                step(0, "metric_profile", node.id, metric=metric.key, mode="noisy",
                     base_value=limit, amplitude=width, noise_std=width / 3, period_seconds=40 + i),
                step(10, "metric_profile", node.id, metric=metric.key, mode="clear"),
            ], kind="normal", incidents=0, horizon=400)
    for i in range(20):
        node, metric = sensors[i % len(sensors)]
        add("short_measurement_gap", i, "easy", [step(0, "metric_profile", node.id, metric=metric.key, mode="missing"), step(45 + (i % 4) * 10, "metric_profile", node.id, metric=metric.key, mode="clear")], kind="insufficient_data", incidents=0, horizon=400)

    # Measured environmental hazards: sensor and network remain healthy.
    for i in range(45):
        node, metric = measurements[i % len(measurements)]
        # Fault ranges describe a measured hazard here, not a broken instrument.
        alert = "ITSDeviceMetricCritical" if metric.level(sum(metric.sim_fault) / 2) == "critical" else "ITSDeviceMetricWarning"
        if i < 15:
            limit = metric.warning if metric.warning is not None else metric.critical
            width = max(abs(limit) * 0.08, 0.02)
            add("environment_event", i, "medium", [
                step(0, "metric_profile", node.id, metric=metric.key, mode="noisy", base_value=limit,
                     amplitude=width, noise_std=width / 10, period_seconds=160 + i * 7),
            ], [root(node.id, ['ITSDeviceMetricWarning', 'ITSDeviceMetricCritical'])], kind="environment")
        else:
            add("environment_event", i, "medium", [step(10 * (i // len(measurements)), "metric_fault", node.id, metric=metric.key)], [root(node.id, [alert])], kind="environment")
    for i in range(30):
        node, metric = faultable[i % len(faultable)]
        add("device_specific_metric", i, "medium", [step(15 * (i // len(faultable)), "metric_fault", node.id, metric=metric.key)], [root(node.id, ["ITSDeviceMetricCritical"])])
    # Include camera, controller and VMS availability separately from metric faults.
    groups = {kind: [n for n in devices if n.device_type == kind] for kind in ("camera", "traffic_camera", "controller", "vms", "water_level")}
    for i in range(15):
        members = groups[list(groups)[i % len(groups)]]
        node = members[i // len(groups) % len(members)]
        alert = "ITSCameraOffline" if node.family == "ip_camera" else "ITSDeviceOffline"
        add("hardware_unreachable", i, "medium", [step(0, "device_fail", node.id, mode="hardware")], [root(node.id, [alert])])

    sensor_ids_by_site: dict[str, set[str]] = {}
    for node, _ in sensors:
        sensor_ids_by_site.setdefault(node.site_id, set()).add(node.id)
    paired_sensors = [(n, m) for n, m in sensors if len(sensor_ids_by_site[n.site_id]) > 1]
    if len(paired_sensors) < 30:
        raise BenchmarkConfigError('IoT hard-case quota requires independent sensors sharing a site')
    for i in range(30):
        node, metric = paired_sensors[i]
        other, other_metric = rng.choice([(n, m) for n, m in sensors if n.site_id == node.site_id and n.id != node.id])
        # Two independent measurements fail behind healthy shared infrastructure.
        add("held_measurement_timestamp", i, "hard", [step(0, "metric_profile", node.id, metric=metric.key, mode="stuck"), step(180 + (i % 4) * 15, "metric_profile", other.id, metric=other_metric.key, mode="drift", rate_per_second=max(abs(sum(other_metric.sim_normal) / 2), 1) * 0.3 / 400)], [root(node.id, ["ITSDeviceMetricCritical"]), root(other.id, ["ITSDeviceMetricCritical"])])
        cabinet = topology.cabinet_of(node.id)
        add("long_measurement_gap", i, "hard", [step(0, "metric_profile", node.id, metric=metric.key, mode="missing"), step(420, "grid_off", cabinet, ups_remaining_ratio=0.0)], [root(node.id, ["ITSDeviceMetricCritical"]), root(cabinet, ["ITSCabinetPowerFailure"])], kind="insufficient_data")
        # A drift is supported by independent reference error, not just a high measurement.
        rate = max(abs(sum(metric.sim_normal) / 2), 1) * 0.25 / 600
        add("sensor_reference_drift", i, "hard", [step(0, "metric_profile", node.id, metric=metric.key, mode="drift", rate_per_second=rate), step(90, "metric_fault", other.id, metric=other_metric.key)], [root(node.id, ["ITSDeviceMetricCritical"]), root(other.id, ["ITSDeviceMetricCritical"])])
        # Half share a site: a network incident and an independent sensor fault
        # cannot be solved by returning one deepest/most-upstream candidate.
        same_site = i % 2 == 1
        if same_site:
            # The independent sensor stays reachable on another switch branch;
            # disconnecting its own uplink would make the second fault unobservable.
            switches = [n for n in topology.nodes('switch') if n.site_id == node.site_id
                        and n.id not in topology.ancestors(node.id) and topology.children(n.id)]
            if not switches:
                raise BenchmarkConfigError('IoT competing roots require separate switch branches')
            upstream = rng.choice(switches)
            action, upstream_alert = 'switch_fail', 'ITSSwitchDown'
            gap = TelemetryGap(upstream.id, 0, 120 + (i % 3) * 60, 'its_switch_up', 'switch_id')
        else:
            uplinks = [n for n in topology.nodes('uplink') if n.site_id != node.site_id and topology.children(n.id)]
            upstream = rng.choice(uplinks)
            action, upstream_alert = 'uplink_down', 'ITSUplinkDown'
            gap = TelemetryGap(upstream.id, 0, 120 + (i % 3) * 60)
        add("upstream_plus_independent_sensor", i, "hard", [step(0, action, upstream.id), step(20 + (i % 4) * 15, "metric_profile", node.id, metric=metric.key, mode="stuck")], [root(upstream.id, [upstream_alert]), root(node.id, ["ITSDeviceMetricCritical"])], incidents=1 if same_site else 2, gaps=[gap])
        # Partial recovery followed by recurrence must not hide the later failure.
        add("stale_recover_relapse", i, "hard", [step(0, "metric_profile", node.id, metric=metric.key, mode="missing"), step(390, "metric_profile", node.id, metric=metric.key, mode="clear"), step(450, "metric_profile", node.id, metric=metric.key, mode="stuck")], [root(node.id, ["ITSDeviceMetricCritical"])], horizon=1100)

    fingerprints = [intervention_fingerprint(c) for c in cases]
    if len(cases) != 300 or len(set(fingerprints)) != 300:
        raise BenchmarkConfigError("IoT 300-case quota contains duplicated interventions; enlarge topology coverage")
    assert Counter(c.difficulty for c in cases) == {"easy": 60, "medium": 90, "hard": 150}
    return cases
