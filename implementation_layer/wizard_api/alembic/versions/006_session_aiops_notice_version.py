"""wizard_sessions.aiops_notice_version: which recording notice the user answered

Revision ID: 006
Revises: 005
Create Date: 2026-11-30

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "006"
down_revision: str | None = "005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Every answer given so far was to the notice that said message text is not
    # stored: version 1. A session keeps that for good, so its text is never sent.
    op.add_column(
        "wizard_sessions",
        sa.Column("aiops_notice_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_column("wizard_sessions", "aiops_notice_version")
