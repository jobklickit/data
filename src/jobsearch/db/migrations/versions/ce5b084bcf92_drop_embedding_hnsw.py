"""Remove the unused HNSW index from embedding writes."""

from alembic import op

revision = "ce5b084bcf92"
down_revision = "91dc42f4a16e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Production may have already dropped it concurrently before deploying.
    op.drop_index("ix_job_embeddings_hnsw", table_name="job_embeddings", if_exists=True)


def downgrade() -> None:
    op.create_index(
        "ix_job_embeddings_hnsw",
        "job_embeddings",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
