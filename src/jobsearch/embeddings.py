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


# int8 export of the same e5-small weights for the server (EMBEDDING_RUNTIME=onnx): ~400 MB RSS
# instead of ~930 MB with torch, ~2 ms instead of ~11 ms per query. Its query vectors are within
# cosine 0.99 of torch's, so passages embedded with torch keep their model_key.
ONNX_REPO = "Xenova/multilingual-e5-small"
ONNX_REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"


def onnx_files(*, download: bool = False) -> tuple[str, str]:
    from huggingface_hub import hf_hub_download

    config = settings()
    return (
        hf_hub_download(
            ONNX_REPO,
            "onnx/model_quantized.onnx",
            revision=ONNX_REVISION,
            local_files_only=not download,
        ),
        # sentencepiece instead of tokenizer.json: same ids, ~70 MB instead of ~385 MB in RAM
        hf_hub_download(
            config.embedding_model,
            "sentencepiece.bpe.model",
            revision=config.embedding_revision,
            local_files_only=not download,
        ),
    )


class OnnxModel:
    """The slice of SentenceTransformer that Encoder uses: mean pooling, normalized."""

    def __init__(self, *, download: bool = False):
        import onnxruntime
        import sentencepiece

        model_path, spm_path = onnx_files(download=download)
        self.spm = sentencepiece.SentencePieceProcessor(model_file=spm_path)
        options = onnxruntime.SessionOptions()
        # Default is every core, which would fight PostgreSQL on the 2 vCPU server.
        options.intra_op_num_threads = settings().embedding_threads
        options.inter_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(
            model_path, options, providers=["CPUExecutionProvider"]
        )
        self.inputs = {i.name for i in self.session.get_inputs()}
        self.max_seq_length = 512

    def get_embedding_dimension(self) -> int:
        return self.session.get_outputs()[0].shape[-1]

    def ids(self, text: str) -> list[int]:
        # XLM-R ids: sentencepiece id + 1 (fairseq offset), its unk (0) is 3, wrapped in <s> </s>.
        # Matches tokenizer.json, except raw tabs/newlines (queries arrive whitespace-collapsed).
        pieces = [i + 1 if i else 3 for i in self.spm.encode(text)]
        return [0, *pieces[: self.max_seq_length - 2], 2]

    def encode(self, texts: list[str], **_):
        import numpy

        rows = [self.ids(text) for text in texts]
        width = max(map(len, rows))
        ids = numpy.array([row + [1] * (width - len(row)) for row in rows], dtype=numpy.int64)
        mask = (numpy.arange(width) < numpy.array([[len(row)] for row in rows])).astype(numpy.int64)
        feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": numpy.zeros_like(ids)}
        hidden = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
        vectors = (hidden * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
        return vectors / numpy.linalg.norm(vectors, axis=1, keepdims=True)


class Encoder:
    def __init__(self, *, download: bool = False):
        config = settings()
        if config.embedding_runtime == "onnx":
            self.model = OnnxModel(download=download)
            self._finish(config)
            return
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
        self._finish(config)

    def _finish(self, config):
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
    if config.embedding_runtime == "onnx":
        # int8 is for queries only: its passages under the torch model_key would mix two models.
        logger.warning("Skipping passage embedding: run `uv run --extra embeddings jobdata embed`")
        return 0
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
