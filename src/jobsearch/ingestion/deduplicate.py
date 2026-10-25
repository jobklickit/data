from difflib import SequenceMatcher

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from jobsearch.config import settings
from jobsearch.db.models import Job, JobEmbedding, JobSource
from jobsearch.ingestion.normalize import normalized_key
from jobsearch.ingestion.store import refresh_canonical


def compatible_titles(left: str, right: str) -> bool:
    return SequenceMatcher(None, normalized_key(left), normalized_key(right)).ratio() >= 0.92


def merge_near_duplicates(db: Session) -> int:
    """Conservative cross-board matching; embeddings alone never cause a merge."""
    config = settings()
    merged = 0
    ids = list(
        db.scalars(
            select(Job.id)
            .join(JobEmbedding)
            .where(
                Job.closed_at.is_(None),
                JobEmbedding.model_key == config.model_key,
                JobEmbedding.content_hash == Job.content_hash,
            )
            .order_by(Job.first_seen_at, Job.id)
        )
    )
    for job_id in ids:
        job = db.get(Job, job_id)
        vector = db.get(JobEmbedding, (job_id, config.model_key))
        if job is None or job.closed_at is not None or vector is None:
            continue
        candidates = list(
            db.scalars(
                select(Job)
                .join(JobEmbedding)
                .where(
                    Job.id != job_id,
                    Job.closed_at.is_(None),
                    Job.offer_type == job.offer_type,
                    func.lower(Job.company_name) == job.company_name.lower(),
                    Job.location_text == job.location_text,
                    JobEmbedding.model_key == config.model_key,
                    JobEmbedding.content_hash == Job.content_hash,
                    JobEmbedding.embedding.cosine_distance(vector.embedding)
                    <= 1 - config.near_duplicate_similarity,
                )
                .order_by(Job.first_seen_at, Job.id)
                .limit(5)
            )
        )
        own_boards = set(db.scalars(select(JobSource.company_id).where(JobSource.job_id == job_id)))
        for candidate in candidates:
            other_boards = set(
                db.scalars(select(JobSource.company_id).where(JobSource.job_id == candidate.id))
            )
            if own_boards & other_boards or not compatible_titles(job.title, candidate.title):
                continue
            keep, drop = sorted((job, candidate), key=lambda j: (j.first_seen_at, str(j.id)))
            db.execute(update(JobSource).where(JobSource.job_id == drop.id).values(job_id=keep.id))
            db.flush()
            refresh_canonical(db, keep.id)
            refresh_canonical(db, drop.id)
            merged += 1
            break
    return merged
