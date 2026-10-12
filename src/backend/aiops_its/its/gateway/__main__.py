"""Run the field gateway: ``python -m aiops_its.its.gateway``.

Collects ``telemetry_source: real`` sites from MQTT and RTSP/TCP probes,
exposes Prometheus metrics (default :9107) and the simulator-compatible
control API (default :9108).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from prometheus_client import start_http_server
import uvicorn
import yaml

from aiops_its.its.collector.exporter import FieldMetricsCollector, build_registry
from aiops_its.its.collector.telemetry_sink import telemetry_sink_from_env
from aiops_its.its.gateway.app import GatewayRuntime, WorkOrderStore, create_gateway_app
from aiops_its.its.gateway.mqtt_bridge import MqttBridge
from aiops_its.its.gateway.rtsp_probe import RtspProber
from aiops_its.its.gateway.source import RealDeviceSource
from aiops_its.its.inventory.document import merge_documents
from aiops_its.its.inventory.sync import InventorySync
from aiops_its.its.topology import Topology, default_topology_path, parse_topology


def _load_topology(path: str | None, overlays: list[str]) -> Topology:
    with open(path or default_topology_path(), encoding="utf-8") as stream:
        document = yaml.safe_load(stream) or {}
    for overlay in overlays:
        with open(overlay, encoding="utf-8") as stream:
            document = merge_documents(document, yaml.safe_load(stream) or {})
    return parse_topology(document)


def _run(coroutine):
    if sys.platform == "win32":
        # Host fallback (plan §8): aiomqtt needs a selector loop, not Windows' default proactor.
        if sys.version_info >= (3, 12):
            return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(coroutine)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="aiops-its field gateway for real ITS devices")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9108, help="control API port")
    parser.add_argument("--metrics-port", type=int, default=9107, help="Prometheus exporter port")
    parser.add_argument(
        "--inventory-url",
        default=os.getenv("ITS_INVENTORY_URL", ""),
        help="API base URL to follow the editable inventory (empty: topology YAML only)",
    )
    parser.add_argument("--topology", default=None, help="topology YAML when no inventory URL is given")
    parser.add_argument(
        "--overlay", action="append", default=[], help="inventory YAML merged over --topology (e.g. lab-vdt.yaml)"
    )
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    parser.add_argument("--mqtt-host", default=os.getenv("MQTT_HOST", "mosquitto"))
    parser.add_argument("--mqtt-port", type=int, default=int(os.getenv("MQTT_PORT", "1883")))
    parser.add_argument("--ffprobe", default=os.getenv("FFPROBE_PATH", "ffprobe"))
    parser.add_argument(
        "--work-orders",
        default=os.getenv("ITS_FIELD_WORK_ORDERS_PATH", "data/its-field-gateway/work_orders.json"),
    )
    args = parser.parse_args(argv)

    inventory = InventorySync(args.inventory_url) if args.inventory_url else None
    topology = _run(inventory.fetch()) if inventory is not None else None
    if topology is None:
        topology = _load_topology(args.topology, args.overlay)
    if not topology.sites_by_source("real"):
        print("warning: no telemetry_source: real site in the topology yet; waiting for the inventory", flush=True)

    bridge = MqttBridge(
        host=args.mqtt_host,
        port=args.mqtt_port,
        username=os.getenv("MQTT_USERNAME") or None,
        password=os.getenv("MQTT_PASSWORD") or None,
    )
    source = RealDeviceSource(topology, bridge, RtspProber(ffprobe=args.ffprobe))
    metrics = FieldMetricsCollector(topology, source_name=source.name, telemetry_source="real")
    start_http_server(args.metrics_port, addr=args.host, registry=build_registry(metrics))

    runtime = GatewayRuntime(
        source,
        bridge,
        metrics,
        inventory=inventory,
        work_orders=WorkOrderStore(args.work_orders),
        poll_seconds=args.poll_seconds,
        telemetry_sink=telemetry_sink_from_env(os.environ),
    )
    config = uvicorn.Config(create_gateway_app(runtime), host=args.host, port=args.port, log_level="warning")
    _run(uvicorn.Server(config).serve())


if __name__ == "__main__":
    main()
