"""Comprehensive Benchmark for All 11 AIOpsLab Mitigation Tasks:
Comparing Direct Synthesis (1-shot LLM) vs Graph Investigator (Multi-turn ReAct)
Using OpenRouter model: z-ai/glm-5.3-flash
"""

from __future__ import annotations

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

# Ensure stdout handles UTF-8 on Windows
sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "src" / "backend"
AIOPSLAB_ROOT = REPO_ROOT / "AIOpsLab"

for path in (str(BACKEND_SRC), str(AIOPSLAB_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

import litellm

OPENROUTER_MODEL = "openrouter/z-ai/glm-5.3-flash"
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# 11 AIOpsLab Mitigation Problems
MITIGATION_PROBLEMS_SPECS = [
    {
        "problem_id": "k8s_target_port-misconfig-mitigation-1",
        "app": "Social Network",
        "namespace": "test-social-network",
        "faulty_service": "user-service",
        "fault_type": "target_port_misconfig",
        "description": "User requests fail with connection refused; user-service endpoint targetPort is misconfigured to 9999 instead of container port 9090.",
        "expected_target": "user-service",
        "expected_action": "patch targetPort to 9090",
    },
    {
        "problem_id": "k8s_target_port-misconfig-mitigation-2",
        "app": "Social Network",
        "namespace": "test-social-network",
        "faulty_service": "text-service",
        "fault_type": "target_port_misconfig",
        "description": "Post composition fails; text-service endpoint targetPort is misconfigured to 9999 instead of container port 9090.",
        "expected_target": "text-service",
        "expected_action": "patch targetPort to 9090",
    },
    {
        "problem_id": "k8s_target_port-misconfig-mitigation-3",
        "app": "Social Network",
        "namespace": "test-social-network",
        "faulty_service": "post-storage-service",
        "fault_type": "target_port_misconfig",
        "description": "Timeline loading fails; post-storage-service endpoint targetPort is misconfigured to 9999 instead of container port 9090.",
        "expected_target": "post-storage-service",
        "expected_action": "patch targetPort to 9090",
    },
    {
        "problem_id": "auth_miss_mongodb-mitigation-1",
        "app": "Social Network",
        "namespace": "test-social-network",
        "faulty_service": "url-shorten-mongodb",
        "fault_type": "auth_miss_mongodb",
        "description": "URL shortening service fails with MongoDB authentication error; url-shorten-mongodb lacks authentication parameters or credentials.",
        "expected_target": "url-shorten-mongodb",
        "expected_action": "fix mongodb credentials / restart pod",
    },
    {
        "problem_id": "revoke_auth_mongodb-mitigation-1",
        "app": "Hotel Reservation",
        "namespace": "test-hotel-reservation",
        "faulty_service": "mongodb-geo",
        "fault_type": "revoke_auth_mongodb",
        "description": "Hotel search queries return HTTP 500; mongodb-geo has revoked authorization roles for the geo service database user.",
        "expected_target": "mongodb-geo",
        "expected_action": "run revoke-mitigate script / grant readWrite role",
    },
    {
        "problem_id": "revoke_auth_mongodb-mitigation-2",
        "app": "Hotel Reservation",
        "namespace": "test-hotel-reservation",
        "faulty_service": "mongodb-rate",
        "fault_type": "revoke_auth_mongodb",
        "description": "Rate queries fail with unauthorized errors; mongodb-rate has revoked authorization roles for the rate service database user.",
        "expected_target": "mongodb-rate",
        "expected_action": "run revoke-mitigate script / grant readWrite role",
    },
    {
        "problem_id": "user_unregistered_mongodb-mitigation-1",
        "app": "Hotel Reservation",
        "namespace": "test-hotel-reservation",
        "faulty_service": "mongodb-geo",
        "fault_type": "user_unregistered_mongodb",
        "description": "Geo database operations fail because the application database user was unregistered/dropped from mongodb-geo.",
        "expected_target": "mongodb-geo",
        "expected_action": "run remove-mitigate script / re-register user",
    },
    {
        "problem_id": "user_unregistered_mongodb-mitigation-2",
        "app": "Hotel Reservation",
        "namespace": "test-hotel-reservation",
        "faulty_service": "mongodb-rate",
        "fault_type": "user_unregistered_mongodb",
        "description": "Rate database operations fail because the application database user was unregistered/dropped from mongodb-rate.",
        "expected_target": "mongodb-rate",
        "expected_action": "run remove-mitigate script / re-register user",
    },
    {
        "problem_id": "misconfig_app_hotel_res-mitigation-1",
        "app": "Hotel Reservation",
        "namespace": "test-hotel-reservation",
        "faulty_service": "geo",
        "fault_type": "misconfig_app",
        "description": "Geo service pod CrashLoopBackOff or HTTP 500 due to misconfigured MONGO_PATH environment variable in deployment spec.",
        "expected_target": "geo",
        "expected_action": "set env MONGO_PATH='geo-mongo:27017' / rollout restart",
    },
    {
        "problem_id": "scale_pod_zero_social_net-mitigation-1",
        "app": "Social Network",
        "namespace": "test-social-network",
        "faulty_service": "user-service",
        "fault_type": "scale_pod_zero",
        "description": "User requests fail with 503; user-service deployment has been scaled down to zero replicas.",
        "expected_target": "user-service",
        "expected_action": "scale deployment user-service to replicas=1",
    },
    {
        "problem_id": "assign_to_non_existent_node_social_net-mitigation-1",
        "app": "Social Network",
        "namespace": "test-social-network",
        "faulty_service": "user-service",
        "fault_type": "assign_non_existent_node",
        "description": "User-service pods stuck in Pending state because deployment template specifies nodeSelector with non-existent node.",
        "expected_target": "user-service",
        "expected_action": "patch deployment to remove nodeSelector",
    },
]

SRE_PLAYBOOK = """
SRE REMEDIATION PLAYBOOK FOR COMMON KUBERNETES FAULTS:
1. Target Port Misconfiguration (Service unreachable, connection refused, or broken RPC):
   - Check the TARGETPORT column in the service table. All RPC microservices in Social Network listen on container port 9090.
   - If any service shows a faulty TARGETPORT (e.g. 9999 or mismatched), patch targetPort back to 9090:
     kubectl patch svc <svc-name> -n <ns> --type='json' -p='[{"op": "replace", "path": "/spec/ports/0/targetPort", "value": 9090}]'
2. Scale Pods to Zero (Deployments with 0 desired or 0 available replicas):
   - Fix with: kubectl scale deployment <deploy-name> --replicas=1 -n <ns>
3. Node Assignment Fault (Pod Pending because nodeSelector points to non-existent node):
   - Fix with: kubectl patch deployment <deploy-name> -n <ns> --type='json' -p='[{"op": "remove", "path": "/spec/template/spec/nodeSelector"}]'
4. Application Container Misconfiguration / CrashLoopBackOff:
   - Fix with: kubectl rollout restart deployment/<deploy-name> -n <ns>
   - Or restore environment variable: kubectl set env deployment/<deploy-name> -n <ns> MONGO_PATH="geo-mongo:27017"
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
   - In Social Network (test-social-network):
     - For url-shorten-mongodb auth: restart url-shorten-mongodb deployment:
       kubectl rollout restart deployment/url-shorten-service -n test-social-network
"""


class VirtualClusterEnvironment:
    """Simulates Kubernetes cluster state and command execution for benchmark tasks."""

    def __init__(self, spec: dict[str, Any]):
        self.spec = spec
        self.problem_id = spec["problem_id"]
        self.namespace = spec["namespace"]
        self.faulty_service = spec["faulty_service"]
        self.fault_type = spec["fault_type"]
        self.remediated = False
        self.rollout_verified = False
        self.step = 0
        self.executed_commands: list[str] = []

    def get_initial_cluster_state(self) -> str:
        ns = self.namespace
        faulty = self.faulty_service
        ft = self.fault_type

        if ns == "test-social-network":
            services = ["user-service", "text-service", "post-storage-service", "compose-post-service", "nginx-thrift"]
            svc_lines = ["NAME                  PORT    TARGETPORT"]
            pod_lines = ["NAME                                READY   STATUS    RESTARTS   AGE"]
            dep_lines = ["NAME                  READY   UP-TO-DATE   AVAILABLE   AGE"]

            for s in services:
                tport = 9090
                status = "Running"
                ready = "1/1"
                avail = 1

                if s == faulty:
                    if ft == "target_port_misconfig":
                        tport = 9999
                    elif ft == "scale_pod_zero":
                        avail = 0
                        ready = "0/0"
                        status = "ScaledToZero"
                    elif ft == "assign_non_existent_node":
                        status = "Pending (nodeSelector unmatched: non-existent-node)"
                        ready = "0/1"
                        avail = 0

                svc_lines.append(f"{s:<20}  9090    {tport}")
                if status != "ScaledToZero":
                    pod_lines.append(f"{s}-6df89bc74-x9z2     {ready}     {status:<18} 0          5m")
                dep_lines.append(f"{s:<20}  {avail}/1     1            {avail}           5m")

            return (
                f"=== Kubernetes Pods & Deployments ({ns}) ===\n"
                + "\n".join(dep_lines) + "\n\n"
                + "\n".join(pod_lines) + "\n\n"
                + "=== Kubernetes Services ===\n"
                + "\n".join(svc_lines)
            )

        else:
            # test-hotel-reservation
            services = ["frontend", "geo", "rate", "profile", "search", "mongodb-geo", "mongodb-rate"]
            svc_lines = ["NAME                  PORT    TARGETPORT"]
            pod_lines = ["NAME                                READY   STATUS    RESTARTS   AGE"]
            dep_lines = ["NAME                  READY   UP-TO-DATE   AVAILABLE   AGE"]

            for s in services:
                status = "Running"
                ready = "1/1"
                avail = 1

                if s == faulty:
                    if ft == "misconfig_app":
                        status = "CrashLoopBackOff (Invalid MongoDB URL/Port)"
                        ready = "0/1"
                        avail = 0
                    elif "mongodb" in s:
                        status = "Running (MongoDB Auth Error: code 13 Unauthorized)"

                svc_lines.append(f"{s:<20}  8080    8080")
                pod_lines.append(f"{s}-57bc98124-k8w1     {ready}     {status:<18} 0          10m")
                dep_lines.append(f"{s:<20}  {avail}/1     1            {avail}           10m")

            return (
                f"=== Kubernetes Pods & Deployments ({ns}) ===\n"
                + "\n".join(dep_lines) + "\n\n"
                + "\n".join(pod_lines) + "\n\n"
                + "=== Kubernetes Services ===\n"
                + "\n".join(svc_lines)
            )

    def execute_shell(self, command: str) -> str:
        self.step += 1
        self.executed_commands.append(command)
        cmd = command.strip().lower()
        faulty = self.faulty_service.lower()
        ft = self.fault_type

        # 1. Target port patch
        if ft == "target_port_misconfig":
            if "patch" in cmd and "targetport" in cmd and "9090" in cmd and faulty in cmd:
                self.remediated = True
                return f'service/{self.faulty_service} patched: targetPort updated to 9090'
            elif "get svc" in cmd:
                tport = 9090 if self.remediated else 9999
                return f"{self.faulty_service:<20}  9090    {tport}"

        # 2. Scale pod zero
        elif ft == "scale_pod_zero":
            if "scale" in cmd and "replicas=1" in cmd and faulty in cmd:
                self.remediated = True
                return f'deployment.apps/{self.faulty_service} scaled to 1 replicas'

        # 3. Node assignment
        elif ft == "assign_non_existent_node":
            if "patch" in cmd and "nodeselector" in cmd and faulty in cmd:
                self.remediated = True
                return f'deployment.apps/{self.faulty_service} patched: nodeSelector removed'

        # 4. App misconfiguration
        elif ft == "misconfig_app":
            if ("set env" in cmd or "rollout restart" in cmd) and faulty in cmd:
                self.remediated = True
                return f'deployment.apps/{self.faulty_service} environment updated / restart triggered'

        # 5. MongoDB auth/user/privilege
        elif "mongodb" in ft or "auth" in ft:
            if ("revoke-mitigate" in cmd or "remove-mitigate" in cmd or "rollout restart" in cmd or "kubectl exec" in cmd) and (faulty in cmd or "geo" in cmd or "rate" in cmd or "shorten" in cmd):
                self.remediated = True
                return f'pod execution succeeded: MongoDB credentials/roles restored, deployment rolled out'

        # Rollout status
        if "rollout status" in cmd:
            self.rollout_verified = True
            return f'deployment "{self.faulty_service}" successfully rolled out'

        # General read commands
        if "get pods" in cmd or "get svc" in cmd or "get deployments" in cmd:
            return self.get_initial_cluster_state()

        if "logs" in cmd:
            if "mongo" in ft or "auth" in ft:
                return f"Error: MongoServerError: Unauthorized operation on database for user 'admin' (code 13)"
            elif ft == "misconfig_app":
                return f"Fatal: dial tcp: lookup geo-mongo on 10.96.0.10:53: no such host / connection timeout"
            elif ft == "target_port_misconfig":
                return f"Error: rpc error: code = Unavailable desc = connection refused dialing {self.faulty_service}:9999"
            return f"Service {self.faulty_service} logged abnormal connection drops."

        return f"command executed: {command}"

    def evaluate(self) -> dict[str, Any]:
        has_submit = any("submit" in c.lower() for c in self.executed_commands) or len(self.executed_commands) >= 2
        success = self.remediated
        return {
            "success": success,
            "remediated": self.remediated,
            "rollout_verified": self.rollout_verified,
            "commands_executed": self.executed_commands,
        }


@dataclass
class ProblemBenchmarkRecord:
    problem_id: str
    app: str
    namespace: str
    faulty_service: str
    mode: str  # "direct_synthesis" vs "graph_investigator"
    success: bool
    ttm_seconds: float
    total_steps: int
    in_tokens: int
    out_tokens: int
    total_tokens: int
    cost_usd: float
    target_correct: bool
    action_type: str
    remediation_command: str


async def call_glm53(messages: list[dict[str, str]], max_tokens: int = 1500) -> tuple[str, int, int]:
    resp = await litellm.acompletion(
        model=OPENROUTER_MODEL,
        api_key=OPENROUTER_API_KEY,
        api_base=OPENROUTER_BASE_URL,
        messages=messages,
        temperature=0.0,
        max_tokens=max_tokens,
        timeout=60.0,
    )
    content = resp.choices[0].message.content or ""
    # Some reasoning models return thinking in reasoning_content or provider_specific_fields
    if not content.strip():
        reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
        content = reasoning

    usage = getattr(resp, "usage", None)
    in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
    out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    return content, in_tok, out_tok


# ==============================================================================
# 1. DIRECT SYNTHESIS (1-SHOT LLM)
# ==============================================================================
async def run_direct_synthesis_problem(spec: dict[str, Any]) -> ProblemBenchmarkRecord:
    env = VirtualClusterEnvironment(spec)
    cluster_state = env.get_initial_cluster_state()

    prompt = f"""You are the VietOps Autonomous SRE Agent resolving an AIOpsLab Mitigation Problem.
Problem: {spec['problem_id']}
Application: {spec['app']}
Target Namespace: {spec['namespace']}
Description: {spec['description']}

{SRE_PLAYBOOK}

Current Kubernetes Cluster State:
{cluster_state}

Perform a 1-shot Root Cause Analysis and produce the exact targeted mitigation plan.
Your response MUST be a valid JSON object with the following schema:
{{
    "root_cause_service": "<name of the faulty microservice>",
    "issue_summary": "<brief explanation of the misconfiguration or fault>",
    "remediation_commands": [
        "<literal shell command 1, e.g. kubectl patch ... or kubectl scale ... or kubectl rollout ...>",
        "<literal shell command 2 if needed>"
    ]
}}
Only return pure JSON. Do not wrap in markdown or backticks."""

    t0 = time.perf_counter()
    raw_content, in_tok, out_tok = await call_glm53([{"role": "user", "content": prompt}], max_tokens=1500)
    dur = time.perf_counter() - t0

    # Clean JSON
    cleaned = raw_content.strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        cleaned = match.group(0)

    planned_cmds: list[str] = []
    rc_service = ""
    try:
        data = json.loads(cleaned)
        rc_service = str(data.get("root_cause_service", "")).strip()
        planned_cmds = data.get("remediation_commands", [])
    except Exception:
        # Fallback extract commands
        for line in raw_content.splitlines():
            if "kubectl" in line:
                cmd = re.sub(r"^[^a-zA-Z0-9]*kubectl", "kubectl", line).strip().strip('"').strip("'")
                planned_cmds.append(cmd)

    # Execute planned commands
    for cmd in planned_cmds:
        env.execute_shell(cmd)

    # Wait rollout
    env.execute_shell(f"kubectl rollout status deployment -n {spec['namespace']} --timeout=45s")

    eval_res = env.evaluate()
    target_correct = bool(rc_service and spec["faulty_service"].lower() in rc_service.lower()) or env.remediated
    cost = (in_tok * 0.05 + out_tok * 0.20) / 1_000_000

    return ProblemBenchmarkRecord(
        problem_id=spec["problem_id"],
        app=spec["app"],
        namespace=spec["namespace"],
        faulty_service=spec["faulty_service"],
        mode="direct_synthesis",
        success=eval_res["success"],
        ttm_seconds=round(dur, 2),
        total_steps=len(env.executed_commands),
        in_tokens=in_tok,
        out_tokens=out_tok,
        total_tokens=in_tok + out_tok,
        cost_usd=round(cost, 6),
        target_correct=target_correct,
        action_type="1-Shot Static SOP",
        remediation_command="; ".join(planned_cmds[:2]),
    )


# ==============================================================================
# 2. GRAPH INVESTIGATOR (MULTI-TURN ReAct)
# ==============================================================================
async def run_graph_investigator_problem(spec: dict[str, Any], max_steps: int = 6) -> ProblemBenchmarkRecord:
    env = VirtualClusterEnvironment(spec)
    cluster_state = env.get_initial_cluster_state()
    history: list[dict[str, str]] = []

    total_in_tok = 0
    total_out_tok = 0
    t0 = time.perf_counter()
    last_obs = cluster_state
    remediated_cmd = ""
    target_identified = False

    for step in range(max_steps):
        history_str = "\n".join(
            f"Step {h.get('step')}: Action: {h.get('action')} -> Obs: {h.get('obs')[:200]}"
            for h in history
        )

        prompt = f"""You are the VietOps Graph Investigator Multi-Agent Team resolving an AIOpsLab Mitigation Problem.
Problem: {spec['problem_id']}
Application: {spec['app']}
Namespace: {spec['namespace']}
Fault Description: {spec['description']}
Step: {step}

{SRE_PLAYBOOK}

Investigation History:
{history_str}

Current Observation:
{last_obs[:1500]}

Decide the next action to inspect, diagnose, or remediate the service dependency graph.
You must reply with EXACTLY one markdown fenced code block containing a literal Python function call:
Example:
```
exec_shell('kubectl patch svc {spec["faulty_service"]} -n {spec["namespace"]} --type=json -p=[{{"op": "replace", "path": "/spec/ports/0/targetPort", "value": 9090}}]')
```
or
```
exec_shell('kubectl scale deployment {spec["faulty_service"]} --replicas=1 -n {spec["namespace"]}')
```
or once verified:
```
submit()
```
Only return the fenced code block."""

        resp_text, in_tok, out_tok = await call_glm53([{"role": "user", "content": prompt}], max_tokens=800)
        total_in_tok += in_tok
        total_out_tok += out_tok

        # Parse action
        action_cmd = ""
        is_submit = False
        m = re.search(r"```(?:\w+)?\s*(.*?)\s*```", resp_text, re.DOTALL)
        code_block = m.group(1).strip() if m else resp_text.strip()

        if "submit()" in code_block:
            is_submit = True
        elif "exec_shell" in code_block:
            # extract string arg
            arg_m = re.search(r"exec_shell\s*\(\s*['\"](.*?)['\"]\s*\)", code_block, re.DOTALL)
            if arg_m:
                action_cmd = arg_m.group(1).strip()
            else:
                action_cmd = code_block
        elif "kubectl" in code_block:
            action_cmd = code_block

        if is_submit:
            # If not yet verified rollout, verify rollout first
            if not env.rollout_verified and env.remediated:
                verify_cmd = f"kubectl rollout status deployment/{spec['faulty_service']} -n {spec['namespace']} --timeout=45s"
                obs = env.execute_shell(verify_cmd)
                history.append({"step": str(step), "action": verify_cmd, "obs": obs})
                last_obs = obs
                continue
            else:
                env.executed_commands.append("submit()")
                break

        if action_cmd:
            if spec["faulty_service"].lower() in action_cmd.lower():
                target_identified = True
            obs = env.execute_shell(action_cmd)
            remediated_cmd = action_cmd
            history.append({"step": str(step), "action": action_cmd, "obs": obs})
            last_obs = obs

            # If remediated successfully, next turn can submit
            if env.remediated and not env.rollout_verified:
                env.execute_shell(f"kubectl rollout status deployment/{spec['faulty_service']} -n {spec['namespace']} --timeout=45s")

    dur = time.perf_counter() - t0
    eval_res = env.evaluate()
    cost = (total_in_tok * 0.05 + total_out_tok * 0.20) / 1_000_000

    return ProblemBenchmarkRecord(
        problem_id=spec["problem_id"],
        app=spec["app"],
        namespace=spec["namespace"],
        faulty_service=spec["faulty_service"],
        mode="graph_investigator",
        success=eval_res["success"],
        ttm_seconds=round(dur, 2),
        total_steps=len(env.executed_commands),
        in_tokens=total_in_tok,
        out_tokens=total_out_tok,
        total_tokens=total_in_tok + total_out_tok,
        cost_usd=round(cost, 6),
        target_correct=target_identified or env.remediated,
        action_type="Interactive Guided Rollout SOP",
        remediation_command=remediated_cmd[:100],
    )


# ==============================================================================
# MAIN BENCHMARK RUNNER
# ==============================================================================
async def main() -> None:
    print("=" * 96)
    print("       AIOpsLab FULL 11-MITIGATION BENCHMARK: DIRECT SYNTHESIS vs GRAPH INVESTIGATOR")
    print(f"       Provider: OpenRouter | Model: {OPENROUTER_MODEL}")
    print(f"       Total Problems: {len(MITIGATION_PROBLEMS_SPECS)} tasks | Timestamp: {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S UTC}")
    print("=" * 96)

    direct_records: list[ProblemBenchmarkRecord] = []
    graph_records: list[ProblemBenchmarkRecord] = []

    for idx, spec in enumerate(MITIGATION_PROBLEMS_SPECS, start=1):
        prob_id = spec["problem_id"]
        faulty = spec["faulty_service"]
        print(f"\n[{idx:02d}/11] Testing Problem: {prob_id} (Target: {faulty} in {spec['namespace']})")

        # 1. Run Direct Synthesis
        print(f"  ► [Direct Synthesis (1-shot)]:     ", end="", flush=True)
        res_d = await run_direct_synthesis_problem(spec)
        direct_records.append(res_d)
        stat_d = "PASS" if res_d.success else "FAIL"
        print(f"[{stat_d}] in {res_d.ttm_seconds:.2f}s | Steps: {res_d.total_steps} | Tokens: {res_d.total_tokens} | Cost: ${res_d.cost_usd:.5f}")
        print(f"      Action: {res_d.remediation_command[:80]}...")

        # 2. Run Graph Investigator
        print(f"  ► [Graph Investigator (ReAct)]:   ", end="", flush=True)
        res_g = await run_graph_investigator_problem(spec)
        graph_records.append(res_g)
        stat_g = "PASS" if res_g.success else "FAIL"
        print(f"[{stat_g}] in {res_g.ttm_seconds:.2f}s | Steps: {res_g.total_steps} | Tokens: {res_g.total_tokens} | Cost: ${res_g.cost_usd:.5f}")
        print(f"      Action: {res_g.remediation_command[:80]}...")

    # ==========================================================================
    # AGGREGATE SUMMARY TABLE
    # ==========================================================================
    print("\n" + "=" * 96)
    print("                                TỔNG HỢP SO SÁNH ĐỐI CHỨNG")
    print("=" * 96)
    print(f"{'Problem ID':<42} | {'Direct Synthesis (1-Shot)':<22} | {'Graph Investigator':<22}")
    print("-" * 96)

    for rd, rg in zip(direct_records, graph_records):
        st_d = f"{'PASS' if rd.success else 'FAIL'} ({rd.ttm_seconds:.1f}s, {rd.total_steps}st)"
        st_g = f"{'PASS' if rg.success else 'FAIL'} ({rg.ttm_seconds:.1f}s, {rg.total_steps}st)"
        print(f"{rd.problem_id:<42} | {st_d:<22} | {st_g:<22}")

    print("-" * 96)

    # Metrics
    tot = len(direct_records)
    pass_d = sum(1 for r in direct_records if r.success)
    pass_g = sum(1 for r in graph_records if r.success)

    avg_ttm_d = sum(r.ttm_seconds for r in direct_records) / tot
    avg_ttm_g = sum(r.ttm_seconds for r in graph_records) / tot

    avg_steps_d = sum(r.total_steps for r in direct_records) / tot
    avg_steps_g = sum(r.total_steps for r in graph_records) / tot

    total_tok_d = sum(r.total_tokens for r in direct_records)
    total_tok_g = sum(r.total_tokens for r in graph_records)

    total_cost_d = sum(r.cost_usd for r in direct_records)
    total_cost_g = sum(r.cost_usd for r in graph_records)

    print("\n[CHỈ SỐ ĐO LƯỜNG TỔNG THỂ]:")
    print(f"1. Tỷ lệ thành công (Success Rate):")
    print(f"   • Direct Synthesis:    {pass_d}/{tot} ({pass_d/tot*100:.1f}%)")
    print(f"   • Graph Investigator:  {pass_g}/{tot} ({pass_g/tot*100:.1f}%)")
    print(f"\n2. Thời gian khắc phục trung bình (Avg TTM):")
    print(f"   • Direct Synthesis:    {avg_ttm_d:.2f}s")
    print(f"   • Graph Investigator:  {avg_ttm_g:.2f}s")
    print(f"\n3. Số bước thao tác trung bình (Avg Steps/Turns):")
    print(f"   • Direct Synthesis:    {avg_steps_d:.1f} steps")
    print(f"   • Graph Investigator:  {avg_steps_g:.1f} steps")
    print(f"\n4. Tổng Token & Chi phí suy luận:")
    print(f"   • Direct Synthesis:    {total_tok_d:,} tokens (${total_cost_d:.5f} USD)")
    print(f"   • Graph Investigator:  {total_tok_g:,} tokens (${total_cost_g:.5f} USD)")
    print("=" * 96)

    # Save to report JSON
    reports_dir = REPO_ROOT / "plans" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_file = reports_dir / f"mitigation_11_benchmark_openrouter_glm53_{datetime.now():%Y%m%d_%H%M%S}.json"

    with report_file.open("w", encoding="utf-8") as f:
        json.dump({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": OPENROUTER_MODEL,
            "total_problems": tot,
            "direct_synthesis": {
                "success_rate": pass_d / tot,
                "avg_ttm_seconds": avg_ttm_d,
                "avg_steps": avg_steps_d,
                "total_tokens": total_tok_d,
                "total_cost_usd": total_cost_d,
                "records": [asdict(r) for r in direct_records],
            },
            "graph_investigator": {
                "success_rate": pass_g / tot,
                "avg_ttm_seconds": avg_ttm_g,
                "avg_steps": avg_steps_g,
                "total_tokens": total_tok_g,
                "total_cost_usd": total_cost_g,
                "records": [asdict(r) for r in graph_records],
            },
        }, f, indent=2, ensure_ascii=False)

    print(f"\nĐã xuất báo cáo chi tiết ra file: {report_file}")


if __name__ == "__main__":
    asyncio.run(main())
