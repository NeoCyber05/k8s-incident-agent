import asyncio
from datetime import datetime, timedelta, timezone
import inspect
from typing import Any, Awaitable, Callable, Optional
import uuid
from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.agent.gala.runner import run_gala_graph
from aiops_its.agent.incident.graph import run_incident_graph
from aiops_its.agent.incident.state import IncidentGraphState
from aiops_its.alerts.repository import AlertRepository
from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
)
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.platform_kernel.work_wake import WorkKind, publish_work_wakeup
from aiops_its.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from aiops_its.rca.hypotheses import finalize_hypotheses
from aiops_its.rca.evidence import EvidenceCollector, sanitize_evidence_item
from aiops_its.rca.live_trace import LiveTraceWriter
from aiops_its.rca.providers import LiteLlmProvider, LlmProvider
from aiops_its.llm.routing import resolve_llm_for_purpose
from aiops_its.rca.repository import DEFAULT_CLAIM_LEASE_SECONDS, RcaRepository
from aiops_its.rca.schemas import RcaAnalysisResult
from aiops_its.rca.trace import (
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
    TraceRecorder,
)
from aiops_its.platform_kernel.mongo import commit_unit, rollback_unit

logger = get_logger("aiops_its.rca.service")


def _build_agent_thoughts_and_tools(
    alert: Any,
    bundle: Any,
    analysis_result: Optional[RcaAnalysisResult],
    graph_state: Optional[dict[str, Any]] = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Build the legacy thought/tool projections from bounded operational data."""
    tool_calls: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for item in getattr(bundle, "items", []):
        t_type = getattr(item, "type", "")
        t_id = getattr(item, "query_template_id", "")
        params = getattr(item, "parameters", {})
        service = params.get("service") or getattr(alert, "service", "unknown-service")

        if t_type == "METRIC":
            key = f"metric:{t_id}:{service}"
            if key not in seen_keys:
                seen_keys.add(key)
                tool_calls.append({
                    "tool": "query_prometheus_metric",
                    "args": {
                        "template_id": t_id,
                        "service": service,
                        "environment": params.get("environment") or getattr(alert, "environment", "unknown-env"),
                    },
                    "status": "success",
                    "summary": f"Query Prometheus metric '{t_id}' for service '{service}'. Extracted time-series telemetry.",
                })

        elif t_type == "LOG":
            log_type = params.get("log_type") or "application_json"
            key = f"log:{t_id}:{service}:{log_type}"
            if key not in seen_keys:
                seen_keys.add(key)
                tool_calls.append({
                    "tool": "query_loki_logs",
                    "args": {
                        "template_id": t_id,
                        "service": service,
                        "log_type": log_type,
                    },
                    "status": "success",
                    "summary": f"Query Loki log stream '{t_id}' (profile: {log_type}) for service '{service}'.",
                })

        elif t_type == "TRACE":
            key = f"trace:{params.get('trace_id')}"
            if key not in seen_keys:
                seen_keys.add(key)
                tool_calls.append({
                    "tool": "query_tempo_traces",
                    "args": {"service": service, "trace_id": params.get("trace_id")},
                    "status": "success",
                    "summary": f"Query Tempo for error/slow traces of '{service}'.",
                })

        elif t_type == "RUNBOOK":
            key = f"runbook:{service}"
            if key not in seen_keys:
                seen_keys.add(key)
                tool_calls.append({
                    "tool": "search_runbooks",
                    "args": {"service": service, "query": getattr(alert, "alert_name", "")},
                    "status": "success",
                    "summary": f"Fetch runbook operational guide for '{service}'.",
                })

    for src in getattr(bundle, "unavailable_sources", []):
        tool_calls.append({
            "tool": f"query_{src.lower()}",
            "args": {"service": getattr(alert, "service", "")},
            "status": "unavailable",
            "summary": f"Telemetry source '{src}' is unavailable within incident window.",
        })

    if any(getattr(it, "type", "") == "LOG" for it in getattr(bundle, "items", [])):
        tool_calls.append({
            "tool": "analyze_log_patterns",
            "args": {"service": getattr(alert, "service", "")},
            "status": "success",
            "summary": "Execute LogPatternAnalyzer to detect [NEW_PATTERN] and [SPIKE] anomalies.",
        })

    agent_thoughts: list[str] = []
    if graph_state and graph_state.get("agent_thoughts"):
        agent_thoughts.extend(graph_state["agent_thoughts"])

    if analysis_result and getattr(analysis_result, "reasoning_steps", None):
        agent_thoughts.extend(analysis_result.reasoning_steps)

    if not agent_thoughts:
        metric_count = sum(1 for it in getattr(bundle, "items", []) if getattr(it, "type", "") == "METRIC")
        log_count = sum(1 for it in getattr(bundle, "items", []) if getattr(it, "type", "") == "LOG")
        root_cause_count = len(analysis_result.root_causes) if analysis_result else 0
        action_count = len(analysis_result.suggested_actions) if analysis_result else 0

        agent_thoughts = [
            f"Step 1 (Ingestion): Ingested alert '{getattr(alert, 'alert_name', '')}' on service '{getattr(alert, 'service', '')}' [{getattr(alert, 'environment', '')}], severity: {getattr(alert, 'severity', '')}.",
            f"Step 2 (Planning): Formulated telemetry investigation plan across metrics (Prometheus) and logs (Loki).",
            f"Step 3 (Tool Execution): Executed 'query_prometheus_metric' ({metric_count} metrics) and 'query_loki_logs' ({log_count} log streams).",
            f"Step 4 (Anomaly Detection): Evaluated error rate/latency spikes and correlated incident window log exceptions.",
            f"Step 5 (RCA Synthesis): Isolated {root_cause_count} grounded root cause hypotheses and formulated {action_count} mitigation actions.",
        ]

    return agent_thoughts, tool_calls


def _accepts_trace_sink(collector: Any) -> bool:
    try:
        parameters = inspect.signature(collector.collect).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        parameter.name == "trace_sink"
        or parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )


def _remap_trace_evidence_ids(
    recorder: TraceRecorder,
    evidence_id_mapping: dict[str, str],
) -> None:
    for event in recorder.events:
        event.evidence_ids = [
            evidence_id_mapping.get(evidence_id, evidence_id)
            for evidence_id in event.evidence_ids
        ]


def _domain_evidences(bundle: Any, run_id: str) -> list[EvidenceReference]:
    return [
        EvidenceReference(
            id=item.id,
            run_id=run_id,
            type=item.type,
            query_template_id=item.query_template_id,
            parameters=item.parameters,
            time_range=item.time_range,
            checksum=item.checksum,
            redacted_excerpt=item.redacted_excerpt,
            freshness=item.freshness,
            parsed=getattr(item, "parsed", []),
            metadata=getattr(item, "metadata", {}),
        )
        for item in bundle.items
    ]


from contextlib import asynccontextmanager
from pymongo.asynchronous.database import AsyncDatabase


class RcaService:
    def __init__(
        self,
        session_factory: Any = None,
        evidence_collector: Optional[EvidenceCollector] = None,
        llm_provider: Optional[LlmProvider] = None,
        use_langgraph: Optional[bool] = None,
        graph_runner: Optional[Callable[..., Awaitable[IncidentGraphState]]] = None,
        graph_checkpointer: Optional[Any] = None,
        rca_engine: Optional[str] = None,
        db: Optional[AsyncDatabase] = None,
    ):
        self.db = db
        self.session_factory = session_factory
        self.evidence_collector = evidence_collector or EvidenceCollector()
        self.llm_provider = llm_provider or LiteLlmProvider()
        self._provider_injected = llm_provider is not None
        self.rca_engine = rca_engine or settings.RCA_ENGINE
        self.use_langgraph = settings.RCA_USE_LANGGRAPH if use_langgraph is None else use_langgraph
        self._graph_runner_override = graph_runner
        default_runner = run_gala_graph if self.rca_engine == "gala_plus" else run_incident_graph
        self.graph_runner = graph_runner or default_runner
        self.graph_checkpointer = graph_checkpointer

    @asynccontextmanager
    async def _session_context(self):
        target = self.db if self.db is not None else (
            self.session_factory if isinstance(self.session_factory, AsyncDatabase) else None
        )
        if target is not None:
            yield target
        elif self.session_factory is not None:
            res = self.session_factory()
            if hasattr(res, "__aenter__"):
                async with res as session:
                    yield session
            elif hasattr(res, "__await__"):
                yield await res
            else:
                yield res
        else:
            from aiops_its.platform_kernel.mongo import get_mongo_database
            yield get_mongo_database()

    async def analyze_run(
        self,
        run_id: str,
        claim_token: Optional[str] = None,
    ) -> Optional[RcaRun]:
        """Collect and analyze one run without holding a DB transaction open."""
        # Steps are persisted and pushed to the UI as they happen, not only in the final report.
        live_writer: Optional[LiveTraceWriter] = None
        trace_recorder = TraceRecorder()
        run_provider: LlmProvider = self.llm_provider
        async with self._session_context() as session:
            rca_repo = RcaRepository(session)
            alert_repo = AlertRepository(session)

            run = await rca_repo.get_run_by_id(run_id)
            if not run:
                raise ValueError(f"RcaRun {run_id} not found")

            alert = await alert_repo.get_by_id(run.alert_id)
            if not alert:
                raise ValueError(f"Alert {run.alert_id} not found for RcaRun {run_id}")

            # A completed or terminal run is already fully processed. This is
            # important when an old envelope and the polling worker both see it.
            if run.state in (
                RcaState.COMPLETED,
                RcaState.FAILED,
                RcaState.INSUFFICIENT_DATA,
            ):
                return run

            effective_token = claim_token or run.claim_token
            if run.state == RcaState.QUEUED:
                effective_token = effective_token or uuid.uuid4().hex
                now = datetime.now(timezone.utc)
                run.transition_to(RcaState.COLLECTING_CONTEXT)
                run.claimed_at = now
                run.claim_token = effective_token
                run.lease_expires_at = now + timedelta(seconds=DEFAULT_CLAIM_LEASE_SECONDS)
                run.attempt += 1
                await rca_repo.save_run(run)
                await commit_unit(session)

            if not self._provider_injected:
                resolved = await resolve_llm_for_purpose("rca", db=session)
                run_provider = LiteLlmProvider(resolved=resolved)
                run.llm_execution = resolved.snapshot.model_dump(mode="json")
                if effective_token:
                    saved = await rca_repo.save_execution_fenced(run_id, effective_token, run.llm_execution)
                    if not saved:
                        await rollback_unit(session)
                        return None
                else:
                    await rca_repo.save_run(run)
                await commit_unit(session)

        # A lock scoped to this single run: some session_factory backends used in
        # tests (e.g. a single shared SQLite connection) cannot tolerate the
        # live-trace writer committing while this method's own session is
        # mid-transaction. Sharing this lock keeps that intra-run interleaving
        # safe without serializing unrelated concurrent runs.
        db_lock = asyncio.Lock()
        trace_target = self.db if self.db is not None else self.session_factory
        live_writer = LiveTraceWriter(
            trace_target,
            run_id=run_id,
            alert_id=run.alert_id,
            db_lock=db_lock,
        )
        await live_writer.reset()
        trace_recorder = TraceRecorder(on_record=live_writer.enqueue)
        try:
            return await self._analyze_run_body(
                run_id=run_id,
                effective_token=effective_token,
                alert=alert,
                run_provider=run_provider,
                trace_recorder=trace_recorder,
                db_lock=db_lock,
            )
        finally:
            await live_writer.drain()

    async def _analyze_run_body(
        self,
        *,
        run_id: str,
        effective_token: Optional[str],
        alert: Any,
        run_provider: LlmProvider,
        trace_recorder: TraceRecorder,
        db_lock: "asyncio.Lock",
    ) -> Optional[RcaRun]:
        # Provider calls happen outside the database transaction.
        if _accepts_trace_sink(self.evidence_collector):
            bundle = await self.evidence_collector.collect(
                alert,
                trace_sink=trace_recorder.record,
            )
        else:
            bundle = await self.evidence_collector.collect(alert)
        for item in bundle.items:
            sanitize_evidence_item(item)

        async with db_lock, self._session_context() as session:
            rca_repo = RcaRepository(session)
            persisted_run = await rca_repo.get_run_by_id(run_id)
            if not persisted_run:
                raise ValueError(f"RcaRun {run_id} not found")

            if persisted_run.state in (
                RcaState.COMPLETED,
                RcaState.FAILED,
                RcaState.INSUFFICIENT_DATA,
            ):
                return persisted_run

            if effective_token and persisted_run.claim_token != effective_token:
                logger.warning(
                    f"RcaRun {run_id} claim token stale before analysis "
                    f"(expected {effective_token}, got {persisted_run.claim_token})"
                )
                return None

            domain_evidences = _domain_evidences(bundle, run_id)

            evidence_id_mapping = await rca_repo.save_evidences(domain_evidences)
            persisted_run.evidences = domain_evidences

            if not bundle.items and self.rca_engine != "gala_plus":
                logger.warning(f"No evidence collected for alert {alert.id}, setting INSUFFICIENT_DATA")
                missing_sources = (
                    list(dict.fromkeys(bundle.unavailable_sources))
                    or ["NO_EVIDENCE_FOUND"]
                )
                trace_recorder.record(
                    TraceEventDraft(
                        phase="insufficient_data",
                        kind=TraceEventKind.EXECUTION_RESULT,
                        status=TraceEventStatus.UNAVAILABLE,
                        observation_summary=(
                            "Insufficient telemetry evidence for grounded root-cause analysis. "
                            f"Unavailable sources: {', '.join(missing_sources)}."
                        ),
                    )
                )
                agent_thoughts, tool_calls = _build_agent_thoughts_and_tools(
                    alert=alert,
                    bundle=bundle,
                    analysis_result=None,
                )
                now = datetime.now(timezone.utc)
                report = RcaReport(
                    id=str(uuid.uuid4()),
                    run_id=run_id,
                    summary="Insufficient telemetry evidence for grounded root-cause analysis.",
                    root_causes=[],
                    suggested_actions=[],
                    missing_data=missing_sources,
                    overall_confidence=0.0,
                    agent_thoughts=agent_thoughts,
                    tool_calls=tool_calls,
                    trace_events=list(trace_recorder.events),
                    created_at=now,
                )
                if effective_token:
                    fenced_ok = await rca_repo.complete_run_fenced(
                        run_id=run_id,
                        claim_token=effective_token,
                        state=RcaState.INSUFFICIENT_DATA,
                        now=now,
                        error_code="NO_EVIDENCE_FOUND",
                    )
                    if not fenced_ok:
                        logger.warning(f"RcaRun {run_id} completion fenced out (claim token stale)")
                        await rollback_unit(session)
                        return None
                    await rca_repo.save_report(report)
                    persisted_run.report = report
                    persisted_run.state = RcaState.INSUFFICIENT_DATA
                    persisted_run.claim_token = None
                    persisted_run.claimed_by = None
                    persisted_run.claimed_at = None
                    persisted_run.lease_expires_at = None
                    persisted_run.updated_at = now
                    persisted_run.completed_at = now
                    await commit_unit(session)
                    return persisted_run
                else:
                    await rca_repo.save_report(report)
                    persisted_run.report = report
                    persisted_run.transition_to(RcaState.INSUFFICIENT_DATA, error_code="NO_EVIDENCE_FOUND")
                    await rca_repo.save_run(persisted_run)
                    await commit_unit(session)
                    return persisted_run

            now = datetime.now(timezone.utc)
            if effective_token:
                fenced_ok = await rca_repo.transition_analyzing_fenced(
                    run_id=run_id,
                    claim_token=effective_token,
                    now=now,
                )
                if not fenced_ok:
                    logger.warning(f"RcaRun {run_id} transition to ANALYZING fenced out (claim token stale)")
                    await rollback_unit(session)
                    return None
                persisted_run.state = RcaState.ANALYZING
                persisted_run.updated_at = now
                await commit_unit(session)
            else:
                persisted_run.transition_to(RcaState.ANALYZING)
                await rca_repo.save_run(persisted_run)
                await commit_unit(session)

        # Invoke the LLM with the existing two-attempt validation boundary, or
        # opt into the isolated LangGraph runtime. The graph receives the
        # already-persisted bundle so Prometheus/Loki are not queried twice.
        available_evidence_ids = {item.id for item in bundle.items}
        analysis_result: Optional[RcaAnalysisResult] = None
        last_error: Optional[str] = None
        graph_state: Optional[IncidentGraphState] = None

        uses_graph_engine = self.rca_engine == "gala_plus" or self.use_langgraph
        default_runner = run_gala_graph if self.rca_engine == "gala_plus" else run_incident_graph
        selected_runner = self._graph_runner_override or default_runner

        if uses_graph_engine:
            try:
                graph_state = await selected_runner(
                    alert,
                    self.evidence_collector,
                    run_provider,
                    run_id=run_id,
                    thread_id=run_id,
                    bundle=bundle,
                    checkpointer=self.graph_checkpointer,
                    trace_recorder=trace_recorder,
                )
                graph_status = graph_state.get("status")
                bundle = graph_state.get("bundle") or bundle
                if graph_status == "completed":
                    analysis_result = graph_state.get("analysis_result")
                elif graph_status == "insufficient_data":
                    last_error = graph_state.get("error") or "INSUFFICIENT_DATA"
                else:
                    last_error = (
                        graph_state.get("error")
                        or graph_state.get("validation_error")
                        or f"GRAPH_{str(graph_status or 'FAILED').upper()}"
                    )
                logger.info(
                    f"Graph RCA run {run_id} ({self.rca_engine}) finished with status {graph_status}"
                )
            except Exception as ex:
                logger.warning(f"Graph analysis failed for run {run_id}: {ex}")
                last_error = str(ex)
            trace_recorder.record(
                TraceEventDraft(
                    phase="synthesis",
                    kind=TraceEventKind.PHASE,
                    status=(
                        TraceEventStatus.COMPLETED
                        if analysis_result is not None
                        else TraceEventStatus.FAILED
                    ),
                    observation_summary=(
                        "Graph-backed RCA synthesis completed."
                        if analysis_result is not None
                        else "Graph-backed RCA synthesis failed."
                    ),
                )
            )
        else:
            for attempt in range(2):
                trace_recorder.record(
                    TraceEventDraft(
                        phase="synthesis",
                        kind=TraceEventKind.PHASE,
                        status=TraceEventStatus.RUNNING,
                        observation_summary=f"Started RCA synthesis attempt {attempt + 1}.",
                    )
                )
                try:
                    feedback = f"Error in previous attempt: {last_error}" if last_error else None
                    analysis_result = await run_provider.analyze(alert, bundle, feedback=feedback)

                    invalid_cites = []
                    for cause in analysis_result.root_causes:
                        for cite_id in cause.cited_evidence_ids():
                            if cite_id not in available_evidence_ids:
                                invalid_cites.append(cite_id)

                    if invalid_cites:
                        trace_recorder.record(
                            TraceEventDraft(
                                phase="citation_validation",
                                kind=TraceEventKind.EVIDENCE,
                                status=TraceEventStatus.FAILED,
                                observation_summary="Synthesis cited unknown evidence identifiers.",
                                evidence_ids=list(dict.fromkeys(invalid_cites)),
                            )
                        )
                        raise ValueError(
                            f"Unknown cited evidence IDs: {invalid_cites}. "
                            f"Allowed IDs: {list(available_evidence_ids)}"
                        )

                    trace_recorder.record(
                        TraceEventDraft(
                            phase="synthesis",
                            kind=TraceEventKind.PHASE,
                            status=TraceEventStatus.COMPLETED,
                            observation_summary=f"RCA synthesis attempt {attempt + 1} completed.",
                        )
                    )
                    break
                except Exception as ex:
                    logger.warning(f"LLM analysis attempt {attempt + 1} failed: {ex}")
                    last_error = str(ex)
                    analysis_result = None
                    trace_recorder.record(
                        TraceEventDraft(
                            phase="synthesis",
                            kind=TraceEventKind.PHASE,
                            status=TraceEventStatus.FAILED,
                            observation_summary=f"RCA synthesis attempt {attempt + 1} failed.",
                        )
                    )

        if uses_graph_engine:
            for item in bundle.items:
                sanitize_evidence_item(item)
            async with db_lock, self._session_context() as session:
                graph_evidence_mapping = await RcaRepository(session).save_evidences(
                    _domain_evidences(bundle, run_id)
                )
                await commit_unit(session)
            evidence_id_mapping.update(graph_evidence_mapping)

        if analysis_result is not None:
            cited_ids = list(
                dict.fromkeys(
                    evidence_id
                    for cause in analysis_result.root_causes
                    for evidence_id in cause.evidence_ids
                )
            )
            trace_recorder.record(
                TraceEventDraft(
                    phase="citation_validation",
                    kind=TraceEventKind.EVIDENCE,
                    status=TraceEventStatus.COMPLETED,
                    observation_summary="All root-cause citations reference collected evidence.",
                    evidence_ids=cited_ids,
                )
            )
            trace_recorder.record(
                TraceEventDraft(
                    phase="result",
                    kind=TraceEventKind.EXECUTION_RESULT,
                    status=TraceEventStatus.COMPLETED,
                    observation_summary="Grounded RCA report completed.",
                    evidence_ids=cited_ids,
                )
            )
        else:
            trace_recorder.record(
                TraceEventDraft(
                    phase="result",
                    kind=TraceEventKind.EXECUTION_RESULT,
                    status=TraceEventStatus.FAILED,
                    observation_summary="RCA analysis failed before a grounded result was produced.",
                )
            )

        _remap_trace_evidence_ids(trace_recorder, evidence_id_mapping)

        # Persist the report, terminal state and notification request together.
        async with db_lock, self._session_context() as session:
            rca_repo = RcaRepository(session)
            notif_repo = NotificationRepository(session)
            persisted_run = await rca_repo.get_run_by_id(run_id)
            if not persisted_run:
                raise ValueError(f"RcaRun {run_id} not found")

            if persisted_run.state in (
                RcaState.COMPLETED,
                RcaState.FAILED,
                RcaState.INSUFFICIENT_DATA,
            ):
                return persisted_run

            now = datetime.now(timezone.utc)

            if analysis_result is not None:
                agent_thoughts, tool_calls = _build_agent_thoughts_and_tools(
                    alert=alert,
                    bundle=bundle,
                    analysis_result=analysis_result,
                    graph_state=graph_state if uses_graph_engine else None,
                )
                report = RcaReport(
                    id=str(uuid.uuid4()),
                    run_id=run_id,
                    summary=analysis_result.summary,
                    root_causes=[
                        {
                            **rc.model_dump(),
                            "evidence_ids": [
                                evidence_id_mapping.get(evidence_id, evidence_id)
                                for evidence_id in rc.evidence_ids
                            ],
                            "causal_chain": [
                                {
                                    **link.model_dump(),
                                    "evidence_ids": [
                                        evidence_id_mapping.get(evidence_id, evidence_id)
                                        for evidence_id in link.evidence_ids
                                    ],
                                }
                                for link in rc.causal_chain
                            ],
                        }
                        for rc in analysis_result.root_causes
                    ],
                    suggested_actions=[sa.model_dump() for sa in analysis_result.suggested_actions],
                    missing_data=list(
                        dict.fromkeys(
                            [*analysis_result.missing_data, *bundle.unavailable_sources]
                        )
                    ),
                    overall_confidence=analysis_result.overall_confidence,
                    agent_thoughts=agent_thoughts,
                    tool_calls=tool_calls,
                    trace_events=list(trace_recorder.events),
                    hypotheses=finalize_hypotheses(
                        analysis_result,
                        evidence_id_mapping=evidence_id_mapping,
                        allowed_evidence_ids={item.id for item in bundle.items},
                    ),
                    created_at=now,
                )
                execution = getattr(run_provider, "execution_snapshot", None)
                llm_execution = execution.model_dump(mode="json") if execution is not None else None
                invocation_started = execution is not None and execution.invocation_status != "not_called"
                provider_name = execution.provider if invocation_started else None
                model_name = execution.requested_model if invocation_started else None

                if effective_token:
                    fenced_ok = await rca_repo.complete_run_fenced(
                        run_id=run_id,
                        claim_token=effective_token,
                        state=RcaState.COMPLETED,
                        now=now,
                        provider=provider_name,
                        model=model_name,
                        llm_execution=llm_execution,
                    )
                    if not fenced_ok:
                        logger.warning(f"RcaRun {run_id} completion fenced out (claim token stale)")
                        await rollback_unit(session)
                        return None
                    persisted_run.state = RcaState.COMPLETED
                    persisted_run.claim_token = None
                    persisted_run.claimed_by = None
                    persisted_run.claimed_at = None
                    persisted_run.lease_expires_at = None
                    persisted_run.updated_at = now
                    persisted_run.completed_at = now
                    persisted_run.provider = provider_name
                    persisted_run.model = model_name
                    persisted_run.llm_execution = llm_execution
                else:
                    persisted_run.transition_to(RcaState.COMPLETED)
                    persisted_run.provider = provider_name
                    persisted_run.model = model_name
                    persisted_run.llm_execution = llm_execution
                    await rca_repo.save_run(persisted_run)

                await rca_repo.save_report(report)
                persisted_run.report = report
                # An ITS alert demoted to a downstream symptom while its analysis
                # was running keeps the report but must not page on its own.
                suppress_enrichment = False
                if settings.ITS_MODULE_ENABLED and str(
                    (getattr(alert, "labels", None) or {}).get("domain", "")
                ).lower() == "its":
                    from aiops_its.its.incidents import notifications_suppressed

                    suppress_enrichment = await notifications_suppressed(session, alert.id)
                if not suppress_enrichment:
                    enrich_attempt = NotificationAttempt.create(
                        channel=NotificationChannel.TELEGRAM,
                        alert_id=alert.id,
                        run_id=run_id,
                        phase=NotificationPhase.ENRICHMENT,
                        source_revision=persisted_run.analysis_version,
                        template_version="v1",
                    )
                    existing_enrich = await notif_repo.get_by_dedup_key(enrich_attempt.dedup_key)
                    if existing_enrich is None:
                        await notif_repo.save(enrich_attempt)

                    if settings.ONCALL_ENABLED:
                        oncall_enrich = NotificationAttempt.create(
                            channel=NotificationChannel.ONCALL,
                            alert_id=alert.id,
                            run_id=run_id,
                            phase=NotificationPhase.ENRICHMENT,
                            source_revision=persisted_run.analysis_version,
                            template_version="v1",
                        )
                        existing_oncall = await notif_repo.get_by_dedup_key(oncall_enrich.dedup_key)
                        if existing_oncall is None:
                            await notif_repo.save(oncall_enrich)

                if hasattr(session, "connection"):
                    await publish_work_wakeup(session, WorkKind.NOTIFICATION)

                # Shadow-mode execution for allowlisted targets under legacy engine
                canonical_target = getattr(alert, "target_id", None) or getattr(alert, "service", "")
                if (
                    self.rca_engine == "legacy"
                    and settings.gala_shadow_enabled_for(canonical_target)
                ):
                    try:
                        import copy
                        shadow_bundle = copy.deepcopy(bundle)
                        shadow_state = await asyncio.wait_for(
                            run_gala_graph(
                                alert,
                                self.evidence_collector,
                                run_provider,
                                run_id=run_id,
                                thread_id=f"shadow-{run_id}",
                                bundle=shadow_bundle,
                            ),
                            timeout=float(settings.GALA_WHOLE_RUN_TIMEOUT_SECONDS),
                        )
                        if shadow_state and shadow_state.get("bundle"):
                            async with self._session_context() as shadow_session:
                                await RcaRepository(shadow_session).save_evidences(
                                    _domain_evidences(shadow_state["bundle"], run_id)
                                )
                                await commit_unit(shadow_session)
                    except Exception as shadow_ex:
                        logger.info(f"GALA shadow run failed for {run_id}: {shadow_ex}")

            else:
                agent_thoughts, tool_calls = _build_agent_thoughts_and_tools(
                    alert=alert,
                    bundle=bundle,
                    analysis_result=None,
                    graph_state=graph_state if uses_graph_engine else None,
                )
                terminal_state = (
                    RcaState.INSUFFICIENT_DATA
                    if graph_state and graph_state.get("status") == "insufficient_data"
                    else RcaState.FAILED
                )
                summary_text = (
                    "Insufficient telemetry evidence for grounded root-cause analysis."
                    if terminal_state == RcaState.INSUFFICIENT_DATA
                    else "RCA analysis failed before a grounded result was produced."
                )
                report = RcaReport(
                    id=str(uuid.uuid4()),
                    run_id=run_id,
                    summary=summary_text,
                    root_causes=[],
                    suggested_actions=[],
                    missing_data=list(dict.fromkeys(bundle.unavailable_sources)),
                    overall_confidence=0.0,
                    agent_thoughts=agent_thoughts,
                    tool_calls=tool_calls,
                    trace_events=list(trace_recorder.events),
                    created_at=now,
                )
                err_code = (
                    last_error
                    or ("NO_EVIDENCE_FOUND" if terminal_state == RcaState.INSUFFICIENT_DATA else "LLM_ANALYSIS_FAILED")
                )[:64]
                execution = getattr(run_provider, "execution_snapshot", None)
                llm_execution = execution.model_dump(mode="json") if execution is not None else None
                invocation_started = execution is not None and execution.invocation_status != "not_called"

                if effective_token:
                    fenced_ok = await rca_repo.complete_run_fenced(
                        run_id=run_id,
                        claim_token=effective_token,
                        state=terminal_state,
                        now=now,
                        error_code=err_code,
                        last_error=last_error,
                        provider=execution.provider if invocation_started else None,
                        model=execution.requested_model if invocation_started else None,
                        llm_execution=llm_execution,
                    )
                    if not fenced_ok:
                        logger.warning(f"RcaRun {run_id} completion fenced out (claim token stale)")
                        await rollback_unit(session)
                        return None
                    persisted_run.state = terminal_state
                    persisted_run.claim_token = None
                    persisted_run.claimed_by = None
                    persisted_run.claimed_at = None
                    persisted_run.lease_expires_at = None
                    persisted_run.error_code = err_code
                    persisted_run.last_error = last_error
                    persisted_run.llm_execution = llm_execution
                    if invocation_started:
                        persisted_run.provider = execution.provider
                        persisted_run.model = execution.requested_model
                    persisted_run.updated_at = now
                    persisted_run.completed_at = now
                else:
                    persisted_run.transition_to(
                        terminal_state,
                        error_code=err_code,
                    )
                    persisted_run.last_error = last_error
                    await rca_repo.save_run(persisted_run)

                await rca_repo.save_report(report)
                persisted_run.report = report

            await commit_unit(session)
            return persisted_run
