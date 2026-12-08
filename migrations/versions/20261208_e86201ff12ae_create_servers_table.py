"""create servers table

Revision ID: e86201ff12ae
Revises:
Create Date: 2026-12-08 13:07:07.942517
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e86201ff12ae"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "servers",
        sa.Column("name", sa.String(length=63), nullable=False),
        sa.Column("role", sa.String(length=63), nullable=False),
        sa.Column("power", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("cores", sa.Integer(), nullable=False),
        sa.Column("memory_gib", sa.Integer(), nullable=False),
        sa.Column("storage_gb", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("power IN ('on', 'off', 'unknown')", name=op.f("ck_servers_power")),
        sa.CheckConstraint(
            "status IN ('new', 'provisioning', 'deployed', 'retired')",
            name=op.f("ck_servers_status"),
        ),
        sa.CheckConstraint(
            "cores >= 0 AND memory_gib >= 0 AND storage_gb >= 0",
            name=op.f("ck_servers_non_negative"),
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_servers")),
    )


def downgrade() -> None:
    op.drop_table("servers")
