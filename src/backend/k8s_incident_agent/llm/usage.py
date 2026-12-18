"""Admin projections separating configured routes from persisted invocations."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.llm.bindings import LlmBindingsService
from k8s_incident_agent.llm.consumers import CONSUMERS
from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, LlmPurpose
from k8s_incident_agent.llm.routing import resolve_llm_for_purpose
from k8s_incident_agent.platform_kernel.errors import DomainError

_SNAPSHOT_FIELDS = set(LlmExecutionSnapshot.model_fields)


def execution_view(snapshot: dict[str, Any] | None) -> LlmExecutionSnapshot | None:
    """Validate and project only known public fields; never infer legacy history."""
    if not snapshot or not isinstance(snapshot, dict):
        return None
    try:
        return LlmExecutionSnapshot.model_validate({key: value for key, value in snapshot.items() if key in _SNAPSHOT_FIELDS})
    except Exception:
        return None


class LlmUsageService:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.db = session

    async def summary(self) -> dict[str, Any]:
        bindings = await LlmBindingsService(self.db).list()
        configured = {}
        for purpose in ("assistant", "rca", "agent"):
            try:
                configured[purpose] = (await resolve_llm_for_purpose(purpose, db=self.db)).snapshot
            except DomainError:
                configured[purpose] = None

        chat_run_doc = None
        title_session_doc = None
        rca_run_doc = None

        if hasattr(self.db, "__getitem__"):
            chat_run_doc = await self.db["chat_runs"].find_one(
                {"llm_execution": {"$ne": None}},
                sort=[("started_at", -1), ("_id", -1)],
            )
            title_session_doc = await self.db["chat_sessions"].find_one(
                {"llm_title_execution": {"$ne": None}},
                sort=[("updated_at", -1), ("_id", -1)],
            )
            rca_run_doc = await self.db["rca_runs"].find_one(
                {"llm_execution": {"$ne": None}},
                sort=[("started_at", -1), ("_id", -1)],
            )

        latest = {
            "assistant_chat": execution_view(chat_run_doc.get("llm_execution")) if chat_run_doc else None,
            "session_title": execution_view(title_session_doc.get("llm_title_execution")) if title_session_doc else None,
            "rca": execution_view(rca_run_doc.get("llm_execution")) if rca_run_doc else None,
            "rca_investigator": execution_view(rca_run_doc.get("llm_execution")) if rca_run_doc else None,
            "rca_remediation": execution_view(rca_run_doc.get("llm_execution")) if rca_run_doc else None,
            "autonomous_agent": None,
        }
        rca_run_id = str(rca_run_doc["_id"]) if rca_run_doc else None
        consumers = []
        for consumer in CONSUMERS:
            purpose = consumer["purpose"]
            consumers.append({
                **consumer,
                "configured": configured.get(purpose),
                "last_execution": latest[consumer["id"]],
                "parent_run_id": rca_run_id if consumer["inherits_from"] == "rca" and rca_run_doc else None,
            })
        return {"bindings": bindings, "consumers": consumers}
