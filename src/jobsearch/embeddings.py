import importlib
import logging
import threading
import unicodedata
from functools import lru_cache

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import EmbeddingModel, Job, JobEmbedding

logger = logging.getLogger(__name__)


class InferenceBusy(Exception):
    pass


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
        if not self.lock.acquire(timeout=0.05):
            raise InferenceBusy("Local inference is busy")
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


def passage(job: Job) -> str:
    return "\n".join(
        (job.title, job.company_name, job.location_text, job.offer_type, job.description_text)
    )


def embed_pending(encoder: Encoder) -> int:
    config = settings()
    count = 0
    with session() as db:
        model = db.get(EmbeddingModel, config.model_key)
        if model is None:
            db.add(
                EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions)
            )
        elif model.dimensions != config.embedding_dimensions:
            raise ValueError(
                "Embedding model dimension mismatch; generate a schema migration first"
            )
    while True:
        with session() as db:
            rows = list(
                db.scalars(
                    select(Job)
                    .outerjoin(
                        JobEmbedding,
                        (
                            (JobEmbedding.job_id == Job.id)
                            & (JobEmbedding.model_key == config.model_key)
                        ),
                    )
                    .where(
                        Job.closed_at.is_(None),
                        or_(
                            JobEmbedding.job_id.is_(None),
                            JobEmbedding.content_hash != Job.content_hash,
                        ),
                    )
                    .order_by(Job.id)
                    .limit(config.embedding_batch_size)
                )
            )
            batch = [(job.id, job.content_hash, passage(job)) for job in rows]
        if not batch:
            logger.info("Embedding complete: %d jobs updated", count)
            return count
        logger.info("Embedding batch of %d jobs (%d updated so far)", len(batch), count)
        vectors = encoder.encode([row[2] for row in batch], config.embedding_passage_prefix)
        with session() as db:
            for (job_id, content_hash, _), vector in zip(batch, vectors, strict=True):
                current = db.get(Job, job_id)
                if current is None or current.content_hash != content_hash or current.closed_at:
                    continue
                statement = insert(JobEmbedding).values(
                    job_id=job_id,
                    model_key=config.model_key,
                    content_hash=content_hash,
                    embedding=vector,
                )
                db.execute(
                    statement.on_conflict_do_update(
                        index_elements=[JobEmbedding.job_id, JobEmbedding.model_key],
                        set_={"content_hash": content_hash, "embedding": vector},
                    )
                )
                count += 1
