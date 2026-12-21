from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from jobsearch import embeddings
from jobsearch.config import settings
from jobsearch.db.models import EmbeddingModel, Job, JobEmbedding


@pytest.fixture
def database(monkeypatch, tmp_path):
    # Exercise SQLAlchemy's real paging and multi-row upsert without PostgreSQL.
    # SQLite accepts pgvector's text serialization but omits FOR SHARE.
    engine = create_engine(f"sqlite:///{tmp_path / 'embeddings.db'}")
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
    ticks = iter([0, 1, 3, 6, 10, 15, 16, 17, 18, 19, 20])
    reads = iter([0, 1, 1, 5])
    monkeypatch.setattr(
        embeddings,
        "time",
        SimpleNamespace(monotonic=lambda: next(ticks), perf_counter=lambda: next(reads)),
    )
    caplog.set_level("INFO", logger=embeddings.__name__)
    assert embeddings.embed_pending(Encoder()) == 6
    pages = [line for line in caplog.messages if "DB read" in line]
    assert len(pages) == 2
    assert "page 4 jobs, 0.3 jobs/s, DB read 1.000s, encode 2.000s" in pages[0]
    assert "DB validate 3.000s, write 4.000s, commit 5.000s" in pages[0]
    assert "6/6 processed, 6 saved, 0.3 jobs/s" in pages[1]
    assert "page 2 jobs, 0.4 jobs/s, DB read 4.000s" in pages[1]
    assert "read wait 1.000s" in pages[1]


def test_prefetched_page_is_revalidated_before_writing(database, monkeypatch):
    from threading import Event

    _, sessions = database
    ready = Event()
    read = embeddings._read_page

    def track(query, variant):
        result = read(query, variant)
        if result[0] and result[0][0][0] == UUID(int=4):
            ready.set()
        return result

    monkeypatch.setattr(embeddings, "_read_page", track)

    class Concurrent(Encoder):
        def encode(self, texts, prefix):
            assert ready.wait(timeout=5), "Next page was not prefetched during inference"
            with sessions.begin() as db:
                db.execute(
                    Job.__table__.update().where(Job.id == UUID(int=4)).values(content_hash="v2")
                )
            return super().encode(texts, prefix)

    assert embeddings.embed_pending(Concurrent()) == 5
    assert embeddings.embed_pending(Encoder()) == 1


def test_eta_forgets_slow_pages(database, monkeypatch, caplog):
    from time import perf_counter
    from types import SimpleNamespace

    monkeypatch.setattr(embeddings, "EMBED_PAGE_SIZE", 1)
    monkeypatch.setattr(embeddings, "ETA_PAGES", 2)
    # First page takes 100 seconds, then one second per page, including empty read waits.
    ticks = iter([0] + [n for n in range(100, 106) for _ in range(5)])
    monkeypatch.setattr(
        embeddings,
        "time",
        SimpleNamespace(monotonic=lambda: next(ticks), perf_counter=perf_counter),
    )
    caplog.set_level("INFO", logger=embeddings.__name__)
    assert embeddings.embed_pending(Encoder()) == 6
    pages = [line for line in caplog.messages if "DB read" in line]
    assert "recent 1.0 jobs/s, ETA 0:00:03" in pages[2]
    assert "ETA n/a" in pages[-1]


def test_psycopg_upsert_sends_binary_vectors_without_interpolating_data():
    from unittest.mock import MagicMock

    from pgvector import Vector
    from psycopg.adapt import PyFormat, Transformer
    from psycopg.pq import Format

    db = MagicMock()
    conn = db.connection.return_value
    conn.dialect.name = "postgresql"
    conn.dialect.driver = "psycopg"
    conn.info = {}
    transformer = Transformer()
    conn.connection.driver_connection = transformer
    rows = [
        dict(
            job_id=UUID(int=i),
            model_key="model's key",
            content_hash="v1",
            embedding=[0.25, -0.5, i],
        )
        for i in (1, 2)
    ]
    embeddings._upsert_embeddings(db, rows)
    sql, params = conn.exec_driver_sql.call_args.args
    assert sql.count("%b::vector") == 2 and "model's key" not in sql
    assert len(params) == 8
    encoded = transformer.dump_sequence(params[3::4], [PyFormat.BINARY] * 2)
    assert list(transformer.formats) == [Format.BINARY] * 2
    for row, payload in zip(rows, encoded, strict=True):
        assert Vector.from_binary(payload).to_list() == row["embedding"]
