"""Run the ITS simulator: ``python -m aiops_its.its.simulator``."""

from __future__ import annotations

import argparse
import asyncio
import os

from prometheus_client import start_http_server
import uvicorn

from aiops_its.its.collector.exporter import FieldMetricsCollector, build_registry
from aiops_its.its.collector.sources import SimulatorSource
from aiops_its.its.collector.telemetry_sink import telemetry_sink_from_env
from aiops_its.its.simulator.app import SimulatorRuntime, create_simulator_app
from aiops_its.its.simulator.control import SimulatorControl
from aiops_its.its.simulator.control_store import ControlStore, control_store_path_from_env
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.inventory.sync import InventorySync
from aiops_its.its.simulator.scenarios import (
    ScenarioConfigurationError,
    ScenarioRunner,
    default_scenarios_path,
    load_scenarios,
    validate_against_topology,
)
from aiops_its.its.topology import default_topology_path, load_topology


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="aiops-its ITS field-device simulator")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9106, help="control API port")
    parser.add_argument("--metrics-port", type=int, default=9105, help="Prometheus exporter port")
    parser.add_argument("--topology", default=None, help="topology YAML (default: config/its_topology.yaml)")
    parser.add_argument("--scenarios", default=None, help="scenario catalog (default: config/its_scenarios.yaml)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--time-scale", type=float, default=1.0, help="simulated seconds per real second")
    parser.add_argument("--tick-seconds", type=float, default=1.0)
    parser.add_argument(
        "--inventory-url",
        default=os.getenv("ITS_INVENTORY_URL", ""),
        help="API base URL to follow the editable inventory (empty: topology YAML only)",
    )
    args = parser.parse_args(argv)

    inventory = InventorySync(args.inventory_url) if args.inventory_url else None
    topology = asyncio.run(inventory.fetch()) if inventory is not None else None
    if topology is None:
        topology = load_topology(args.topology or default_topology_path())
    simulator = FieldSimulator(topology, seed=args.seed, time_scale=args.time_scale)
    catalog = load_scenarios(args.scenarios or default_scenarios_path())
    try:
        validate_against_topology(catalog, simulator)
    except ScenarioConfigurationError as exc:
        # The inventory is editable; a scenario on a deleted node fails only when started.
        print(f"warning: {exc}", flush=True)

    source = SimulatorSource(simulator)
    metrics = FieldMetricsCollector(topology, source_name=source.name, telemetry_source="simulator")
    start_http_server(args.metrics_port, addr=args.host, registry=build_registry(metrics))

    runtime = SimulatorRuntime(
        simulator,
        ScenarioRunner(simulator, catalog),
        metrics,
        source=source,
        tick_seconds=args.tick_seconds,
        inventory=inventory,
        telemetry_sink=telemetry_sink_from_env(os.environ),
    )
    control_store = ControlStore(control_store_path_from_env(os.environ))
    control = SimulatorControl(control_store, runtime, topology=topology)
    uvicorn.run(
        create_simulator_app(runtime, control=control), host=args.host, port=args.port, log_level="warning"
    )


if __name__ == "__main__":
    main()
