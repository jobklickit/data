"""Publish a complete graph in one transaction. Requests read only indexed rows."""

import re

from sqlalchemy import delete, insert, select, text
from sqlalchemy.orm import Session

from jobsearch.db import session
from jobsearch.db.models import Job, SkillLinks
from jobsearch.skills import key, learn, rank_key


def refresh():
    with session() as db:
        if not db.scalar(text("SELECT pg_try_advisory_xact_lock(714223)")):
            raise RuntimeError("Skill discovery is already running")
        query = (
            select(Job.title, Job.company_name, Job.description_text, Job.opportunity_key)
            .where(Job.closed_at.is_(None))
            .execution_options(yield_per=250)
        )
        with db.execute(query) as rows:
            report = learn(rows.mappings())
        links = report.pop("links")
        db.execute(delete(SkillLinks))
        if links:
            db.execute(insert(SkillLinks), [dict(term=k, suggestions=v) for k, v in links.items()])
        return {**report, "linked_terms": len(links)}


def related(db: Session, query: str) -> list[dict]:
    """Support simple terms and explicit OR expansions without rewriting complex queries."""
    parts = re.split(r"\s+(?:oder|or)\s+", query.strip(), flags=re.I)
    if not query.strip() or len(parts) > 5:
        return []
    terms = set()
    for part in parts:
        if part.startswith('"') and part.endswith('"'):
            part = part[1:-1]
        term = key(part)
        if not re.fullmatch(r"[\w.][\w.+#/ -]{1,63}", term) or " -" in term:
            return []
        terms.add(term)
    suggestions = {}
    for items in db.scalars(select(SkillLinks.suggestions).where(SkillLinks.term.in_(terms))):
        for item in items:
            term = key(item["term"])
            if term in terms:
                continue
            if term not in suggestions or item["jobs"] > suggestions[term]["jobs"]:
                suggestions[term] = item
    ranked = [
        item
        for item in sorted(suggestions.values(), key=rank_key)
        if len(query) + len(item["term"]) + 8 <= 300
    ]
    return [x for x in ranked if not x.get("occupation")][:5] + [
        x for x in ranked if x.get("occupation")
    ][:3]
