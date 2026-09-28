"""Render AIOpsLab Prometheus Helm values from the checked-in rule files."""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml


def build_values(root: Path) -> dict:
    observation = root / "infra" / "aiopslab" / "observation"
    rules = root / "config" / "prometheus"
    values = yaml.safe_load((observation / "prometheus-values.yaml").read_text(encoding="utf-8"))
    values["serverFiles"] = {
        "recording_rules.yml": yaml.safe_load(
            (rules / "recording_rules" / "aiopslab.yaml").read_text(encoding="utf-8")
        ),
        "alerting_rules.yml": yaml.safe_load(
            (rules / "alert_rules" / "aiopslab.yaml").read_text(encoding="utf-8")
        ),
    }
    alertmanager = yaml.safe_load(
        (root / "infra" / "local" / "alertmanager" / "alertmanager.yml").read_text(encoding="utf-8")
    )
    for receiver in alertmanager["receivers"]:
        for webhook in receiver.get("webhook_configs", []):
            webhook["url"] = "http://host.docker.internal:8000/api/v1/webhooks/alertmanager"
    values["alertmanager"]["config"] = alertmanager
    return values


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    args.output.write_text(yaml.safe_dump(build_values(root), sort_keys=False), encoding="utf-8")
