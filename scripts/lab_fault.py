"""Presenter fallback for the hardware demo: inject or clear a lab fault over MQTT.

    uv run python scripts/lab_fault.py hang CAM-LAB-02
    uv run python scripts/lab_fault.py recover CAM-LAB-02

Publishes ``{"target": ..., "fault": ...}`` to ``lab/<site>/fault`` as the
``lab-demo`` broker user, the only user the ACL lets write ``lab/#`` — the
agent/gateway path can never inject faults. Same effect as the BOOT button on
the ESP32-CAM: RTSP stops while Wi-Fi + MQTT stay up; only a power cycle
(relay) clears ``hang``. ``recover`` is for rehearsals.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import paho.mqtt.publish as publish

FAULTS = {"hang", "recover"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fault", choices=sorted(FAULTS))
    parser.add_argument("target", nargs="?", default="CAM-LAB-02")
    parser.add_argument("--site", default="lab-vdt")
    parser.add_argument("--host", default=os.getenv("MQTT_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MQTT_PORT", "1883")))
    parser.add_argument("--username", default=os.getenv("LAB_DEMO_MQTT_USERNAME", "lab-demo"))
    parser.add_argument("--password", default=os.getenv("LAB_DEMO_MQTT_PASSWORD"))
    args = parser.parse_args(argv)
    if not args.password:
        print("Set LAB_DEMO_MQTT_PASSWORD (or --password) for the lab-demo broker user.", file=sys.stderr)
        return 2

    topic = f"lab/{args.site}/fault"
    payload = json.dumps({"target": args.target, "fault": args.fault})
    publish.single(
        topic,
        payload,
        qos=1,
        hostname=args.host,
        port=args.port,
        auth={"username": args.username, "password": args.password},
        client_id="lab-demo-cli",
    )
    print(f"published {payload} to {topic}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
