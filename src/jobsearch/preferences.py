"""Request-local relevance feedback. Never change eligibility or a cached index order."""

from uuid import UUID

import numpy as np

from jobsearch.index import halves, unit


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


def personalize(ranking, votes: dict[UUID, int] | None):
    """Blend the original retrieval rank with centered preference similarity."""
    if not votes or len(ranking) < 2:
        return
    ix = ranking.index
    voted = ix.rows_of(*halves(b"".join(job_id.bytes for job_id in votes)))
    examples = [
        (job_id, unit(ix.vectors[ix.line[[row]]])[0])
        for job_id, row in zip(votes, voted, strict=True)
        if row >= 0 and ix.line[row] >= 0
    ]
    direction = preference_vector(examples, votes)
    if direction is None:
        return
    # Missing vectors keep their slots. Cap the influence to 20 rank points.
    lines = ix.line[ranking.rows[:200]]
    slots = np.flatnonzero(lines >= 0)
    if len(slots) < 2:
        return
    scores = unit(ix.vectors[lines[slots]]) @ direction
    shifts = np.clip((scores - np.median(scores)) * 100, -20, 20)
    order = np.argsort(slots - shifts, kind="stable")
    before = ranking.rows[slots]
    ranking.rows[slots] = before[order]
    ranking.preference_moves = {
        int(before[i]): int(slots[i] - slots[j]) for j, i in enumerate(order) if i != j
    }
