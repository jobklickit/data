from unittest.mock import MagicMock

import pytest
import yaml

from jobsearch import skills
from jobsearch.db.skills import related
from jobsearch.skills import extract, key, learn


def ad(company, body="Terraform, Kubernetes, K8s", group=None):
    return dict(
        company_name=company, title="Engineer", description_text=body, opportunity_key=group
    )


def test_discovery_uses_context_and_preserves_technical_punctuation():
    result = extract(
        "C++ Entwickler",
        "Profil\nErfahrung mit FluxPilot, Graph Mining und C#\n"
        "Infrastructure as Code, K8s, Kubernetes, .NET und MS Office\n"
        "Wir bieten\nPython und SQL",
        "Beispiel GmbH",
    )
    assert set(result) == {
        "C++",
        "C#",
        ".NET",
        "FluxPilot",
        "Graph Mining",
        "Infrastructure as Code",
        "Kubernetes",
        "Microsoft Office",
    }
    assert key("  K8S  ") == "kubernetes"
    assert key("Neuroscience") == "neurowissenschaften"


def test_every_spelling_in_the_term_file_is_listed_once():
    # YAML drops a repeated key and reads a bare `no` or `1` as something else than text.
    lines = [x for x in skills.TERMS.read_text().splitlines() if x and not x.startswith("#")]
    terms = yaml.safe_load("\n".join(lines))
    names = [name for term, others in terms.items() for name in (term, *(others or ()))]
    assert len(terms) == len(lines)
    assert all(isinstance(name, str) for name in names)
    assert len({name.casefold() for name in names}) == len(names)


def test_phrases_with_umlauts_are_learned():
    body = "Profil\nErfahrung in Präklinische Forschung, Neue Medien und Ökologische Bewertung"
    assert extract("Referent", body, "Beispiel GmbH") == [
        "Präklinische Forschung",
        "Neue Medien",
        "Ökologische Bewertung",
    ]


def test_repeated_ads_and_employer_templates_cannot_create_links():
    rows = [ad("A", group=b"one") for _ in range(10)] + [ad("B"), ad("C", "Pflege")]
    assert learn(rows)["links"] == {}
    assert learn(rows)["opportunities"] == 3
    assert (
        learn([ad(" A ") for _ in range(10)] + [ad("a"), ad("B"), ad("C", "Pflege")])["links"] == {}
    )
    assert learn([ad(str(i)) for i in range(6)])["links"] == {}


def test_learned_terms_and_employer_support():
    rows = [ad(str(i), "Kenntnisse in FluxPilot, Terraform und Terraform") for i in range(5)]
    rows.extend([ad("B", "Lagerlogistik"), ad("C", "Filter\nSuchen\nAbstand\nTerraform")])
    report = learn(rows)
    assert report["opportunities"] == 6
    assert report["links"]["terraform"] == [dict(term="FluxPilot", jobs=5, employers=5, npmi=1)]
    assert report["links"]["fluxpilot"][0]["term"] == "Terraform"
    assert report == learn(reversed(rows))
    with pytest.raises(ValueError):
        learn(rows, min_jobs=1)


def test_related_excludes_existing_aliases_and_deduplicates():
    db = MagicMock()

    def entry(term):
        return dict(term=term, jobs=8, employers=5, npmi=0.5)

    db.scalars.return_value = [
        [entry("Terraform"), entry("Kubernetes"), entry("AWS")],
        [entry("AWS"), entry("SQL")],
    ]
    assert [s["term"] for s in related(db, 'K8s oder "Terraform"')] == ["AWS", "SQL"]
    assert related(db, "") == []
    assert related(db, "Terraform @saved") == []
    assert related(db, '"Python') == []
    assert related(db, "SQL oder -Python") == []
    db.scalars.assert_called_once()


def test_titles_count_distinct_opportunities_and_keep_separate_skill_budget():
    rows = [
        {**ad(str(i), group=str(i)), "title": "Senior Cloud Engineer (m/w/d)"} for i in range(5)
    ]
    rows += [rows[0], ad("X", "Pflege")]
    links = learn(rows)["links"]
    assert [item for item in links["terraform"] if item.get("occupation")] == [
        dict(term="Cloud Engineer", jobs=5, employers=5, npmi=1, occupation=True)
    ]
    assert links["cloud engineer"][0]["term"] in ("Kubernetes", "Terraform")
    assert links["terraform"][0]["term"] == "Kubernetes"


def test_fields_of_study_are_known_in_both_languages_and_inflected():
    assert skills.extract("Stelle", "Master in cognitive science, psychology or fMRI", "x") == [
        "Kognitionswissenschaft",
        "Psychologie",
        "fMRT",
    ]
    assert skills.extract("Stelle", "Erfahrung in der klinischen Forschung", "x") == [
        "Klinische Forschung"
    ]
    assert skills.key("Kognitionswissenschaften") == skills.key("Cognitive Science")


def test_rare_terms_keep_their_links_beside_thousands_of_frequent_ones(monkeypatch):
    monkeypatch.setattr(skills, "extract", lambda title, *_: title.split("|"))
    frequent = ["|".join(f"Begriff{group}x{i}" for i in range(16)) for group in range(130)]
    report = skills.learn(
        dict(title=title, description_text="", company_name=f"Firma {n % 6}", opportunity_key=None)
        for title, times in [*((title, 6) for title in frequent), ("EEG|EMG", 5)]
        for n in range(times)
    )
    assert report["vocabulary"] == 130 * 16 + 2
    assert [item["term"] for item in report["links"]["eeg"]] == ["EMG"]
