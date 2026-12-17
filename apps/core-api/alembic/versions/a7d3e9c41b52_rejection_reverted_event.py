"""Add rejection_reverted to timeline_event_type (HR undoes a rejection)."""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "a7d3e9c41b52"
down_revision: Union[str, Sequence[str], None] = "f3a9c2d7e518"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE timeline_event_type ADD VALUE IF NOT EXISTS 'rejection_reverted'")


def downgrade() -> None:
    # Postgres cannot drop one enum label; drop the events and leave the
    # unused label in place (harmless, and re-added idempotently on upgrade).
    op.execute(
        "DELETE FROM application_timeline_events WHERE event_type::text = 'rejection_reverted'"
    )
