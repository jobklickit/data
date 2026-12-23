"""An index on title_vector, and none on the jobs columns that searches stopped using

A search ranks title matches without reading the title of every other match. ix_jobs_fts went
unused in November 2026 (b8e1f4c7a920), but every write of a job still maintained it.
Searches keep running meanwhile, crawls wait. The columns stay: a crawler of the previous
release still selects them.
"""

from alembic import op

revision = "d4a7f0c31e58"
down_revision = "3e7b90c1d5fa"
branch_labels = None
depends_on = None

SEARCHED = ("jobs", "job_search", "job_sources", "job_attributes")


def upgrade() -> None:
    # Before job_search, the order in which a crawl locks them: the other one could deadlock.
    op.execute("LOCK TABLE jobs IN SHARE ROW EXCLUSIVE MODE")
    op.create_index("ix_job_search_title", "job_search", ["title_vector"], postgresql_using="gin")
    # Written from now on, title vectors stay in the row; every seventh was out of line.
    op.execute("ALTER TABLE job_search ALTER COLUMN title_vector SET STORAGE MAIN")
    # Read by several workers at once when a search asks for it (search.EAGER).
    for table in SEARCHED:
        op.execute(f"ALTER TABLE {table} SET (parallel_workers = 4)")
    # Last, because this lock stops searches too. Production may have dropped it already.
    op.drop_index("ix_jobs_fts", table_name="jobs", if_exists=True)


def downgrade() -> None:
    for table in SEARCHED:
        op.execute(f"ALTER TABLE {table} RESET (parallel_workers)")
    op.execute("ALTER TABLE job_search ALTER COLUMN title_vector SET STORAGE EXTENDED")
    op.drop_index("ix_job_search_title", table_name="job_search")
    op.create_index(
        "ix_jobs_fts",
        "jobs",
        ["search_vector"],
        postgresql_using="gin",
        postgresql_where="closed_at IS NULL",
    )
