"""Live driver: the running stack (simulator -> Prometheus -> Alertmanager -> backend -> LLM RCA -> action).

aiops-its is measured end to end through its own API; the two reference
systems are replayed on the alert stream captured from Alertmanager during
the same run, so all three see identical input.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
import json
import re
import time
from typing import Any

import httpx
from prometheus_client.parser import text_string_to_metric_families

from aiops_its.benchmarks.its.models import (
    AIOPS,
    BenchmarkCase,
    FiredAlert,
    LlmUsage,
    RemediationOutcome,
    RunResult,
    SystemVerdict,
)
from aiops_its.benchmarks.its.systems import nodes_mentioned, reference_systems
from aiops_its.its.topology import Topology

ACTION_TOOLS = {
    "reset_poe_port": "its_reset_poe_port",
    "reboot_device": "its_reboot_device",
    "work_order": "its_create_field_work_order",
}
TERMINAL_ACTION_STATES = frozenset(
    {"succeeded", "failed", "inconclusive", "rejected", "expired", "cancelled", "policy_denied"}
)
TERMINAL_RCA_STATES = frozenset({"COMPLETED", "FAILED", "INSUFFICIENT_DATA"})
STALE_ALERT_GRACE_S = 5.0
APPROVAL_REASON = "ITS benchmark: hành động khớp kịch bản kiểm thử"

_FRACTION_RE = re.compile(r"\.(\d+)")


class PreconditionError(RuntimeError):
    """A required service is down; abort before producing any report (exit code 2)."""


class InvalidRun(RuntimeError):
    """Infrastructure failure inside one run (timeout, 5xx); reported, excluded from denominators."""


class SkipCase(RuntimeError):
    """The operator chose to skip a case."""


def parse_time(text: Any) -> float | None:
    """RFC 3339 with 'Z' and up to nanosecond fractions (Alertmanager) -> epoch seconds."""
    if not text:
        return None
    value = str(text).replace("Z", "+00:00")
    value = _FRACTION_RE.sub(lambda match: "." + (match.group(1) + "000000")[:6], value, count=1)
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


@dataclass(frozen=True)
class LiveSettings:
    backend_url: str = "http://localhost:8000"
    simulator_url: str = "http://localhost:9106"
    alertmanager_url: str = "http://localhost:9093"
    rca_metrics_url: str | None = "http://localhost:9101/metrics"
    gateway_url: str = "http://localhost:9108"
    simulator_token: str = ""
    actions_token: str = ""
    timeout_s: float = 180.0
    poll_s: float = 2.0
    settle_s: float = 90.0
    rca_timeout_s: float = 240.0
    verify_timeout_s: float = 180.0
    reset_timeout_s: float = 600.0


class AlertCapture:
    """First-seen ITS alerts from Alertmanager polls, times relative to injection."""

    def __init__(self, topology: Topology, t0: float) -> None:
        self.topology = topology
        self.t0 = t0
        self._alerts: dict[str, FiredAlert] = {}
        self._active: set[str] = set()

    def observe(self, payload: Sequence[dict[str, Any]], now: float) -> None:
        seen: set[str] = set()
        for item in payload:
            labels = {str(key): str(value) for key, value in (item.get("labels") or {}).items()}
            name = labels.get("alertname", "")
            if not (name.startswith("ITS") or labels.get("domain") == "its"):
                continue
            started = parse_time(item.get("startsAt")) or now
            if started < self.t0 - STALE_ALERT_GRACE_S:
                continue  # left over from the previous case
            key = str(item.get("fingerprint") or f"{name}:{sorted(labels.items())}")
            seen.add(key)
            if key not in self._alerts:
                node = self.topology.node_for_labels(labels)
                offset = started - self.t0
                self._alerts[key] = FiredAlert(
                    alert_id=key,
                    name=name,
                    labels=labels,
                    node_id=node.id if node is not None else None,
                    site=labels.get("site") or (node.site_id if node is not None else None),
                    active_at=offset,
                    fired_at=offset,
                )
        for key in self._active - seen:
            alert = self._alerts[key]
            if alert.resolved_at is None:
                self._alerts[key] = replace(alert, resolved_at=now - self.t0)
        self._active = seen

    def alerts(self) -> list[FiredAlert]:
        return list(self._alerts.values())


class LiveDriver:
    mode = "live"
    accepted_sources: frozenset[str] = frozenset({"named"})

    def __init__(
        self,
        settings: LiveSettings,
        topology: Topology,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        log: Callable[..., None] = print,
        progress: Callable[[RunResult], None] | None = None,
    ) -> None:
        self.settings = settings
        self.topology = topology
        self.client = client or httpx.AsyncClient(timeout=30.0)
        self.clock = clock
        self.sleep = sleep
        self.log = log
        self.progress = progress

    # -- http helpers --------------------------------------------------------

    async def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        response = await self.client.request(method, url, **kwargs)
        response.raise_for_status()
        return response.json() if response.content else {}

    def _simulator_headers(self) -> dict[str, str]:
        token = self.settings.simulator_token
        return {"X-Simulator-Token": token} if token else {}

    def _operator_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.settings.actions_token}"}

    async def _incidents(self, status: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": 100}
        if status:
            params["status"] = status
        body = await self._json("GET", f"{self.settings.backend_url}/api/v1/its/incidents", params=params)
        return list(body.get("incidents") or [])

    # -- preconditions -------------------------------------------------------

    def health_checks(self) -> list[tuple[str, str]]:
        s = self.settings
        return [
            ("simulator", f"{s.simulator_url}/healthz"),
            ("backend", f"{s.backend_url}/health/live"),
            ("alertmanager", f"{s.alertmanager_url}/-/healthy"),
        ]

    async def check_preconditions(self) -> None:
        for name, url in self.health_checks():
            try:
                response = await self.client.get(url)
            except httpx.HTTPError as exc:
                raise PreconditionError(f"{name} unreachable at {url}: {exc}") from exc
            if response.status_code >= 400:
                raise PreconditionError(f"{name} unhealthy at {url}: HTTP {response.status_code}")

    # -- run loop ------------------------------------------------------------

    async def run(self, cases: Sequence[BenchmarkCase], repeats: int = 1) -> list[RunResult]:
        await self.check_preconditions()
        results: list[RunResult] = []
        for repeat in range(repeats):
            for case in cases:
                result = await self._run_guarded(case, repeat)
                results.append(result)
                if self.progress is not None:
                    self.progress(result)
        return results

    async def _run_guarded(self, case: BenchmarkCase, repeat: int) -> RunResult:
        if case.source not in self.accepted_sources:
            allowed = "/".join(sorted(self.accepted_sources))
            return RunResult(case, self.mode, repeat, status="skipped", reason=f"{self.mode} mode runs {allowed} cases only")
        try:
            return await self.run_case(case, repeat)
        except SkipCase as exc:
            return RunResult(case, self.mode, repeat, status="skipped", reason=str(exc))
        except (InvalidRun, httpx.HTTPError) as exc:
            return RunResult(case, self.mode, repeat, status="invalid", reason=(str(exc) or type(exc).__name__)[:300])

    def case_sites(self, case: BenchmarkCase) -> set[str]:
        sites = {root.site for root in case.roots}
        sites |= {self.topology.site_of(step.target) for step in case.steps if step.target and step.target in self.topology}
        return sites

    async def run_case(self, case: BenchmarkCase, repeat: int) -> RunResult:
        sites = self.case_sites(case)
        await self.prepare(case, sites)
        before = await self._llm_counters()
        known = {item["incident_id"] for item in await self._incidents()}
        try:
            t0 = await self.inject(case)
            capture = AlertCapture(self.topology, t0)
            incidents = await self._await_incidents(case, sites, known, capture, t0)
            incidents, rca_done = await self._await_rca(incidents, capture)
            result = RunResult(case=case, mode=self.mode, repeat=repeat, fault_at=0.0)
            if case.remediation is not None:
                result.remediation = await self._remediate(case, t0)
            await self._capture(capture)
            result.alerts = capture.alerts()
            for system in reference_systems(self.topology):
                result.verdicts[system.name] = system.evaluate(result.alerts)
            result.verdicts[AIOPS] = self._aiops_verdict(incidents, t0)
            result.llm = self._usage(before, await self._llm_counters(), incidents, rca_done)
            return result
        finally:
            await self.restore(case)

    # -- hooks overridden by the hardware driver ------------------------------

    async def prepare(self, case: BenchmarkCase, sites: set[str]) -> None:
        await self._json("POST", f"{self.settings.simulator_url}/recover", headers=self._simulator_headers())
        await self._wait_quiet(sites)

    async def inject(self, case: BenchmarkCase) -> float:
        t0 = self.clock()
        await self._json(
            "POST",
            f"{self.settings.simulator_url}/scenarios/{case.scenario_name}/start",
            headers=self._simulator_headers(),
        )
        return t0

    async def restore(self, case: BenchmarkCase) -> None:
        try:
            await self._json("POST", f"{self.settings.simulator_url}/recover", headers=self._simulator_headers())
        except httpx.HTTPError as exc:
            self.log(f"cảnh báo: không khôi phục được simulator: {exc}")

    # -- waits ---------------------------------------------------------------

    async def _wait_quiet(self, sites: set[str]) -> None:
        if not sites:
            return
        deadline = self.clock() + self.settings.reset_timeout_s
        while True:
            active = [i for i in await self._incidents("ACTIVE") if set(i.get("sites") or []) & sites]
            if not active:
                return
            if self.clock() >= deadline:
                raise InvalidRun(f"incident {active[0]['incident_id']} from a previous case is still active")
            await self.sleep(self.settings.poll_s)

    async def _capture(self, capture: AlertCapture) -> None:
        payload = await self._json("GET", f"{self.settings.alertmanager_url}/api/v2/alerts")
        capture.observe(payload or [], self.clock())

    async def _await_incidents(
        self, case: BenchmarkCase, sites: set[str], known: set[str], capture: AlertCapture, t0: float
    ) -> list[dict[str, Any]]:
        root_sites = {root.site for root in case.roots}
        deadline = t0 + self.settings.timeout_s
        while True:
            await self._capture(capture)
            new = [
                incident
                for incident in await self._incidents()
                if incident["incident_id"] not in known and (not sites or set(incident.get("sites") or []) & sites)
            ]
            covered = {site for incident in new for site in incident.get("sites") or []}
            now = self.clock()
            if root_sites and root_sites <= covered:
                return new
            if not root_sites and now >= t0 + self.settings.settle_s:
                return new
            if now >= deadline:
                if new:
                    return new
                raise InvalidRun(f"no incident within {self.settings.timeout_s:.0f}s (MTTD timeout)")
            await self.sleep(self.settings.poll_s)

    async def _await_rca(
        self, incidents: list[dict[str, Any]], capture: AlertCapture
    ) -> tuple[list[dict[str, Any]], float | None]:
        ids = {incident["incident_id"] for incident in incidents}
        if not ids:
            return incidents, None
        deadline = self.clock() + self.settings.rca_timeout_s
        while True:
            fresh = [incident for incident in await self._incidents() if incident["incident_id"] in ids] or incidents
            analyses = [root.get("analysis") for incident in fresh for root in incident.get("root_alerts") or []]
            if not analyses or all(item and item.get("state") in TERMINAL_RCA_STATES for item in analyses):
                return fresh, self.clock()
            if self.clock() >= deadline:
                return fresh, None
            await self._capture(capture)
            await self.sleep(self.settings.poll_s)

    # -- verdicts ------------------------------------------------------------

    def _aiops_verdict(self, incidents: list[dict[str, Any]], t0: float) -> SystemVerdict:
        ranking: dict[str, tuple[str, ...]] = {}
        notified: list[str] = []
        roots = symptoms = 0
        for incident in incidents:
            symptoms += int(incident.get("symptom_count") or 0)
            for root in incident.get("root_alerts") or []:
                roots += 1
                node = root.get("node_id")
                if not node or node not in self.topology:
                    continue
                if node not in notified:
                    notified.append(node)
                site = self.topology.site_of(node)
                analysis = root.get("analysis") or {}
                texts = [
                    str(analysis.get("top_cause") or ""),
                    *(f"{link.get('from_node', '')} {link.get('to_node', '')}" for link in analysis.get("causal_chain") or []),
                    str(analysis.get("summary") or ""),
                ]
                merged = list(ranking.get(site, ()))
                for item in (*nodes_mentioned(texts, self.topology, site), node):
                    if item not in merged:
                        merged.append(item)
                ranking[site] = tuple(merged)
        opened = [parse_time(incident.get("opened_at")) for incident in incidents]
        offsets = [value - t0 for value in opened if value is not None]
        return SystemVerdict(
            system=AIOPS,
            notifications=roots,
            notified_nodes=tuple(notified),
            incidents=len(incidents),
            symptoms=symptoms,
            ranking=ranking,
            detected_at=min(offsets) if offsets else None,
        )

    # -- LLM usage from the RCA worker's /metrics ------------------------------

    async def _llm_counters(self) -> dict[str, Any] | None:
        url = self.settings.rca_metrics_url
        if not url:
            return None
        try:
            response = await self.client.get(url)
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        totals: dict[str, Any] = {"input": 0.0, "output": 0.0, "seconds": 0.0, "calls": 0.0, "model": None}
        for family in text_string_to_metric_families(response.text):
            for sample in family.samples:
                if sample.name == "aiops_llm_tokens_total" and sample.labels.get("direction") in ("input", "output"):
                    totals[sample.labels["direction"]] += sample.value
                    totals["model"] = sample.labels.get("model")
                elif sample.name == "aiops_llm_request_seconds_sum":
                    totals["seconds"] += sample.value
                elif sample.name == "aiops_llm_request_seconds_count":
                    totals["calls"] += sample.value
        return totals

    def _usage(
        self,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        incidents: list[dict[str, Any]],
        rca_done: float | None,
    ) -> LlmUsage | None:
        if before is None or after is None or after["calls"] - before["calls"] <= 0:
            return None
        opened = [value for value in (parse_time(i.get("opened_at")) for i in incidents) if value is not None]
        latency = rca_done - min(opened) if rca_done is not None and opened else after["seconds"] - before["seconds"]
        return LlmUsage(
            model=str(after["model"] or "unknown"),
            input_tokens=int(after["input"] - before["input"]),
            output_tokens=int(after["output"] - before["output"]),
            latency_s=max(0.0, latency),
            calls=int(after["calls"] - before["calls"]),
        )

    # -- remediation through the chat agent ----------------------------------

    async def _ask(self, session_id: str, message: str) -> list[dict[str, Any]]:
        proposals: list[dict[str, Any]] = []
        url = f"{self.settings.backend_url}/api/v1/chat/sessions/{session_id}/runs/stream"
        async with self.client.stream("POST", url, json={"message": message}, timeout=self.settings.rca_timeout_s) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    envelope = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if envelope.get("type") == "action_proposed":
                    proposals.append(envelope.get("payload") or {})
        return proposals

    async def _remediate(self, case: BenchmarkCase, t0: float) -> RemediationOutcome:
        expected = case.remediation
        outcome = RemediationOutcome(action=expected.action, target=expected.target, proposed=False)
        base = self.settings.backend_url
        session = await self._json("POST", f"{base}/api/v1/chat/sessions", json={"scope": {"type": "SYSTEM"}})
        proposals = await self._ask(str(session["id"]), f"Tại sao {expected.target} chết?")
        outcome.evidence.append("proposed=" + (",".join(str(p.get("name")) for p in proposals) or "none"))
        wanted = ACTION_TOOLS[expected.action]
        proposal = next((p for p in proposals if p.get("name") == wanted and p.get("action_id")), None)
        if proposal is None:
            return outcome
        action_url = f"{base}/api/v1/actions/{proposal['action_id']}"
        action = await self._json("GET", action_url, headers=self._operator_headers())
        arguments = action.get("arguments") or {}
        if expected.target not in (arguments.get("device_id"), arguments.get("node_id")):
            outcome.evidence.append(f"action targets {arguments}, not {expected.target}; left unapproved")
            return outcome
        outcome.proposed = True
        decision = {"fingerprint": action["fingerprint"], "reason": APPROVAL_REASON}
        if not expected.approve:
            await self._json("POST", f"{action_url}/reject", json=decision, headers=self._operator_headers())
            return outcome
        await self._json("POST", f"{action_url}/approve", json=decision, headers=self._operator_headers())
        outcome.approved_at = self.clock() - t0
        deadline = self.clock() + self.settings.verify_timeout_s
        while True:
            state = (await self._json("GET", action_url, headers=self._operator_headers())).get("state")
            if state in TERMINAL_ACTION_STATES:
                break
            if self.clock() >= deadline:
                outcome.evidence.append(f"verification timeout in state {state}")
                return outcome
            await self.sleep(self.settings.poll_s)
        outcome.verified_at = self.clock() - t0
        outcome.evidence.append(f"action state={state}")
        if state in ("succeeded", "failed"):
            outcome.recovered = state == "succeeded"
            outcome.verdict_correct = outcome.recovered == expected.expect_recovered
        return outcome
