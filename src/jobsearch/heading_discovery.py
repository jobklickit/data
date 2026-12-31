"""Find possible new section headings and explain extraction gaps in a frozen snapshot."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from jobsearch.description_sections import _heading, sections

# Hints for human review only. Never expand the extraction rules automatically.
HINTS = {
    "other": r"\bbiet|benefit|bewerb|vorteil|weitergehen|wie geht es weiter|arbeitgeber|perspektiv|"
    r"über uns|interessiert|offer|about us|apply|avantage|offriamo",
    "requirements": r"mitbring|bring.{0,15}mit|qualifik|anforder|voraussetz|profil|"
    r"über dich|passt du|überzeug|wünschen|erwart.{0,8}von|"
    r"skills|experience|qualifications?|requirements?|compétences|requisiti",
    "tasks": r"aufgab|tätigkeit|zuständig|verantwort(?!ungsbewusst)|arbeitest|lernst|"
    r"ans werk|machst|duties|responsibilit|your role|mission|tâches|mansioni",
}
PATTERNS = {name: re.compile(pattern) for name, pattern in HINTS.items()}
IGNORE = re.compile(
    r"\b(?:telefon|tel|e-mail|fax|adresse|standort|ort|arbeitszeit|arbeitsort|"
    r"beginn|gehalt|dauer|eintritt|referenz|filter|suchen|whatsapp|job-id|"
    r"vollzeit|teilzeit|datum|ansprechpartner|kontakt|jetzt bewerben)\b"
)
BULLET = re.compile(r"^(?:[•▪✓✔*–-]|\d+[.)])\s+")
SEARCH = re.compile(
    r"(?im)^\s*(filter|suchen|abstand|art der anstellung|"
    r"innerhalb \d+ km|suchergebnisse|stellen suchen|job alerts?)\s*$"
)


def possible_search_page(text: str) -> bool:
    return len(set(SEARCH.findall(text.casefold()))) >= 3


def candidate(line: str, following: list[str]):
    if BULLET.match(line):
        return None
    head, colon, inline = line.partition(":")
    label = unicodedata.normalize("NFC", head.strip(" •#*–-!?.")).casefold()
    if not (4 <= len(label) <= 72 and len(label.split()) <= 11):
        return None
    if (
        not label.isprintable()
        or re.search(r"[\d@/<>]|https?|www\.", label)
        or IGNORE.search(label)
    ):
        return None
    hints = [kind for kind, pattern in PATTERNS.items() if pattern.search(label)]
    signals = []
    if colon and (not inline.strip() or hints):
        signals.append("colon")
    if head.endswith("?") and len(label.split()) <= 7:
        signals.append("question")
    if len(following) >= 2 and all(BULLET.match(x) for x in following):
        signals.append("before_list")
    if hints and not head.endswith(".") and (len(label.split()) <= 4 or signals):
        signals.append("vocabulary")
    if head.isupper() and len(label.split()) > 1 and not head.endswith("."):
        signals.append("uppercase")
    if not signals or (not inline.strip() and (not following or _heading(following[0]))):
        return None
    if inline.strip() and not hints:
        return None
    return label, hints[0] if len(hints) == 1 else "unknown", signals


def diagnose(doc):
    text = doc["description_text"]
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    tasks, requirements = sections(text)
    found = {"tasks": bool(tasks), "requirements": bool(requirements)}
    status = (
        "both"
        if all(found.values())
        else "tasks_only"
        if tasks
        else "requirements_only"
        if requirements
        else "fallback"
    )
    flags = []
    if possible_search_page(text):
        flags.append("possible_search_page")
    if len(text.strip()) < 200:
        flags.append("short_text")
    elif len(lines) <= 3:
        flags.append("few_line_breaks")
    known = Counter()
    candidates = {}
    for i, line in enumerate(lines):
        if heading := _heading(line):
            known[heading[0]] += 1
        elif match := candidate(line, lines[i + 1 : i + 3]):
            label, hint, signals = match
            candidates.setdefault(label, dict(line=i + 1, hint=hint, signals=signals))
    if status != "both":
        if any(known[k] and not found[k] for k in found):
            flags.append("empty_section")
        if any(c["hint"] != "other" for c in candidates.values()):
            flags.append("possible_unknown_heading")
        if status == "fallback" and known and set(known) == {"other"}:
            flags.append("only_stop_headings")
        if not flags:
            flags.append("no_clear_heading_for_missing_section")
    return dict(
        status=status,
        flags=flags,
        characters=len(text),
        lines=len(lines),
        known=dict(known),
        candidates=candidates,
    )


def discover(docs, min_jobs=2):
    if min_jobs < 1:
        raise ValueError("min_jobs must be positive")
    listings = {}
    groups = defaultdict(list)
    reasons = Counter()
    statuses = Counter()
    for key, doc in docs.items():
        row = diagnose(doc)
        listings[key] = row
        statuses[row["status"]] += 1
        if row["status"] == "fallback":
            reasons.update(row["flags"])
        if "possible_search_page" in row["flags"]:
            continue
        for label in row["candidates"]:
            groups[label].append(key)
    headings: list[dict] = []
    for label, ids in groups.items():
        if len(ids) < min_jobs:
            continue
        companies = {" ".join(docs[key]["company_name"].casefold().split()) for key in ids}
        companies.discard("")
        hint = listings[ids[0]]["candidates"][label]["hint"]
        headings.append(
            dict(
                heading=label,
                hint=hint,
                jobs=len(ids),
                employers=len(companies),
                fallback=sum(listings[key]["status"] == "fallback" for key in ids),
                examples=sorted(ids)[:3],
            )
        )
    headings.sort(key=lambda h: (-h["fallback"], -h["employers"], -h["jobs"], h["heading"]))
    return dict(
        jobs=len(docs),
        statuses=dict(statuses),
        fallback_flags=dict(reasons),
        min_jobs=min_jobs,
        headings=headings,
        listings=listings,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--min-jobs", type=int, default=2)
    parser.add_argument(
        "--out", type=Path, help="New JSON report, defaults to headings.json beside the snapshot"
    )
    args = parser.parse_args()
    if args.min_jobs < 1:
        parser.error("--min-jobs must be positive")
    path = args.out or args.snapshot.with_name("headings.json")
    if path.exists():
        parser.error(f"{path} exists. Choose a new --out path.")
    report = discover(json.loads(args.snapshot.read_text(encoding="utf-8"))["docs"], args.min_jobs)
    with path.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(
        json.dumps({key: report[key] for key in ("jobs", "statuses", "fallback_flags")}, indent=2)
    )
    print(f"\n{len(report['headings'])} candidate headings in {path}")
    print("Fallback   Jobs   Employers   Suggested section   Heading")
    for row in report["headings"][:12]:
        print(
            f"{row['fallback']:8} {row['jobs']:6} {row['employers']:11}   "
            f"{row['hint']:19} {row['heading']}"
        )


if __name__ == "__main__":
    main()
