from datetime import datetime, timezone

from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot
from k8s_incident_agent.llm.usage import execution_view


def test_legacy_run_does_not_invent_provider_or_model():
    assert execution_view(None) is None
    assert execution_view({"provider": "old-model", "model": "old-model"}) is None


def test_execution_projection_keeps_alias_and_response_model_but_drops_unknown_fields():
    snapshot = {
        "purpose": "rca",
        "connection_id": "f4f794b6-701e-4e91-8e33-92a6022e4f58",
        "connection_name": "Gateway",
        "provider": "openai_compatible",
        "requested_model": "gateway-alias",
        "response_models": ["upstream-model"],
        "selection_source": "purpose",
        "connection_revision": 2,
        "binding_revision": 3,
        "resolved_at": datetime.now(timezone.utc).isoformat(),
        "invocation_status": "responded",
        "api_key": "must-never-project",
        "base_url": "https://gateway.example/v1",
    }
    projected = execution_view(snapshot)
    assert projected is not None
    assert projected.requested_model == "gateway-alias"
    assert projected.response_models == ["upstream-model"]
    assert "api_key" not in projected.model_dump()
    assert "base_url" not in projected.model_dump()
