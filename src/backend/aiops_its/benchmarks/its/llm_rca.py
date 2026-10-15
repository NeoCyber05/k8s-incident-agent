"""Offline LLM RCA: the production incident graph over simulated telemetry."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from aiops_its.agent.incident.graph import run_incident_graph
from aiops_its.agent.tools import SearchRunbooksTool, ToolRegistry
from aiops_its.agent.tools.its.field_state import LocateItsUpstreamFailureTool
from aiops_its.alerts.domain import AlertRecord
from aiops_its.benchmarks.its.models import FiredAlert, LlmUsage
from aiops_its.benchmarks.its.series import SeriesStore
from aiops_its.benchmarks.its.systems import nodes_mentioned
from aiops_its.its.evidence import ItsTopologyEvidenceProvider
from aiops_its.its.topology import Topology
from aiops_its.platform_kernel.config import settings
from aiops_its.rca.evidence import EvidenceCollector
from aiops_its.rca.providers import LiteLlmProvider, LlmProvider, UsageCallback
from aiops_its.rca.schemas import RcaAnalysisResult

BENCH_PROMETHEUS_URL = "http://its-benchmark.invalid"
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)

ProviderFactory = Callable[[UsageCallback], LlmProvider]


class LlmRcaError(RuntimeError):
    """The incident graph produced no analysis (provider or gateway failure)."""


class _NoTelemetry:
    """Generic Prometheus/Loki evidence is out of scope offline; ITS evidence comes from the store."""

    async def query(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []


def ranked_texts(result: RcaAnalysisResult) -> list[str]:
    texts: list[str] = []
    for cause in sorted(result.root_causes, key=lambda item: item.rank):
        texts.append(cause.title)
    return texts


class LlmRca:
    def __init__(self, model: str | None = None, *, provider_factory: ProviderFactory | None = None) -> None:
        self.model = model or settings.LLM_MODEL
        import os
        api_key = os.getenv("OPENROUTER_API_KEY") if (self.model and "openrouter" in self.model) else None
        base_url = "https://openrouter.ai/api/v1" if (self.model and "openrouter" in self.model) else None
        self._factory = provider_factory or (
            lambda on_usage: LiteLlmProvider(
                model=self.model,
                api_key=api_key,
                base_url=base_url,
                on_usage=on_usage,
            )
        )
        # The evidence collector only adds ITS topology evidence when the module is on.
        settings.ITS_MODULE_ENABLED = True

    def _record(self, alert: FiredAlert) -> AlertRecord:
        labels = {str(key): str(value) for key, value in alert.labels.items()}
        return AlertRecord.raise_alert(
            alert.alert_id,
            alert.name,
            labels.get("service") or alert.node_id or "its-field",
            "benchmark",
            labels.get("severity", "critical"),
            EPOCH + timedelta(seconds=alert.active_at),
            labels=labels,
        )

    async def analyse(
        self, alert: FiredAlert, store: SeriesStore, topology: Topology
    ) -> tuple[tuple[str, ...], LlmUsage]:
        usage = LlmUsage(model=self.model)

        def on_usage(model: str, input_tokens: int, output_tokens: int, seconds: float) -> None:
            usage.add(LlmUsage(model, input_tokens, output_tokens, seconds, 1))
            usage.model = model

        transport = store.transport()
        collector = EvidenceCollector(
            prom_client=_NoTelemetry(),
            loki_client=_NoTelemetry(),
            its_evidence_provider=ItsTopologyEvidenceProvider(
                topology, prometheus_url=BENCH_PROMETHEUS_URL, transport=transport
            ),
        )
        registry = ToolRegistry(
            [
                LocateItsUpstreamFailureTool(topology=topology, prometheus_url=BENCH_PROMETHEUS_URL, transport=transport),
                SearchRunbooksTool(),
            ]
        )
        started = time.perf_counter()
        state = await run_incident_graph(
            self._record(alert), collector, self._factory(on_usage), tool_registry=registry, run_id=f"bench-{alert.alert_id}"
        )
        result = state.get("analysis_result")
        if result is None:
            raise LlmRcaError(str(state.get("error") or state.get("status") or "no analysis"))
        usage.latency_s = time.perf_counter() - started  # end-to-end RCA latency, not just model time
        return nodes_mentioned(ranked_texts(result), topology, alert.site), usage
