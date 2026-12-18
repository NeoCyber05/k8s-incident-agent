from types import SimpleNamespace

import pytest

from k8s_incident_agent.platform_kernel.metrics import AIOPS_REGISTRY
from k8s_incident_agent.rca import providers
from k8s_incident_agent.rca.providers import LiteLlmProvider
from k8s_incident_agent.rca.schemas import RcaAnalysisResult

PAYLOAD = (
    '{"summary": "s", "overall_confidence": 0.9, "root_causes": '
    '[{"rank": 1, "title": "CB-01", "explanation": "e", "confidence": 0.9, "evidence_ids": ["ev-1"]}]}'
)


def tokens(model, direction):
    return AIOPS_REGISTRY.get_sample_value("aiops_llm_tokens_total", {"model": model, "direction": direction}) or 0.0


def requests(model):
    return AIOPS_REGISTRY.get_sample_value("aiops_llm_request_seconds_count", {"model": model}) or 0.0


@pytest.fixture
def fake_litellm(monkeypatch):
    async def acompletion(**kwargs):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=PAYLOAD))],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
        )

    monkeypatch.setattr(providers.litellm, "acompletion", acompletion)


async def test_complete_structured_records_usage(fake_litellm):
    seen = []
    provider = LiteLlmProvider(model="test/usage-a", api_key="k", on_usage=lambda *args: seen.append(args))
    before_in, before_out, before_n = tokens("test/usage-a", "input"), tokens("test/usage-a", "output"), requests("test/usage-a")

    result = await provider.complete_structured(
        messages=[{"role": "user", "content": "x"}], response_model=RcaAnalysisResult, temperature=0, timeout_seconds=5
    )

    assert result.input_tokens == 120 and result.output_tokens == 30
    assert tokens("test/usage-a", "input") - before_in == 120
    assert tokens("test/usage-a", "output") - before_out == 30
    assert requests("test/usage-a") - before_n == 1
    (model, input_tokens, output_tokens, seconds), = seen
    assert (model, input_tokens, output_tokens) == ("test/usage-a", 120, 30) and seconds >= 0


async def test_analyze_records_usage(fake_litellm):
    from datetime import datetime, timezone

    from k8s_incident_agent.alerts.domain import AlertRecord
    from k8s_incident_agent.rca.evidence import EvidenceBundle

    alert = AlertRecord.raise_alert("fp", "ITSCameraOffline", "CAM-01", "dev", "critical", datetime.now(timezone.utc))
    bundle = EvidenceBundle(alert_id=alert.id, window={"start": "2026-01-01T00:00:00+00:00", "end": "2026-01-01T00:10:00+00:00"})
    before = tokens("test/usage-b", "input")
    await LiteLlmProvider(model="test/usage-b", api_key="k").analyze(alert, bundle)
    assert tokens("test/usage-b", "input") - before == 120


async def test_missing_usage_is_zero(monkeypatch):
    async def acompletion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=PAYLOAD))], usage=None)

    monkeypatch.setattr(providers.litellm, "acompletion", acompletion)
    before = requests("test/usage-c")
    await LiteLlmProvider(model="test/usage-c", api_key="k").complete_structured(
        messages=[], response_model=RcaAnalysisResult, temperature=0, timeout_seconds=5
    )
    assert requests("test/usage-c") - before == 1
    assert tokens("test/usage-c", "input") == 0
