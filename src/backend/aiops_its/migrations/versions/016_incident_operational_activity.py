"""Add operational activity timestamp and estimated flag to incident cases.

Revision ID: 016_incident_activity
Revises: 015_telegram_action_cards
Create Date: 2026-09-23
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "016_incident_activity"
down_revision: Union[str, None] = "015_telegram_action_cards"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _to_dt(val: Union[datetime, str, None]) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            return val.replace(tzinfo=timezone.utc)
        return val.astimezone(timezone.utc)
    if isinstance(val, str):
        # Convert SQLite text datetime format
        dt = datetime.fromisoformat(val.replace(" ", "T"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


def upgrade() -> None:
    # -------------------------------------------------------------------------
    # 1. Add nullable columns
    # -------------------------------------------------------------------------
    with op.batch_alter_table("incident_case") as batch_op:
        batch_op.add_column(sa.Column("last_operational_activity_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("activity_time_estimated", sa.Boolean(), server_default=sa.text("false"), nullable=True)
        )

    # -------------------------------------------------------------------------
    # 2. Backfill existing rows without updated_at
    # -------------------------------------------------------------------------
    connection = op.get_bind()
    cases = connection.execute(
        sa.text("SELECT id, opened_at, recovery_started_at, closed_at FROM incident_case")
    ).mappings().all()

    for case_row in cases:
        case_id = case_row["id"]
        opened_at = _to_dt(case_row["opened_at"])
        rec_started_at = _to_dt(case_row["recovery_started_at"])
        closed_at = _to_dt(case_row["closed_at"])

        timestamps: list[datetime] = []
        if opened_at is not None:
            timestamps.append(opened_at)
        if rec_started_at is not None:
            timestamps.append(rec_started_at)
        if closed_at is not None:
            timestamps.append(closed_at)

        links = connection.execute(
            sa.text("SELECT attached_at, resolved_at FROM incident_alert WHERE incident_id = :case_id"),
            {"case_id": case_id},
        ).mappings().all()

        for link in links:
            att = _to_dt(link["attached_at"])
            res = _to_dt(link["resolved_at"])
            if att is not None:
                timestamps.append(att)
            if res is not None:
                timestamps.append(res)

        max_activity = max(timestamps) if timestamps else datetime.now(timezone.utc)

        connection.execute(
            sa.text("""
                UPDATE incident_case
                SET last_operational_activity_at = :activity_at,
                    activity_time_estimated = :estimated
                WHERE id = :case_id
            """),
            {
                "case_id": case_id,
                "activity_at": max_activity,
                "estimated": True,
            },
        )

    # -------------------------------------------------------------------------
    # 3. Alter columns to non-null and create index using batch alteration
    # -------------------------------------------------------------------------
    with op.batch_alter_table("incident_case") as batch_op:
        batch_op.alter_column("last_operational_activity_at", nullable=False)
        batch_op.alter_column("activity_time_estimated", nullable=False, server_default=sa.text("false"))
        batch_op.create_index("ix_incident_case_activity", ["last_operational_activity_at"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("incident_case") as batch_op:
        batch_op.drop_index("ix_incident_case_activity")
        batch_op.drop_column("activity_time_estimated")
        batch_op.drop_column("last_operational_activity_at")
