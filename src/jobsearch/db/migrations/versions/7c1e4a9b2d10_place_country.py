"""place country"""

import sqlalchemy as sa
from alembic import op

revision = "7c1e4a9b2d10"
down_revision = "d22b3e85e167"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("places", sa.Column("country", sa.String(), server_default="DE", nullable=False))
    op.drop_constraint(op.f("pk_places"), "places", type_="primary")
    op.create_primary_key(op.f("pk_places"), "places", ["country", "postal_code", "city"])


def downgrade() -> None:
    op.execute("DELETE FROM places WHERE country <> 'DE'")
    op.drop_constraint(op.f("pk_places"), "places", type_="primary")
    op.create_primary_key(op.f("pk_places"), "places", ["postal_code", "city"])
    op.drop_column("places", "country")
