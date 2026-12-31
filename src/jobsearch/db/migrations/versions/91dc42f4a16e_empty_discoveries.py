"""Count consecutive clean generic searches without a posting."""

import sqlalchemy as sa
from alembic import op

revision = "91dc42f4a16e"
down_revision = "6b41f05c832d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "companies",
        sa.Column("empty_discoveries", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("companies", "empty_discoveries")
