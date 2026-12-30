"""Param.ai import: link jobs and applications to their Param records.

Adds ``param`` to ``application_source``, ``param_job_id`` /
``param_auto_import`` / ``param_sync`` on job_descriptions, and
``param_candidate_id`` on applications, each Param record unique per
organization / job.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b6e2f4a9c731"
down_revision: Union[str, Sequence[str], None] = "a7d3e9c41b52"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TYPE application_source ADD VALUE IF NOT EXISTS 'param'")

    op.add_column(
        "job_descriptions",
        sa.Column("param_job_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "job_descriptions",
        sa.Column(
            "param_auto_import",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )
    op.add_column(
        "job_descriptions",
        sa.Column("param_sync", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_index(
        "uq_job_descriptions_org_param_job",
        "job_descriptions",
        ["organization_id", "param_job_id"],
        unique=True,
        postgresql_where=sa.text("param_job_id IS NOT NULL"),
    )

    op.add_column(
        "applications",
        sa.Column("param_candidate_id", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "uq_applications_job_param_candidate",
        "applications",
        ["job_description_id", "param_candidate_id"],
        unique=True,
        postgresql_where=sa.text("param_candidate_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_applications_job_param_candidate", table_name="applications")
    op.drop_column("applications", "param_candidate_id")
    op.drop_index("uq_job_descriptions_org_param_job", table_name="job_descriptions")
    op.drop_column("job_descriptions", "param_sync")
    op.drop_column("job_descriptions", "param_auto_import")
    op.drop_column("job_descriptions", "param_job_id")
    # Postgres cannot drop one enum label; Param applications keep the value.
    op.execute(
        "UPDATE applications SET source = 'hr_bulk' WHERE source::text = 'param'"
    )
