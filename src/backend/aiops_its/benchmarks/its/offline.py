"""Offline driver: production simulator, exporter and rule mirror in simulated time."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Protocol

from aiops_its.actions.executors.base import ExecutorResult
from aiops_its.agent.tools.its.field_state import LocateItsUpstreamFailureTool
from aiops_its.benchmarks.its.catalog import BenchmarkConfig, lab_twin_topology
from aiops_its.benchmarks.its.models import (
    AIOPS,
    AIOPS_LLM,
    BenchmarkCase,
    FiredAlert,
    LlmUsage,
    RemediationOutcome,
    RunResult,
)
from aiops_its.benchmarks.its.rules import AlertRuleEvaluator, RuleSpec, load_rule_specs
from aiops_its.benchmarks.its.series import SeriesStore, collect_samples
from aiops_its.benchmarks.its.systems import AiopsTopologySystem, CorrelationSystem, build_systems
from aiops_its.its.collector.exporter import FieldMetricsCollector
from aiops_its.its.inhibition import InhibitionRule, default_inhibition_rules_path, load_inhibition_rules
from aiops_its.its.live import LiveFieldState, query_live_state
from aiops_its.its.simulator.engine import FieldSimulator, SimulatorError
from aiops_its.its.simulator.scenarios import Scenario, ScenarioRunner
from aiops_its.its.topology import Topology, default_topology_path, load_topology
from aiops_its.its.verification import ItsRecoveryVerifier

BENCH_PROMETHEUS_URL = "http://its-benchmark.invalid"
REPEAT_SEED_STRIDE = 7919
RCA_DELAY_S = 30.0  # production RCA starts after alert grouping; the LLM sees the state at that moment
PROPOSAL_ACTIONS = {
    "its_reset_poe_port": "reset_poe_port",
    "its_reboot_device": "reboot_device",
    "its_create_field_work_order": "work_order",
}
SIMULATED_ACTIONS = frozenset({"reset_poe_port", "reboot_device"})


class InvalidRun(RuntimeError):
    """Infrastructure failure; the run is reported but excluded from metric denominators."""


class RcaAnalyser(Protocol):
    async def analyse(self, alert: FiredAlert, store: SeriesStore, topology: Topology) -> tuple[tuple[str, ...], LlmUsage]: ...


class SimRun:
    """One case in flight; simulator, exporter, store and evaluator share simulated time."""

    def __init__(
        self,
        case: BenchmarkCase,
        topology: Topology,
        specs: dict[str, RuleSpec],
        *,
        step_seconds: float,
        warmup_seconds: float,
        seed: int,
    ) -> None:
        self.case = case
        self.topology = topology
        self.step_seconds = step_seconds
        self.simulator = FieldSimulator(topology, seed=seed)
        scenario = Scenario(name=case.case_id, title=case.title, steps=case.steps, seed=seed)
        self.runner = ScenarioRunner(self.simulator, {case.case_id: scenario})
        self.collector = FieldMetricsCollector(topology, "simulator")
        self.store = SeriesStore()
        self.evaluator = AlertRuleEvaluator(specs, topology)
        self.fault_at = warmup_seconds
        self.last_step_at = warmup_seconds + max((step.at for step in case.steps), default=0.0)
        self.started = False
        self._scrape()

    @property
    def now(self) -> float:
        return self.simulator.sim_seconds

    def _scrape(self) -> None:
        if not self.simulator.state.collector_stalled:
            self.collector.update(self.simulator.snapshot(now=self.now))
        samples = collect_samples(self.collector)
        # Withhold source measurements, never stamp cached healthy values as fresh.
        for gap in self.case.telemetry_gaps:
            if self.fault_at + gap.at <= self.now < self.fault_at + gap.at + gap.duration_s:
                samples = [s for s in samples if not (
                    s.name == gap.metric and s.labels.get(gap.label) == gap.node
                )]
        self.store.ingest(self.now, samples)
        self.evaluator.evaluate(self.store, self.now)

    def tick(self) -> None:
        self.simulator.advance(self.step_seconds)
        if not self.started and self.now >= self.fault_at:
            self.runner.start(self.case.case_id)
            self.started = True
        self.runner.tick()
        self._scrape()

    async def sleep(self, seconds: float) -> None:
        """Verifier sleep: simulated time passes and telemetry keeps flowing."""
        for _ in range(max(1, round(seconds / self.step_seconds))):
            self.tick()

    async def live_query(self, prometheus_url: str, *, site_id: str | None = None) -> LiveFieldState:
        return await query_live_state(prometheus_url, site_id=site_id, transport=self.store.transport())


class OfflineDriver:
    def __init__(
        self,
        config: BenchmarkConfig,
        *,
        topology: Topology | None = None,
        specs: dict[str, RuleSpec] | None = None,
        inhibition_rules: Sequence[InhibitionRule] | None = None,
        llm: RcaAnalyser | None = None,
        approval_delay_s: float = 0.0,
        progress: Callable[[RunResult], None] | None = None,
    ) -> None:
        self.config = config
        self.topology = topology or load_topology(default_topology_path())
        self.specs = specs or load_rule_specs()
        self.rules = tuple(inhibition_rules or load_inhibition_rules(default_inhibition_rules_path()))
        self.llm = llm
        self.approval_delay_s = approval_delay_s
        self.progress = progress
        self.quiet_s = 2 * max(spec.for_seconds for spec in self.specs.values())
        self._lab_topology: Topology | None = None
        self._systems: dict[int, list[CorrelationSystem]] = {}

    def topology_for(self, case: BenchmarkCase) -> Topology:
        if case.source in ("twin", "hardware"):
            if self._lab_topology is None:
                self._lab_topology = lab_twin_topology(self.config)
            return self._lab_topology
        return self.topology

    def systems_for(self, topology: Topology) -> list[CorrelationSystem]:
        key = id(topology)
        if key not in self._systems:
            self._systems[key] = build_systems(topology, self.rules)
        return self._systems[key]

    async def run(self, cases: Sequence[BenchmarkCase], repeats: int = 1) -> list[RunResult]:
        results: list[RunResult] = []
        for repeat in range(repeats):
            for case in cases:
                result = await self.run_case(case, repeat)
                results.append(result)
                if self.progress is not None:
                    self.progress(result)
        return results

    async def run_case(self, case: BenchmarkCase, repeat: int = 0) -> RunResult:
        # This driver mirrors Prometheus rules, not the separate smart monitor
        # evaluator. Unsupported expectations must remain visible as skips;
        # supported alerts failing to fire are still valid benchmark misses.
        expected_groups = [root.alerts for root in case.roots]
        if not expected_groups and case.expect_alerts:
            expected_groups = [case.expect_alerts]
        unsupported = set().union(*(names for names in expected_groups if names and names.isdisjoint(self.specs)))
        if unsupported:
            return RunResult(
                case=case, mode="offline", repeat=repeat, status="skipped",
                reason="offline rule mirror does not support expected alerts: " + ", ".join(sorted(unsupported)),
            )
        topology = self.topology_for(case)
        run = SimRun(
            case,
            topology,
            self.specs,
            step_seconds=self.config.step_seconds,
            warmup_seconds=self.config.warmup_seconds,
            seed=case.seed + self._seed_offset(case, repeat),
        )
        result = RunResult(case=case, mode="offline", repeat=repeat, fault_at=run.fault_at,
                           localization_at_first_decision=True)
        llm_rankings: dict[str, tuple[str, ...]] = {}
        usage: LlmUsage | None = None
        remediation_due = case.remediation is not None
        end = run.fault_at + case.horizon_s
        try:
            while run.now < end:
                run.tick()
                alerts = run.evaluator.alerts()
                self._capture_initial_rankings(run, result, alerts)
                if remediation_due and any(alert.node_id == case.remediation.target for alert in alerts):
                    remediation_due = False
                    result.remediation = await self._remediate(run)
                if self.llm is not None:
                    usage = await self._analyse_due_sites(
                        run, llm_rankings, usage, result.decision_at.setdefault(AIOPS_LLM, {})
                    )
                if not remediation_due and self._settled(run):
                    break
        except (SimulatorError, InvalidRun) as exc:
            result.status, result.reason = "invalid", str(exc)[:300]
            return result

        result.alerts = run.evaluator.alerts()
        for system in self.systems_for(topology):
            result.verdicts[system.name] = system.evaluate(result.alerts)
        if self.llm is not None:
            aiops = result.verdicts[AIOPS]
            result.verdicts[AIOPS_LLM] = replace(
                aiops, system=AIOPS_LLM, ranking=dict(llm_rankings)
            )
            result.initial_rankings[AIOPS_LLM] = dict(llm_rankings)
            result.llm = usage
        return result

    def _capture_initial_rankings(self, run: SimRun, result: RunResult, alerts: list[FiredAlert]) -> None:
        """Freeze each site's ranking at its first notification + production RCA delay.

        Uses observed notifications only; expected roots never choose the deadline.
        Later evidence remains available in the converged verdicts.
        """
        observed_sites = {alert.site for alert in alerts if alert.site is not None and alert.node_id is not None}
        if not observed_sites:
            return
        for system in self.systems_for(run.topology):
            rankings = result.initial_rankings.setdefault(system.name, {})
            # Frozen sites cannot change. A later independent site's observed
            # alert reopens replay, using the full stream for correlation.
            if observed_sites <= rankings.keys():
                continue
            verdict = system.evaluate(alerts)
            deadlines = result.decision_at.setdefault(system.name, {})
            for site, nodes in verdict.ranking.items():
                in_site = [a for a in alerts if a.site == site and a.node_id in verdict.notified_nodes]
                if site in rankings or not in_site:
                    continue
                deadline = min(a.fired_at for a in in_site) + RCA_DELAY_S
                if run.now >= deadline:
                    # Verifier sleeps can advance time past the deadline. Replay only
                    # evidence available at that deadline, never the later snapshot.
                    observed = [a for a in alerts if a.fired_at <= deadline]
                    rankings[site] = tuple(system.evaluate(observed).ranking.get(site, ()))
                    deadlines[site] = deadline

    @staticmethod
    def _seed_offset(case: BenchmarkCase, repeat: int) -> int:
        return REPEAT_SEED_STRIDE * repeat

    # -- stop condition ----------------------------------------------------

    def _settled(self, run: SimRun) -> bool:
        case = run.case
        # A quiet alert stream is not evidence that slow drift has finished.
        # Use the declared observation window, regardless of expected labels.
        if run.now < max(run.last_step_at, run.fault_at + case.horizon_s, run.fault_at + case.min_duration_s):
            return False
        if run.evaluator.pending:
            return False
        return run.now - max(run.evaluator.last_change, run.last_step_at) >= self.quiet_s

    # -- remediation -------------------------------------------------------

    async def _remediate(self, run: SimRun) -> RemediationOutcome:
        expected = run.case.remediation
        outcome = RemediationOutcome(action=expected.action, target=expected.target, proposed=False)
        tool = LocateItsUpstreamFailureTool(
            topology=run.topology, prometheus_url=BENCH_PROMETHEUS_URL, transport=run.store.transport()
        )
        located = await tool.execute(node_id=expected.target)
        recommended = (located.data or {}).get("recommended_action") or {}
        proposed = PROPOSAL_ACTIONS.get(str(recommended.get("tool")))
        outcome.evidence.append(f"proposed={proposed}")
        outcome.proposed = proposed == expected.action
        if not outcome.proposed or not expected.approve or expected.action not in SIMULATED_ACTIONS:
            return outcome

        if self.approval_delay_s:
            await run.sleep(self.approval_delay_s)
        outcome.approved_at = run.now
        output = getattr(run.simulator, expected.action)(expected.target)
        verifier = ItsRecoveryVerifier(
            BENCH_PROMETHEUS_URL,
            topology=run.topology,
            live_query=run.live_query,
            sleep=run.sleep,
            clock=lambda: run.now,
        )
        # Duck-typed ActionRequest: the verifier only reads ``arguments``.
        request = SimpleNamespace(arguments={"device_id": expected.target})
        verdict = await verifier.verify(request, ExecutorResult(changed=True, output=output))  # type: ignore[arg-type]
        outcome.verified_at = run.now
        outcome.evidence.extend(verdict.evidence)
        if verdict.conclusive:
            outcome.recovered = verdict.succeeded
            outcome.verdict_correct = verdict.succeeded == expected.expect_recovered
        return outcome

    # -- optional LLM RCA (Task 9) -----------------------------------------

    async def _analyse_due_sites(
        self, run: SimRun, rankings: dict[str, tuple[str, ...]], usage: LlmUsage | None,
        decision_at: dict[str, float] | None = None,
    ) -> LlmUsage | None:
        alerts = run.evaluator.alerts()
        if not alerts:
            return usage
        verdict = AiopsTopologySystem(run.topology, self.rules).evaluate(alerts)
        for site, nodes in verdict.ranking.items():
            if site in rankings or not nodes:
                continue
            in_site = [alert for alert in alerts if alert.site == site]
            if run.now < min(alert.fired_at for alert in in_site) + RCA_DELAY_S:
                continue
            target = next(alert for alert in in_site if alert.node_id == nodes[0])
            try:
                ranking, spent = await self.llm.analyse(target, run.store, run.topology)
            except Exception as exc:  # LLM gateway/provider failure is infrastructure, not a wrong answer
                raise InvalidRun(f"llm: {exc}") from exc
            rankings[site] = ranking
            if decision_at is not None:
                decision_at[site] = run.now
            if usage is None:
                usage = LlmUsage(model=spent.model)
            usage.add(spent)
        return usage
