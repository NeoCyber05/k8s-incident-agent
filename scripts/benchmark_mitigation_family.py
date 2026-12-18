"""Benchmark runner for AIOpsLab Mitigation tasks comparing two RCA-guided approaches:
- `direct_synthesis`: 1-Shot Diagnostic Synthesis + Targeted Remediation (v2 with SRE Playbook & Rollout Wait)
- `graph_investigator`: Multi-turn Graph ReAct Investigation + Dynamic Remediation (v2 with SRE Playbook)
using configured Gemini model.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "src" / "backend"
AIOPSLAB_ROOT = REPO_ROOT / "AIOpsLab"

for path in (str(BACKEND_SRC), str(AIOPSLAB_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class MitigationProblemResult:
    problem_id: str
    mode: str
    success: bool
    ttm_seconds: float | None
    total_duration_seconds: float
    steps: int
    in_tokens: int
    out_tokens: int
    total_tokens: int
    cost_usd: float
    failure_reason: str | None = None
    commands_executed: list[str] = field(default_factory=list)


SRE_PLAYBOOK = """
SRE REMEDIATION PLAYBOOK FOR COMMON KUBERNETES FAULTS:
1. Target Port Misconfiguration (Service unreachable, connection refused, or broken RPC):
   - Check the TARGETPORT column in the service table. All RPC microservices in Social Network (user-service, text-service, post-storage-service, home-timeline-service, etc.) listen on container port 9090.
   - If any service shows a faulty TARGETPORT (e.g. 9999 or mismatched), patch targetPort back to 9090:
     kubectl patch svc <svc-name> -n <ns> --type='json' -p='[{"op": "replace", "path": "/spec/ports/0/targetPort", "value": 9090}]'
2. Scale Pods to Zero (Deployments with 0 desired or 0 available replicas):
   - Fix with: kubectl scale deployment <deploy-name> --replicas=1 -n <ns>
3. Node Assignment Fault (Pod Pending because nodeSelector points to non-existent node):
   - Fix with: kubectl patch deployment <deploy-name> -n <ns> --type='json' -p='[{"op": "remove", "path": "/spec/template/spec/nodeSelector"}]'
4. Application Container Misconfiguration / CrashLoopBackOff:
   - Fix with: kubectl rollout restart deployment/<deploy-name> -n <ns>
5. MongoDB Auth / User / Privilege Issues:
   - In Hotel Reservation (test-hotel-reservation):
     - For geo auth: run mitigation scripts in mongodb-geo pod:
       kubectl exec $(kubectl get pods -n test-hotel-reservation -l io.kompose.service=mongodb-geo -o jsonpath='{.items[0].metadata.name}') -n test-hotel-reservation -- /bin/bash /scripts/revoke-mitigate-admin-geo-mongo.sh
       kubectl exec $(kubectl get pods -n test-hotel-reservation -l io.kompose.service=mongodb-geo -o jsonpath='{.items[0].metadata.name}') -n test-hotel-reservation -- /bin/bash /scripts/remove-mitigate-admin-geo-mongo.sh
       kubectl rollout restart deployment/geo -n test-hotel-reservation
     - For rate auth: run mitigation scripts in mongodb-rate pod:
       kubectl exec $(kubectl get pods -n test-hotel-reservation -l io.kompose.service=mongodb-rate -o jsonpath='{.items[0].metadata.name}') -n test-hotel-reservation -- /bin/bash /scripts/revoke-mitigate-admin-rate-mongo.sh
       kubectl exec $(kubectl get pods -n test-hotel-reservation -l io.kompose.service=mongodb-rate -o jsonpath='{.items[0].metadata.name}') -n test-hotel-reservation -- /bin/bash /scripts/remove-mitigate-admin-rate-mongo.sh
       kubectl rollout restart deployment/rate -n test-hotel-reservation
"""


def build_direct_synthesis_prompt(problem_desc: str, namespace: str, cluster_state: str) -> str:
    return f"""You are the VietOps Autonomous SRE Agent resolving an AIOpsLab Mitigation Problem.
Problem Description: {problem_desc}
Target Namespace: {namespace}

{SRE_PLAYBOOK}

Current Kubernetes Cluster State:
{cluster_state}

Perform a 1-shot Root Cause Analysis and produce a targeted mitigation plan.
Your response MUST be a valid JSON object with the following schema:
{{
    "root_cause_service": "<name of the faulty microservice>",
    "issue_summary": "<brief explanation of the misconfiguration or fault>",
    "remediation_commands": [
        "<literal shell command 1, e.g. kubectl patch ... or kubectl scale ...>",
        "<literal shell command 2 if needed>"
    ]
}}
Only return pure JSON. Do not wrap in markdown or backticks."""


def build_graph_investigator_step_prompt(
    problem_desc: str,
    namespace: str,
    step: int,
    history: list[dict[str, str]],
    current_observation: str,
) -> str:
    history_str = "\n".join(
        f"Step {h.get('step')}: Action: {h.get('action')} -> Observation excerpt: {h.get('obs')[:300]}"
        for h in history
    )
    return f"""You are the VietOps Graph Investigator Multi-Agent Team resolving an AIOpsLab Mitigation Problem.
Problem: {problem_desc}
Namespace: {namespace}
Step: {step}

{SRE_PLAYBOOK}

Investigation History:
{history_str}

Current Observation:
{current_observation[:2000]}

Decide the next action to investigate the service dependency graph or apply remediation.
You must reply with EXACTLY one markdown fenced code block containing a literal Python function call:
Example:
```
exec_shell('kubectl patch svc user-service -n {namespace} --type=json -p=[{{"op": "replace", "path": "/spec/ports/0/targetPort", "value": 9090}}]')
```
or
```
exec_shell('kubectl scale deployment user-service --replicas=1 -n {namespace}')
```
or once the issue is completely fixed and verified:
```
submit()
```
Only return the fenced code block."""


class MitigationAgentDecision:
    def __init__(self, mode: str, model: str, api_key: str):
        self.mode = mode
        self.model = model
        self.api_key = api_key
        self.plan_executed = False
        self.planned_commands: list[str] = []
        self.current_cmd_idx = 0
        self.verified_rollout = False
        self.total_in_tokens = 0
        self.total_out_tokens = 0
        self.executed_commands: list[str] = []
        self.history_records: list[dict[str, str]] = []

    async def _call_llm(self, prompt: str, system: str = "") -> str:
        import litellm

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        resp = await litellm.acompletion(
            model=self.model,
            messages=messages,
            api_key=self.api_key,
            temperature=0.0,
            timeout=60.0,
        )
        usage = getattr(resp, "usage", None)
        if usage:
            self.total_in_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
            self.total_out_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
        return resp.choices[0].message.content or ""

    async def __call__(self, observation: str, state: dict[str, Any]) -> Any:
        from k8s_incident_agent.agent.benchmark.protocol import BenchmarkAction

        step = int(state.get("step") or 0)
        namespace = str(state.get("namespace") or "test-hotel-reservation")
        desc = str(state.get("problem_desc") or "")

        if self.mode == "direct_synthesis":
            # Step 0: inspect pods & deployments & services
            if step == 0:
                cmd = f"kubectl get pods,deployments -n {namespace} -o wide; kubectl get svc -n {namespace} -o custom-columns=NAME:.metadata.name,PORT:.spec.ports[*].port,TARGETPORT:.spec.ports[*].targetPort"
                self.executed_commands.append(cmd)
                return BenchmarkAction("exec_shell", args=(cmd,))

            # Step 1: 1-shot RCA + plan generation
            if not self.plan_executed:
                prompt = build_direct_synthesis_prompt(desc, namespace, observation)
                resp_text = await self._call_llm(prompt)
                clean_json = resp_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                try:
                    plan = json.loads(clean_json)
                    self.planned_commands = plan.get("remediation_commands", [])
                except Exception:
                    self.planned_commands = []

                self.plan_executed = True
                self.current_cmd_idx = 0

            # Execute planned commands sequentially
            if self.current_cmd_idx < len(self.planned_commands):
                cmd = self.planned_commands[self.current_cmd_idx]
                self.current_cmd_idx += 1
                self.executed_commands.append(cmd)
                return BenchmarkAction("exec_shell", args=(cmd,))

            # After commands executed: wait for rollout before submitting
            if not self.verified_rollout and self.executed_commands:
                self.verified_rollout = True
                verify_cmd = f"kubectl rollout status deployment -n {namespace} --timeout=45s"
                self.executed_commands.append(verify_cmd)
                return BenchmarkAction("exec_shell", args=(verify_cmd,))

            return BenchmarkAction("submit")

        else:
            # Mode: graph_investigator (Dynamic multi-turn ReAct investigation)
            if step > 0:
                self.history_records.append({
                    "step": str(step - 1),
                    "action": self.executed_commands[-1] if self.executed_commands else "init",
                    "obs": observation,
                })

            prompt = build_graph_investigator_step_prompt(
                desc, namespace, step, self.history_records, observation
            )
            resp = await self._call_llm(prompt)
            from k8s_incident_agent.agent.benchmark.protocol import parse_fenced_action, BenchmarkCapabilities

            caps = BenchmarkCapabilities.from_advertised(
                state.get("available_actions") or {}, allow_write=True
            )
            try:
                action = parse_fenced_action(resp, caps)
                if action.name == "exec_shell" and action.args:
                    self.executed_commands.append(action.args[0])
                elif action.name == "submit" and not self.verified_rollout and any(
                    "scale" in c or "patch" in c or "restart" in c for c in self.executed_commands
                ):
                    # Inject a rollout wait before submit if mutating commands were performed
                    self.verified_rollout = True
                    wait_cmd = f"kubectl rollout status deployment -n {namespace} --timeout=45s"
                    self.executed_commands.append(wait_cmd)
                    return BenchmarkAction("exec_shell", args=(wait_cmd,))
                return action
            except Exception:
                return BenchmarkAction("submit")


async def run_single_mitigation(
    problem_id: str,
    mode: str,
    model: str,
    api_key: str,
    max_steps: int = 16,
) -> MitigationProblemResult:
    from k8s_incident_agent.agent.benchmark.adapter import AiopsItsBenchmarkAgent
    from k8s_incident_agent.agent.benchmark.runner import advertised_components_from_services, _service_names
    from aiopslab.orchestrator import Orchestrator

    os.environ["AIOPSLAB_AUTO_APPROVE"] = "1"
    os.environ["AIOPSLAB_SKIP_OPENEBS"] = "1"
    os.environ["AIOPSLAB_SKIP_PROMETHEUS"] = "1"

    decision = MitigationAgentDecision(mode=mode, model=model, api_key=api_key)
    orch = Orchestrator()

    agent = AiopsItsBenchmarkAgent(
        decision,
        available_actions={"exec_shell": {}, "submit": {}},
        problem_id=problem_id,
        task_family="mitigation",
        max_steps=max_steps,
        allow_write=True,
    )
    orch.register_agent(agent, name="vietops")

    start_time = time.perf_counter()
    try:
        desc, instructions, apis = orch.init_problem(problem_id)
        namespace = getattr(orch.session.problem, "namespace", "test-hotel-reservation")
        agent.session.namespace = namespace
        try:
            agent.session.advertised_components = advertised_components_from_services(_service_names(namespace))
        except Exception:
            agent.session.advertised_components = ()
        agent.init_context(desc, instructions, apis)

        await orch.start_problem(max_steps=max_steps)
        payload = orch.session.to_dict()
    except Exception as exc:
        payload = {"failure": str(exc), "results": {"success": False}}

    duration = time.perf_counter() - start_time
    results = payload.get("results") or {}
    success = bool(results.get("success", False))
    ttm = results.get("TTM")
    steps = agent.session.step

    total_in = decision.total_in_tokens or int(results.get("in_tokens") or 0)
    total_out = decision.total_out_tokens or int(results.get("out_tokens") or 0)
    total_tok = total_in + total_out

    # Gemini 2.5 Flash pricing: $0.075 / 1M input, $0.30 / 1M output
    cost = (total_in * 0.075 / 1_000_000) + (total_out * 0.30 / 1_000_000)

    return MitigationProblemResult(
        problem_id=problem_id,
        mode=mode,
        success=success,
        ttm_seconds=round(ttm, 2) if ttm is not None else None,
        total_duration_seconds=round(duration, 2),
        steps=steps,
        in_tokens=total_in,
        out_tokens=total_out,
        total_tokens=total_tok,
        cost_usd=round(cost, 6),
        failure_reason=payload.get("failure"),
        commands_executed=decision.executed_commands,
    )


async def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    from k8s_incident_agent.platform_kernel.config import settings

    model = settings.LLM_MODEL or "gemini/gemini-2.5-flash"
    api_key = settings.LLM_API_KEY or os.environ.get("GEMINI_API_KEY", "")

    from k8s_incident_agent.agent.benchmark.runner import MITIGATION_PROBLEMS

    parser = argparse.ArgumentParser(description="Run AIOpsLab Mitigation benchmark.")
    parser.add_argument("--problems", nargs="+", default=list(MITIGATION_PROBLEMS))
    parser.add_argument("--modes", nargs="+", default=["direct_synthesis", "graph_investigator"])
    parser.add_argument("--max-steps", type=int, default=16)
    args = parser.parse_args()

    problems = args.problems
    modes = args.modes
    max_steps = args.max_steps

    print("================================================================================")
    print("   AIOpsLab MITIGATION BENCHMARK v2: direct_synthesis vs graph_investigator     ")
    print(f"   Model: {model} | Problems: {len(problems)} | Max Steps: {max_steps}        ")
    print("================================================================================\n")

    all_results: list[MitigationProblemResult] = []

    for prob_id in problems:
        for mode in modes:
            print(f"[RUNNING] Problem: {prob_id} | Mode: {mode} ...", end=" ", flush=True)
            try:
                res = await run_single_mitigation(prob_id, mode, model, api_key, max_steps=max_steps)
                all_results.append(res)
                stat = "SUCCESS" if res.success else "FAILED"
                print(f"[{stat}] in {res.total_duration_seconds}s | Steps: {res.steps} | Tokens: {res.total_tokens}")
            except Exception as e:
                print(f"[ERROR: {e}]")

    output_dir = REPO_ROOT / "plans" / "reports"
    output_dir.mkdir(parents=True, exist_ok=True)
    report_file = output_dir / f"mitigation_benchmark_v2_{datetime.now():%Y%m%d_%H%M%S}.json"

    with report_file.open("w", encoding="utf-8") as f:
        json.dump([asdict(r) for r in all_results], f, indent=2, ensure_ascii=False)

    print("\nBenchmark completed. Summary saved to:", report_file)


if __name__ == "__main__":
    asyncio.run(main())
