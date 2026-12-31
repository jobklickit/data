"""Shared scoring for job-to-job search and offline evaluation."""

import re
from dataclasses import dataclass

from jobsearch.config import settings
from jobsearch.ingestion.opportunities import parse_title
from jobsearch.skills import extract, key

# Preserve C++, C# and .NET. Generic connectors add no occupational evidence.
WORDS = re.compile(r"\.?\w+(?:\+\+|#)?")
IGNORE = frozenset(
    (
        "als für von und oder im in am bei der die das mit the for of and to "
        "zum zur ein eine ausbildung auszubildende auszubildender praktikum internship "
        "mitarbeiter mitarbeiterin manager vollzeit teilzeit"
    ).split()
)


@dataclass(frozen=True)
class Role:
    terms: frozenset[str]
    seniority: str | None
    offer: str | int


def role(title: str, offer: str | int) -> Role:
    parsed = parse_title(title)
    return Role(
        frozenset(word for word in WORDS.findall(parsed.core) if not word.isdecimal()) - IGNORE,
        parsed.seniority,
        offer,
    )


def adjustment(source: Role, candidate: Role) -> float:
    """Additive bonuses in cosine units. Unknown seniority gives no evidence."""
    config = settings()
    shared = len(source.terms & candidate.terms)
    overlap = 2 * shared / max(1, len(source.terms) + len(candidate.terms))
    level = 0
    if source.seniority and candidate.seniority:
        level = overlap if source.seniority == candidate.seniority else -1
    return (
        config.similar_title_weight * overlap
        + config.similar_offer_weight * (source.offer == candidate.offer)
        + config.similar_seniority_weight * level
    )


SKILL_WINDOW = 50
SKILL_CHARS = 8000


def skill_set(title: str, description: str, company: str) -> frozenset[str]:
    return frozenset(key(term) for term in extract(title, description[:SKILL_CHARS], company))


def skill_bonus(source: frozenset[str], candidate: frozenset[str]) -> float:
    return (
        settings().similar_skill_weight
        * 2
        * len(source & candidate)
        / max(1, len(source) + len(candidate))
    )
