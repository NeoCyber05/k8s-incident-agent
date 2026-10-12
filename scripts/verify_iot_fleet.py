"""Verify the shared fleet through simulator/exporter/query and save map fixtures.

This is an offline integration probe, not a live deployment or full benchmark.
No MongoDB writes, network services or external fault injection are performed.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "backend"))

from aiops_its.benchmarks.its.iot import generate_iot_cases, intervention_fingerprint
from aiops_its.benchmarks.its.series import SeriesStore, collect_samples
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.fleet import CAMERA_TYPES
from aiops_its.its.health import FieldTrends, score_node
from aiops_its.its.live import query_live_state
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.topology import default_topology_path, load_topology


async def verify(profile: str, output: Path) -> dict:
    started = perf_counter()
    topology = load_topology(default_topology_path(), profile=profile)
    load_seconds = perf_counter() - started
    devices = topology.devices()
    counts = Counter(node.device_type for node in devices)
    expected = {"small": (94, 24), "city": (7000, 5000), "stress": (14000, 10000)}[profile]
    cameras = sum(counts[code] for code in CAMERA_TYPES)
    assert (len(devices), cameras) == expected
    assert all(node.geo is not None for node in devices)
    cases = generate_iot_cases(topology, seed=7)
    assert len(cases) == len({intervention_fingerprint(case) for case in cases}) == 300
    simulator = FieldSimulator(topology, seed=7)
    collector = FieldMetricsCollector(topology, "simulator")
    store = SeriesStore()
    snapshot_at = datetime.now(timezone.utc).timestamp()
    started = perf_counter()
    collector.update(simulator.snapshot(now=snapshot_at))
    exported = collect_samples(collector)
    store.ingest(snapshot_at, exported)
    live = await query_live_state("http://offline.invalid", transport=store.transport())
    scrape_query_seconds = perf_counter() - started
    missing = [node.id for node in devices if live.value(node.id, "its_device_up") is None]
    assert not missing, f"Missing device availability: {missing[:10]}"
    assert all(live.measurement_id(node.id) is not None for node in devices)
    observed_at = datetime.fromtimestamp(snapshot_at, timezone.utc).isoformat()
    state = {}
    trends = FieldTrends({})
    for node in topology.nodes():
        if node.kind == "site":
            continue
        health, reasons = live.health(topology, node.id)
        state[node.id] = {
            "health": health, "reasons": reasons,
            "metrics": live.samples.get(node.id, {}),
            **score_node(topology, live, trends, node.id).as_dict(),
        }
    result = {
        "evidence_scope": "offline simulator/exporter/query integration probe; not live E2E or full benchmark",
        "profile": profile, "devices": len(devices), "cameras": cameras,
        "other_devices": len(devices) - cameras, "sites": len(topology.nodes("site")),
        "types": dict(counts), "cases_generated": len(cases),
        "difficulty": dict(Counter(case.difficulty for case in cases)),
        "exported_series": len(exported), "observed_device_count": len(devices) - len(missing),
        "device_health": dict(Counter(state[node.id]["health"] for node in devices)),
        "load_seconds": round(load_seconds, 3), "scrape_query_seconds": round(scrape_query_seconds, 3),
        "observed_at": observed_at,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / f"{profile}-verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    fixture = {
        "evidence_scope": result["evidence_scope"],
        "topology": {"nodes": [node.as_public_dict() for node in topology.nodes()]},
        "state": {"observed_at": observed_at, "available": True, "nodes": state},
    }
    (output / f"{profile}-map-fixture.json").write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("small", "city", "stress"), default="city")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "benchmark" / "results" / "iot-city-verified")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(verify(args.profile, args.output_dir)), indent=2))


if __name__ == "__main__":
    main()
