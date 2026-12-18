import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Union
import uuid

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.platform_kernel.live_events import publish_live_event
from k8s_incident_agent.rca.documents import (
    document_to_evidence,
    document_to_rca_run,
    document_to_report,
    ensure_utc,
    evidence_to_document,
    rca_run_to_document,
    report_to_document,
)
from k8s_incident_agent.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.schema import (
    RCA_EVIDENCE_COLLECTION,
    RCA_RUNS_COLLECTION,
    RCA_TRACE_EVENTS_COLLECTION,
)
from k8s_incident_agent.rca.trace import trace_event_to_dict

DEFAULT_CLAIM_LEASE_SECONDS = 300


class RcaRepository:
    def __init__(self, session_or_db: Any):
        self.db: Any = session_or_db
        self.session: Any = None
        self._runs_col = self.db[RCA_RUNS_COLLECTION]
        self._evidences_col = self.db[RCA_EVIDENCE_COLLECTION]
        self._traces_col = self.db[RCA_TRACE_EVENTS_COLLECTION]

    async def get_run_by_id(self, run_id: str) -> Optional[RcaRun]:
        doc = await self._runs_col.find_one({"_id": run_id})
        if doc is None:
            return None
        ev_docs = await self._evidences_col.find({"run_id": run_id}).to_list(length=None)
        evidences = [document_to_evidence(d) for d in ev_docs]
        return document_to_rca_run(doc, evidences=evidences)

    async def get_by_id(self, run_id: str) -> Optional[RcaRun]:
        return await self.get_run_by_id(run_id)

    async def get_latest_run_for_alert(self, alert_id: str) -> Optional[RcaRun]:
        doc = await self._runs_col.find_one(
            {"alert_id": alert_id},
            sort=[("analysis_version", -1)],
        )
        if doc is None:
            return None
        ev_docs = await self._evidences_col.find({"run_id": doc["_id"]}).to_list(length=None)
        evidences = [document_to_evidence(d) for d in ev_docs]
        return document_to_rca_run(doc, evidences=evidences)

    async def get_next_analysis_version(self, alert_id: str) -> int:
        doc = await self._runs_col.find_one(
            {"alert_id": alert_id},
            sort=[("analysis_version", -1)],
            projection={"analysis_version": 1},
        )
        if doc is None:
            return 1
        return int(doc.get("analysis_version", 0)) + 1

    async def claim_due(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> list[RcaRun]:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        lease_expires = now_utc + timedelta(seconds=lease_seconds)
        claimed_items: list[RcaRun] = []
        for _ in range(limit):
            token = uuid.uuid4().hex
            doc = await self._runs_col.find_one_and_update(
                {
                    "state": RcaState.QUEUED.value,
                    "available_at": {"$lte": now_utc},
                },
                {
                    "$set": {
                        "state": RcaState.COLLECTING_CONTEXT.value,
                        "claim_token": token,
                        "claimed_by": worker_id,
                        "claimed_at": now_utc,
                        "lease_expires_at": lease_expires,
                        "updated_at": now_utc,
                    },
                    "$inc": {"attempt": 1},
                },
                sort=[("available_at", 1), ("started_at", 1), ("_id", 1)],
                return_document=ReturnDocument.AFTER,
            )
            if doc is None:
                break
            ev_docs = await self._evidences_col.find({"run_id": doc["_id"]}).to_list(length=None)
            evidences = [document_to_evidence(d) for d in ev_docs]
            claimed_items.append(document_to_rca_run(doc, evidences=evidences))
        return claimed_items

    async def claim_due_batch(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> list[RcaRun]:
        return await self.claim_due(worker_id=worker_id, now=now, lease_seconds=lease_seconds, limit=limit)

    async def claim_next_run(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> Optional[RcaRun]:
        runs = await self.claim_due(worker_id=worker_id, now=now, lease_seconds=lease_seconds, limit=1)
        return runs[0] if runs else None

    async def next_due_at(self) -> Optional[datetime]:
        doc = await self._runs_col.find_one(
            {"state": RcaState.QUEUED.value},
            sort=[("available_at", 1)],
            projection={"available_at": 1},
        )
        if doc is None:
            return None
        return ensure_utc(doc.get("available_at"))

    async def renew_lease(
        self,
        work_id: str,
        claim_token: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        res = await self._runs_col.update_one(
            {
                "_id": work_id,
                "claim_token": claim_token,
                "state": {
                    "$in": [
                        RcaState.COLLECTING_CONTEXT.value,
                        RcaState.ANALYZING.value,
                    ]
                },
            },
            {
                "$set": {
                    "lease_expires_at": now_utc + timedelta(seconds=lease_seconds),
                    "updated_at": now_utc,
                }
            },
        )
        return res.modified_count == 1

    async def recover_expired_leases(self, now: datetime) -> int:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        res = await self._runs_col.update_many(
            {
                "state": {
                    "$in": [
                        RcaState.COLLECTING_CONTEXT.value,
                        RcaState.ANALYZING.value,
                    ]
                },
                "lease_expires_at": {"$ne": None, "$lte": now_utc},
            },
            {
                "$set": {
                    "state": RcaState.QUEUED.value,
                    "claim_token": None,
                    "claimed_by": None,
                    "claimed_at": None,
                    "lease_expires_at": None,
                    "updated_at": now_utc,
                }
            },
        )
        return res.modified_count

    async def recover_stale_runs(self, now: datetime) -> int:
        return await self.recover_expired_leases(now)

    async def transition_analyzing_fenced(
        self,
        run_id: str,
        claim_token: str,
        now: datetime,
    ) -> bool:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        res = await self._runs_col.update_one(
            {
                "_id": run_id,
                "claim_token": claim_token,
                "state": RcaState.COLLECTING_CONTEXT.value,
            },
            {
                "$set": {
                    "state": RcaState.ANALYZING.value,
                    "updated_at": now_utc,
                }
            },
        )
        return res.modified_count == 1

    async def save_execution_fenced(self, run_id: str, claim_token: str, snapshot: dict[str, Any]) -> bool:
        now_utc = datetime.now(timezone.utc)
        res = await self._runs_col.update_one(
            {
                "_id": run_id,
                "claim_token": claim_token,
                "state": {
                    "$in": [
                        RcaState.COLLECTING_CONTEXT.value,
                        RcaState.ANALYZING.value,
                    ]
                },
            },
            {"$set": {"llm_execution": snapshot, "updated_at": now_utc}},
        )
        return res.modified_count == 1

    async def complete_run_fenced(
        self,
        run_id: str,
        claim_token: str,
        state: RcaState,
        now: datetime,
        completed_at: Optional[datetime] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        error_code: Optional[str] = None,
        last_error: Optional[str] = None,
        summary: Optional[str] = None,
        error: Optional[str] = None,
        llm_execution: Optional[dict[str, Any]] = None,
    ) -> bool:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        values: dict[str, Any] = {
            "state": state.value if isinstance(state, RcaState) else state,
            "claim_token": None,
            "claimed_by": None,
            "claimed_at": None,
            "lease_expires_at": None,
            "updated_at": now_utc,
            "completed_at": ensure_utc(completed_at) or now_utc,
        }
        if provider is not None:
            values["provider"] = provider
        if model is not None:
            values["model"] = model
        if llm_execution is not None:
            values["llm_execution"] = llm_execution
        if error_code is not None:
            values["error_code"] = error_code
        if last_error is not None:
            values["last_error"] = last_error
        elif error is not None:
            values["last_error"] = error

        res = await self._runs_col.update_one(
            {
                "_id": run_id,
                "claim_token": claim_token,
                "state": {
                    "$in": [
                        RcaState.COLLECTING_CONTEXT.value,
                        RcaState.ANALYZING.value,
                    ]
                },
            },
            {"$set": values},
        )
        return res.modified_count == 1

    async def claim_next_queued(self) -> Optional[RcaRun]:
        now_utc = datetime.now(timezone.utc)
        token = uuid.uuid4().hex
        lease_expires = now_utc + timedelta(seconds=DEFAULT_CLAIM_LEASE_SECONDS)
        doc = await self._runs_col.find_one_and_update(
            {"state": RcaState.QUEUED.value},
            {
                "$set": {
                    "state": RcaState.COLLECTING_CONTEXT.value,
                    "claimed_at": now_utc,
                    "claim_token": token,
                    "lease_expires_at": lease_expires,
                    "updated_at": now_utc,
                },
                "$inc": {"attempt": 1},
            },
            sort=[("started_at", 1), ("_id", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None
        ev_docs = await self._evidences_col.find({"run_id": doc["_id"]}).to_list(length=None)
        evidences = [document_to_evidence(d) for d in ev_docs]
        return document_to_rca_run(doc, evidences=evidences)

    async def claim_oldest_queued(self) -> Optional[RcaRun]:
        return await self.claim_next_queued()

    async def claim_next_queued_run(self) -> Optional[RcaRun]:
        return await self.claim_next_queued()

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        res = await self._runs_col.update_many(
            {
                "state": {
                    "$in": [
                        RcaState.COLLECTING_CONTEXT.value,
                        RcaState.ANALYZING.value,
                    ]
                },
                "$or": [
                    {"claimed_at": None},
                    {"claimed_at": {"$lt": cutoff}},
                ],
            },
            {
                "$set": {
                    "state": RcaState.QUEUED.value,
                    "claimed_at": None,
                }
            },
        )
        return res.modified_count

    async def claim_queued_run(self, run_id: str) -> Optional[RcaRun]:
        now_utc = datetime.now(timezone.utc)
        token = uuid.uuid4().hex
        lease_expires = now_utc + timedelta(seconds=DEFAULT_CLAIM_LEASE_SECONDS)
        doc = await self._runs_col.find_one_and_update(
            {"_id": run_id, "state": RcaState.QUEUED.value},
            {
                "$set": {
                    "state": RcaState.COLLECTING_CONTEXT.value,
                    "claimed_at": now_utc,
                    "claim_token": token,
                    "lease_expires_at": lease_expires,
                    "updated_at": now_utc,
                },
                "$inc": {"attempt": 1},
            },
            return_document=ReturnDocument.AFTER,
        )
        if doc is None:
            return None
        ev_docs = await self._evidences_col.find({"run_id": run_id}).to_list(length=None)
        evidences = [document_to_evidence(d) for d in ev_docs]
        return document_to_rca_run(doc, evidences=evidences)

    async def save_run(self, entity: RcaRun, session: AsyncClientSession | None = None) -> None:
        doc = rca_run_to_document(entity)
        await self._runs_col.replace_one(
            {"_id": entity.id},
            doc,
            upsert=True,
            session=session,
        )
        await publish_live_event(
            self.db,
            session,
            "rca.updated",
            {
                "run_id": entity.id,
                "alert_id": entity.alert_id,
                "state": entity.state.value if isinstance(entity.state, RcaState) else entity.state,
            },
        )

    async def save_evidences(
        self,
        evidences: List[EvidenceReference],
        session: AsyncClientSession | None = None,
    ) -> Dict[str, str]:
        if not evidences:
            return {}

        id_mapping: Dict[str, str] = {}
        for ev in evidences:
            original_id = ev.id
            # Collectors derive evidence IDs from the query, so a re-analysis (or another
            # alert on the same service) produces the same ID. Upsert only within this run;
            # an ID owned by another run gets a run-scoped ID instead of stealing its row.
            candidates = [original_id, f"{original_id}-{ev.run_id[:8]}"]
            candidates.extend(f"{original_id}-{uuid.uuid4().hex[:8]}" for _ in range(3))
            for candidate in candidates:
                ev.id = candidate
                try:
                    await self._evidences_col.replace_one(
                        {"_id": candidate, "run_id": ev.run_id},
                        evidence_to_document(ev),
                        upsert=True,
                        session=session,
                    )
                    break
                except DuplicateKeyError:
                    continue
            else:
                ev.id = original_id
                raise RuntimeError(f"could not allocate a unique evidence id for {original_id}")
            id_mapping[original_id] = ev.id
        return id_mapping

    async def save_report(
        self,
        report: RcaReport,
        session: AsyncClientSession | None = None,
    ) -> None:
        rep_doc = report_to_document(report)
        await self._runs_col.update_one(
            {"_id": report.run_id},
            {
                "$set": {
                    "report": rep_doc,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            session=session,
        )
