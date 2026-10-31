"""employer suggestions"""

import sqlalchemy as sa
from alembic import op

revision = "9b4d2e6f1a30"
down_revision = "7c1e4a9b2d10"
branch_labels = None
depends_on = None


def upgrade() -> None:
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


def downgrade() -> None:
    op.drop_table("employer_suggestions")
