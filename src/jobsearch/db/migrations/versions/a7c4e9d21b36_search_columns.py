"""countries and title_vector on jobs: a search filters and ranks without other tables or re-parsing

Rewrites jobs once (the generated column); searches wait for it, a few minutes at 150k jobs.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR

revision = "a7c4e9d21b36"
down_revision = "f1b6d3a8c047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("countries", ARRAY(sa.String(2)), server_default="{}", nullable=False),
    )
    op.execute(
        "UPDATE jobs SET countries = located.countries FROM ("
        " SELECT job_id, array_agg(DISTINCT coalesce(country, '') ORDER BY coalesce(country, '')) countries"
        " FROM job_locations GROUP BY job_id) located WHERE jobs.id = located.job_id"
    )
    # Last: the rewrite also drops the row versions the update left behind.
    op.add_column(
        "jobs",
        sa.Column(
            "title_vector",
            TSVECTOR,
            sa.Computed(
                "setweight(to_tsvector('german', title), 'A') || "
                "setweight(to_tsvector('german', company_name || ' ' || location_text), 'B')",
                persisted=True,
            ),
        ),
    )


def downgrade() -> None:
    op.drop_column("jobs", "title_vector")
    op.drop_column("jobs", "countries")
