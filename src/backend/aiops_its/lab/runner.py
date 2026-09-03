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
    def __init__(self, providers: dict[str, Any] | None = None) -> None:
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

    async def start(
        self,
        session: AsyncSession,
        scenario: LabScenario,
        environment: str | None = None,
    ) -> LabRunReceipt:
        benchmark_run_id = str(uuid.uuid4())
        selected_environment = environment or scenario.public_metadata.environment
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
            message=f"Lab scenario {scenario.scenario_id!r} was accepted for RCA analysis.",
        )
