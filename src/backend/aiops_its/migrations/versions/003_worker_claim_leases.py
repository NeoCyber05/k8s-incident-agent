"""Add worker claim timestamps for stale work recovery.

Revision ID: 003_worker_claim_leases
Revises: 002_alert_fingerprint_unique
Create Date: 2026-08-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "003_worker_claim_leases"
down_revision: Union[str, None] = "002_alert_fingerprint_unique"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("rca_run", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "notification_attempt",
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("notification_attempt", "claimed_at")
    op.drop_column("rca_run", "claimed_at")
