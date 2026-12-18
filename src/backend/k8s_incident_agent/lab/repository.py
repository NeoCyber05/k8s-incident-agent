"""Dual-mode (PostgreSQL/SQLAlchemy and MongoDB) repository for durable lab runs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from k8s_incident_agent.platform_kernel.mongo import commit_unit, rollback_unit
and_ = or_ = select = update = None
IntegrityError = Exception
AsyncSession = Any

from k8s_incident_agent.lab.documents import LAB_RUNS_COLLECTION, lab_run_from_document, lab_run_to_document
from k8s_incident_agent.lab.domain import ObservationSnapshot, ProgressEvent
from k8s_incident_agent.lab.models import LabRun, LabRunModel, LabRunState, TERMINAL_STATES

ACTIVE_STATES = tuple(state.value for state in LabRunState if state not in TERMINAL_STATES)
DEFAULT_CLAIM_LEASE_SECONDS = 120

# Fields that identify "the same logical request" for idempotency-key payload
# comparison. Two creates with the same idempotency_key but a different
# signature are a client bug (different payload reusing a key) and must 409,
# not silently return the first run.
_PAYLOAD_IDENTITY_FIELDS = (
    "suite_id",
    "scenario_id",
    "domain",
    "runtime_kind",
    "target_kind",
    "target_id",
    "application_id",
    "namespace",
    "telemetry_source",
    "environment",
    "execution_mode",
    "problem_id",
    "scope_key",
)


def _payload_signature(run: LabRun) -> tuple[Any, ...]:
    return tuple(getattr(run, field_name) for field_name in _PAYLOAD_IDENTITY_FIELDS)


class ActiveLabRunConflictError(RuntimeError):
    pass


class IdempotencyConflictError(RuntimeError):
    """Same idempotency_key reused with a different request payload (409)."""


class LabRunRepository:
    def __init__(self, db: AsyncSession | AsyncDatabase) -> None:
        self.db = db
        # `AsyncSession` is a placeholder (typing.Any) since the MongoDB cutover;
        # isinstance() against it raises, and every runtime handle is MongoDB now.
        self._is_sql = False
        self.session: AsyncSession | None = db if self._is_sql else None

    async def create(self, run: LabRun) -> None:
        if self._is_sql:
            conflict = await self.session.scalar(
                select(LabRunModel.id).where(
                    LabRunModel.telemetry_source == run.telemetry_source,
                    LabRunModel.application_id == run.application_id,
                    LabRunModel.namespace == run.namespace,
                    LabRunModel.state.in_(ACTIVE_STATES),
                ).limit(1)
            )
            if conflict is not None:
                raise ActiveLabRunConflictError(
                    f"an active run already owns application namespace {run.namespace!r}"
                )
            self.session.add(LabRunModel.from_domain(run))
            await commit_unit(self.session)
            return

        conflict = await self.db[LAB_RUNS_COLLECTION].find_one({
            "telemetry_source": run.telemetry_source,
            "application_id": run.application_id,
            "namespace": run.namespace,
            "state": {"$in": list(ACTIVE_STATES)},
        })
        if conflict is not None:
            raise ActiveLabRunConflictError(
                f"an active run already owns application namespace {run.namespace!r}"
            )
        await self.db[LAB_RUNS_COLLECTION].insert_one(lab_run_to_document(run))

    async def list_active(self, domain: str | None = None) -> list[LabRun]:
        if self._is_sql:
            statement = select(LabRunModel).where(LabRunModel.state.in_(ACTIVE_STATES))
            if domain is not None:
                statement = statement.where(LabRunModel.domain == domain)
            statement = statement.order_by(LabRunModel.created_at.desc())
            models = (await self.session.execute(statement)).scalars()
            return [model.to_domain() for model in models]

        query: dict[str, Any] = {"state": {"$in": list(ACTIVE_STATES)}}
        if domain is not None:
            query["domain"] = domain
        cursor = self.db[LAB_RUNS_COLLECTION].find(query).sort("created_at", -1)
        return [lab_run_from_document(d) async for d in cursor]

    async def get(self, run_id: str, *, for_update: bool = False) -> LabRun | None:
        if self._is_sql:
            statement = select(LabRunModel).where(LabRunModel.id == run_id)
            if for_update:
                statement = statement.with_for_update()
            model = (await self.session.execute(statement)).scalar_one_or_none()
            return model.to_domain() if model else None

        doc = await self.db[LAB_RUNS_COLLECTION].find_one({"_id": run_id})
        return lab_run_from_document(doc) if doc else None

    async def save(self, run: LabRun, *, release_claim: bool = True) -> None:
        if self._is_sql:
            model = await self.session.get(LabRunModel, run.id)
            if model is None:
                self.session.add(LabRunModel.from_domain(run))
            else:
                if release_claim:
                    run.claimed_at = None
                model.update_from_domain(run)
            await commit_unit(self.session)
            return

        if release_claim:
            run.claimed_at = None
        doc = lab_run_to_document(run)
        await self.db[LAB_RUNS_COLLECTION].replace_one({"_id": run.id}, doc, upsert=True)

    async def create_or_get(self, run: LabRun) -> LabRun:
        """Idempotently create ``run``.

        If ``run.idempotency_key`` matches an existing row, that row is returned
        unchanged when the request payload is identical (same client retrying);
        a mismatched payload raises :class:`IdempotencyConflictError` (409) since
        reusing a key for a different request is a client bug, not a retry.

        Otherwise this claims ``run.scope_key`` for an active run.
        """
        if run.idempotency_key:
            existing = await self._get_by_idempotency_key(run.idempotency_key)
            if existing is not None:
                if _payload_signature(existing) != _payload_signature(run):
                    raise IdempotencyConflictError(
                        f"idempotency_key {run.idempotency_key!r} was already used for a "
                        "different request payload"
                    )
                return existing

        if self._is_sql:
            self.session.add(LabRunModel.from_domain(run))
            try:
                await commit_unit(self.session)
            except IntegrityError:
                await rollback_unit(self.session)
                if run.idempotency_key:
                    existing = await self._get_by_idempotency_key(run.idempotency_key)
                    if existing is not None:
                        if _payload_signature(existing) != _payload_signature(run):
                            raise IdempotencyConflictError(
                                f"idempotency_key {run.idempotency_key!r} was already used for a "
                                "different request payload"
                            ) from None
                        return existing
                raise ActiveLabRunConflictError(
                    f"an active run already owns scope {run.scope_key!r}"
                ) from None
            return run

        # MongoDB active scope and insert path
        active_conflict = await self.db[LAB_RUNS_COLLECTION].find_one({
            "scope_key": run.scope_key,
            # `active` lets the planner use the partial unique scope index.
            "active": True,
            "state": {"$in": list(ACTIVE_STATES)},
        })
        if active_conflict is not None:
            # A concurrent retry of the same request may have inserted between our
            # idempotency lookup and this check; that is a retry, not a conflict.
            if run.idempotency_key and active_conflict.get("idempotency_key") == run.idempotency_key:
                return self._idempotent_match(lab_run_from_document(active_conflict), run)
            raise ActiveLabRunConflictError(
                f"an active run already owns scope {run.scope_key!r}"
            )

        try:
            await self.db[LAB_RUNS_COLLECTION].insert_one(lab_run_to_document(run))
        except DuplicateKeyError:
            if run.idempotency_key:
                existing = await self._get_by_idempotency_key(run.idempotency_key)
                if existing is not None:
                    if _payload_signature(existing) != _payload_signature(run):
                        raise IdempotencyConflictError(
                            f"idempotency_key {run.idempotency_key!r} was already used for a "
                            "different request payload"
                        ) from None
                    return existing
            raise ActiveLabRunConflictError(
                f"an active run already owns scope {run.scope_key!r}"
            ) from None
        return run

    @staticmethod
    def _idempotent_match(existing: LabRun, run: LabRun) -> LabRun:
        if _payload_signature(existing) != _payload_signature(run):
            raise IdempotencyConflictError(
                f"idempotency_key {run.idempotency_key!r} was already used for a "
                "different request payload"
            )
        return existing

    async def _get_by_idempotency_key(self, idempotency_key: str) -> LabRun | None:
        if self._is_sql:
            model = await self.session.scalar(
                select(LabRunModel).where(LabRunModel.idempotency_key == idempotency_key)
            )
            return model.to_domain() if model else None

        doc = await self.db[LAB_RUNS_COLLECTION].find_one({"idempotency_key": idempotency_key})
        return lab_run_from_document(doc) if doc else None

    async def save_if_revision(self, run: LabRun, expected_revision: int) -> bool:
        """Compare-and-swap update: persist ``run`` only if it is still at
        ``expected_revision``. Returns False (without writing anything) for a
        stale worker that is behind a concurrent writer -- e.g. a worker that
        read the run before a newer recovery request landed must not clobber
        that newer intent by blindly overwriting on save.
        """
        if self._is_sql:
            values = LabRunModel._values(run)
            values["revision"] = expected_revision + 1
            result = await self.session.execute(
                update(LabRunModel)
                .where(LabRunModel.id == run.id, LabRunModel.revision == expected_revision)
                .values(**values)
            )
            await commit_unit(self.session)
            if result.rowcount == 0:
                return False
            run.revision = expected_revision + 1
            return True

        target_revision = expected_revision + 1
        doc = lab_run_to_document(run)
        doc["revision"] = target_revision
        doc.pop("_id", None)
        result = await self.db[LAB_RUNS_COLLECTION].update_one(
            {"_id": run.id, "revision": expected_revision},
            {"$set": doc},
        )
        if result.matched_count == 0:
            return False
        run.revision = target_revision
        return True

    async def record_observation(
        self,
        run_id: str,
        snapshot: ObservationSnapshot,
        events: list[ProgressEvent],
    ) -> None:
        """Persist an observation snapshot and progress events for ``run_id``."""
        if self._is_sql:
            model = await self.session.get(LabRunModel, run_id)
            if model is None:
                return
            run = model.to_domain()

            snapshot_dict = snapshot.model_dump(mode="json")
            if run.baseline_observation is None:
                run.baseline_observation = snapshot_dict
            run.current_observation = snapshot_dict

            recovery_started_at = run.recovery_started_at
            if recovery_started_at is not None and recovery_started_at.tzinfo is None:
                recovery_started_at = recovery_started_at.replace(tzinfo=timezone.utc)
            if (
                recovery_started_at is not None
                and snapshot.normal
                and snapshot.captured_at >= recovery_started_at
            ):
                recovery_observations = list(run.recovery_observations)
                already_recorded = any(
                    existing.get("captured_at") == snapshot_dict["captured_at"]
                    for existing in recovery_observations
                )
                if not already_recorded:
                    recovery_observations.append(snapshot_dict)
                    run.recovery_observations = recovery_observations[-2:]

            events_by_key = {event["key"]: event for event in run.progress_events}
            for event in events:
                events_by_key[event.key] = event.model_dump(mode="json")
            run.progress_events = list(events_by_key.values())

            model.update_from_domain(run)
            await commit_unit(self.session)
            return

        doc = await self.db[LAB_RUNS_COLLECTION].find_one({"_id": run_id})
        if doc is None:
            return
        run = lab_run_from_document(doc)

        snapshot_dict = snapshot.model_dump(mode="json")
        if run.baseline_observation is None:
            run.baseline_observation = snapshot_dict
        run.current_observation = snapshot_dict

        recovery_started_at = run.recovery_started_at
        if recovery_started_at is not None and recovery_started_at.tzinfo is None:
            recovery_started_at = recovery_started_at.replace(tzinfo=timezone.utc)
        if (
            recovery_started_at is not None
            and snapshot.normal
            and snapshot.captured_at >= recovery_started_at
        ):
            recovery_observations = list(run.recovery_observations)
            already_recorded = any(
                existing.get("captured_at") == snapshot_dict["captured_at"]
                for existing in recovery_observations
            )
            if not already_recorded:
                recovery_observations.append(snapshot_dict)
                run.recovery_observations = recovery_observations[-2:]

        events_by_key = {event["key"]: event for event in run.progress_events}
        for event in events:
            events_by_key[event.key] = event.model_dump(mode="json")
        run.progress_events = list(events_by_key.values())
        run.updated_at = datetime.now(timezone.utc)

        # Observation writes must not overwrite a stop request committed during the poll.
        update_fields = {key: getattr(run, key) for key in (
            "baseline_observation", "current_observation", "recovery_observations",
            "progress_events", "updated_at",
        )}
        await self.db[LAB_RUNS_COLLECTION].update_one({"_id": run_id}, {"$set": update_fields})

    async def claim_next(self, lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS) -> LabRun | None:
        if self._is_sql:
            stale_before = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
            statement = (
                select(LabRunModel)
                .where(
                    LabRunModel.state.in_(ACTIVE_STATES),
                    or_(LabRunModel.claimed_at.is_(None), LabRunModel.claimed_at < stale_before),
                )
                .order_by(LabRunModel.created_at, LabRunModel.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            model = (await self.session.execute(statement)).scalar_one_or_none()
            if model is None:
                return None
            model.claimed_at = datetime.now(timezone.utc)
            await commit_unit(self.session)
            return model.to_domain()

        now = datetime.now(timezone.utc)
        stale_before = now - timedelta(seconds=lease_seconds)
        doc = await self.db[LAB_RUNS_COLLECTION].find_one_and_update(
            {
                "state": {"$in": list(ACTIVE_STATES)},
                "$or": [
                    {"claimed_at": None},
                    {"claimed_at": {"$lt": stale_before}},
                ],
            },
            {"$set": {"claimed_at": now}},
            sort=[("created_at", 1), ("_id", 1)],
            return_document=ReturnDocument.AFTER,
        )
        return lab_run_from_document(doc) if doc else None
