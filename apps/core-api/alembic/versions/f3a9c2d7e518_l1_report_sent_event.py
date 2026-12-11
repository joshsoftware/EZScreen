"""Add l1_report_sent to timeline_event_type (L1 panel report emails)."""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "f3a9c2d7e518"
down_revision: Union[str, Sequence[str], None] = "d8f2a61b4c07"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE timeline_event_type ADD VALUE IF NOT EXISTS 'l1_report_sent'")


def downgrade() -> None:
    # Postgres cannot drop one enum label; drop the events and leave the
    # unused label in place (harmless, and re-added idempotently on upgrade).
    op.execute(
        "DELETE FROM application_timeline_events WHERE event_type::text = 'l1_report_sent'"
    )
