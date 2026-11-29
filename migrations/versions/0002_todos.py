from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_todos"
down_revision: str | None = "0001_platform"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the todos table."""
    op.create_table(
        "todos",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_todos_created", "todos", ["created_at", "id"])
    op.create_index("ix_todos_status_created", "todos", ["status", "created_at", "id"])


def downgrade() -> None:
    """Remove the todos table."""
    op.drop_index("ix_todos_status_created", table_name="todos")
    op.drop_index("ix_todos_created", table_name="todos")
    op.drop_table("todos")
