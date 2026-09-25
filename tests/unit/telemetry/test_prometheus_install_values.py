from __future__ import annotations

from pathlib import Path

from scripts.render_aiopslab_prometheus_values import build_values


def test_install_values_include_recording_and_alert_rules() -> None:
    root = Path(__file__).resolve().parents[3]
    values = build_values(root)

    assert any(group["name"] == "aiopslab-canonical-hotel-reservation" for group in values["serverFiles"]["recording_rules.yml"]["groups"])
    assert any(group["name"] == "aiopslab-application-alerts" for group in values["serverFiles"]["alerting_rules.yml"]["groups"])


def test_install_values_route_alertmanager_to_local_incident_ingestion() -> None:
    root = Path(__file__).resolve().parents[3]
    values = build_values(root)

    config = values["alertmanager"]["config"]
    receiver = next(item for item in config["receivers"] if item["name"] == config["route"]["receiver"])
    webhook = receiver["webhook_configs"][0]

    assert webhook["url"] == "http://host.docker.internal:8000/api/v1/webhooks/alertmanager"
    assert webhook["send_resolved"] is True
    assert webhook["http_config"]["authorization"]["type"] == "Bearer"
