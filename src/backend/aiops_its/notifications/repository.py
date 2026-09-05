from datetime import datetime, timezone
from datetime import timedelta
from typing import Optional
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.notifications.domain import NotificationAttempt, NotificationState
from aiops_its.notifications.persistence import NotificationAttemptModel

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

    async def claim_next_pending(self) -> Optional[NotificationAttempt]:
        """Claim and commit the oldest pending or retrying notification."""
        stmt = (
            select(NotificationAttemptModel)
            .where(NotificationAttemptModel.state.in_((
                NotificationState.PENDING.value,
                NotificationState.RETRYING.value,
            )))
            .order_by(NotificationAttemptModel.created_at.asc(), NotificationAttemptModel.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if model is None:
            return None

        claimed_at = datetime.now(timezone.utc)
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
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None

        model.state = NotificationState.SENDING.value
        model.updated_at = claimed_at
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
            )
        )
        if claimed.rowcount != 1:
            await self.session.rollback()
            return None

        model.state = NotificationState.SENDING.value
        model.updated_at = claimed_at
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
        else:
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
            )
            self.session.add(model)
