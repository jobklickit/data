"""Corpus-derived skill associations. No model or external service is needed."""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from itertools import chain
from pathlib import Path

import yaml

from jobsearch.description_sections import sections
from jobsearch.heading_discovery import possible_search_page
from jobsearch.ingestion.opportunities import parse_title

# Common terms, recognized even outside explicit skill lists, by every spelling in the file.
# Unknown terms can enter via cues.
TERMS = Path(__file__).parents[2] / "data" / "skills.yaml"
KNOWN: dict[str, str] = {
    name.casefold(): term
    for term, others in yaml.safe_load(TERMS.read_text(encoding="utf-8")).items()
    for name in (term, *(others or ()))
}
PHRASE_STARTS = {term.split()[0] for term in KNOWN if " " in term}

TOKEN = re.compile(r"\.net\b|[\w][\w]*(?:[./-]\w+)*(?:\+\+|#)?", re.I)
CUE = re.compile(
    r"\b(?:kenntnisse|erfahrung(?:en)?|praxis|umgang|expertise|erfahren|sicher) "
    r"(?:in|mit|im|bei) |\b(?:experience|proficiency|skills|knowledge) (?:in|with|of) |"
    r"\b(?:compétences en|expérience en|esperienza in) ",
    re.I,
)
DOMAIN = re.compile(
    r"^[A-ZÄÖÜ][a-zäöüß-]{2,}(?:technik|analyse|entwicklung|programmierung|management|"
    r"forschung|biologie|wissenschaften|therapie|pädagogik|diagnostik|pflege|planung|"
    r"buchhaltung|verarbeitung|administration|steuerung|montage|logistik|modellierung)$"
)
PHRASE = re.compile(r"[A-ZÄÖÜ][a-zäöüß]{2,18} [A-ZÄÖÜ][a-zäöüß]{2,18}")
TECH = re.compile(r"(?:[A-Z]{2,7}\d{0,2}|[A-Z][a-z]+[A-Z]\w+)")
STOP = frozenset(
    (
        "microsoft amazon google "
        "der die das den dem des ein einer einem eine einen und oder sowie mit von "
        "deutsch englisch wort schrift bereich bereichen team umgang menschen kunden "
        "vergleichbaren position beruf erfahrung kenntnisse arbeit aufgaben it edv "
        "ms du sie wir ihr ihre bei im als aus an zu am auch z b bzw the and or this "
        "working a an our you in to on with m w d gn gmbh ag kg eu de hr pdf pkw "
        "vollzeit teilzeit homeoffice ausbildung weiterbildung arbeitszeit arbeitszeiten "
        "urlaubsplanung weiterentwicklung karriereentwicklung personalentwicklung "
        "einsatzplanung dienstplanung bewerbung teamfähigkeit"
    ).split()
)


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def key(value: str) -> str:
    value = normalize(value)
    return normalize(KNOWN.get(value, value))


def extract(title: str, description: str, company: str) -> list[str]:
    """Take a bounded set per posting, prioritizing titles and requirements."""
    tasks, requirements = sections(description)
    found = {}
    employer = set(TOKEN.findall(normalize(company)))
    for part in (title, requirements, tasks if tasks or requirements else description):
        for line in part.splitlines():
            if "@" in line or "://" in line:
                continue
            cue = CUE.search(line)
            words = TOKEN.findall(line)
            # A cue can introduce a comma-separated list of previously unknown tools.
            after = set(TOKEN.findall(line[cue.end() :])[:6]) if cue else set()
            # Discover new short noun phrases in explicit lists without accepting prose.
            if cue:
                for piece in re.split(r"[,;]|\s+(?:und|oder|or|and)\s+", line[cue.end() :]):
                    phrase = piece.strip(" .")
                    if (
                        PHRASE.fullmatch(phrase)
                        and not any(
                            w.casefold() in STOP
                            or w.casefold() in employer
                            or w.casefold() in KNOWN
                            for w in phrase.split()
                        )
                        and normalize(phrase) not in KNOWN
                    ):
                        found.setdefault(normalize(phrase), phrase)
                        after.difference_update(phrase.split())
                        if len(found) >= 16:
                            return list(found.values())
            skip = 0
            for i, word in enumerate(words):
                if i < skip:
                    continue
                folded = word.casefold()
                if folded in employer:
                    continue
                label = None
                for length in (3, 2, 1) if folded in PHRASE_STARTS else (1,):
                    if i + length <= len(words):
                        label = KNOWN.get(" ".join(words[i : i + length]).casefold())
                        if label:
                            skip = i + length
                            break
                if not label and "-" in word:
                    # Common compounds such as Python-Kenntnisse or SAP-Erfahrung.
                    label = KNOWN.get(folded.split("-")[0])
                if not label and folded not in STOP and 3 <= len(word) <= 36 and word.isalpha():
                    if DOMAIN.fullmatch(word) or (part == requirements and TECH.fullmatch(word)):
                        label = word
                    elif word[0].isupper() and word in after:
                        label = word
                if label:
                    found.setdefault(normalize(label), label)
                if len(found) >= 16:
                    return list(found.values())
    return list(found.values())


MIN_JOBS = 5


def rank_key(item, min_jobs=MIN_JOBS):
    # Discount high association scores supported by very few postings.
    return (
        -item["npmi"] * item["jobs"] / (item["jobs"] + min_jobs),
        -item["employers"],
        item["term"],
    )


def learn(documents, min_jobs=MIN_JOBS, min_employers=3):
    """Count once per opportunity, with distinct employer support per pair."""
    if min_jobs < 2 or min_employers < 2:
        raise ValueError("Skill links need at least two jobs and two employers")
    seen = set()
    counts = Counter()
    occupations = Counter()
    spellings = {}
    employers = {}
    postings = []
    total = 0
    for doc in documents:
        group = doc.get("opportunity_key")
        if group:
            if group in seen:
                continue
            seen.add(group)
        company = normalize(doc["company_name"])
        if not company or possible_search_page(doc["description_text"]):
            continue
        total += 1
        terms_found = extract(doc["title"], doc["description_text"], company)
        labels = [spellings.setdefault(normalize(t), t) for t in terms_found]
        # A separate vocabulary keeps titles from displacing useful skill terms.
        title = parse_title(doc["title"]).core
        occupation = None
        if (
            len(title) <= 64
            and re.fullmatch(r"[a-zäöüß][a-zäöüß+#.-]+(?: [a-zäöüß][a-zäöüß+#.-]+){1,4}", title)
            and not {"oder", "or", "in", "bei", "für"}.intersection(title.split())
            and title not in KNOWN
        ):
            original = " ".join(doc["title"].split())
            start = original.lower().find(title)
            label = original[start : start + len(title)] if start >= 0 else title
            occupation = spellings.setdefault("title:" + title, "title:" + label)
            occupations[occupation] += 1
        if labels:
            counts.update(labels)
            if occupation:
                labels.append(occupation)
            postings.append((employers.setdefault(company, len(employers)), labels))
    del seen, employers, spellings
    counts = Counter({term: n for term, n in counts.items() if n >= min_jobs})
    counts.update({term: n for term, n in occupations.items() if n >= min_jobs})
    # One term at a time over the postings that name it: a table of all pairs would grow with
    # the square of the vocabulary, and used to limit it to the 1536 most frequent terms.
    naming = defaultdict(list)
    for posting in postings:
        posting[1][:] = [term for term in posting[1] if term in counts]
        for term in posting[1]:
            naming[term].append(posting)
    links = defaultdict(list)
    for source, rows in naming.items():
        name = key(source.removeprefix("title:"))
        by_employer = defaultdict(set)
        for employer, labels in rows:
            by_employer[employer].update(labels)
        if len(by_employer) < min_employers:
            continue
        diversity = Counter(chain.from_iterable(by_employer.values()))
        for target, n in Counter(chain.from_iterable(labels for _, labels in rows)).items():
            if n < min_jobs or diversity[target] < min_employers or n == total:
                continue
            npmi = math.log(n * total / (counts[source] * counts[target])) / math.log(total / n)
            label = target.removeprefix("title:")
            if npmi <= 0 or key(label) == name:
                continue
            item = dict(term=label, jobs=n, employers=diversity[target], npmi=round(npmi, 5))
            if target.startswith("title:"):
                item["occupation"] = True
            links[name].append(item)
    for name, related in links.items():
        related.sort(key=lambda x: rank_key(x, min_jobs))
        links[name] = [x for x in related if not x.get("occupation")][:6] + [
            x for x in related if x.get("occupation")
        ][:3]
    return {"opportunities": total, "vocabulary": len(counts), "links": dict(links)}
