from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from jobsearch import embeddings
from jobsearch.config import settings
from jobsearch.db.models import EmbeddingModel, Job, JobEmbedding


@pytest.fixture
def database(monkeypatch):
    # Exercise SQLAlchemy's real paging and multi-row upsert without PostgreSQL.
    # SQLite accepts pgvector's text serialization but omits FOR SHARE.
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """CREATE TABLE jobs (id CHAR(32) PRIMARY KEY, content_hash TEXT, closed_at DATETIME,
            title TEXT, company_name TEXT, location_text TEXT, offer_type TEXT,
            description_text TEXT)"""
        )
        EmbeddingModel.__table__.create(conn)
        conn.exec_driver_sql(
            """CREATE TABLE job_embeddings (job_id CHAR(32), model_key TEXT,
            content_hash TEXT, embedding TEXT, PRIMARY KEY(job_id, model_key))"""
        )
        conn.exec_driver_sql(
            "INSERT INTO jobs VALUES (?, 'v1', NULL, ?, 'A', 'Kiel', 'job', 'Details')",
            [(UUID(int=i).hex, f"Title {i}") for i in range(1, 7)],
        )
    sessions = sessionmaker(engine)
    monkeypatch.setattr(embeddings, "session", sessions.begin)
    monkeypatch.setattr(embeddings, "EMBED_PAGE_SIZE", 3)
    return engine, sessions


class Encoder:
    def encode(self, texts, prefix):
        assert prefix == settings().embedding_passage_prefix
        return [[0.1] * settings().embedding_dimensions for _ in texts]


def test_batched_writes_and_resume_after_interruption(database, monkeypatch):
    engine, sessions = database
    statements = []
    event.listen(engine, "before_cursor_execute", lambda c, cur, sql, *args: statements.append(sql))
    calls = []

    def interrupted(texts, prefix):
        calls.append(texts)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return Encoder().encode(texts, prefix)

    encoder = Encoder()
    monkeypatch.setattr(encoder, "encode", interrupted)
    with pytest.raises(KeyboardInterrupt):
        embeddings.embed_pending(encoder)
    assert [len(batch) for batch in calls] == [3, 3]
    assert sum(sql.startswith("INSERT INTO job_embeddings") for sql in statements) == 1
    assert any("jobs.id >" in sql for sql in statements)
    assert embeddings.embed_pending(Encoder()) == 3
    assert embeddings.embed_pending(Encoder()) == 0
    with sessions.begin() as db:
        db.execute(Job.__table__.update().where(Job.id == UUID(int=1)).values(content_hash="v2"))
    assert embeddings.embed_pending(Encoder()) == 1
    with sessions.begin() as db:
        hashes = dict(db.execute(select(JobEmbedding.job_id, JobEmbedding.content_hash)).all())
        assert len(hashes) == 6 and hashes[UUID(int=1)] == "v2"


def test_skips_jobs_changed_during_inference(database):
    _, sessions = database

    class Concurrent(Encoder):
        def encode(self, texts, prefix):
            with sessions.begin() as db:
                jobs = Job.__table__
                db.execute(jobs.update().where(Job.id == UUID(int=1)).values(content_hash="v2"))
                db.execute(
                    jobs.update().where(Job.id == UUID(int=2)).values(closed_at=datetime.now())
                )
                db.execute(jobs.delete().where(Job.id == UUID(int=3)))
            return super().encode(texts, prefix)

    assert embeddings.embed_pending(Concurrent()) == 3
    assert embeddings.embed_pending(Encoder()) == 1
    assert embeddings.embed_pending(Encoder()) == 0


def test_embedding_page_timings_include_commit_and_partial_page(database, monkeypatch, caplog):
    from types import SimpleNamespace

    monkeypatch.setattr(embeddings, "EMBED_PAGE_SIZE", 4)
    ticks = iter([0, 0, 1, 3, 6, 10, 15, 15, 16, 17, 18, 19, 20])
    monkeypatch.setattr(embeddings, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    caplog.set_level("INFO", logger=embeddings.__name__)
    assert embeddings.embed_pending(Encoder()) == 6
    pages = [line for line in caplog.messages if "DB read" in line]
    assert len(pages) == 2
    assert "page 4 jobs, 0.3 jobs/s, DB read 1.000s, encode 2.000s" in pages[0]
    assert "DB validate 3.000s, write 4.000s, commit 5.000s" in pages[0]
    assert "6/6 processed, 6 saved, 0.3 jobs/s" in pages[1]
    assert "page 2 jobs, 0.4 jobs/s" in pages[1]
