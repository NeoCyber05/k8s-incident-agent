"""Enforce one alert record per Alertmanager fingerprint.

Revision ID: 002_alert_fingerprint_unique
Revises: 001_initial_schema
Create Date: 2026-08-27
"""
from typing import Sequence, Union

from alembic import op


revision: str = "002_alert_fingerprint_unique"
down_revision: Union[str, None] = "001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_alert_record_fingerprint",
        "alert_record",
        ["fingerprint"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_alert_record_fingerprint", table_name="alert_record")
