from pathlib import Path

import yaml

from jobsearch.description_sections import sections
from jobsearch.section_benchmark import coverage, legacy_sections, quality


def test_labeled_section_examples():
    cases = yaml.safe_load(Path("evaluation/sections.yaml").read_text(encoding="utf-8"))
    assert len({case["id"] for case in cases}) == len(cases) >= 18
    for case in cases:
        for key in ("tasks", "requirements"):
            assert all(line in case["text"] for line in case.get(key, []))
    assert quality(cases, sections)["failures"] == []
    assert quality(cases, legacy_sections)["correct"] == 14


def test_wrong_section_duplicate_and_missing_line():
    cases = [dict(id="test", text="", tasks=["a", "b"], requirements=["c"])]
    result = quality(cases, lambda _: ("a\na\nc", ""))
    assert result == dict(
        cases=1,
        failures=["test"],
        expected=3,
        predicted=3,
        correct=1,
        extra_lines=1,
        precision=0.3333,
        recall=0.3333,
    )


def test_ambiguous_heading_does_not_look_past_next_heading():
    assert sections("Das erwartet Dich\nDokumentation\nUnser Angebot\nJobticket") == (
        "Dokumentation",
        "",
    )
    assert sections("Das erwartet Dich: Jobticket\nRabatte\nProfil: Erfahrung") == ("", "Erfahrung")


def test_coverage_separates_fallback_from_extraction():
    docs = {
        "1": {"description_text": "Aufgaben: Code\nProfil: SQL\nUnser Angebot\nJobticket"},
        "2": {"description_text": "Jobticket"},
    }
    assert coverage(docs, sections) == dict(
        jobs=2,
        tasks=1,
        requirements=1,
        both=1,
        either=1,
        fallback=1,
        possible_noise_extracted=0,
        possible_noise_with_fallback=1,
        mean_description_chars=8,
    )
