"""Reproducible retrieval evaluation, with explicit separation of labels and diagnostics."""

import hashlib
import json
import math
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Literal, NotRequired, TypedDict
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from jobsearch import index
from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import Job, JobEmbedding
from jobsearch.embeddings import Encoder
from jobsearch.search import Offer, SearchFilters, search

Grade = Annotated[int, Field(strict=True, ge=0, le=3)]
MODES = ("keyword", "vector", "hybrid")


class EvaluationHit(TypedDict):
    id: UUID | str
    title: str
    company_name: str
    offer_type: str
    canonical_url: str


class RunReport(TypedDict):
    retrieval_ms_precomputed_query: float
    distinct_before_grouping_at_20: int
    raw_count: int
    grouped_count: int
    results: list[EvaluationHit]
    expected_offer_type_fraction: float | None


class PoolReport(TypedDict):
    status: str
    pool_size: int
    judged_pool_count: int
    pool_coverage: float | None
    unjudged_ids: list[str]
    positive_judgments: int
    metrics: dict[str, dict[str, float]] | None
    missing_corpus_ids: NotRequired[list[str]]


class QueryReport(TypedDict):
    id: str
    query: str
    filters: dict[str, Any]
    expected_offer_types: list[Offer]
    query_encoding_ms: float
    runs: dict[str, RunReport]
    judging: PoolReport


class EvaluationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=300)
    expected_offer_types: list[Offer] = Field(min_length=1)
    rationale: str
    filters: dict[str, Any] = Field(default_factory=dict)
    judgments: dict[UUID, Grade] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_filters(self):
        if "q" in self.filters or "page" in self.filters:
            raise ValueError("Set query separately; evaluation always uses the first result page")
        SearchFilters(q=self.query, **self.filters)
        return self


class EvaluationSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    corpus_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    queries: list[EvaluationQuery] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_queries_and_frozen_judgments(self):
        if len({case.id for case in self.queries}) != len(self.queries):
            raise ValueError("Evaluation query IDs must be unique")
        if any(case.judgments for case in self.queries) and not self.corpus_fingerprint:
            raise ValueError("Judgments require a corpus_fingerprint from a frozen corpus")
        return self


def ranking_metrics(
    ranked_ids: Sequence[str], judgments: Mapping[str, int], k: int = 10
) -> dict[str, float]:
    """Graded nDCG and binary MRR/recall; unknown is not equivalent to irrelevant."""
    if k < 1:
        raise ValueError("k must be positive")
    top = list(ranked_ids[:k])
    if len(top) != len(set(top)):
        raise ValueError("A ranked list must not contain duplicate IDs")
    if any(type(grade) is not int or not 0 <= grade <= 3 for grade in judgments.values()):
        raise ValueError("Judgment grades must be integers from zero to three")
    if set(top) - judgments.keys():
        raise ValueError("All returned top-k jobs need explicit judgments")
    positives = sum(grade > 0 for grade in judgments.values())
    if not positives:
        raise ValueError("At least one positive judgment is required")
    grades = [judgments[job_id] for job_id in top]

    def dcg(values):
        return sum((2**grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(values, 1))

    ideal = dcg(sorted(judgments.values(), reverse=True)[:k])
    reciprocal = next((1 / rank for rank, grade in enumerate(grades, 1) if grade > 0), 0.0)
    return {
        f"ndcg@{k}": dcg(grades) / ideal,
        f"mrr@{k}": reciprocal,
        f"recall@{k}": sum(grade > 0 for grade in grades) / positives,
    }


def corpus_fingerprint(
    rows: Sequence[tuple[str, str]], *, attributes: Sequence[Mapping[str, Any]] = ()
) -> str:
    """Freeze content and facet semantics; a refresh timestamp alone is not a content change."""
    observations = [
        {
            "job_id": str(row["job_id"]),
            **{key: row[key] for key in ("code", "method", "status", "version", "evidence")},
        }
        for row in attributes
    ]
    observations.sort(key=lambda row: (row["job_id"], row["code"], row["method"]))
    payload = json.dumps(
        {"jobs": sorted(rows), "attributes": observations},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class PreparedQuery(Encoder):
    """Reuse one measured query vector across retrieval modes, including when LRU is disabled."""

    def __init__(self, text: str, vector: list[float]):
        self.text = text.strip()
        self.vector = vector

    def query(self, query: str) -> list[float]:
        if query != self.text:
            raise ValueError("Prepared evaluation vector belongs to a different query")
        return self.vector


def judge_pool(
    case: EvaluationQuery, runs: Mapping[str, Mapping[str, Any]], open_ids: set[str]
) -> PoolReport:
    judgments = {str(job_id): grade for job_id, grade in case.judgments.items()}
    pool = {str(hit["id"]) for run in runs.values() for hit in run["results"][:10]}
    judged_pool = pool & judgments.keys()
    result: PoolReport = {
        "status": "unjudged",
        "pool_size": len(pool),
        "judged_pool_count": len(judged_pool),
        "pool_coverage": len(judged_pool) / len(pool) if pool else None,
        "unjudged_ids": sorted(pool - judgments.keys()),
        "positive_judgments": sum(grade > 0 for grade in judgments.values()),
        "metrics": None,
    }
    if judgments.keys() - open_ids:
        result["status"] = "stale_judgments"
        result["missing_corpus_ids"] = sorted(judgments.keys() - open_ids)
    elif not judgments:
        result["status"] = "unjudged"
    elif pool - judgments.keys():
        result["status"] = "incomplete_pool"
    elif not any(judgments.values()):
        result["status"] = "no_positive_judgments"
    else:
        result["status"] = "judged"
        result["metrics"] = {
            mode: ranking_metrics([str(hit["id"]) for hit in run["results"]], judgments)
            for mode, run in runs.items()
        }
    return result


def evaluate_cases(
    db: Session,
    encoder: Encoder,
    suite: EvaluationSuite,
    open_rows: Sequence[tuple[str, str]],
    *,
    attributes: Sequence[Mapping[str, Any]] = (),
) -> dict:
    fingerprint = corpus_fingerprint(open_rows, attributes=attributes)
    if suite.corpus_fingerprint and suite.corpus_fingerprint != fingerprint:
        raise ValueError("Corpus changed. Re-freeze it and rejudge before comparing relevance.")
    open_ids = {row[0] for row in open_rows}
    reports: list[QueryReport] = []
    for case in suite.queries:
        filters = SearchFilters(q=case.query, **case.filters)
        # Measure one query encoding separately; all retrieval branches reuse the same vector.
        started = time.perf_counter()
        prepared = PreparedQuery(case.query, encoder.query(case.query))
        encoding_ms = (time.perf_counter() - started) * 1000
        runs: dict[str, RunReport] = {}
        for mode in MODES:
            started = time.perf_counter()
            response = search(db, prepared, filters, mode=mode, grouped=True)
            hits = response["results"][:10]
            runs[mode] = {
                "distinct_before_grouping_at_20": response["distinct_before_grouping_at_20"],
                "raw_count": response["raw_count"],
                "grouped_count": response["candidate_count"],
                "retrieval_ms_precomputed_query": (time.perf_counter() - started) * 1000,
                "results": [
                    EvaluationHit(
                        id=hit["id"],
                        title=hit["title"],
                        company_name=hit["company_name"],
                        offer_type=hit["offer_type"],
                        canonical_url=hit["canonical_url"],
                    )
                    for hit in hits
                ],
                "expected_offer_type_fraction": (
                    sum(hit["offer_type"] in case.expected_offer_types for hit in hits) / len(hits)
                    if hits
                    else None
                ),
            }
        reports.append(
            {
                "id": case.id,
                "query": case.query,
                "filters": case.filters,
                "expected_offer_types": case.expected_offer_types,
                "query_encoding_ms": encoding_ms,
                "runs": runs,
                "judging": judge_pool(case, runs, open_ids),
            }
        )
    judged = [metrics for row in reports if (metrics := row["judging"]["metrics"]) is not None]
    aggregate = None
    if judged:
        aggregate = {
            mode: {
                metric: sum(metrics[mode][metric] for metrics in judged) / len(judged)
                for metric in ("ndcg@10", "mrr@10", "recall@10")
            }
            for mode in MODES
        }
    config = settings()
    return {
        "corpus_fingerprint": fingerprint,
        "open_jobs": len(open_rows),
        "model_key": config.model_key,
        "embedding_dimensions": config.embedding_dimensions,
        "ranking": {
            "rrf_k": config.rrf_k,
            "vector_weight": config.rrf_vector_weight,
            "text_weight": config.rrf_text_weight,
            "candidate_limit_per_branch": None,
        },
        "total_queries": len(reports),
        "fully_judged_queries": len(judged),
        "relevance_metrics": aggregate,
        "recall_scope": "Only the manually supplied positive judgments in this frozen corpus",
        "type_diagnostic_note": "Expected offer type is not a relevance judgment",
        "timing_note": (
            "One local run; query encoding is measured once, retrieval reuses that vector"
        ),
        "queries": reports,
    }


def evaluate(path: Path, *, encoder: Encoder | None = None) -> dict:
    from jobsearch.db.attributes import JobAttribute

    suite = EvaluationSuite.model_validate(yaml.safe_load(path.read_text()))
    with session() as db:
        # One database snapshot covers all branches and queries, even if a crawler is running.
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        if db.scalar(
            select(Job.id).where(Job.closed_at.is_(None), Job.normalized_title.is_(None)).limit(1)
        ):
            raise ValueError("Run jobdata prepare before evaluating grouped results.")
        index.serve(db)
        rows = [
            (str(job_id), content_hash)
            for job_id, content_hash in db.execute(
                select(Job.id, Job.content_hash).where(Job.closed_at.is_(None)).order_by(Job.id)
            )
        ]
        if not rows:
            raise ValueError("No open jobs to evaluate. Crawl and embed a corpus first.")
        config = settings()
        embedded_ids = set(
            db.scalars(
                select(JobEmbedding.job_id)
                .join(Job)
                .where(
                    Job.closed_at.is_(None),
                    JobEmbedding.model_key == config.model_key,
                    JobEmbedding.content_hash == Job.content_hash,
                )
            )
        )
        if len(embedded_ids) != len(rows):
            raise ValueError("Every open job needs a current embedding for a fair comparison.")
        observations = list(
            db.execute(
                select(
                    JobAttribute.job_id,
                    JobAttribute.code,
                    JobAttribute.method,
                    JobAttribute.status,
                    JobAttribute.version,
                    JobAttribute.evidence,
                )
                .join(Job)
                .where(Job.closed_at.is_(None))
            ).mappings()
        )
        result = evaluate_cases(db, encoder or Encoder(), suite, rows, attributes=observations)
        # CLI json.dumps has no default=str; keep the report a plain JSON artifact.
        return json.loads(json.dumps(result, default=str))
