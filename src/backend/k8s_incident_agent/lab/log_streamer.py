"""Real log stream emitter for AIOpsLab benchmark scenarios.

Streams simulated scenario logs to Loki (via /loki/api/v1/push) and local log sinks,
so that RCA and observability pipelines process genuine log streams rather than static mock fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any, Optional
import uuid
import httpx

from k8s_incident_agent.lab.domain import LabScenario
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.lab.log_streamer")


@dataclass(frozen=True)
class LogStreamReceipt:
    streamed_count: int
    loki_pushed: bool
    file_written: bool
    service: str
    environment: str
    log_type: str
    loki_url: str
    error: Optional[str] = None


class LokiLogStreamer:
    """Streams live log entries into Loki Push API and local log files."""

    def __init__(
        self,
        loki_url: Optional[str] = None,
        local_log_dir: Optional[Path] = None,
    ) -> None:
        self.loki_url = (loki_url or settings.LOKI_URL).rstrip("/")
        if local_log_dir is None:
            # Locate infra/local/logs relative to project root
            repo_root = Path(__file__).resolve().parents[4]
            local_log_dir = repo_root / "infra" / "local" / "logs"
        self.local_log_dir = local_log_dir

    async def stream_scenario_logs(
        self,
        scenario: LabScenario,
        environment: str,
        run_id: str,
    ) -> LogStreamReceipt:
        metadata = scenario.public_metadata
        service = metadata.service
        log_type = scenario.log_type or "application_json"
        now = datetime.now(timezone.utc)
        now_ns = int(now.timestamp() * 1e9)

        raw_events = self._generate_scenario_events(scenario, environment, run_id, now)
        formatted_stream_values = []
        file_lines = []

        for offset_ns, level, msg, error_type in raw_events:
            ts_ns = now_ns - offset_ns
            ts_iso = datetime.fromtimestamp(ts_ns / 1e9, tz=timezone.utc).isoformat()
            line = self._format_line(
                log_type=log_type,
                timestamp=ts_iso,
                level=level,
                message=msg,
                service=service,
                environment=environment,
                error_type=error_type,
                run_id=run_id,
                scenario_id=scenario.scenario_id,
            )
            formatted_stream_values.append([str(ts_ns), line])
            file_lines.append(line)

        # 1. Push directly to Loki HTTP API
        loki_pushed = False
        loki_error = None
        push_url = f"{self.loki_url}/loki/api/v1/push"
        payload = {
            "streams": [
                {
                    "stream": {
                        "service": service,
                        "environment": environment,
                        "log_type": log_type,
                        "benchmark_scenario_id": scenario.scenario_id,
                        "benchmark_suite": scenario.suite_id,
                    },
                    "values": formatted_stream_values,
                }
            ]
        }

        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                res = await client.post(
                    push_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                if res.status_code in (200, 204):
                    loki_pushed = True
                    logger.info(
                        f"Successfully pushed {len(formatted_stream_values)} log lines to Loki for {service} [{scenario.scenario_id}]"
                    )
                else:
                    loki_error = f"Loki push returned status {res.status_code}: {res.text[:200]}"
                    logger.warning(loki_error)
        except Exception as exc:
            loki_error = f"Could not push logs to Loki at {push_url}: {exc}"
            logger.info(loki_error)

        # 2. Append to local log file for file collectors (e.g. Alloy)
        file_written = False
        try:
            if self.local_log_dir.exists():
                log_file = self.local_log_dir / f"{service}.log"
                with open(log_file, "a", encoding="utf-8") as f:
                    for l in file_lines:
                        f.write(l + "\n")
                file_written = True
        except Exception as exc:
            logger.warning(f"Could not append to local log file: {exc}")

        return LogStreamReceipt(
            streamed_count=len(formatted_stream_values),
            loki_pushed=loki_pushed,
            file_written=file_written,
            service=service,
            environment=environment,
            log_type=log_type,
            loki_url=self.loki_url,
            error=loki_error,
        )

    def _generate_scenario_events(
        self,
        scenario: LabScenario,
        environment: str,
        run_id: str,
        now: datetime,
    ) -> list[tuple[int, str, str, str | None]]:
        """Generate a realistic sequence of log events: normal -> warning -> failure."""
        metadata = scenario.public_metadata
        service = metadata.service
        fault_type = metadata.fault_type

        # (offset_nanoseconds_from_now, level, message, error_type)
        events: list[tuple[int, str, str, str | None]] = [
            (
                int(20 * 1e9),
                "INFO",
                f"Service {service} initialized, handling inbound traffic normally",
                None,
            ),
            (
                int(14 * 1e9),
                "INFO",
                f"Processing batch operations for {metadata.application}",
                None,
            ),
            (
                int(8 * 1e9),
                "WARN",
                f"Degradation detected in {service}: latency spike or resource contention [{fault_type}]",
                "PerformanceDegraded",
            ),
        ]

        # Append specific scenario logs
        configured_logs = scenario.fixture_observations.logs
        if configured_logs:
            for idx, obs in enumerate(configured_logs):
                offset_ns = int((5 - idx * 2) * 1e9)
                events.append((
                    max(offset_ns, int(1 * 1e9)),
                    obs.level or "ERROR",
                    obs.message,
                    f"Fault_{fault_type}",
                ))
        else:
            events.append((
                int(2 * 1e9),
                "ERROR",
                f"Fatal operational fault in {service}: {metadata.description}",
                f"Fault_{fault_type}",
            ))

        return events

    def _format_line(
        self,
        log_type: str,
        timestamp: str,
        level: str,
        message: str,
        service: str,
        environment: str,
        error_type: str | None,
        run_id: str,
        scenario_id: str,
    ) -> str:
        if log_type == "application_json":
            payload = {
                "timestamp": timestamp,
                "level": level,
                "message": message,
                "service": service,
                "environment": environment,
                "benchmark_scenario_id": scenario_id,
                "benchmark_run_id": run_id,
            }
            if error_type:
                payload["error_type"] = error_type
            return json.dumps(payload, ensure_ascii=False)

        if log_type == "nginx_access":
            status_code = "500" if level == "ERROR" else ("400" if level == "WARN" else "200")
            return f'127.0.0.1 - - [{timestamp}] "{message}" {status_code} 1024'

        if log_type in ("go_logfmt", "logfmt"):
            err_part = f' error_type="{error_type}"' if error_type else ""
            return f'timestamp="{timestamp}" level={level.lower()} service="{service}" msg="{message}"{err_part}'

        # raw_text / fallback
        return f"{timestamp} [{level}] {service}: {message}"
