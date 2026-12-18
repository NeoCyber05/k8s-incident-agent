"""Persist and reload legacy persistence models through the production MongoDB mappers.

Tests written against the SQL schema build rows with the ``*Model`` dataclasses.
``seed`` stores them exactly as the application would (model -> domain ->
document mapper), and ``fetch`` reads one back as the same model type, so those
tests keep their fixtures while exercising the real MongoDB documents.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from k8s_incident_agent.actions import documents as action_docs
from k8s_incident_agent.actions.models import ActionApprovalModel, ActionExecutionModel, ActionRequestModel
from k8s_incident_agent.alerts.documents import alert_from_document, alert_to_document
from k8s_incident_agent.alerts.persistence import AlertRecordModel
from k8s_incident_agent.chat_sessions import documents as chat_docs
from k8s_incident_agent.chat_sessions.persistence import (
    ChatChannelBindingModel,
    ChatMessageModel,
    ChatRunModel,
    ChatSessionEventModel,
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
)
from k8s_incident_agent.lab.documents import lab_run_from_document, lab_run_to_document
from k8s_incident_agent.lab.models import LabRunModel
from k8s_incident_agent.notifications import documents as notification_docs
from k8s_incident_agent.notifications.persistence import NotificationAttemptModel, NotificationThreadModel
from k8s_incident_agent.rca.documents import document_to_rca_run, rca_run_to_document
from k8s_incident_agent.rca.persistence import RcaRunModel


@dataclass(frozen=True)
class _Mapping:
    collection: str
    to_document: Callable[[Any], dict[str, Any]]
    from_document: Callable[[dict[str, Any]], Any]
    key: Callable[[Any], Any] = lambda key: key


def _composite(key: Any) -> str:
    return f"{key[0]}:{key[1]}" if isinstance(key, tuple) else key


MAPPINGS: dict[type, _Mapping] = {
    AlertRecordModel: _Mapping("alerts", alert_to_document, alert_from_document),
    IncidentCaseModel: _Mapping("incidents", chat_docs.incident_to_document, chat_docs.incident_from_document),
    IncidentAlertModel: _Mapping(
        "incident_alerts", chat_docs.incident_alert_to_document, chat_docs.incident_alert_from_document, _composite
    ),
    ChatSessionModel: _Mapping("chat_sessions", chat_docs.chat_session_to_document, chat_docs.chat_session_from_document),
    ChatMessageModel: _Mapping("chat_messages", chat_docs.chat_message_to_document, chat_docs.chat_message_from_document),
    ChatRunModel: _Mapping("chat_runs", chat_docs.chat_run_to_document, chat_docs.chat_run_from_document),
    ChatSessionEventModel: _Mapping(
        "chat_session_events", chat_docs.chat_session_event_to_document, chat_docs.chat_session_event_from_document
    ),
    ChatChannelBindingModel: _Mapping(
        "chat_channel_bindings", chat_docs.chat_channel_binding_to_document, chat_docs.chat_channel_binding_from_document
    ),
    RcaRunModel: _Mapping("rca_runs", rca_run_to_document, document_to_rca_run),
    NotificationAttemptModel: _Mapping(
        "notification_attempts",
        notification_docs.notification_attempt_to_document,
        notification_docs.document_to_notification_attempt,
    ),
    NotificationThreadModel: _Mapping(
        "notification_threads",
        notification_docs.notification_thread_to_document,
        notification_docs.document_to_notification_thread,
    ),
    LabRunModel: _Mapping("lab_runs", lab_run_to_document, lab_run_from_document),
    ActionRequestModel: _Mapping(
        "action_requests", action_docs.action_request_to_document, action_docs.document_to_action_request
    ),
}


# Models handed out by fetch/all_of per database, re-saved by flush() like an ORM session.
_TRACKED: dict[int, list[Any]] = {}


def _track(db: Any, models: Iterable[Any]) -> None:
    tracked = _TRACKED.setdefault(id(db), [])
    for model in models:
        if type(model) in MAPPINGS and all(item is not model for item in tracked):
            tracked.append(model)


async def flush(db: Any) -> None:
    """Persist every model fetched from ``db`` since the last flush (mutations included)."""
    await seed(db, *_TRACKED.pop(id(db), []))


def _flatten(models: Iterable[Any]) -> list[Any]:
    flat: list[Any] = []
    for model in models:
        if isinstance(model, (list, tuple)):
            flat.extend(_flatten(model))
        else:
            flat.append(model)
    return flat


async def seed(db: Any, *models: Any) -> None:
    """Upsert each model as the application would store it."""
    for model in _flatten(models):
        if isinstance(model, ActionApprovalModel):
            # Approvals live inside their action request document.
            doc = action_docs.action_approval_to_document(model.action_request_id, model.to_domain())
            await db.action_requests.update_one({"_id": model.action_request_id}, {"$set": {"approval": doc}})
            continue
        if isinstance(model, ActionExecutionModel):
            doc = action_docs.action_execution_to_document(model.action_request_id, model.to_domain())
            await db.action_executions.replace_one({"_id": doc["_id"]}, doc, upsert=True)
            continue
        mapping = MAPPINGS[type(model)]
        doc = mapping.to_document(model.to_domain())
        await db[mapping.collection].replace_one({"_id": doc["_id"]}, doc, upsert=True)


async def fetch(db: Any, model_type: type, key: Any) -> Any:
    """Load one stored row back as ``model_type`` (``None`` when missing)."""
    mapping = MAPPINGS[model_type]
    doc = await db[mapping.collection].find_one({"_id": mapping.key(key)})
    if doc is None:
        return None
    model = _as_model(model_type, mapping.from_document(doc))
    _track(db, [model])
    return model


async def all_of(db: Any, model_type: type, query: dict[str, Any] | None = None) -> list[Any]:
    """Every stored row of ``model_type`` matching ``query``, as models."""
    mapping = MAPPINGS[model_type]
    models = [_as_model(model_type, mapping.from_document(doc)) async for doc in db[mapping.collection].find(query or {})]
    _track(db, models)
    return models


def _as_model(model_type: type, domain: Any) -> Any:
    # Some models only map one way; the domain entity carries the same attributes.
    from_domain = getattr(model_type, "from_domain", None)
    return from_domain(domain) if from_domain is not None else domain
