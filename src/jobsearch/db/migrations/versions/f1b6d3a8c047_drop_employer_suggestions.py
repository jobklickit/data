"""drop employer suggestions; the pages open an email instead"""

import sqlalchemy as sa
from alembic import op

revision = "f1b6d3a8c047"
down_revision = "e5a7c2f0b913"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("employer_suggestions")


def downgrade() -> None:
    op.create_table(
        "employer_suggestions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), server_default="open", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_employer_suggestions")),
        sa.UniqueConstraint("url", name=op.f("uq_employer_suggestions_url")),
    )
