"""Add guests and let accounts be deleted"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("fk_audit_logs_actor_id"), "audit_logs", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_audit_logs_actor_id"),
        "audit_logs",
        "users",
        ["actor_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(op.f("fk_campaigns_owner_id"), "campaigns", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_campaigns_owner_id"),
        "campaigns",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(op.f("fk_files_owner_id"), "files", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_files_owner_id"), "files", "users", ["owner_id"], ["id"], ondelete="CASCADE"
    )
    op.drop_constraint(op.f("fk_jobs_owner_id"), "jobs", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_jobs_owner_id"), "jobs", "users", ["owner_id"], ["id"], ondelete="CASCADE"
    )
    op.add_column("users", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("users", "email", existing_type=sa.VARCHAR(length=320), nullable=True)
    op.alter_column("users", "password_hash", existing_type=sa.VARCHAR(), nullable=True)
    op.create_index(op.f("ix_users_expires_at"), "users", ["expires_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_users_expires_at"), table_name="users")
    op.alter_column("users", "password_hash", existing_type=sa.VARCHAR(), nullable=False)
    op.alter_column("users", "email", existing_type=sa.VARCHAR(length=320), nullable=False)
    op.drop_column("users", "expires_at")
    op.drop_constraint(op.f("fk_jobs_owner_id"), "jobs", type_="foreignkey")
    op.create_foreign_key(op.f("fk_jobs_owner_id"), "jobs", "users", ["owner_id"], ["id"])
    op.drop_constraint(op.f("fk_files_owner_id"), "files", type_="foreignkey")
    op.create_foreign_key(op.f("fk_files_owner_id"), "files", "users", ["owner_id"], ["id"])
    op.drop_constraint(op.f("fk_campaigns_owner_id"), "campaigns", type_="foreignkey")
    op.create_foreign_key(op.f("fk_campaigns_owner_id"), "campaigns", "users", ["owner_id"], ["id"])
    op.drop_constraint(op.f("fk_audit_logs_actor_id"), "audit_logs", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_audit_logs_actor_id"), "audit_logs", "users", ["actor_id"], ["id"]
    )
