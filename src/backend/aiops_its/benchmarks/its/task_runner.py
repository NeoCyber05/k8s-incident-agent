"""iot2 runner: streaming systems and interactive agents on the same cases, emitting spec §6 records.

Streaming systems (baseline, rule, aiops) are replayed on one alert stream as in
the existing offline driver; their analysis is the alert class of each site's
first-ranked node, and their mitigation is replayed deterministically from the
decision moment. Agents run in their own IotEnvironment with the same seed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from aiops_its.agent.tools.its.field_state import LocateItsUpstreamFailureTool
from aiops_its.benchmarks.its.agents import Agent
from aiops_its.benchmarks.its.catalog import BenchmarkConfig
from aiops_its.benchmarks.its.env import EnvSettings, IotEnvironment
from aiops_its.benchmarks.its.judge import LlmJudge
from aiops_its.benchmarks.its.metrics import llm_cost_usd
from aiops_its.benchmarks.its.mitigation import replay_mitigation
from aiops_its.benchmarks.its.models import (
    AIOPS, BASELINE, RULE_BASED, BenchmarkCase, FiredAlert, Finding, LlmUsage, RunResult, TaskPrediction,
)
from aiops_its.benchmarks.its.offline import BENCH_PROMETHEUS_URL, PROPOSAL_ACTIONS, REPEAT_SEED_STRIDE, OfflineDriver, SimRun
from aiops_its.benchmarks.its.rules import RuleSpec, load_rule_specs
from aiops_its.benchmarks.its.task_eval import evaluate
from aiops_its.benchmarks.its.taxonomy import WORK_ORDER, classify_alert, static_playbook
from aiops_its.its.topology import Topology

STREAMING_SYSTEMS: tuple[str, ...] = (BASELINE, RULE_BASED, AIOPS)


def _first_alerts(alerts: Sequence[FiredAlert]) -> dict[str, FiredAlert]:
    first: dict[str, FiredAlert] = {}
    for alert in sorted(alerts, key=lambda a: (a.fired_at, a.alert_id)):
        if alert.node_id:
            first.setdefault(alert.node_id, alert)
    return first


def streaming_prediction(run: RunResult, system: str) -> TaskPrediction:
    verdict = run.verdicts[system]
    # iot2 always scores the first decision, even for hand-built RunResults.
    ranking = dict(run.initial_rankings.get(system, {}))
    decisions = run.decision_at.get(system, {})
    decided = min(decisions.values()) if decisions else None
    findings = []
    for site, nodes in ranking.items():
        deadline = decisions.get(site)
        if not nodes or deadline is None:
            continue
        first = _first_alerts([a for a in run.alerts if a.site == site and a.fired_at <= deadline])
        if nodes[0] in first:
            alert = first[nodes[0]]
            findings.append(Finding(nodes[0], *classify_alert(alert.name, alert.labels)))
    return TaskPrediction(
        system=system, detected=verdict.notifications > 0, detected_at=verdict.detected_at,
        ranking_by_site={site: tuple(nodes) for site, nodes in ranking.items()},
        symptoms=tuple(verdict.symptom_nodes), localized_at=decided, findings=tuple(findings), analysed_at=decided,
    )


class IotTaskRunner:
    def __init__(
        self, config: BenchmarkConfig, topology: Topology, *, run_id: str,
        specs: Mapping[str, RuleSpec] | None = None, systems: Sequence[str] = STREAMING_SYSTEMS,
        agents: Sequence[Agent] = (), judge: LlmJudge | None = None,
        pricing: Mapping[str, Mapping[str, float]] | None = None, settings: EnvSettings = EnvSettings(),
    ) -> None:
        self.config = config
        self.topology = topology
        self.run_id = run_id
        self.specs = dict(specs or load_rule_specs())
        self.systems = tuple(systems)
        self.agents = list(agents)
        self.judge = judge
        self.pricing = pricing if pricing is not None else config.pricing
        self.settings = settings
        self.driver = OfflineDriver(config, topology=topology, specs=self.specs)

    async def run_case(self, case: BenchmarkCase, repeat: int = 0) -> list[dict[str, Any]]:
        seed = case.seed + REPEAT_SEED_STRIDE * repeat
        records: list[dict[str, Any]] = []
        if self.systems:
            try:
                # Old-driver remediation follows expected labels; iot2 policies
                # choose actions from observed evidence in the isolated replay.
                result = await self.driver.run_case(replace(case, remediation=None), repeat)
            except Exception as exc:
                records += [self._invalid(case, s, repeat, f"streaming: {exc}"[:300]) for s in self.systems]
            else:
                if result.status != "valid":
                    records += [self._invalid(case, s, repeat, result.reason) for s in self.systems]
                else:
                    for system in self.systems:
                        try:
                            prediction = streaming_prediction(result, system)
                            await self._streaming_mitigation(case, result, system, prediction, seed)
                            records.append(self._record(case, repeat, result.fault_at, result.alerts, prediction))
                        except Exception as exc:
                            records.append(self._invalid(case, system, repeat, f"streaming: {exc}"[:300]))
        for agent in self.agents:
            records.append(await self._agent_record(agent, case, repeat, seed))
        return records

    async def _streaming_mitigation(self, case: BenchmarkCase, result: RunResult, system: str,
                                    prediction: TaskPrediction, seed: int) -> None:
        decisions = result.decision_at.get(system, {})
        if not decisions:
            return
        site = min(decisions, key=decisions.get)
        nodes = prediction.ranking_by_site.get(site, ())
        if not nodes:
            return
        top = nodes[0]
        first = _first_alerts([a for a in result.alerts if a.site == site and a.fired_at <= decisions[site]])

        async def choose(run: SimRun) -> tuple[str, str]:
            if system == AIOPS:
                return await self._aiops_action(run, top)
            node = self.topology.node(top)
            alert = first.get(top)
            allowed = node.type_spec.allowed_actions if node.type_spec else ()
            return (static_playbook(alert.name, alert.labels, allowed_actions=allowed) if alert else WORK_ORDER), top

        prediction.mitigation = await replay_mitigation(
            case, self.topology, self.specs, step_seconds=self.config.step_seconds,
            warmup_seconds=self.config.warmup_seconds, seed=seed, decision_at=decisions[site], choose=choose,
            window_s=self.settings.verify_window_s, downtime_s=self.settings.reboot_downtime_s,
        )

    @staticmethod
    async def _aiops_action(run: SimRun, top: str) -> tuple[str, str]:
        """Production upstream locator's recommended next step (failover is not in production)."""
        tool = LocateItsUpstreamFailureTool(topology=run.topology, prometheus_url=BENCH_PROMETHEUS_URL,
                                            transport=run.store.transport())
        located = await tool.execute(node_id=top)
        recommended = (located.data or {}).get("recommended_action") or {}
        action = PROPOSAL_ACTIONS.get(str(recommended.get("tool")), "work_order")
        return (WORK_ORDER if action == "work_order" else action), str(recommended.get("node_id") or top)

    async def _agent_record(self, agent: Agent, case: BenchmarkCase, repeat: int, seed: int) -> dict[str, Any]:
        try:
            env = IotEnvironment(case, self.topology, self.specs, step_seconds=self.config.step_seconds,
                                 warmup_seconds=self.config.warmup_seconds, seed=seed, system=agent.name,
                                 settings=self.settings)
            await agent.run(env)
            env.finish("agent stopped")
        except Exception as exc:  # provider/gateway outage is infrastructure, not a wrong answer
            return self._invalid(case, agent.name, repeat, f"agent: {exc}"[:300])
        prediction = env.prediction
        ops = prediction.operations
        if agent.model and (ops.tokens_in or ops.tokens_out):
            ops.cost_usd = llm_cost_usd(LlmUsage(agent.model, ops.tokens_in, ops.tokens_out), self.pricing)
        judge_error = None
        if self.judge is not None and prediction.reasoning:
            try:
                prediction.judge = await self.judge.score(case, prediction, env.trajectory)
            except Exception as exc:  # judge outage must not change the agent's task scores
                judge_error = str(exc)[:300]
        record = self._record(case, repeat, env.run.fault_at, env.run.evaluator.alerts(), prediction)
        record["trajectory"] = env.trajectory
        if judge_error:
            record["judge_error"] = judge_error
        return record

    def _record(self, case: BenchmarkCase, repeat: int, fault_at: float, alerts: Sequence[FiredAlert],
                prediction: TaskPrediction) -> dict[str, Any]:
        ops = prediction.operations
        return {
            "run_id": self.run_id, "scenario_id": case.case_id, "system": prediction.system, "repeat": repeat,
            "status": "valid", "difficulty": case.difficulty, "family": case.family,
            "observation_kind": case.observation_kind,
            "evaluation": evaluate(case, fault_at, alerts, self.topology, prediction),
            "operations": {
                "turn_count": ops.turns, "tool_calls_count": ops.tool_calls,
                "valid_action_ratio": ops.valid_action_ratio, "tokens_in": ops.tokens_in,
                "tokens_out": ops.tokens_out, "est_cost_usd": ops.cost_usd, "wall_seconds": round(ops.wall_s, 3),
            },
        }

    def _invalid(self, case: BenchmarkCase, system: str, repeat: int, reason: str | None) -> dict[str, Any]:
        return {"run_id": self.run_id, "scenario_id": case.case_id, "system": system, "repeat": repeat,
                "status": "invalid", "reason": reason, "difficulty": case.difficulty, "family": case.family}

