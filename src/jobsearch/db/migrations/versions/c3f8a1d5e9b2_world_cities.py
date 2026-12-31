"""world cities"""

import sqlalchemy as sa
from alembic import op

revision = "c3f8a1d5e9b2"
down_revision = "9b4d2e6f1a30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "world_cities",
        sa.Column("name_key", sa.Text(), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("population", sa.BigInteger(), nullable=False),
        sa.Column("lat", sa.Double(), nullable=False),
        sa.Column("lon", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("name_key", "country", name=op.f("pk_world_cities")),
    )


def downgrade() -> None:
    op.drop_table("world_cities")
