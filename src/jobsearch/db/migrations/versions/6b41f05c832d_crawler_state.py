"""Persist crawl preparation state and index open source deadlines."""

import sqlalchemy as sa
from alembic import op

revision = "6b41f05c832d"
down_revision = "71e9205da66a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "registry_import",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("boards", sa.Integer(), nullable=False),
        sa.Column("companies", sa.Integer(), nullable=False),
    )
    op.create_table(
        "vendor_checks",
        sa.Column("host", sa.Text(), primary_key=True),
        sa.Column("rules", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column(
        "companies", sa.Column("unchanged_crawls", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("job_sources", sa.Column("valid_through", sa.DateTime(timezone=True)))
    # Snapshot timestamps come from datetime.isoformat(). Legacy naive values mean UTC.
    # Only open sources need backfilling. Reopening always writes the new deadline.
    op.execute("SET LOCAL TIME ZONE 'UTC'")
    op.execute("""
        UPDATE job_sources
        SET valid_through = (snapshot ->> 'valid_through')::timestamptz
        WHERE closed_at IS NULL
          AND jsonb_typeof(snapshot -> 'valid_through') = 'string'
          AND snapshot ->> 'valid_through' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}($|[T ])'
          AND pg_input_is_valid(snapshot ->> 'valid_through', 'timestamptz')
    """)
    op.create_index(
        "ix_job_sources_open_deadline",
        "job_sources",
        ["valid_through"],
        postgresql_where=sa.text("closed_at IS NULL AND valid_through IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_job_sources_open_deadline", table_name="job_sources")
    op.drop_column("job_sources", "valid_through")
    op.drop_column("companies", "unchanged_crawls")
    op.drop_table("vendor_checks")
    op.drop_table("registry_import")
