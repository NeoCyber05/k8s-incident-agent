import json
from types import SimpleNamespace

import pytest

from k8s_incident_agent.llm.runtime import LlmConnection
from k8s_incident_agent.logformats import infer_llm
from k8s_incident_agent.logformats.infer_llm import LlmInferenceError, LlmOutputError, infer_with_llm
from k8s_incident_agent.logformats.preview import shutdown_preview_pool
from k8s_incident_agent.logformats.safety import MAX_LLM_RECORDS

RECORDS = [f"2026-10-11 10:00:0{i} [worker-{i}] boom password=hunter2" for i in range(5)] * 3
GOOD = {
    "parser_expression": r"^(?P<timestamp>\S+ \S+) \[(?P<thread>[^\]]+)\] (?P<message>(?s:.*))$",
    "field_mapping": {"timestamp": "timestamp", "message": "message"},
}


@pytest.fixture(autouse=True, scope="module")
def _pool():
    yield
    shutdown_preview_pool()


@pytest.fixture(autouse=True)
def connection(monkeypatch):
    async def resolve(**_kwargs):
        return LlmConnection("openai_compatible", "test-model", "key", "http://llm", 5.0, "database")

    monkeypatch.setattr(infer_llm, "resolve_llm_for", resolve)


def completion_returning(content, captured=None):
    async def completion(**kwargs):
        if captured is not None:
            captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    return completion


async def test_valid_answer_becomes_scored_candidate_and_prompt_is_bounded_and_redacted():
    captured = {}
    result = await infer_with_llm(RECORDS, completion=completion_returning(json.dumps(GOOD), captured))
    assert result.detector_id == "llm" and result.parser == "regexp"
    assert result.match_ratio == 1.0
    prompt = captured["messages"][1]["content"]
    assert "hunter2" not in prompt
    assert prompt.count("[worker-") == MAX_LLM_RECORDS
    assert captured["model"] == "openai/test-model"


@pytest.mark.parametrize(
    "content,message",
    [
        ("not json", "JSON"),
        (json.dumps({"parser_expression": 5, "field_mapping": {}}), "parser_expression"),
        (json.dumps({**GOOD, "parser_expression": r"^(?=x)(?P<message>.*)$"}), "RE2"),
        (json.dumps({**GOOD, "parser_expression": r"^(?P<message>(a+)+)$", "field_mapping": {"message": "message"}}), "nested"),
        (json.dumps({**GOOD, "field_mapping": {"severity": "missing"}}), "named parser group"),
    ],
)
async def test_bad_answers_are_rejected(content, message):
    with pytest.raises(LlmOutputError, match=message):
        await infer_with_llm(RECORDS, completion=completion_returning(content))


async def test_provider_failure_is_reported_as_inference_error():
    async def failing(**_kwargs):
        raise RuntimeError("upstream 500")

    with pytest.raises(LlmInferenceError, match="RuntimeError"):
        await infer_with_llm(RECORDS, completion=failing)
