"""stats snapshot"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e5a7c2f0b913"
down_revision = "c3f8a1d5e9b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stats_snapshot",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stats_snapshot")),
    )


def downgrade() -> None:
    op.drop_table("stats_snapshot")
