"""SLO overview API: availability and latency objectives per application."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict

from k8s_incident_agent.lab.application_catalog import LabApplication, load_configured_application_catalog
from k8s_incident_agent.slo.evaluator import ApplicationSlo, evaluate_application, unavailable
from k8s_incident_agent.telemetry.prometheus import PrometheusClientFactory

slo_router = APIRouter(prefix="/api/v1/slo", tags=["slo"])


class SloOverview(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    evaluated_at: datetime
    items: list[ApplicationSlo]


async def _evaluate(app: LabApplication, factory: Any, now: float) -> ApplicationSlo:
    try:
        client = factory.client(app.telemetry_source)
    except KeyError:
        return unavailable(app, "Chưa cấu hình nguồn telemetry của ứng dụng.")
    except Exception:
        return unavailable(app, "Không khởi tạo được nguồn telemetry của ứng dụng.")
    try:
        return await evaluate_application(app, client, now)
    except Exception:
        # Provider errors are isolated per application, and exception text may
        # contain credentials or endpoints which must not enter API responses.
        return unavailable(app, "Không truy vấn được dữ liệu Prometheus.")


@slo_router.get("", response_model=SloOverview)
async def get_slo_overview(request: Request) -> SloOverview:
    catalog = getattr(request.app.state, "application_catalog", None)
    if catalog is None:
        catalog = load_configured_application_catalog()
    factory = getattr(request.app.state, "slo_client_factory", None)
    if factory is None:
        factory = PrometheusClientFactory(catalog.telemetry_sources)
    now = time.time()
    applications = [app for app in catalog.list_applications() if app.enabled]
    items = await asyncio.gather(*(_evaluate(app, factory, now) for app in applications))
    return SloOverview(evaluated_at=datetime.fromtimestamp(now, timezone.utc), items=list(items))
