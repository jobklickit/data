import asyncio
from decimal import Decimal

import httpx
import pytest

from jobsearch.sources.commoncrawl import boards
from jobsearch.sources.dvinci import DVinci
from jobsearch.sources.recruitee import Recruitee
from jobsearch.sources.teamtailor import Teamtailor
from jobsearch.sources.workable import Workable

OFFER = {
    "id": 2774756,
    "status": "published",
    "title": "Werkstudent Data (m/w/d)",
    "company_name": "Beispiel GmbH",
    "careers_url": "https://beispiel.recruitee.com/o/werkstudent-data",
    "description": "<p>Aufgaben</p>",
    "requirements": "<p>Profil</p>",
    "employment_type_code": "parttime",
    "experience_code": "student_college",
    "category_code": "engineering",
    "hybrid": True,
    "remote": False,
    "published_at": "2026-10-07 12:20:15 UTC",
    "close_at": None,
    "salary": {"min": "18", "max": "20", "period": "hour", "currency": "EUR"},
    "locations": [
        {"city": "Berlin", "postal_code": "10115", "country_code": "DE", "state": "Berlin"}
    ],
}


def test_recruitee_offer_maps_location_salary_and_mode():
    [job] = Recruitee.parse({"offers": [OFFER, {**OFFER, "id": 2, "status": "draft"}]}, "x")
    assert (job.source_job_id, job.company_name, job.remote_hint) == (
        "2774756",
        "Beispiel GmbH",
        "hybrid",
    )
    assert job.description == "<p>Aufgaben</p>\n<p>Profil</p>"
    assert (job.locations[0].city, job.locations[0].postal_code) == ("Berlin", "10115")
    assert (job.salary_min, job.salary_max, job.salary_period) == (
        Decimal("18"),
        Decimal("20"),
        "hour",
    )
    assert job.posted_at.isoformat() == "2026-10-07T12:20:15+00:00"
    with pytest.raises(ValueError):
        Recruitee.parse({"jobs": []}, "x")


PUBLICATION = {
    "id": 20434,
    "position": "Ausbildung zum Berufskraftfahrer (m/w/d)",
    "jobPublicationURL": "https://altmann.dvinci-easy.com/de/jobs/20434/ausbildung",
    "startDate": "2026-07-07T22:00Z",
    "endDate": None,
    "introduction": None,
    "tasks": "<ul><li>Fahren</li></ul>",
    "profile": "<ul><li>Führerschein</li></ul>",
    "jobOpening": {
        "orgUnit": {"name": "AFT H. Altmann Fahrzeugtransporte GmbH"},
        "targetGroups": [{"name": "Auszubildende"}],
        "workingTimes": [{"name": "Full-time"}],
        "locations": [
            {
                "name": "Wolnzach",
                "address": {"zipCode": "85283", "city": "Wolnzach", "country": {"isoA2": "DE"}},
            }
        ],
        "responsibleUser": {"firstName": "Erika", "email": "erika@example.org"},
    },
}


def test_dvinci_publication_maps_fields_and_never_contact_person():
    [job] = DVinci.parse([PUBLICATION], "x")
    assert job.company_name == "AFT H. Altmann Fahrzeugtransporte GmbH"
    assert (job.locations[0].city, job.locations[0].postal_code, job.locations[0].country) == (
        "Wolnzach",
        "85283",
        "DE",
    )
    assert "Auszubildende" in job.offer_hint and job.employment_hint == "Full-time"
    assert "Erika" not in repr(job) and "erika@example.org" not in repr(job)
    with pytest.raises(ValueError):
        DVinci.parse({"jobs": []}, "x")


def test_discovery_registers_recruitee_and_dvinci_tenants():
    found = boards(
        [
            "com,recruitee,beispiel)/o/werkstudent 2026 {}",
            "com,recruitee,www)/ 2026 {}",
            "com,dvinci-easy,altmann)/de/jobs/1 2026 {}",
            "com,dvinci-hr,bwhw-gruppe)/ 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in found] == [
        ("dvinci", "https://altmann.dvinci-easy.com/jobPublication/list.json"),
        ("dvinci", "https://bwhw-gruppe.dvinci-hr.com/jobPublication/list.json"),
        ("recruitee", "https://beispiel.recruitee.com/api/offers/"),
    ]


def test_discovery_registers_rexx_portals_and_concludis_list_pages():
    found = boards(
        [
            "com,rexx-systems,brueggen-portal)/ 2026 {}",
            "com,rexx-systems,aha-region-portal-intranet)/ 2026 {}",
            "de,concludis,dfg)/prj/lst/a3a3e8b30dd6eadfc78c77bb2b8e6b60/gesamtliste.htm 2026 "
            '{"url": '
            '"https://dfg.concludis.de/prj/lst/a3a3e8b30dd6eadfc78c77bb2b8e6b60/'
            'GesamtlisteOffenePositionen.htm?", "status": "200"}',
            "de,concludis,dfg)/bewerber/empty.php 2026 {}",
        ]
    )
    assert sorted(b.board_url for b in found) == [
        "https://brueggen-portal.rexx-systems.com/stellenangebote.html",
        "https://dfg.concludis.de/prj/lst/a3a3e8b30dd6eadfc78c77bb2b8e6b60/"
        "GesamtlisteOffenePositionen.htm",
    ]


TEAMTAILOR = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel>
<title>Beispiel GmbH</title>
<item><title>Werkstudent Marketing (m/w/d)</title>
<description>&lt;p&gt;Aufgaben&lt;/p&gt;</description>
<pubDate>Fri, 24 Jul 2026 09:05:16 +0200</pubDate>
<link>https://beispiel.teamtailor.com/jobs/1-werkstudent</link>
<remoteStatus>hybrid</remoteStatus><guid>4ff07fd5</guid>
<tt:locations><tt:location><tt:zip>10115</tt:zip><tt:city>Berlin</tt:city>
<tt:country>Germany</tt:country></tt:location></tt:locations>
<tt:department>Marketing</tt:department></item>
</channel></rss>"""


def test_teamtailor_item_maps_fields():
    [job] = Teamtailor.parse(TEAMTAILOR, "x")
    assert (job.source_job_id, job.company_name, job.remote_hint) == (
        "4ff07fd5",
        "Beispiel GmbH",
        "hybrid",
    )
    assert job.description == "<p>Aufgaben</p>"
    assert (job.locations[0].city, job.locations[0].postal_code) == ("Berlin", "10115")
    assert job.locations[0].country == "Germany" and job.posted_at.utcoffset().seconds == 7200
    with pytest.raises(ValueError):
        Teamtailor.parse(b"<html/>", "x")


def test_workable_job_maps_fields_and_skips_hidden_locations():
    [job] = Workable.parse(
        {
            "name": "Beispiel GmbH",
            "jobs": [
                {
                    "title": "Junior Data Engineer",
                    "shortcode": "B326446AFE",
                    "employment_type": "Full-time",
                    "telecommuting": True,
                    "url": "https://apply.workable.com/j/B326446AFE",
                    "application_url": "https://apply.workable.com/j/B326446AFE/apply",
                    "published_on": "2026-08-05",
                    "description": "<p>Aufgaben</p>",
                    "locations": [
                        {"countryCode": "DE", "city": "München", "region": "Bayern"},
                        {"countryCode": "DE", "city": "Geheim", "hidden": True},
                    ],
                }
            ],
        },
        "x",
    )
    assert (job.source_job_id, job.company_name, job.remote_hint) == (
        "B326446AFE",
        "Beispiel GmbH",
        "remote",
    )
    assert [(p.city, p.country) for p in job.locations] == [("München", "DE")]
    assert job.posted_at.isoformat() == "2026-08-05T00:00:00+00:00"
    with pytest.raises(ValueError):
        Workable.parse([], "x")


def test_discovery_registers_teamtailor_and_workable_tenants():
    found = boards(
        [
            "com,teamtailor,beispiel)/jobs/1 2026 {}",
            "com,teamtailor,app)/ 2026 {}",
            "com,teamtailor,na,beispiel)/jobs 2026 {}",
            "com,workable,apply)/beispiel/j/ABC 2026 {}",
            "com,workable,apply)/j/ABC 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in found] == [
        ("teamtailor", "https://beispiel.teamtailor.com/jobs.rss?per_page=500"),
        ("workable", "https://apply.workable.com/api/v1/widget/accounts/beispiel?details=true"),
    ]


def test_teamtailor_full_page_is_partial():
    item = TEAMTAILOR.split(b"<item>")[1].split(b"</item>")[0]
    full = TEAMTAILOR.replace(b"<item>" + item + b"</item>", (b"<item>" + item + b"</item>") * 500)

    class Fetch:
        async def get(self, url, headers=None):
            return httpx.Response(200, content=full)

    result = asyncio.run(Teamtailor().crawl(Fetch(), "u", "x"))
    assert len(result.jobs) == 500 and not result.complete


def test_discovery_registers_dach_career_subdomains_but_not_vendor_hosts():
    found = boards(
        [
            "de,example,karriere)/stellen/1 2026 {}",
            "ch,beispiel,jobs)/ 2026 {}",
            "de,example,www)/karriere 2026 {}",
            "de,concludis,jobs)/ 2026 {}",
            "com,example,karriere)/ 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in found] == [
        ("generic", "https://jobs.beispiel.ch/"),
        ("generic", "https://karriere.example.de/"),
    ]
