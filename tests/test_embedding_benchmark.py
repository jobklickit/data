import json
from unittest.mock import MagicMock

import pytest

from jobsearch import embedding_benchmark as bench
from jobsearch.db.models import Job
from jobsearch.embeddings import passage


def test_pairs_and_inputs():
    docs, queries, targets = bench.fixtures()
    assert len(queries) == len(targets) == 50
    assert len(docs) == 100
    for key, (a, b) in targets.items():
        assert queries[key] and docs[a]["company_name"] != docs[b]["company_name"]
        for job_id in (a, b):
            job = Job(**docs[job_id])
            variants = bench.inputs(job)
            assert variants["current"] == passage(job)
            assert "Jobticket" in variants["role"]
            assert "Jobticket" not in variants["focused"]
            assert job.company_name not in variants["focused"]
    job = Job(**docs["cloud-a"])
    job.description_text = "Intro\nYour role: maintenance\nSkills\nPython\nBenefits\nGym"
    variants = bench.inputs(job)
    assert variants["focused"].endswith("maintenance\nPython")
    assert variants["requirements_first"].endswith("Python\nmaintenance")
    job.description_text = "Free text"
    variants = bench.inputs(job)
    assert variants["role"] == variants["focused"] == variants["requirements_first"]


def test_sampling(monkeypatch):
    context = MagicMock()
    monkeypatch.setattr(bench, "session", lambda: context)
    db = context.__enter__.return_value
    # No stored grouping fields. The first two postings differ only by location
    # and gender suffix. Short descriptions must remain separate.
    docs = [
        dict(
            id=i,
            title="Engineer" if i else "Engineer (m/w/d)",
            company_name="Company",
            location_text="Berlin" if i else "Bonn",
            offer_type="job",
            description_text="Tasks " * 50 if i < 2 else "Short",
            employment_type=[],
            is_staffing_agency=False,
            remote_type="onsite",
            entry_level=False,
            salary_min=None,
            salary_max=None,
            salary_period=None,
            salary_currency=None,
        )
        for i in range(51)
    ]
    rows = MagicMock()
    rows.__enter__.return_value.scalars.return_value = iter(range(51))
    first, refill = MagicMock(), MagicMock()
    first.mappings.return_value = reversed(docs[:50])
    refill.mappings.return_value = docs[50:]
    db.execute.side_effect = [None, rows, first, refill]
    result = bench.sample(50)
    assert list(result) == ["0", *map(str, range(2, 51))]
    assert set(result["0"]) == set(bench.FIELDS)
    assert "READ ONLY" in str(db.execute.call_args_list[0].args[0])
    db.scalar.assert_not_called()
    rows.__exit__.assert_called_once()


@pytest.fixture
def run():
    docs = dict(list(bench.fixtures()[0].items())[:12])
    snapshot = dict(docs=docs, queries={"test": "example"}, targets={})
    encoder = MagicMock()
    encoder.query.return_value = [1, 0]
    encoder.encode.return_value = [[2, 0]] * len(docs)
    report = bench.benchmark(**snapshot, encoder=encoder, query_encoder=encoder)
    encoder.query.assert_called_once_with("example")
    assert encoder.encode.call_count == len(bench.VARIANTS)
    return snapshot, report


def test_ranking_and_grading(run):
    snapshot, report = run
    for case in report["cases"]:
        for ids in case["runs"].values():
            assert len(set(ids)) == 10
            assert case.get("anchor") not in ids
            assert ids == [key for key in snapshot["docs"] if key != case.get("anchor")][:10]
    case = report["cases"][0]
    labels = dict.fromkeys(case["runs"]["current"], 0)
    grades = {case["id"]: labels}
    text = bench.summarize(report, grades)["text"]
    assert text["positive_pools"] == 0
    assert text["metrics"]["current"] == {"precision@10": 0}
    labels.update(zip(list(labels)[:3], [1, 2, 3], strict=True))
    text = bench.summarize(report, grades)["text"]
    assert text["metrics"]["current"]["precision@10"] == 0.2
    assert text["metrics"]["current"]["mrr@10"] == 1
    case["runs"]["focused"][-1] = list(snapshot["docs"])[-1]
    assert bench.summarize(report, grades)["text"]["scored"] == 0


def test_resume_blind_review(run, tmp_path, monkeypatch, capsys):
    snapshot, report = run
    bench.write_json(tmp_path / "snapshot.json", snapshot)
    bench.write_json(tmp_path / "report.json", report)
    for n in (1, 2):
        answers = iter(["2", "q"])
        monkeypatch.setattr("builtins.input", lambda _, answers=answers: next(answers))
        assert bench.review(tmp_path, True, "job")["job"]["scored"] == 0
        grades = json.loads((tmp_path / "grades.json").read_text())["grades"]
        assert len(grades["job/cloud-a"]) == n
        assert "focused" not in capsys.readouterr().out
    snapshot["queries"]["test"] = "changed"
    bench.write_json(tmp_path / "snapshot.json", snapshot)
    with pytest.raises(ValueError, match="Snapshot changed"):
        bench.review(tmp_path, False)


def test_rerank_adds_comparisons_only_for_job_cases():
    docs = dict(list(bench.fixtures()[0].items())[:12])
    encoder = MagicMock()
    encoder.query.return_value = [1, 0]
    encoder.encode.return_value = [[2, 0]] * len(docs)
    last = list(docs)[-1]
    docs[last] = docs["cloud-a"].copy()
    report = bench.benchmark(
        docs, {"cloud": "cloud"}, {"cloud": ["cloud-a", last]}, encoder, encoder, rerank=True
    )
    text, job = report["cases"]
    assert set(text["runs"]) == set(bench.VARIANTS)
    assert job["runs"]["current_reranked"][0] == last
    assert all(len(run) == 10 and "cloud-a" not in run for run in job["runs"].values())
    assert bench.summarize(report)["job"]["metrics"]["current_reranked"]["hit@1"] == 1


def test_focused_passage_is_versioned_and_matches_review_input():
    from jobsearch.config import Settings

    job = Job(**bench.fixtures()[0]["cloud-a"])
    assert passage(job, "focused") == bench.inputs(job)["focused"]
    assert (
        Settings(embedding_input="focused").model_key
        != Settings(embedding_input="current").model_key
    )
    assert "Jobticket" not in bench.inputs(job)["skills_first"]


def test_skill_overlap_uses_aliases_and_ignores_benefits(monkeypatch):
    from jobsearch.similarity import skill_bonus, skill_set

    monkeypatch.setattr(bench.settings(), "similar_skill_weight", 0.02)
    source = skill_set("Engineer", "Profil\nK8s\nWir bieten\nPython", "Firma")
    assert skill_bonus(source, skill_set("Engineer", "Kubernetes", "Firma")) == 0.02
    assert skill_bonus(source, skill_set("Engineer", "Python", "Firma")) == 0
