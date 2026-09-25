"""Start configured lab scenarios through the normal alert ingestion path."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.alerts.service import AlertService
from aiops_its.lab.catalog import LabCatalog
from aiops_its.lab.domain import LabScenario
from aiops_its.lab.application_catalog import (
    ApplicationCatalog,
    load_configured_application_catalog,
)
from aiops_its.lab.models import LabRun
from aiops_its.lab.repository import LabRunRepository
from aiops_its.lab.log_streamer import LokiLogStreamer
from aiops_its.lab.providers import FixtureLabProvider, TelemetryLabProvider
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.log_profiles import default_log_profiles_path


class LabProviderConfigurationError(ValueError):
    """The runner registry cannot execute every supported scenario mode."""


def default_lab_suites_path() -> Path:
    configured = settings.LAB_SUITES_PATH
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    return Path(__file__).resolve().parents[4] / "config" / "lab" / "suites"


def load_configured_lab_catalog() -> LabCatalog:
    return LabCatalog.from_directory(default_lab_suites_path(), default_log_profiles_path())


@dataclass(frozen=True)
class LabRunReceipt:
    run_id: str
    accepted: int
    execution_mode: str
    message: str


class LabRunner:
    def __init__(
        self,
        providers: dict[str, Any] | None = None,
        log_streamer: LokiLogStreamer | None = None,
        application_catalog: ApplicationCatalog | None = None,
    ) -> None:
        if providers is None:
            providers = {
                "fixture": FixtureLabProvider(),
                "telemetry": TelemetryLabProvider(),
            }
        required_modes = {"fixture", "telemetry"}
        missing_modes = required_modes - set(providers)
        if missing_modes:
            raise LabProviderConfigurationError(
                "lab provider registry must include fixture and telemetry adapters; "
                f"missing: {', '.join(sorted(missing_modes))}"
            )
        invalid_modes = sorted(
            mode
            for mode in required_modes
            if not callable(getattr(providers[mode], "build_alertmanager_payload", None))
        )
        if invalid_modes:
            raise LabProviderConfigurationError(
                "lab provider adapters must expose callable build_alertmanager_payload; "
                f"invalid: {', '.join(invalid_modes)}"
            )
        self.providers = dict(providers)
        self.log_streamer = log_streamer or LokiLogStreamer()
        self.application_catalog = application_catalog or load_configured_application_catalog()

    async def start(
        self,
        session: AsyncSession,
        scenario: LabScenario,
        environment: str | None = None,
        manual_investigation: bool = False,
    ) -> LabRunReceipt:
        benchmark_run_id = str(uuid.uuid4())
        selected_environment = environment or scenario.public_metadata.environment

        if scenario.execution_mode == "telemetry":
            if scenario.application_id is None:
                raise LabProviderConfigurationError(
                    f"telemetry scenario {scenario.scenario_id!r} requires application_id"
                )
            application = self.application_catalog.get(scenario.application_id)
            run = LabRun.create(
                suite_id=scenario.suite_id,
                scenario_id=scenario.scenario_id,
                application_id=application.application_id,
                problem_id=scenario.public_metadata.problem_id,
                namespace=application.namespace,
                telemetry_source=application.telemetry_source,
                environment=selected_environment,
                execution_mode="telemetry",
                baseline_timeout_seconds=scenario.baseline_timeout_seconds,
                alert_timeout_seconds=scenario.alert_timeout_seconds,
                recovery_timeout_seconds=scenario.recovery_timeout_seconds,
                manual_investigation=manual_investigation,
            )
            await LabRunRepository(session).create(run)
            return LabRunReceipt(
                run_id=run.id,
                accepted=1,
                execution_mode="telemetry",
                message=f"Lab scenario {scenario.scenario_id!r} was queued for real telemetry execution.",
            )

        # Stream scenario logs to Loki and local log sink in real-time
        stream_receipt = await self.log_streamer.stream_scenario_logs(
            scenario,
            selected_environment,
            benchmark_run_id,
        )

        provider = self.providers[scenario.execution_mode]
        payload = provider.build_alertmanager_payload(
            scenario,
            benchmark_run_id,
            selected_environment,
        )
        result = await AlertService(session).ingest_alertmanager_payload(payload)
        return LabRunReceipt(
            run_id=benchmark_run_id,
            accepted=result.accepted,
            execution_mode=scenario.execution_mode,
            message=(
                f"Lab scenario {scenario.scenario_id!r} was accepted for RCA analysis. "
                f"Streamed {stream_receipt.streamed_count} log entries to Loki."
            ),
        )
