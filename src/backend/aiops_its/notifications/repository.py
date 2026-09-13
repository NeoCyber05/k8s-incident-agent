from datetime import datetime, timedelta, timezone
from typing import Any, Optional
import uuid
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)
from aiops_its.notifications.persistence import (
    NotificationAttemptModel,
    NotificationThreadModel,
)

DEFAULT_CLAIM_LEASE_SECONDS = 300


class NotificationRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, attempt_id: str) -> Optional[NotificationAttempt]:
        model = await self.session.get(NotificationAttemptModel, attempt_id)
        return model.to_domain() if model else None

    async def get_by_dedup_key(self, dedup_key: str) -> Optional[NotificationAttempt]:
        stmt = select(NotificationAttemptModel).where(NotificationAttemptModel.dedup_key == dedup_key)
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            parts = dedup_key.split(":")
            if len(parts) == 4:
                channel, alert_id, run_id, version = parts
                equiv_key = f"{channel}:{alert_id}:{run_id}:INITIAL:1:{version}"
                stmt = select(NotificationAttemptModel).where(NotificationAttemptModel.dedup_key == equiv_key)
                result = await self.session.execute(stmt)
                model = result.scalar_one_or_none()
            elif len(parts) == 6:
                channel, alert_id, run_id, _phase, _rev, version = parts
                equiv_key = f"{channel}:{alert_id}:{run_id}:{version}"
                stmt = select(NotificationAttemptModel).where(NotificationAttemptModel.dedup_key == equiv_key)
                result = await self.session.execute(stmt)
                model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def get_by_alert_id(self, alert_id: str) -> Optional[NotificationAttempt]:
        stmt = select(NotificationAttemptModel).where(NotificationAttemptModel.alert_id == alert_id).order_by(NotificationAttemptModel.created_at.desc()).limit(1)
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def list_by_alert_id(self, alert_id: str) -> list[NotificationAttempt]:
        """Return every channel receipt for an alert, newest first."""
        stmt = (
            select(NotificationAttemptModel)
            .where(NotificationAttemptModel.alert_id == alert_id)
            .order_by(NotificationAttemptModel.created_at.desc(), NotificationAttemptModel.id.desc())
        )
        result = await self.session.execute(stmt)
        return [model.to_domain() for model in result.scalars().all()]

    async def claim_due(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> list[NotificationAttempt]:
        stmt = (
            select(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                )),
                NotificationAttemptModel.available_at <= now,
            )
            .order_by(
                NotificationAttemptModel.available_at.asc(),
                NotificationAttemptModel.created_at.asc(),
                NotificationAttemptModel.id.asc(),
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        models = list(result.scalars().all())
        if not models:
            return []

        claimed_items: list[NotificationAttempt] = []
        for model in models:
            token = uuid.uuid4().hex
            lease_expires = now + timedelta(seconds=lease_seconds)
            next_attempt = model.attempt + 1
            claimed = await self.session.execute(
                update(NotificationAttemptModel)
                .where(
                    NotificationAttemptModel.id == model.id,
                    NotificationAttemptModel.state.in_((
                        NotificationState.PENDING.value,
                        NotificationState.RETRYING.value,
                    )),
                )
                .values(
                    state=NotificationState.SENDING.value,
                    claim_token=token,
                    claimed_by=worker_id,
                    claimed_at=now,
                    lease_expires_at=lease_expires,
                    attempt=next_attempt,
                    updated_at=now,
                )
            )
            if claimed.rowcount == 1:
                self.session.expunge(model)
                model.state = NotificationState.SENDING.value
                model.claim_token = token
                model.claimed_by = worker_id
                model.claimed_at = now
                model.lease_expires_at = lease_expires
                model.attempt = next_attempt
                model.updated_at = now
                claimed_items.append(model.to_domain())

        await self.session.commit()
        return claimed_items

    async def next_due_at(self) -> Optional[datetime]:
        stmt = (
            select(func.min(NotificationAttemptModel.available_at))
            .where(
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                ))
            )
        )
        result = await self.session.execute(stmt)
        val = result.scalar_one_or_none()
        if val is not None and val.tzinfo is None:
            return val.replace(tzinfo=timezone.utc)
        return val

    async def renew_lease(
        self,
        work_id: str,
        claim_token: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool:
        stmt = (
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.id == work_id,
                NotificationAttemptModel.claim_token == claim_token,
                NotificationAttemptModel.state == NotificationState.SENDING.value,
            )
            .values(
                lease_expires_at=now + timedelta(seconds=lease_seconds),
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def recover_expired_leases(self, now: datetime) -> int:
        stmt = (
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.state == NotificationState.SENDING.value,
                NotificationAttemptModel.lease_expires_at.is_not(None),
                NotificationAttemptModel.lease_expires_at <= now,
            )
            .values(
                state=NotificationState.PENDING.value,
                claim_token=None,
                claimed_by=None,
                claimed_at=None,
                lease_expires_at=None,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return result.rowcount or 0

    async def complete_attempt_fenced(
        self,
        attempt_id: str,
        claim_token: str,
        state: NotificationState,
        now: datetime,
        provider_message_id: Optional[str] = None,
        last_error: Optional[str] = None,
        available_at: Optional[datetime] = None,
    ) -> bool:
        values: dict[str, Any] = {
            "state": state.value,
            "claim_token": None,
            "claimed_by": None,
            "claimed_at": None,
            "lease_expires_at": None,
            "updated_at": now,
        }
        if provider_message_id is not None:
            values["provider_message_id"] = provider_message_id
        if last_error is not None:
            values["last_error"] = last_error
        if available_at is not None:
            values["available_at"] = available_at
        elif state == NotificationState.RETRYING:
            values["available_at"] = now

        stmt = (
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.id == attempt_id,
                NotificationAttemptModel.state == NotificationState.SENDING.value,
                NotificationAttemptModel.claim_token == claim_token,
            )
            .values(**values)
        )
        result = await self.session.execute(stmt)
        return (result.rowcount or 0) == 1

    async def claim_next_pending(
        self, now: Optional[datetime] = None
    ) -> Optional[NotificationAttempt]:
        """Claim and commit the oldest pending or retrying notification."""
        current_time = now or datetime.now(timezone.utc)
        stmt = (
            select(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                )),
                NotificationAttemptModel.available_at <= current_time,
            )
            .order_by(
                NotificationAttemptModel.available_at.asc(),
                NotificationAttemptModel.created_at.asc(),
                NotificationAttemptModel.id.asc(),
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None

        claimed_at = datetime.now(timezone.utc)
        token = uuid.uuid4().hex
        lease_expires = claimed_at + timedelta(seconds=DEFAULT_CLAIM_LEASE_SECONDS)
        next_attempt = model.attempt + 1
        claimed = await self.session.execute(
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.id == model.id,
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                )),
            )
            .values(
                state=NotificationState.SENDING.value,
                updated_at=claimed_at,
                claimed_at=claimed_at,
                claim_token=token,
                lease_expires_at=lease_expires,
                attempt=next_attempt,
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None

        self.session.expunge(model)
        model.state = NotificationState.SENDING.value
        model.updated_at = claimed_at
        model.claimed_at = claimed_at
        model.claim_token = token
        model.lease_expires_at = lease_expires
        model.attempt = next_attempt
        attempt = model.to_domain()
        await self.session.commit()
        return attempt

    async def claim_oldest_pending(self) -> Optional[NotificationAttempt]:
        return await self.claim_next_pending()

    async def claim_next_pending_or_retrying(self) -> Optional[NotificationAttempt]:
        return await self.claim_next_pending()

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        """Return abandoned Telegram sends to the pending queue."""
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        recovered_at = datetime.now(timezone.utc)
        result = await self.session.execute(
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.state == NotificationState.SENDING.value,
                (
                    NotificationAttemptModel.claimed_at.is_(None)
                    | (NotificationAttemptModel.claimed_at < cutoff)
                ),
            )
            .values(
                state=NotificationState.PENDING.value,
                claimed_at=None,
                updated_at=recovered_at,
            )
        )
        await self.session.commit()
        return result.rowcount or 0

    async def claim_by_id(self, attempt_id: str) -> Optional[NotificationAttempt]:
        """Claim one pending/retrying attempt by id and commit the claim."""
        stmt = (
            select(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.id == attempt_id,
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                )),
            )
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None

        claimed_at = datetime.now(timezone.utc)
        token = uuid.uuid4().hex
        lease_expires = claimed_at + timedelta(seconds=DEFAULT_CLAIM_LEASE_SECONDS)
        next_attempt = model.attempt + 1
        claimed = await self.session.execute(
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.id == attempt_id,
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                )),
            )
            .values(
                state=NotificationState.SENDING.value,
                updated_at=claimed_at,
                claimed_at=claimed_at,
                claim_token=token,
                lease_expires_at=lease_expires,
                attempt=next_attempt,
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None

        self.session.expunge(model)
        model.state = NotificationState.SENDING.value
        model.updated_at = claimed_at
        model.claimed_at = claimed_at
        model.claim_token = token
        model.lease_expires_at = lease_expires
        model.attempt = next_attempt
        attempt = model.to_domain()
        await self.session.commit()
        return attempt

    async def save(self, entity: NotificationAttempt) -> None:
        existing = await self.session.get(NotificationAttemptModel, entity.id)
        if existing:
            existing.state = entity.state.value
            existing.attempt = entity.attempt
            existing.provider_message_id = entity.provider_message_id
            existing.last_error = entity.last_error
            existing.updated_at = entity.updated_at
            existing.claimed_at = entity.claimed_at
            existing.phase = entity.phase.value
            existing.source_revision = entity.source_revision
            existing.available_at = entity.available_at
            existing.lease_expires_at = entity.lease_expires_at
            existing.claim_token = entity.claim_token
            existing.claimed_by = entity.claimed_by
            return

        # Dedup-key idempotency: a concurrent/retried insert must not create a
        # second row for the same durable notification identity.
        existing_dedup = await self.get_by_dedup_key(entity.dedup_key)
        if existing_dedup is not None:
            return

        model = NotificationAttemptModel(
            id=entity.id,
            channel=entity.channel.value,
            alert_id=entity.alert_id,
            run_id=entity.run_id,
            dedup_key=entity.dedup_key,
            state=entity.state.value,
            attempt=entity.attempt,
            provider_message_id=entity.provider_message_id,
            last_error=entity.last_error,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
            claimed_at=entity.claimed_at,
            phase=entity.phase.value,
            source_revision=entity.source_revision,
            available_at=entity.available_at,
            lease_expires_at=entity.lease_expires_at,
            claim_token=entity.claim_token,
            claimed_by=entity.claimed_by,
        )
        self.session.add(model)
    async def get_thread(
        self, run_id: str, channel: NotificationChannel
    ) -> Optional[NotificationThread]:
        stmt = select(NotificationThreadModel).where(
            NotificationThreadModel.run_id == run_id,
            NotificationThreadModel.channel == channel.value,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def get_thread_by_alert(
        self, alert_id: str, channel: NotificationChannel
    ) -> Optional[NotificationThread]:
        stmt = (
            select(NotificationThreadModel)
            .where(
                NotificationThreadModel.alert_id == alert_id,
                NotificationThreadModel.channel == channel.value,
            )
            .order_by(NotificationThreadModel.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def save_thread(self, thread: NotificationThread) -> None:
        stmt = select(NotificationThreadModel).where(
            (NotificationThreadModel.id == thread.id)
            | (
                (NotificationThreadModel.run_id == thread.run_id)
                & (NotificationThreadModel.channel == thread.channel.value)
            )
        )
        result = await self.session.execute(stmt)
        existing = result.scalar_one_or_none()
        now = datetime.now(timezone.utc)
        if existing:
            existing.provider_message_id = thread.provider_message_id
            existing.current_phase = thread.current_phase.value if thread.current_phase else None
            existing.content_checksum = thread.content_checksum
            existing.chat_id = thread.chat_id
            existing.updated_at = thread.updated_at or now
        else:
            model = NotificationThreadModel.from_domain(thread)
            self.session.add(model)

    async def supersede_pending_attempts(
        self,
        run_id: str,
        channel: NotificationChannel,
        before_phase: NotificationPhase,
    ) -> int:
        if before_phase == NotificationPhase.RESOLVED:
            phases_to_supersede = [
                NotificationPhase.INITIAL.value,
                NotificationPhase.ENRICHMENT.value,
            ]
        elif before_phase == NotificationPhase.ENRICHMENT:
            phases_to_supersede = [NotificationPhase.INITIAL.value]
        else:
            return 0

        now = datetime.now(timezone.utc)
        stmt = (
            update(NotificationAttemptModel)
            .where(
                NotificationAttemptModel.run_id == run_id,
                NotificationAttemptModel.channel == channel.value,
                NotificationAttemptModel.phase.in_(phases_to_supersede),
                NotificationAttemptModel.state.in_((
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                )),
            )
            .values(
                state=NotificationState.SUPERSEDED.value,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        return result.rowcount or 0

