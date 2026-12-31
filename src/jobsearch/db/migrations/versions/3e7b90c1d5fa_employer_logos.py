"""Logos employers state in their postings."""

import sqlalchemy as sa
from alembic import op

revision = "3e7b90c1d5fa"
down_revision = "ce5b084bcf92"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employer_logos",
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("employer", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=True),
        sa.Column("media_type", sa.Text(), nullable=True),
        sa.Column("data", sa.LargeBinary(), nullable=True),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_employer_logos_company_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("company_id", "employer", name=op.f("pk_employer_logos")),
    )
    op.create_index(op.f("ix_employer_logos_digest"), "employer_logos", ["digest"])


def downgrade() -> None:
    op.drop_table("employer_logos")
