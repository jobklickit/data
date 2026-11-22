"""job_search: the narrow table keyword searches read, kept by a trigger on jobs

Only adds: the old columns and indexes stay, so the previous release keeps working on this
schema. Computes the description vectors of all open jobs once, about a minute per 130k jobs
in a benchmark; searches keep running meanwhile, crawls wait.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "b8e1f4c7a920"
down_revision = "a7c4e9d21b36"
branch_labels = None
depends_on = None

TITLE = (
    "setweight(to_tsvector('german', {0}title), 'A') || "
    "setweight(to_tsvector('german', {0}company_name || ' ' || {0}location_text), 'B')"
)
# The offer type as D: positions as in jobs.search_vector, but 'C' is the description alone.
REST = (
    " || setweight(to_tsvector('german', {0}offer_type), 'D')"
    " || setweight(to_tsvector('german', {0}description_text), 'C')"
)


def upgrade() -> None:
    op.create_table(
        "job_search",
        sa.Column("n", sa.Integer, sa.Identity(), nullable=False),
        sa.Column("job_id", sa.Uuid, nullable=False),
        sa.Column("title_vector", TSVECTOR, nullable=False),
        sa.Column("search_vector", TSVECTOR, nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_job_search_job_id"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("n", name=op.f("pk_job_search")),
        sa.UniqueConstraint("job_id", name=op.f("uq_job_search_job_id")),
        postgresql_with={"toast_tuple_target": 256},
    )
    op.execute(
        f"""
        CREATE FUNCTION job_search_sync() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE head tsvector;
        BEGIN
          IF NEW.closed_at IS NOT NULL THEN
            DELETE FROM job_search WHERE job_id = NEW.id;
          ELSE
            head := {TITLE.format("NEW.")};
            INSERT INTO job_search (job_id, title_vector, search_vector)
            VALUES (NEW.id, head, head{REST.format("NEW.")})
            ON CONFLICT (job_id) DO UPDATE
              SET title_vector = EXCLUDED.title_vector, search_vector = EXCLUDED.search_vector
              WHERE job_search.search_vector IS DISTINCT FROM EXCLUDED.search_vector;
          END IF;
          RETURN NULL;
        END $$
        """
    )
    # Only when the text or the open state is written: a crawl that just confirms a job
    # (last_seen_at) leaves this table and its index alone.
    op.execute(
        "CREATE TRIGGER job_search_sync AFTER INSERT OR UPDATE OF"
        " title, company_name, location_text, offer_type, description_text, closed_at"
        " ON jobs FOR EACH ROW EXECUTE FUNCTION job_search_sync()"
    )
    op.execute(
        "INSERT INTO job_search (job_id, title_vector, search_vector)"
        f" SELECT id, title_vector, title_vector{REST.format('')}"
        " FROM jobs WHERE closed_at IS NULL"
    )
    op.create_index("ix_job_search_fts", "job_search", ["search_vector"], postgresql_using="gin")


def downgrade() -> None:
    op.execute("DROP TRIGGER job_search_sync ON jobs")
    op.execute("DROP FUNCTION job_search_sync()")
    op.drop_table("job_search")
