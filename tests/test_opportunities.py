from unittest.mock import MagicMock

import pytest

from jobsearch import cli
from jobsearch.db.models import Job
from jobsearch.ingestion.opportunities import derive_opportunity, parse_title


@pytest.mark.parametrize(
    "title,level",
    [
        ("Senior DevOps Engineer (m/w/d)", "senior"),
        ("DevOps Engineer – Vollzeit (gn)", None),
        ("DEVOPS ENGINEER (all genders)", None),
        ("Junior DevOps Engineer (w/m/d)", "junior"),
    ],
)
def test_title(title, level):
    parsed = parse_title(title)
    assert parsed.core == "devops engineer"
    assert parsed.seniority == level
    assert parsed.gender


def vacancy(**changes):
    values = dict(
        title="DevOps Engineer (m/w/d)",
        company_name="Test GmbH",
        location_text="Berlin",
        employment_type=["full_time"],
        offer_type="job",
        remote_type="onsite",
        entry_level=False,
        description_text="Kubernetes und AWS betreuen. " * 10,
    )
    job = Job(**(values | changes))
    derive_opportunity(job)
    assert job.title == (values | changes)["title"]
    return job.opportunity_key


def test_equivalent_roles_match_across_places_only_with_strong_evidence():
    key = vacancy()
    assert key and key == vacancy(
        title="DEVOPS Engineer – Vollzeit (gn)",
        location_text="Frankfurt",
        description_text="Kubernetes  und AWS betreuen.\n" * 10,
    )
    for change in [
        {"title": "Senior DevOps Engineer"},
        {"title": "DevOps Engineer C++"},
        {"company_name": "Other"},
        {"salary_min": 60000},
        {"remote_type": "hybrid"},
        {"employment_type": ["part_time"]},
        {"description_text": "Other responsibilities " * 15},
    ]:
        assert key != vacancy(**change)
    assert vacancy(description_text="Apply here") is None
    assert vacancy(location_text="") is None
    assert vacancy(is_staffing_agency=True) is None


@pytest.mark.parametrize(
    "command,fetch,process",
    [
        (["crawl", "--fetch-only"], True, False),
        (["postprocess"], False, True),
        (["crawl"], True, True),
    ],
)
def test_pipeline_stages(monkeypatch, command, fetch, process):
    monkeypatch.setattr("sys.argv", ["jobdata", *command])
    monkeypatch.setattr("jobsearch.db.engine", MagicMock())
    monkeypatch.setattr(cli, "session", MagicMock())
    monkeypatch.setattr(cli.command, "upgrade", MagicMock())
    monkeypatch.setattr(cli.threading, "Thread", MagicMock())
    monkeypatch.setattr(cli, "seed", MagicMock())
    monkeypatch.setattr(cli, "retype", MagicMock())
    monkeypatch.setattr("jobsearch.stats.save_snapshot", MagicMock())
    refresh = MagicMock()
    monkeypatch.setattr("jobsearch.db.skills.refresh", refresh)
    crawl = MagicMock(return_value=[])
    embed = MagicMock(return_value=0)
    monkeypatch.setattr("jobsearch.ingestion.crawl.crawl", crawl)
    monkeypatch.setattr("jobsearch.embeddings.Encoder", MagicMock())
    monkeypatch.setattr("jobsearch.embeddings.embed_pending", embed)
    monkeypatch.setattr(
        "jobsearch.ingestion.deduplicate.merge_near_duplicates", MagicMock(return_value=0)
    )
    monkeypatch.setattr("jobsearch.enrichment.enrich_pending", MagicMock(return_value={}))
    cli.main()
    refresh.assert_called_once()
    assert crawl.called == fetch
    assert embed.called == process
