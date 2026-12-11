"""Candidate feedback on AI screening interviews."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8f2a61b4c07"
down_revision: Union[str, Sequence[str], None] = "c3e7a9d15f42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "candidate_feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "interview_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("interview_session.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("overall_rating", sa.SmallInteger(), nullable=False),
        sa.Column("communication_rating", sa.SmallInteger(), nullable=True),
        sa.Column("question_clarity_rating", sa.SmallInteger(), nullable=True),
        sa.Column("audio_timing_rating", sa.SmallInteger(), nullable=True),
        sa.Column("difficulties", sa.Text(), nullable=True),
        sa.Column("comments", sa.Text(), nullable=True),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "interview_session_id", "attempt", name="uq_candidate_feedback_session_attempt"
        ),
    )


def downgrade() -> None:
    op.drop_table("candidate_feedback")
