"""Compare the original and expanded section rules without loading any model or database."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

import yaml

from jobsearch.description_sections import sections

# Frozen baseline from the first embedding pilot.
HEADINGS = {
    "tasks": r"aufgaben|tätigkeiten|verantwortlichkeiten|das erwartet (?:dich|sie)|"
    r"responsibilities|what you['’]ll do|your role",
    "requirements": r"profil|anforderungen|qualifikationen|voraussetzungen|"
    r"das bringst du mit|das solltest du mitbringen|was du mitbringst|"
    r"requirements|qualifications|skills|what you bring",
    "other": r"benefits|vorteile|wir bieten|das bieten wir(?: dir)?|was wir bieten|"
    r"über uns|bewerbung|kontakt|we offer|about us|how to apply|equal opportunity",
}
HEADING = re.compile(
    r"^(?:(?:ihre?|deine?|unsere?|your|our)\s+)?(?:"
    + "|".join(f"(?P<{key}>{pattern})" for key, pattern in HEADINGS.items())
    + r")\s*(?::\s*(?P<inline>.*)|$)",
    re.I,
)


def legacy_sections(description: str) -> tuple[str, str]:
    """Recognize standalone or colon-delimited headings. Keep unstructured text as fallback."""
    parts: dict[str, list[str]] = {"tasks": [], "requirements": []}
    section = "other"
    for line in description.splitlines():
        line = line.strip()
        if heading := HEADING.match(line):
            section = next(key for key in HEADINGS if heading[key])
            line = heading["inline"] or ""
        if section in parts and line:
            parts[section].append(line)
    return "\n".join(parts["tasks"]), "\n".join(parts["requirements"])


def quality(cases, extractor):
    """Micro-average exact line assignments. A wrong section is both a miss and an extra."""
    expected = predicted = correct = extra = 0
    failures = []
    for case in cases:
        actual = extractor(case["text"])
        gold = [case.get(key, []) for key in ("tasks", "requirements")]
        if [part.splitlines() for part in actual] != gold:
            failures.append(case["id"])
        for part, lines in zip(actual, gold, strict=True):
            matches = Counter(part.splitlines()) & Counter(lines)
            expected += len(lines)
            predicted += len(part.splitlines())
            correct += matches.total()
        # Extra content excludes relevant lines assigned to the wrong section.
        remaining = Counter(line for part in actual for line in part.splitlines())
        extra += (remaining - Counter(line for lines in gold for line in lines)).total()
    return dict(
        cases=len(cases),
        failures=failures,
        expected=expected,
        predicted=predicted,
        correct=correct,
        extra_lines=extra,
        precision=round(correct / predicted, 4) if predicted else None,
        recall=round(correct / expected, 4) if expected else None,
    )


# Diagnostic only. Phrases may legitimately occur in a job's responsibilities.
NOISE = re.compile(
    r"\b(?:bewerbung|jetzt bewerben|urlaubstage|tage urlaub|jobticket|"
    r"betriebliche altersvorsorge|wir bieten|unser angebot|corporate benefits|"
    r"how to apply|apply now|we offer|cosa offriamo|nos avantages)\b",
    re.I,
)


def coverage(docs, extractor):
    counts = Counter()
    for doc in docs.values():
        text = doc["description_text"]
        tasks, requirements = extractor(text)
        focused = "\n".join(filter(None, (tasks, requirements)))
        counts["tasks"] += bool(tasks)
        counts["requirements"] += bool(requirements)
        counts["both"] += bool(tasks and requirements)
        counts["either"] += bool(focused)
        counts["fallback"] += not focused
        counts["possible_noise_extracted"] += bool(NOISE.search(focused))
        counts["possible_noise_with_fallback"] += bool(NOISE.search(focused or text))
        counts["characters"] += len(focused or text)
    return dict(
        jobs=len(docs), mean_description_chars=round(counts.pop("characters") / len(docs)), **counts
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, help="Optional frozen embedding benchmark corpus")
    parser.add_argument("--section-model", type=Path, help="Include a trained line tagger")
    args = parser.parse_args()
    cases = yaml.safe_load(Path("evaluation/sections.yaml").read_text(encoding="utf-8"))
    docs = json.loads(args.snapshot.read_text(encoding="utf-8"))["docs"] if args.snapshot else None
    results = {}
    extractors = {"legacy": legacy_sections, "expanded": sections}
    if args.section_model:
        from jobsearch.section_model import SectionModel

        model = SectionModel.load(args.section_model)
        extractors["learned"] = model.sections
        extractors["fallback"] = model.fallback
    for name, extractor in extractors.items():
        results[name] = {"labeled": quality(cases, extractor)}
        if docs:
            results[name]["snapshot"] = coverage(docs, extractor)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
