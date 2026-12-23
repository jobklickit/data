import importlib
import logging
import threading
import time
import unicodedata
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from pgvector import Vector
from pgvector.psycopg.vector import VectorBinaryDumper
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, load_only

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import EmbeddingModel, Job, JobEmbedding
from jobsearch.description_sections import sections
from jobsearch.ingestion.opportunities import parse_title

logger = logging.getLogger(__name__)


class InferenceBusy(Exception):
    pass


# Searches that arrive together take turns at the model. It was 0.05 s: of four at once, three
# got a 503 (an assistant sends its searches in parallel). This is the total for one request,
# which may ask for 25 terms: it holds a database connection meanwhile, and others wait at
# most 5 s for one (pool_timeout).
LOCK_WAIT_SECONDS = 2.0
# Per request: Starlette runs each one in a thread with its own copy of the context.
_waited: ContextVar[float] = ContextVar("waited_for_model", default=0.0)


def take_turn(lock) -> None:
    if lock.acquire(blocking=False):
        return
    started = time.monotonic()
    acquired = lock.acquire(timeout=max(0.0, LOCK_WAIT_SECONDS - _waited.get()))
    _waited.set(_waited.get() + time.monotonic() - started)
    if not acquired:
        raise InferenceBusy("Local inference is busy")


class Encoder:
    def __init__(self, *, download: bool = False):
        config = settings()
        torch = importlib.import_module("torch")
        torch.set_num_threads(config.embedding_threads)
        library = importlib.import_module("sentence_transformers")
        self.model = library.SentenceTransformer(
            config.embedding_model,
            revision=config.embedding_revision,
            device=config.embedding_device,
            local_files_only=not download,
            trust_remote_code=False,
        )
        self.model.max_seq_length = 512
        get_dimensions = getattr(self.model, "get_embedding_dimension", None)
        if get_dimensions is None:
            get_dimensions = self.model.get_sentence_embedding_dimension
        if get_dimensions() != config.embedding_dimensions:
            raise ValueError("Model dimensions differ from the configured database schema")
        self.lock = threading.Lock()
        self.cached_query = lru_cache(maxsize=config.query_cache_size)(self._query)

    def encode(self, texts: list[str], prefix: str) -> list[list[float]]:
        take_turn(self.lock)
        try:
            return self.model.encode(
                [prefix + text for text in texts],
                normalize_embeddings=True,
                batch_size=settings().embedding_batch_size,
                show_progress_bar=False,
            ).tolist()
        finally:
            self.lock.release()

    def _query(self, query: str) -> list[float]:
        return self.encode([query], settings().embedding_query_prefix)[0]

    def query(self, query: str) -> list[float]:
        return self.cached_query(" ".join(unicodedata.normalize("NFKC", query).split()))


class QueryEncoder(Encoder):
    """Search queries on the int8 ONNX model (scripts/quantize_query_model.py), no torch:
    job vectors use the full-precision Encoder."""

    def __init__(self):
        config = settings()
        path = Path(config.query_model_dir)
        source = f"{config.embedding_model}@{config.embedding_revision}"
        if (path / "source").read_text().strip() != source:
            raise ValueError(f"{path} is not {source}; rerun scripts/quantize_query_model.py")
        ort = importlib.import_module("onnxruntime")
        self.np = importlib.import_module("numpy")
        options = ort.SessionOptions()
        options.intra_op_num_threads = config.embedding_threads
        options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False  # the arena kept peak batch memory after each query
        self.session = ort.InferenceSession(
            str(path / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        if self.session.get_outputs()[0].shape[-1] != config.embedding_dimensions:
            raise ValueError("Model dimensions differ from the configured database schema")
        self.tokenizer = importlib.import_module("sentencepiece").SentencePieceProcessor(
            model_file=str(path / "sentencepiece.bpe.model")
        )
        self.lock = threading.Lock()
        self.cached_query = lru_cache(maxsize=config.query_cache_size)(self._query)

    def token_ids(self, text: str) -> list[int]:
        # XLM-R IDs: SentencePiece's plus one, its <unk> (0) becomes 3;
        # <s> 0 ... </s> 2; 512 at most.
        pieces = [i + 1 if i else 3 for i in self.tokenizer.encode(text)]
        return [0, *pieces[:510], 2]

    def encode(self, texts: list[str], prefix: str) -> list[list[float]]:
        # One text at a time: no padding, so the E5 mean pooling is a plain mean over the tokens.
        take_turn(self.lock)
        try:
            np = self.np
            vectors = []
            for text in texts:
                ids = np.array([self.token_ids(prefix + text)], dtype=np.int64)
                ones = np.ones_like(ids)
                output = self.session.run(
                    None, {"input_ids": ids, "attention_mask": ones, "token_type_ids": ones * 0}
                )[0]
                hidden = np.asarray(output)[0]
                vector = hidden.mean(axis=0)
                vectors.append((vector / np.linalg.norm(vector)).tolist())
            return vectors
        finally:
            self.lock.release()


def focused_passage(job: Job, extractor=sections) -> str:
    title = parse_title(job.title)
    body = "\n".join(filter(None, extractor(job.description_text))) or job.description_text
    return "\n".join(filter(None, (title.core, title.seniority, job.offer_type, body)))


def passage(job: Job, variant: str = "current") -> str:
    if variant == "focused":
        return focused_passage(job)
    return "\n".join(
        (job.title, job.company_name, job.location_text, job.offer_type, job.description_text)
    )


# One database page spans several inference batches. SentenceTransformer sorts
# those texts by length before batching, so shorter inputs need less padding.
EMBED_PAGE_SIZE = 256
ETA_PAGES = 20


def _read_page(query, variant):
    started = time.perf_counter()
    with session() as db:
        batch = [(job.id, job.content_hash, passage(job, variant)) for job in db.scalars(query)]
    return batch, time.perf_counter() - started


def _pages(page, variant):
    # Only plain values cross threads. The reader always owns its session and
    # never holds a transaction open while waiting for the encoder or writer.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="embedding-read") as reader:
        pending = reader.submit(_read_page, page, variant)
        while True:
            batch, elapsed = pending.result()
            if not batch:
                return
            more = len(batch) == EMBED_PAGE_SIZE
            if more:
                pending = reader.submit(_read_page, page.where(Job.id > batch[-1][0]), variant)
            yield batch, elapsed
            if not more:
                return


def _upsert_embeddings(db: Session, rows: list[dict]) -> None:
    connection = db.connection()
    if connection.dialect.name == "postgresql" and connection.dialect.driver == "psycopg":
        # Explicit casts let PostgreSQL infer the extension type without an OID
        # lookup. Only register a dumper, leaving pooled connection reads alone.
        if not connection.info.get("embedding_binary_dumper"):
            driver = connection.connection.driver_connection
            assert driver is not None
            driver.adapters.register_dumper(Vector, VectorBinaryDumper)
            connection.info["embedding_binary_dumper"] = True
        values = ", ".join(["(%s, %s, %s, %b::vector)"] * len(rows))
        params = tuple(
            value
            for row in rows
            for value in (
                row["job_id"],
                row["model_key"],
                row["content_hash"],
                Vector(row["embedding"]),
            )
        )
        connection.exec_driver_sql(
            "INSERT INTO job_embeddings (job_id, model_key, content_hash, embedding) VALUES "
            + values
            + " ON CONFLICT (job_id, model_key) DO UPDATE SET "
            "content_hash = excluded.content_hash, embedding = excluded.embedding",
            params,
        )
        return

    stmt = insert(JobEmbedding).values(rows)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[JobEmbedding.job_id, JobEmbedding.model_key],
            set_={"content_hash": stmt.excluded.content_hash, "embedding": stmt.excluded.embedding},
        )
    )


def embed_pending(encoder: Encoder) -> int:
    config = settings()
    key = config.model_key
    pending = (
        select(Job)
        .outerjoin(
            JobEmbedding,
            (JobEmbedding.job_id == Job.id) & (JobEmbedding.model_key == key),
        )
        .where(
            Job.closed_at.is_(None),
            or_(JobEmbedding.job_id.is_(None), JobEmbedding.content_hash != Job.content_hash),
        )
    )
    with session() as db:
        model = db.get(EmbeddingModel, key)
        if model is None:
            db.add(EmbeddingModel(model_key=key, dimensions=config.embedding_dimensions))
        elif model.dimensions != config.embedding_dimensions:
            raise ValueError(
                "Embedding model dimension mismatch; generate a schema migration first"
            )
        total = db.scalar(pending.with_only_columns(func.count(Job.id))) or 0
    logger.info(
        "Embedding %d pending jobs on %s, batch size %d",
        total,
        config.embedding_device,
        config.embedding_batch_size,
    )
    page = (
        pending.options(
            load_only(
                Job.id,
                Job.content_hash,
                Job.title,
                Job.company_name,
                Job.location_text,
                Job.offer_type,
                Job.description_text,
                raiseload=True,
            )
        )
        .order_by(Job.id)
        .limit(EMBED_PAGE_SIZE)
    )
    started = time.monotonic()
    count = processed = 0
    recent = deque([(started, 0)], maxlen=ETA_PAGES + 1)
    for batch, read_seconds in _pages(page, config.embedding_input):
        page_start = recent[-1][0]
        read_end = time.monotonic()
        vectors = encoder.encode([row[2] for row in batch], config.embedding_passage_prefix)
        encode_end = time.monotonic()
        with session() as db:
            # Lock only for the short write transaction. A crawler update must
            # not slip between the hash check and the upsert.
            current = dict(
                db.execute(
                    select(Job.id, Job.content_hash)
                    .where(Job.id.in_([row[0] for row in batch]), Job.closed_at.is_(None))
                    .order_by(Job.id)
                    .with_for_update(read=True)
                ).all()
            )
            rows = [
                dict(job_id=job_id, model_key=key, content_hash=content_hash, embedding=vector)
                for (job_id, content_hash, _), vector in zip(batch, vectors, strict=True)
                if current.get(job_id) == content_hash
            ]
            validate_end = time.monotonic()
            if rows:
                _upsert_embeddings(db, rows)
            write_end = time.monotonic()
        committed = time.monotonic()
        count += len(rows)
        processed += len(batch)
        recent.append((committed, processed))
        since, previous = recent[0]
        rolling = (processed - previous) / max(committed - since, 0.001)
        rate = processed / max(committed - started, 0.001)
        page_rate = len(batch) / max(committed - page_start, 0.001)
        eta = (
            timedelta(seconds=round((total - processed) / rolling)) if processed < total else "n/a"
        )
        logger.info(
            "Embedding %d/%d processed, %d saved, %.1f jobs/s, recent %.1f jobs/s, ETA %s | "
            "page %d jobs, %.1f jobs/s, DB read %.3fs, encode %.3fs, "
            "DB validate %.3fs, write %.3fs, commit %.3fs, read wait %.3fs",
            processed,
            total,
            count,
            rate,
            rolling,
            eta,
            len(batch),
            page_rate,
            read_seconds,
            encode_end - read_end,
            validate_end - encode_end,
            write_end - validate_end,
            committed - write_end,
            read_end - page_start,
        )
    logger.info("Embedding complete: %d saved, %d changed or closed", count, processed - count)
    return count
