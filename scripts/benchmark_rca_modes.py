"""Benchmark comparison between GALA+ RCA investigation modes:
`direct_synthesis` (1-shot Direct Synthesis) vs `graph_investigator` (Multi-Agent ReAct Team)
using configured Gemini LLM.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "src" / "backend"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))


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
class LlmCallRecord:
    model: str
    input_tokens: int
    output_tokens: int
    duration_s: float


@dataclass
class ScenarioResult:
    scenario_id: str
    description: str
    mode: str
    status: str
    expected_root_cause: str
    identified_root_cause: str | None
    is_accurate: bool
    healthy_callee_protected: bool | None
    duration_s: float
    llm_calls_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    causal_chain: list[dict[str, str]]
    supporting_evidence_count: int
    used_fallback: bool
    summary: str
    root_cause_explanation: str
    llm_calls: list[LlmCallRecord] = field(default_factory=list)


def load_gala_fixture(fixture_path: Path):
    from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
    from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem

    with fixture_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    obs = data["observations"]
    alert_raw = obs["alert"]
    labels = dict(alert_raw.get("labels", {}))
    labels["target_id"] = alert_raw.get("target_id", "hotel-reservation")

    alert = AlertRecord(
        id=alert_raw["id"],
        fingerprint=alert_raw["fingerprint"],
        alert_name=alert_raw.get("rule_name", "TestAlert"),
        service=labels.get("service", "frontend"),
        environment=labels.get("env", "production"),
        severity=alert_raw.get("severity", "critical"),
        status=AlertStatus.FIRING,
        starts_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        labels=labels,
        annotations=alert_raw.get("annotations", {}),
    )

    items = [
        EvidenceItem(
            id=item["id"],
            type=item["type"],
            query_template_id=item["query_template_id"],
            parameters=item["parameters"],
            time_range=item["time_range"],
            checksum=item["checksum"],
            redacted_excerpt=item["redacted_excerpt"],
            parsed=item["parsed"],
        )
        for item in obs["evidence_items"]
    ]

    bundle = EvidenceBundle(
        alert_id=alert.id,
        window={"start": "2026-09-23T09:40:00Z", "end": "2026-09-23T10:05:00Z"},
        items=items,
    )
    return alert, bundle, data.get("expected", {}), data.get("description", "")


async def run_scenario_benchmark(
    fixture_path: Path,
    mode: str,
) -> ScenarioResult:
    from k8s_incident_agent.agent.gala.config import GalaConfig
    from k8s_incident_agent.agent.gala.runner import run_gala_graph
    from k8s_incident_agent.agent.tools.base import ToolRegistry
    from k8s_incident_agent.rca.evidence import EvidenceCollector
    from k8s_incident_agent.rca.providers import LiteLlmProvider
    from k8s_incident_agent.rca.trace import TraceRecorder

    alert, bundle, expected, desc = load_gala_fixture(fixture_path)
    scenario_id = fixture_path.stem

    llm_calls: list[LlmCallRecord] = []

    def on_usage(model: str, in_tok: int, out_tok: int, dur: float) -> None:
        llm_calls.append(LlmCallRecord(model=model, input_tokens=in_tok, output_tokens=out_tok, duration_s=dur))

    provider = LiteLlmProvider(on_usage=on_usage)
    collector = EvidenceCollector(None, None, None)
    config = GalaConfig(investigation_mode=mode)
    recorder = TraceRecorder()
    tools = ToolRegistry()

    start_time = time.perf_counter()
    res = await run_gala_graph(
        alert=alert,
        evidence_collector=collector,
        llm_provider=provider,
        bundle=bundle,
        config=config,
        trace_recorder=recorder,
        tool_registry=tools,
    )
    duration_s = time.perf_counter() - start_time

    status = res.get("status", "unknown")
    analysis = res.get("analysis_result")

    identified_service = None
    explanation = ""
    summary = ""
    causal_chain_data: list[dict[str, str]] = []
    used_fallback = False
    evidence_count = 0

    if analysis and analysis.root_causes:
        top_rc = analysis.root_causes[0]
        identified_service = getattr(top_rc, "service", None) or top_rc.title
        explanation = top_rc.explanation or ""
        summary = analysis.summary or ""
        evidence_count = len(top_rc.evidence_ids)
        if hasattr(top_rc, "causal_chain"):
            for step in top_rc.causal_chain:
                causal_chain_data.append({
                    "from_node": step.from_node,
                    "to_node": step.to_node,
                    "mechanism": step.mechanism,
                })
        used_fallback = "Deterministic Fallback" in summary or "deterministic fallback" in explanation.lower()
    else:
        summary = res.get("error") or "No root causes produced"

    expected_service = expected.get("root_cause_service", "")
    callee_healthy = expected.get("callee_healthy")

    is_accurate = False
    if identified_service and expected_service:
        is_accurate = expected_service.lower() in identified_service.lower()

    healthy_callee_protected = None
    if callee_healthy and identified_service:
        healthy_callee_protected = callee_healthy.lower() not in identified_service.lower()

    total_in = sum(c.input_tokens for c in llm_calls)
    total_out = sum(c.output_tokens for c in llm_calls)
    total_tok = total_in + total_out

    # Gemini 2.5 Flash pricing: $0.075 / 1M input, $0.30 / 1M output
    cost = (total_in * 0.075 / 1_000_000) + (total_out * 0.30 / 1_000_000)

    return ScenarioResult(
        scenario_id=scenario_id,
        description=desc,
        mode=mode,
        status=status,
        expected_root_cause=expected_service,
        identified_root_cause=identified_service,
        is_accurate=is_accurate,
        healthy_callee_protected=healthy_callee_protected,
        duration_s=round(duration_s, 2),
        llm_calls_count=len(llm_calls),
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        total_tokens=total_tok,
        estimated_cost_usd=round(cost, 6),
        causal_chain=causal_chain_data,
        supporting_evidence_count=evidence_count,
        used_fallback=used_fallback,
        summary=summary,
        root_cause_explanation=explanation,
        llm_calls=llm_calls,
    )


async def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    fixtures_dir = REPO_ROOT / "tests" / "fixtures" / "gala"
    fixtures = sorted(fixtures_dir.glob("*.json"))

    if not fixtures:
        print("No fixtures found in tests/fixtures/gala")
        return

    modes = ["direct_synthesis", "graph_investigator"]
    results: list[ScenarioResult] = []

    print("================================================================================")
    print("      AIOpsLab / GALA+ RCA BENCHMARK: direct_synthesis vs graph_investigator     ")
    print(f"      Model: {os.environ.get('LLM_MODEL', 'gemini/gemini-2.5-flash')}           ")
    print("================================================================================\n")

    for fix in fixtures:
        for mode in modes:
            print(f"[RUNNING] Fixture: {fix.name} | Mode: {mode} ...", end=" ", flush=True)
            res = await run_scenario_benchmark(fix, mode)
            results.append(res)
            acc_str = "SUCCESS" if res.is_accurate else "FAILED"
            print(f"[{acc_str}] in {res.duration_s}s | Calls: {res.llm_calls_count} | Tokens: {res.total_tokens}")

    # Output detailed report
    output_dir = REPO_ROOT / "plans" / "reports"
    output_dir.mkdir(parents=True, exist_ok=True)
    report_file = output_dir / f"rca_benchmark_comparison_{datetime.now():%Y%m%d_%H%M%S}.json"

    with report_file.open("w", encoding="utf-8") as f:
        json.dump([asdict(r) for r in results], f, indent=2, ensure_ascii=False)

    print("\nBenchmark finished successfully. Results saved to:", report_file)


if __name__ == "__main__":
    asyncio.run(main())
