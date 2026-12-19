import asyncio

import httpx
import pytest
from defusedxml.common import EntitiesForbidden

from jobsearch.sources.greenhouse import Greenhouse
from jobsearch.sources.personio import Personio


def test_personio_fixture():
    xml = b"""<workzag-jobs><position><id>42</id><name>Ausbildung IT</name>
      <office>Berlin</office><additionalOffices><office>Hamburg</office></additionalOffices>
      <employmentType>permanent</employmentType><schedule>full-time</schedule>
      <jobDescriptions><jobDescription><name>Aufgaben</name>
      <value><![CDATA[<p>Computer installieren.</p>]]></value></jobDescription></jobDescriptions>
      </position></workzag-jobs>"""
    jobs = Personio.parse(xml, "https://example.jobs.personio.de/xml?language=de", "Beispiel")
    assert len(jobs) == 1
    assert jobs[0].canonical_url == "https://example.jobs.personio.de/job/42?language=de"
    assert [loc.city for loc in jobs[0].locations] == ["Berlin", "Hamburg"]


def test_personio_unexpected_page_and_entity_rejected():
    with pytest.raises(ValueError):
        Personio.parse(b"<html>challenge</html>", "https://example.org/xml", "Beispiel")
    with pytest.raises(EntitiesForbidden):
        Personio.parse(
            b'<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
            b"<workzag-jobs>&a;</workzag-jobs>",
            "https://example.org/xml",
            "Beispiel",
        )


def test_greenhouse_content_and_partial_board_detection():
    data = {
        "jobs": [
            {
                "id": 1,
                "title": "Praktikum IT",
                "content": "Computer reparieren.",
                "absolute_url": "https://example.org/jobs/1",
                "location": {"name": "Berlin"},
            }
        ],
        "meta": {"total": 1},
    }
    jobs = Greenhouse.parse(data, "Beispiel")
    assert jobs[0].source_job_id == "1"
    assert jobs[0].posted_at is None  # updated_at must not become a fabricated posting date.
    data["meta"]["total"] = 2
    with pytest.raises(ValueError):
        Greenhouse.parse(data, "Beispiel")


def test_not_modified_is_explicit_and_not_empty_board():
    class Fetcher:
        async def get(self, url, headers=None):
            return httpx.Response(304)

    result = asyncio.run(Greenhouse().crawl(Fetcher(), "https://example.org", "Beispiel"))
    assert result.unchanged
    assert result.complete


def test_greenhouse_prefers_advertised_locations_over_regional_offices():
    job = {
        "id": 4423494009,
        "title": "Senior / Principal Computational Biologist, AI Safety",
        "content": "<p>Text</p>",
        "absolute_url": "https://job-boards.greenhouse.io/lilasciences/jobs/4423494009",
        "location": {"name": "Cambridge, MA USA; London, UK; San Francisco, CA USA"},
        "offices": [{"name": "Europe"}],
    }
    [parsed] = Greenhouse.parse({"jobs": [job]}, "Lila Sciences")
    assert [loc.city for loc in parsed.locations] == [
        "Cambridge, MA USA",
        "London, UK",
        "San Francisco, CA USA",
    ]
    job["location"] = {"name": " "}
    [parsed] = Greenhouse.parse({"jobs": [job]}, "Lila Sciences")
    assert [loc.city for loc in parsed.locations] == ["Europe"]
    job["location"] = {"name": "Remote"}
    job["offices"] = [{"location": "United States"}]
    [parsed] = Greenhouse.parse({"jobs": [job]}, "x")
    assert [loc.city for loc in parsed.locations] == ["United States"]
    assert parsed.remote_hint == "remote"


def test_greenhouse_null_location_names_become_unknown_not_errors():
    from jobsearch.ingestion.geocode import supported_locations
    from jobsearch.sources.greenhouse import Greenhouse

    job = {
        "id": 1,
        "title": "Engineer",
        "content": "<p>Text</p>",
        "absolute_url": "https://job-boards.greenhouse.io/x/jobs/1",
        "location": {"name": None},
        "offices": [{"location": None, "name": None}],
    }
    [parsed] = Greenhouse.parse({"jobs": [job], "meta": {"total": 1}}, "x")
    assert [location.city for location in parsed.locations] == [""]
    assert supported_locations(None, parsed.locations) == []
