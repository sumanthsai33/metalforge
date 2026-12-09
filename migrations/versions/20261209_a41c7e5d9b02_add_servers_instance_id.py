"""add servers.instance_id

Expand step: a nullable column and a unique constraint. The running API version ignores the
column, so this can be applied while it serves traffic (decision 011).

Revision ID: a41c7e5d9b02
Revises: e86201ff12ae
Create Date: 2026-12-09 09:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a41c7e5d9b02"
down_revision: str | Sequence[str] | None = "e86201ff12ae"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("servers", sa.Column("instance_id", sa.String(length=19), nullable=True))
    op.create_unique_constraint(op.f("uq_servers_instance_id"), "servers", ["instance_id"])


def downgrade() -> None:
    op.drop_constraint(op.f("uq_servers_instance_id"), "servers", type_="unique")
    op.drop_column("servers", "instance_id")
