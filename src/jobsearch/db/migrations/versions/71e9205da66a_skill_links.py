"""Corpus-derived related search terms."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "71e9205da66a"
down_revision = "c9d260af8371"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "skill_links",
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("suggestions", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("term", name=op.f("pk_skill_links")),
    )


def downgrade() -> None:
    op.drop_table("skill_links")
