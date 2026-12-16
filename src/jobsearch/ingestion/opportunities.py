"""Derived search fields. These never decide which source or requisition survives."""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

from jobsearch.db.models import Job

GENDER = re.compile(
    r"(?<!\w)(?:[\[(]\s*(?:all genders?|gn|divers)\s*[])]|"
    r"[\[(]?\s*(?:[mwfdx]\s*[/|:]\s*){1,3}[mwfdx]\s*[])]?)(?!\w)",
    re.I,
)
HOURS = re.compile(r"\b(?:vollzeit|teilzeit|full[ -]time|part[ -]time)\b", re.I)
LEVEL = re.compile(r"^(senior|junior|sr\.?|jr\.?)\s+(?=\w)", re.I)


@dataclass(frozen=True)
class Title:
    core: str
    seniority: str | None
    gender: str | None
    hours: tuple[str, ...]


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).lower().split())


def parse_title(title: str) -> Title:
    text = normalized(title)
    gender = GENDER.search(text)
    hours = tuple(
        sorted(
            {
                "full_time" if m.startswith(("voll", "full")) else "part_time"
                for m in HOURS.findall(text)
            }
        )
    )
    core = HOURS.sub(" ", GENDER.sub(" ", text))
    core = re.sub(r"\(\s*\)|\[\s*\]", " ", core)
    core = " ".join(core.split()).strip(" |–—-/,") or text
    level = LEVEL.match(core)
    seniority = None
    if level:
        seniority = "senior" if core.startswith("s") else "junior"
        core = core[level.end() :]
    return Title(core, seniority, gender[0].strip() if gender else None, hours)


def derive_opportunity(job: Job) -> None:
    title = parse_title(job.title)
    job.normalized_title = title.core
    job.seniority = title.seniority
    job.gender_marker = title.gender
    job.opportunity_key = None
    # Short descriptions and unnamed workplaces give too little evidence. Keep
    # specializations, numbers and punctuation (C++, C#, etc.) significant.
    if not job.location_text.strip() or job.is_staffing_agency or not title.core:
        return
    body = normalized(job.description_text)
    if len(body) < 200:
        return
    fields = [
        normalized(job.company_name),
        title.core,
        title.seniority,
        job.offer_type,
        sorted(set(job.employment_type).union(title.hours)),
        job.remote_type,
        job.entry_level,
        job.salary_min,
        job.salary_max,
        job.salary_currency,
        job.salary_period,
        body,
    ]
    job.opportunity_key = hashlib.blake2b(
        json.dumps(fields, ensure_ascii=False, default=str).encode(), digest_size=16
    ).digest()
