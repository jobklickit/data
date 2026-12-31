"""Nullable until the next canonical refresh or jobdata prepare."""

import sqlalchemy as sa
from alembic import op

revision = "c9d260af8371"
down_revision = "b8e1f4c7a920"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("normalized_title", "seniority", "gender_marker"):
        op.add_column("jobs", sa.Column(name, sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("opportunity_key", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    for name in ("opportunity_key", "gender_marker", "seniority", "normalized_title"):
        op.drop_column("jobs", name)
