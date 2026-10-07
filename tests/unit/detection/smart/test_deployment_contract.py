"""Deployment-contract tests for the its-smart-alerting rollout (Task 11).

These tests only parse the actual infra YAML files (``infra/local/compose.yaml``
and ``infra/local/prometheus/prometheus.yml``) with a plain YAML loader --
they never shell out to Docker, start a container, or touch a running
Prometheus/Postgres. The point is to pin down the deployment *contract* so a
future edit cannot silently regress it:

- the ``smart-alerting`` compose profile stays opt-in (never part of a plain
  ``docker compose up``);
- the worker service reuses the existing backend image/Dockerfile and the
  same ``DATABASE_URL`` convention as other backend-image services, rather
  than inventing a new image or duplicating env wiring;
- the worker's config/rule inputs are actually mounted;
- the worker's metrics port (:9107) is never published as a public host
  port -- it is reachable only from inside the compose network, and there
  is no arbitrary monitor-query endpoint;
- Prometheus has a scrape job for the worker, under the exact ``job_name``
  the shipped alert rules filter on;
- Prometheus's TSDB has 28-day retention and a named (not anonymous) volume.

None of this constitutes a live-readiness claim: passing these tests means
the YAML is internally consistent, not that the stack actually runs
end-to-end (that is Task 12's live acceptance harness).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
COMPOSE_PATH = REPO_ROOT / "infra" / "local" / "compose.yaml"
PROMETHEUS_PATH = REPO_ROOT / "infra" / "local" / "prometheus" / "prometheus.yml"

SERVICE_NAME = "its-smart-alert-worker"
EXPECTED_PROFILE = "smart-alerting"
EXPECTED_SCRAPE_JOB = "its-smart-alerting"
EXPECTED_METRICS_PORT = "9107"


def _load_yaml(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert isinstance(data, dict), f"{path} did not parse to a mapping"
    return data


def _compose() -> dict[str, Any]:
    return _load_yaml(COMPOSE_PATH)


def _prometheus() -> dict[str, Any]:
    return _load_yaml(PROMETHEUS_PATH)


def _worker_service() -> dict[str, Any]:
    services = _compose()["services"]
    assert SERVICE_NAME in services, f"{SERVICE_NAME} is missing from compose.yaml services"
    return services[SERVICE_NAME]


def _volume_entries(service: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    """Normalize the (short-syntax) volume strings of a service into (src, dst, mode)."""

    entries: list[tuple[str, str, str | None]] = []
    for raw in service.get("volumes") or []:
        assert isinstance(raw, str), f"expected short-syntax volume string, got {raw!r}"
        parts = raw.split(":")
        if len(parts) == 1:
            entries.append((parts[0], parts[0], None))
        elif len(parts) == 2:
            entries.append((parts[0], parts[1], None))
        else:
            entries.append((parts[0], parts[1], parts[2]))
    return entries


def _env_map(service: dict[str, Any]) -> dict[str, str]:
    env = service.get("environment") or []
    out: dict[str, str] = {}
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}
    for item in env:
        key, _, value = str(item).partition("=")
        out[key] = value
    return out


def _command_text(service: dict[str, Any]) -> str:
    command = service.get("command")
    assert command is not None, "service has no command"
    if isinstance(command, list):
        return " ".join(str(part) for part in command)
    return str(command)


# --- compose: the worker service exists and is opt-in ----------------------


def test_worker_service_exists_in_compose():
    _worker_service()


def test_worker_profile_is_opt_in_and_named_smart_alerting():
    service = _worker_service()
    profiles = service.get("profiles")
    assert profiles, "its-smart-alert-worker must declare a profiles list"
    assert EXPECTED_PROFILE in profiles


def test_worker_not_started_by_default_compose_up():
    """A service with no `profiles` key is what a plain `docker compose up`
    starts. The worker must not be one of those -- it must only start when
    --profile smart-alerting (or COMPOSE_PROFILES) is explicitly passed."""

    services = _compose()["services"]
    default_services = {name for name, cfg in services.items() if not cfg.get("profiles")}
    assert SERVICE_NAME not in default_services


# --- compose: image/command/env conventions ---------------------------------


def test_worker_reuses_existing_backend_image():
    service = _worker_service()
    build = service.get("build") or {}
    assert build.get("dockerfile") == "infra/local/Dockerfile.backend"
    assert build.get("context") == "../.."


def test_worker_command_runs_the_smart_alert_worker_entrypoint():
    text = _command_text(_worker_service())
    assert "python" in text
    assert "aiops_its.apps.smart_alert_worker" in text


def test_worker_uses_existing_database_url_convention():
    env = _env_map(_worker_service())
    assert "DATABASE_URL" in env
    db_url = env["DATABASE_URL"]
    assert db_url.startswith("postgresql+asyncpg://")
    assert "postgres:5432" in db_url
    # Same credentials/convention as other backend-image services in this
    # file (e.g. aiops-its-rca-worker, aiops-its-notification-worker) --
    # not a newly invented set of credentials.
    other_db_services = [
        name
        for name, cfg in _compose()["services"].items()
        if name != SERVICE_NAME and "DATABASE_URL" in _env_map(cfg)
    ]
    assert other_db_services, "expected at least one other service to compare DATABASE_URL against"
    reference_url = _env_map(_compose()["services"][other_db_services[0]])["DATABASE_URL"]
    assert db_url == reference_url


def test_worker_depends_on_healthy_postgres():
    service = _worker_service()
    depends_on = service.get("depends_on") or {}
    assert "postgres" in depends_on
    assert depends_on["postgres"].get("condition") == "service_healthy"


# --- compose: config/rule mounts --------------------------------------------


def test_worker_mounts_config_directory_containing_monitor_file():
    entries = _volume_entries(_worker_service())
    config_mounts = [(src, dst, mode) for src, dst, mode in entries if dst.rstrip("/") == "/app/config"]
    assert config_mounts, "expected a mount covering /app/config (its_smart_monitors.yaml + telemetry_sources.yaml)"
    src, _dst, mode = config_mounts[0]
    assert src.endswith("config")
    assert mode == "ro", "monitor/rule config should be mounted read-only into the worker"


def test_worker_monitors_path_env_points_inside_mounted_config():
    env = _env_map(_worker_service())
    monitors_path = env.get("SMART_ALERT_MONITORS_PATH")
    assert monitors_path == "/app/config/its_smart_monitors.yaml"


def test_worker_telemetry_sources_path_env_points_inside_mounted_config():
    env = _env_map(_worker_service())
    assert env.get("TELEMETRY_SOURCES_PATH") == "/app/config/lab/telemetry_sources.yaml"


def test_its_smart_monitors_config_file_actually_exists_on_disk():
    # Guards against the mount pointing at a file that was never created.
    assert (REPO_ROOT / "config" / "its_smart_monitors.yaml").is_file()


# --- compose: metrics port is internal-only, no query endpoint -------------


def test_worker_does_not_publish_metrics_port_to_host():
    service = _worker_service()
    ports = service.get("ports") or []
    assert not any(EXPECTED_METRICS_PORT in str(p) for p in ports), (
        "the worker's :9107 metrics must stay reachable only from inside the "
        "compose network, not published on the host"
    )


# --- prometheus: rule files mounted into the prometheus container ----------


def test_prometheus_service_mounts_smart_rules_file():
    service = _compose()["services"]["prometheus"]
    entries = _volume_entries(service)
    targets = {dst for _src, dst, _mode in entries}
    assert "/etc/prometheus/its_smart_rules.yml" in targets


def test_prometheus_config_declares_smart_rules_in_rule_files():
    config = _prometheus()
    rule_files = config.get("rule_files") or []
    assert "/etc/prometheus/its_smart_rules.yml" in rule_files


# --- prometheus: scrape job for the worker ----------------------------------


def test_prometheus_has_scrape_job_for_worker():
    config = _prometheus()
    jobs = {job["job_name"]: job for job in config.get("scrape_configs", [])}
    assert EXPECTED_SCRAPE_JOB in jobs, (
        "its_smart_rules.yml's ITSSmartAlertWorkerDown filters on "
        f'up{{job="{EXPECTED_SCRAPE_JOB}"}} -- the scrape job_name must match exactly'
    )
    job = jobs[EXPECTED_SCRAPE_JOB]
    targets: list[str] = []
    for static_config in job.get("static_configs", []):
        targets.extend(static_config.get("targets", []))
    assert any(SERVICE_NAME in t and t.endswith(f":{EXPECTED_METRICS_PORT}") for t in targets), targets


# --- prometheus: retention + named TSDB volume ------------------------------


def test_prometheus_retention_is_28_days():
    service = _compose()["services"]["prometheus"]
    text = _command_text(service)
    assert "--storage.tsdb.retention.time=28d" in text


def test_prometheus_tsdb_uses_named_volume_not_anonymous():
    compose = _compose()
    service = compose["services"]["prometheus"]
    entries = _volume_entries(service)
    data_mounts = [(src, mode) for src, dst, mode in entries if dst.rstrip("/") == "/prometheus"]
    assert data_mounts, "expected a volume mapping targeting /prometheus"
    src, _mode = data_mounts[0]
    # An anonymous volume in compose short syntax would be a bare path with
    # no "name:" source (e.g. "/prometheus" alone, which _volume_entries
    # would report as src == dst). A bind mount would start with "." or "/".
    assert src != "/prometheus"
    assert not src.startswith(".") and not src.startswith("/"), f"expected a named volume source, got {src!r}"
    top_level_volumes = compose.get("volumes") or {}
    assert src in top_level_volumes, f"{src} must be declared under the top-level volumes: section"
