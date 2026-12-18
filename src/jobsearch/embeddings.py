import importlib
import logging
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import EmbeddingModel, Job, JobEmbedding
from jobsearch.description_sections import sections
from jobsearch.ingestion.opportunities import parse_title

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
        if not self.lock.acquire(timeout=0.05):
            raise InferenceBusy("Local inference is busy")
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
            batch = [
                (job.id, job.content_hash, passage(job, config.embedding_input)) for job in rows
            ]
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
