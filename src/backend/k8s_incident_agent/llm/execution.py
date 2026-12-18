"""Credential-free execution snapshot transitions shared by provider adapters."""

from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot


def record_attempt(snapshot: LlmExecutionSnapshot | None) -> LlmExecutionSnapshot | None:
    if snapshot is None:
        return None
    return snapshot.model_copy(update={"invocation_status": "attempted"})


def record_response(
    snapshot: LlmExecutionSnapshot | None,
    response_model: str | None = None,
) -> LlmExecutionSnapshot | None:
    if snapshot is None:
        return None
    models = list(snapshot.response_models)
    if response_model and response_model.strip() and response_model.strip() not in models:
        models.append(response_model.strip()[:256])
    return snapshot.model_copy(update={"invocation_status": "responded", "response_models": models[:16]})
