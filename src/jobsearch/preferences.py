"""Request-local relevance feedback. Never change eligibility or a cached index order."""

from uuid import UUID

import numpy as np
from sqlalchemy import select

from jobsearch.config import settings
from jobsearch.db.models import Job, JobEmbedding


def preference_vector(examples, votes):
    sides = {1: [], -1: []}
    for job_id, vector in examples:
        length = np.linalg.norm(vector)
        if length > 0 and np.isfinite(length):
            sides[votes[job_id]].append(np.asarray(vector) / length)
    positive, negative = (np.mean(sides[sign], axis=0) if sides[sign] else 0 for sign in (1, -1))
    direction = positive - 0.6 * negative
    if np.linalg.norm(direction) > 1e-6:
        return direction
    return None


def current_vectors(ids):
    return (
        select(JobEmbedding.job_id)
        .join(Job, Job.id == JobEmbedding.job_id)
        .where(
            Job.id.in_(ids),
            Job.closed_at.is_(None),
            JobEmbedding.model_key == settings().model_key,
            JobEmbedding.content_hash == Job.content_hash,
        )
    )


def personalize(db, ranking, votes: dict[UUID, int] | None):
    """Blend the original retrieval rank with centered preference similarity."""
    if not votes or len(ranking) < 2:
        return
    examples = db.execute(current_vectors(list(votes)).add_columns(JobEmbedding.embedding))
    direction = preference_vector(examples, votes)
    if direction is None:
        return
    ids = ranking.ids(200)
    distance = JobEmbedding.embedding.cosine_distance(direction.tolist())
    scores = {
        job_id: (1 - value) * np.linalg.norm(direction)
        for job_id, value in db.execute(current_vectors(ids).add_columns(distance))
        if value is not None and np.isfinite(value)
    }
    if len(scores) < 2:
        return
    baseline = np.median(list(scores.values()))
    # Missing vectors keep their slots. Cap the influence to 20 rank points.
    slots = np.array([i for i, job_id in enumerate(ids) if job_id in scores])
    shifts = np.clip([(scores[ids[i]] - baseline) * 100 for i in slots], -20, 20)
    order = np.argsort(slots - shifts, kind="stable")
    before = ranking.rows[slots]
    ranking.rows[slots] = before[order]
    ranking.preference_moves = {
        int(before[i]): int(slots[i] - slots[j]) for j, i in enumerate(order) if i != j
    }
