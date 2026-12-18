import pytest
from pydantic import ValidationError

from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, LlmSelection


def test_selection_does_not_accept_connection_credentials():
    with pytest.raises(ValidationError):
        LlmSelection(
            connection_id="11111111-1111-4111-8111-111111111111",
            model="gateway-chat",
            api_key="should-never-be-accepted",
        )


def test_execution_snapshot_is_safe_metadata_only():
    snapshot = LlmExecutionSnapshot(
        purpose="assistant",
        connection_id="11111111-1111-4111-8111-111111111111",
        connection_name="Custom Gateway",
        provider="openai_compatible",
        requested_model="gateway-chat",
        response_models=[],
        selection_source="session",
        connection_revision=1,
        binding_revision=1,
        session_revision=2,
        resolved_at="2026-10-11T00:00:00Z",
    )

    serialized = snapshot.model_dump(mode="json")
    assert serialized["provider"] == "openai_compatible"
    assert serialized["requested_model"] == "gateway-chat"
    assert "api_key" not in serialized
    assert "base_url" not in serialized


def test_selection_rejects_blank_model():
    with pytest.raises(ValidationError):
        LlmSelection(
            connection_id="11111111-1111-4111-8111-111111111111",
            model="   ",
        )
