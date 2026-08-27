"""Persist canonical log profile output and resolution metadata.

Revision ID: 004_log_profile_evidence
Revises: 003_worker_claim_leases
Create Date: 2026-08-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "004_log_profile_evidence"
down_revision: Union[str, None] = "003_worker_claim_leases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "evidence_reference",
        sa.Column("parsed", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "evidence_reference",
        sa.Column("metadata", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )


def downgrade() -> None:
    op.drop_column("evidence_reference", "metadata")
    op.drop_column("evidence_reference", "parsed")
