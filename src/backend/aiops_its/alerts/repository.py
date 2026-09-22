from typing import List, Optional, Tuple
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.alerts.domain import AlertRecord, compute_alert_content_hash
from aiops_its.alerts.persistence import AlertRecordModel


class AlertRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, alert_id: str, for_update: bool = False) -> Optional[AlertRecord]:
        stmt = select(AlertRecordModel).where(AlertRecordModel.id == alert_id)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def get_by_fingerprint(
        self,
        fingerprint: str,
        for_update: bool = False,
    ) -> Optional[AlertRecord]:
        stmt = select(AlertRecordModel).where(AlertRecordModel.fingerprint == fingerprint)
        if for_update:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return model.to_domain() if model else None

    async def save(self, entity: AlertRecord) -> None:
        # Check if exists in session or db
        existing = await self.session.get(AlertRecordModel, entity.id)
        if existing:
            existing.status = entity.status.value
            existing.starts_at = entity.starts_at
            existing.ends_at = entity.ends_at
            existing.alert_name = entity.alert_name
            existing.service = entity.service
            existing.environment = entity.environment
            existing.severity = entity.severity
            existing.labels = entity.labels
            existing.annotations = entity.annotations
            existing.version = entity.version
            existing.last_seen_at = entity.last_seen_at
            existing.content_hash = entity.content_hash or compute_alert_content_hash(
                severity=entity.severity,
                service=entity.service,
                environment=entity.environment,
                labels=entity.labels,
                annotations=entity.annotations,
            )
        else:
            model = AlertRecordModel.from_domain(entity)
            self.session.add(model)

    async def list_alerts(
        self,
        service: Optional[str] = None,
        environment: Optional[str] = None,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        limit: int = 50,
        cursor: Optional[str] = None,
    ) -> Tuple[List[AlertRecord], Optional[str], int]:
        stmt = select(AlertRecordModel)

        if service:
            stmt = stmt.where(AlertRecordModel.service == service)
        if environment:
            stmt = stmt.where(AlertRecordModel.environment == environment)
        if status:
            stmt = stmt.where(AlertRecordModel.status == status)
        if severity:
            stmt = stmt.where(AlertRecordModel.severity == severity)

        # Count total
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar_one() or 0

        # Sort order: newest received_at desc, then id desc
        stmt = stmt.order_by(desc(AlertRecordModel.received_at), desc(AlertRecordModel.id))

        if cursor:
            # The cursor represents the last row in the same global ordering.
            # Keep accepting the historical plain-id cursor while applying
            # both sort keys so a newer row with a lexically smaller ID does
            # not hide older alerts from the next page.
            cursor_stmt = select(
                AlertRecordModel.received_at,
                AlertRecordModel.id,
            ).where(AlertRecordModel.id == cursor)
            cursor_result = await self.session.execute(cursor_stmt)
            cursor_row = cursor_result.one_or_none()
            if cursor_row is None:
                stmt = stmt.where(AlertRecordModel.id < cursor)
            else:
                cursor_received_at, cursor_id = cursor_row
                stmt = stmt.where(
                    or_(
                        AlertRecordModel.received_at < cursor_received_at,
                        and_(
                            AlertRecordModel.received_at == cursor_received_at,
                            AlertRecordModel.id < cursor_id,
                        ),
                    )
                )

        stmt = stmt.limit(limit + 1)
        result = await self.session.execute(stmt)
        models = list(result.scalars().all())

        next_cursor = None
        if len(models) > limit:
            models = models[:limit]
            next_cursor = models[-1].id

        return [m.to_domain() for m in models], next_cursor, total
