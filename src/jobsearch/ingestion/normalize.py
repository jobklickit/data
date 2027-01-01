import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from jobsearch.ingestion.geocode import COUNTRIES
from jobsearch.ingestion.privacy import clean_text
from jobsearch.sources.base import Location, SourceJob
from jobsearch.sources.urls import safe_url

OFFER_PATTERNS = [
    ("dual", r"dual(?:es|en|er)?\s+(?:studium|studien|student)|dual study"),
    ("ausbildung", r"ausbildung|auszubild|azubi|apprentice"),
    ("werkstudent", r"werkstudent|working student"),
    ("praktikum", r"praktik|\bintern(?:ship)?\b"),
    ("trainee", r"trainee"),
]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalized_key(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"\(?\b[mwdf](?:\s*[/|]\s*[mwdf]){1,3}\)?", "", value)
    return " ".join(re.sub(r"[^\w]+", " ", value).split())


def exact_hash(title: str, company: str, location_text: str) -> str:
    return digest("|".join(normalized_key(x) for x in (title, company, location_text)))


@dataclass
class NormalizedJob:
    fields: dict
    locations: list[Location]
    valid_through: datetime | None = None

    def snapshot(self) -> dict:
        fields = dict(self.fields)
        if fields["posted_at"]:
            fields["posted_at"] = fields["posted_at"].isoformat()
        for name in ("salary_min", "salary_max"):
            if fields[name] is not None:
                fields[name] = str(fields[name])
        return {
            "fields": fields,
            "locations": [asdict(loc) for loc in self.locations],
            "valid_through": self.valid_through.isoformat() if self.valid_through else None,
        }


def remote_type(text: str) -> str:
    """Unknown is distinct from remote: only what the title, source hint or office text
    ("Remote - Europe", "Berlin (Hybrid)") states is classified."""
    if re.search(r"hybrid", text, re.I):
        return "hybrid"
    if re.search(r"remote|homeoffice|home.office", text, re.I):
        return "remote"
    return "unknown"


def salary_amount(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid salary amount") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("Invalid salary amount")
    return amount


# Symbols that belong to names or units, although Unicode files them with decorations.
KEPT_SYMBOLS = set("°©®™")


def clean_title(value: str) -> str:
    """Drop decorative symbols ("➥ Ausbildung …", "🚀 Sales …") and the separators they
    leave behind; letters, digits, brackets and ordinary punctuation stay."""
    # Decorative symbols go, and so do invisible format characters such as soft hyphens
    # ("An\u00adla\u00adgen\u00adme\u00adcha\u00adni\u00adker"), which break text search.
    text = "".join(
        char
        for char in unicodedata.normalize("NFC", value)
        if unicodedata.category(char) not in ("So", "Cf") or char in KEPT_SYMBOLS
    )
    text = " ".join(text.split())
    return text.strip(" -–—|:•·*>~_").strip()


# Where the job itself starts: ads usually open with the company ("Wer wir sind ..."), the
# tasks say more about the job. Matched at the start of a line; the heading may share it.
TASKS = re.compile(
    r"^(?:ihre|deine|eure|die)?\s*"
    r"(?:aufgaben|tätigkeiten|tätigkeitsbereich|verantwortlichkeiten)\b"
    r"|^das\s+(?:erwartet|erwarten)\s+(?:dich|sie|euch)\b"
    r"|^was\s+(?:dich|sie|euch)\s+(?:erwartet|erwarten)\b"
    r"|^(?:dein|ihr|euer)\s+(?:job|aufgabengebiet|einsatzgebiet|verantwortungsbereich)\b"
    r"|^(?:what you(?:['’]ll| will) do|the role|your role)\b"
    r"|^(?:(?:your|our|the|key|main)\s+)*(?:"
    # "Tasks and responsibilities" is one heading. Alone, "tasks" and "duties" also open
    # sentences ("Duties as assigned"), so they need the end of the line or a colon.
    r"(?:tasks|duties|responsibilities)\s*(?:and|&|/)\s*(?:tasks|duties|responsibilities)\b"
    r"|responsibilities\b|(?:tasks|duties)(?=\s*(?::|$)))"
    r"|^your tasks\b",
    re.I,
)
SNIPPET = 280


def snippet(description: str) -> str:
    """The first SNIPPET characters from the tasks section if there is one, else from the start.
    Keeps line breaks (list items, paragraphs) and cuts at a word with an ellipsis."""
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    start = next((i for i, line in enumerate(lines) if TASKS.match(line)), None)
    if start is not None:
        heading = TASKS.match(lines[start])
        rest = lines[start][heading.end() :].lstrip(" :–-")
        lines = ([rest] if rest else []) + lines[start + 1 :]
    text = "\n".join(lines)
    if len(text) <= SNIPPET:
        return text
    head = text[:SNIPPET]
    cut = head.rsplit(None, 1)[0] if any(c.isspace() for c in head) else head
    if "\n" in cut and len(cut.rsplit("\n", 1)[1]) < 20:  # no lone "Ihr …" from the next heading
        cut = cut.rsplit("\n", 1)[0]
    return cut.rstrip(" ,;:–-") + " …"


OPEN_APPLICATION = re.compile(
    r"\b(?:initiativ|spontan|blind)[- ]?bewerbung"
    r"|\b(?:initiative|spontaneous|speculative|unsolicited) application"
    r"|\bcandidature spontanée|\btalent[- ]?pool\b|\bfreelance pool\b",
    re.I,
)


def placeholder_text(description: str) -> bool:
    """Dummy text where the ad should be: a template or a theme's demo, no vacancy (Personio's
    sample jobs, demo restaurants of 2017). One left further down in a real ad doesn't count."""
    return description.lstrip().casefold().startswith("lorem ipsum")


def unfilled_open_application(title: str, description: str) -> bool:
    """An open application whose template was never filled in ("Text Text Text"). Vacancies stay
    without a description too: title, employer and link still lead to a real job."""
    return bool(OPEN_APPLICATION.search(title)) and (
        len(description) < 200 or "lorem ipsum" in description.casefold()
    )


# Function words of the languages DACH ads are written in, and of other European languages.
DACH_WORDS = set(
    "und der die das mit für wir sie ist den ein eine werden zu im auf bei "  # German
    "and the of to with for our you we are is will your in "  # English
    "et les des vous pour nous dans une est avec sur au "  # French
    "di che per con il della una sono nel gli alla".split()  # Italian
)
OTHER_WORDS = (
    set(
        "och att för som är på av till ett vi dig hos eller "  # Swedish
        "og at til er du af "  # Danish, Norwegian
        "ja on se että tai sekä olet sinulla meillä myös "  # Finnish
        "het een van voor wij zijn naar jij jouw ook "  # Dutch
        "się oraz jest dla lub na do pracy nie "  # Polish
        "pro je že nebo jsme jako práce si "  # Czech, Slovak
        "los las para que del nuestro os com uma em não você nosso "  # Spanish, Portuguese
        "és az egy hogy vagy nem meg și cu pentru care sau este din".split()  # Hungarian, Romanian
    )
    - DACH_WORDS
)


# Account and legal pages of a career site, read as text before pages were classified, and
# the bot check of Anubis (intew.de, Dec 2026): the whole title, or all of it before the
# site's name ("Register | Kienbaum"). Python and SQL.
UTILITY_PAGE = (
    r"^(?:register|registering to|registration|registrierung(?: auf)?|anmelden|log ?in"
    r"|sign (?:in|up)|(?:reset|forgot) password|passwort (?:vergessen|zurücksetzen)"
    r"|get ai recommendations|job ?alert|job search|impressum|datenschutz(?:erklärung)?"
    r"|kontakt|making sure you['’]re not a bot)\W*(?:$|\s[–·|-]\s)"
)


def foreign_language(text: str) -> bool:
    """Clearly written in another language than German, English, French or Italian."""
    letters = [char for char in text if char.isalpha()]
    if sum(char > "\u024f" for char in letters) * 3 > len(letters):  # Not Latin: Japanese, Greek
        return True
    # One-letter words don't count: the "w" of "(m/w/d)" is Polish for "in".
    words = re.findall(r"[^\W\d_]{2,}", text.casefold())[:600]
    other = sum(word in OTHER_WORDS for word in words)
    return (
        len(words) >= 15
        and other >= 0.05 * len(words)
        and other > 2 * sum(word in DACH_WORDS for word in words)
    )


def unwanted(title: str, description: str, *, placed: bool) -> bool:
    """Ads no search should show. A foreign-language ad counts only without a workplace: it
    would match every country, while a Polish ad for a job in Rostock is a real DACH job."""
    return (
        bool(re.search(UTILITY_PAGE, title, re.I))
        or placeholder_text(description)
        or unfilled_open_application(title, description)
        or (not placed and foreign_language(f"{title} {description}"))
    )


def normalize(job: SourceJob, source: str, locations: list[Location]) -> NormalizedJob:
    title = clean_title(clean_text(job.title, remove_contact_sections=False))
    company = clean_text(job.company_name, remove_contact_sections=False)
    description = clean_text(job.description)
    if not title or not company:
        raise ValueError("Missing sanitized title/company")
    canonical = safe_url(job.canonical_url)
    offer_type, evidence = "job", "default:job"
    for candidate, pattern in OFFER_PATTERNS:
        if re.search(pattern, title, re.I):
            offer_type, evidence = candidate, "title:" + candidate
            break
    else:
        for candidate, pattern in OFFER_PATTERNS:
            if re.search(pattern, job.offer_hint, re.I):
                offer_type, evidence = candidate, "source:" + candidate
                break
    entry = offer_type != "job" or bool(
        re.search(
            r"\bjunior\b|berufseinsteig|berufsanfänger|ohne berufserfahrung|entry.level",
            title,
            re.I,
        )
    )
    employment = []
    for kind, pattern in [
        ("full_time", r"full.time|vollzeit"),
        ("part_time", r"part.time|teilzeit"),
    ]:
        if re.search(pattern, title + " " + job.employment_hint, re.I):
            employment.append(kind)
    # Resolved (DACH) places first, then every other office the source names, so a job
    # listed for "Dänemark Remote; Bremen; Rom, Italien" isn't shown as a Bremen job.
    offices = [
        clean_text(loc.city or loc.country, remove_contact_sections=False) for loc in job.locations
    ]
    dach = [loc.city for loc in locations if loc.country in COUNTRIES]
    others = [office for office in offices if office and office.split(",")[0].strip() not in dach]
    location_text = "; ".join(dict.fromkeys(dach + others))
    remote = remote_type(" ".join((title, job.remote_hint, location_text)))
    minimum, maximum = salary_amount(job.salary_min), salary_amount(job.salary_max)
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError("Minimum salary exceeds maximum")
    fields = dict(
        source=source,
        source_job_id=job.source_job_id,
        company_name=company,
        title=title,
        description_text=description,
        snippet=snippet(description),
        canonical_url=canonical,
        apply_url=safe_url(job.apply_url) if job.apply_url else None,
        location_text=location_text,
        remote_type=remote,
        employment_type=employment,
        offer_type=offer_type,
        entry_level=entry,
        classification_evidence=evidence,
        salary_min=minimum,
        salary_max=maximum,
        salary_currency=job.salary_currency,
        salary_period=job.salary_period,
        posted_at=job.posted_at.replace(tzinfo=UTC)
        if job.posted_at and not job.posted_at.tzinfo
        else job.posted_at,
        is_staffing_agency=job.is_staffing_agency,
    )
    fields["exact_hash"] = exact_hash(title, company, location_text)
    # Include metadata so changed filters/canonical destinations also invalidate the snapshot.
    fields["content_hash"] = digest(
        json.dumps(
            {
                **fields,
                "locations": [asdict(loc) for loc in locations],
                "valid_through": job.valid_through,
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
    )
    return NormalizedJob(fields, locations, job.valid_through)
