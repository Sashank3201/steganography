"""Remember which request started a job"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("request_id", sa.String(length=32), nullable=True))
    op.create_index(op.f("ix_jobs_finished_at"), "jobs", ["finished_at"], unique=False)
    op.drop_constraint(op.f("fk_jobs_campaign_id"), "jobs", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_jobs_campaign_id"),
        "jobs",
        "campaigns",
        ["campaign_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_jobs_campaign_id"), "jobs", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_jobs_campaign_id"),
        "jobs",
        "campaigns",
        ["campaign_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_index(op.f("ix_jobs_finished_at"), table_name="jobs")
    op.drop_column("jobs", "request_id")
