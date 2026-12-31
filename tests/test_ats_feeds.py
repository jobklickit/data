import asyncio
from decimal import Decimal

import httpx
import pytest

from jobsearch.ingestion.geocode import job_locations
from jobsearch.sources import commoncrawl
from jobsearch.sources.ashby import Ashby
from jobsearch.sources.commoncrawl import boards, vendor_feed
from jobsearch.sources.dvinci import DVinci
from jobsearch.sources.factorial import Factorial
from jobsearch.sources.lever import Lever
from jobsearch.sources.recruitee import Recruitee
from jobsearch.sources.teamtailor import Teamtailor
from jobsearch.sources.workable import Workable
from jobsearch.sources.workday import Workday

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


@pytest.mark.parametrize(
    ("company", "unit", "url", "employer"),
    [
        # The company wins over the unit; a unit is often a department, a town or "Global".
        ("Harry Süd GmbH", "Ratingen", "https://jobs-harry-brot.dvinci-hr.com/1", "Harry Süd GmbH"),
        (None, "Desitin", "https://jobs.desitin.de/de/jobs/1", "Desitin"),
        (None, "Bonn", "https://jobs.dzne.de/de/jobs/1", "jobs.dzne.de"),
        (None, "Global", "https://bnu-jobs.dvinci-hr.com/de/jobs/1", "bnu-jobs"),
    ],
)
def test_dvinci_employer_is_the_company_not_the_org_unit(company, unit, url, employer):
    opening = {"company": company and {"name": company}, "orgUnit": {"name": unit}}
    item = {**PUBLICATION, "jobPublicationURL": url, "jobOpening": opening}
    assert DVinci.parse([item], "x")[0].company_name == employer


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


@pytest.mark.parametrize(
    "fields",
    [
        {"locations": [{"city": None, "countryCode": "US"}]},
        {"country": "United States"},
        {"locations": [{"city": ""}], "country": "United States"},
        {"locations": [{"country_code": "US"}]},
    ],
)
def test_workable_remote_us_is_not_placeless(fields):
    job = {
        "shortcode": "EB2663D292",
        "title": "Preclinical Scientist, AI Expert",
        "url": "https://apply.workable.com/weekday-1/j/EB2663D292",
        "telecommuting": True,
        **fields,
    }
    [parsed] = Workable.parse({"jobs": [job]}, "Weekday")
    assert parsed.remote_hint == "remote"
    assert [loc.country for loc in job_locations(None, parsed.locations)] == ["US"]


def test_country_only_restrictions_survive_other_feeds():
    [recruitee] = Recruitee.parse(
        {"offers": [{**OFFER, "locations": [{"country_code": "US"}]}]}, "x"
    )
    [dvinci] = DVinci.parse(
        [{**PUBLICATION, "jobOpening": {"locations": [{"country": {"isoA2": "US"}}]}}], "x"
    )
    [teamtailor] = Teamtailor.parse(
        TEAMTAILOR.replace(b"Berlin", b"").replace(b"Germany", b"United States"), "x"
    )
    [lever] = Lever.parse(
        [{"id": "1", "text": "Engineer", "hostedUrl": "https://example.org", "country": "US"}], "x"
    )
    for job in [recruitee, dvinci, teamtailor, lever]:
        assert [loc.country for loc in job_locations(None, job.locations)] == ["US"]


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


def test_lever_posting_joins_sections_and_keeps_single_country():
    [job] = Lever.parse(
        [
            {
                "id": "abc",
                "text": "Werkstudent Backend (m/w/d)",
                "categories": {"commitment": "Working Student", "allLocations": ["Bochum"]},
                "country": "DE",
                "description": "<p>Intro</p>",
                "lists": [{"text": "Aufgaben", "content": "<li>Code</li>"}],
                "additional": "<p>Benefits</p>",
                "hostedUrl": "https://jobs.lever.co/beispiel/abc",
                "applyUrl": "https://jobs.lever.co/beispiel/abc/apply",
                "createdAt": 1785155309260,
                "workplaceType": "hybrid",
            }
        ],
        "Beispiel",
    )
    assert (job.locations[0].city, job.locations[0].country) == ("Bochum", "DE")
    assert "<h3>Aufgaben</h3><ul><li>Code</li></ul>" in job.description
    assert job.description.endswith("<p>Benefits</p>") and job.posted_at.year == 2026
    with pytest.raises(ValueError):
        Lever.parse({"ok": False}, "x")


def test_ashby_reads_listing_and_skips_postings_placed_abroad():
    listing = (
        b'<script>window.__appData = {"organization": {"name": "Beispiel"}, "jobBoard": '
        b'{"jobPostings": [{"id": "de1", "locationName": "Berlin", "secondaryLocations": [], '
        b'"workplaceType": "Remote"}, {"id": "us1", "locationName": "Remote - United States", '
        b'"secondaryLocations": []}]}};\n</script>'
    )
    detail = (
        b'<script type="application/ld+json">{"@context": "https://schema.org/", "@type": '
        b'"JobPosting", "title": "Werkstudent (m/w/d)", "description": "<p>Aufgaben</p>", '
        b'"hiringOrganization": {"name": "Beispiel"}, "jobLocation": {"@type": "Place", '
        b'"address": {"addressLocality": "Berlin", "addressCountry": "DE"}}}</script>'
    )
    requested = []

    class Fetch:
        async def get(self, url, headers=None):
            requested.append(url)
            return httpx.Response(200, content=detail if url.endswith("de1") else listing)

    result = asyncio.run(Ashby().crawl(Fetch(), "https://jobs.ashbyhq.com/beispiel", "x"))
    assert requested == [
        "https://jobs.ashbyhq.com/beispiel",
        "https://jobs.ashbyhq.com/beispiel/de1",
    ]
    [job] = result.jobs
    assert (job.source_job_id, job.company_name, job.remote_hint) == ("de1", "Beispiel", "remote")
    assert result.complete


def test_workday_reads_the_filtered_list_and_only_new_job_pages():
    host = "https://acme.wd3.myworkdayjobs.com"
    places = {1: "Olten, Switzerland", 2: "2 Locations", 3: "Boston, United States of America"}
    listed = [
        {
            "title": "Koch",
            "externalPath": f"/job/Ort/Koch_JR{n}",
            "locationsText": places.get(n, "Berlin, Germany"),
            "postedOn": "Posted Today",
        }
        for n in range(1, 23)
    ]
    asked, refused = [], set()

    class Fetch:
        async def post_json(self, url, body):
            assert url == f"{host}/wday/cxs/acme/Jobs/jobs"
            assert body["appliedFacets"] == {"hiringCompany": ["a", "b"]}
            assert body["searchText"] == "koch"
            start = body["offset"]
            # Later pages say 0, as Workday's do.
            page = {"total": 0 if start else len(listed), "jobPostings": listed[start : start + 20]}
            return httpx.Response(200, json=page)

        async def get_unconditional(self, url):
            asked.append(url)
            request = httpx.Request("GET", url)
            if url in refused:
                return httpx.Response(429, request=request).raise_for_status()
            text = (
                '<script type="application/ld+json">{"@type": "JobPosting", "title": "Koch",'
                ' "description": "Kochen", "hiringOrganization": {"name": "Acme"}, "jobLocation":'
                ' {"address": {"addressLocality": "CHE - Plant", "addressCountry": "CH"}}}</script>'
            )
            return httpx.Response(200, text=text, request=request)

    def crawl(known=None):
        asked.clear()
        address = f"{host}/Jobs?hiringCompany=a&hiringCompany=b&q=koch"
        return asyncio.run(Workday(known).crawl(Fetch(), address, "x"))

    result = crawl()
    assert result.complete and len(result.jobs) == 21  # Not the one in Boston.
    assert (result.jobs[0].source_job_id, result.jobs[0].company_name) == ("JR1", "Acme")
    # The list names the town, the page an internal name; "2 Locations" names none.
    assert [job.locations[0].city for job in result.jobs[:3]] == ["Olten", "CHE - Plant", "Berlin"]
    assert result.jobs[0].canonical_url == asked[0] == f"{host}/Jobs/job/Ort/Koch_JR1"
    # A day later: only the job whose entry changed is read again.
    for item in listed:
        item["postedOn"] = "Posted Yesterday"
    listed[1]["title"] = "Köchin"
    again = crawl(result.listing_hashes)
    assert again.complete and [job.source_job_id for job in again.jobs] == ["JR2"]
    assert len(again.reused_source_ids) == 20
    # Told to stop, it keeps what it has and asks for nothing more.
    refused.add(f"{host}/Jobs/job/Ort/Koch_JR4")
    stopped = crawl()
    assert [job.source_job_id for job in stopped.jobs] == ["JR1", "JR2"] and len(asked) == 3
    assert not stopped.complete and stopped.warnings == ["throttled", "workday_partial"]


def test_ashby_preserves_remote_europe_when_detail_omits_location():
    board = b"""<script>window.__appData = {"jobBoard": {"jobPostings": [
        {"id": "eu1", "locationName": "Europe", "workplaceType": "Remote"}
    ]}};
    </script>"""
    detail = b"""<script type="application/ld+json">{"@type": "JobPosting",
        "title": "Engineer", "description": "Build software."}</script>"""

    class Fetch:
        async def get(self, url, headers=None):
            return httpx.Response(200, content=detail if url.endswith("/eu1") else board)

    result = asyncio.run(Ashby().crawl(Fetch(), "https://jobs.ashbyhq.com/beispiel", "x"))
    [job] = result.jobs
    assert job.remote_hint == "remote"
    assert [loc.city for loc in job.locations] == ["Europe"]


def test_discovery_registers_lever_and_ashby_boards():
    found = boards(
        [
            "co,lever,jobs)/beispiel/abc 2026 {}",
            "co,lever,eu,jobs)/euro 2026 {}",
            "co,lever,jobs)/robots.txt 2026 {}",
            "com,ashbyhq,jobs)/mistral.ai/123 2026 {}",
            "com,ashbyhq,jobs)/api/x 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in found] == [
        ("ashby", "https://jobs.ashbyhq.com/mistral.ai"),
        ("lever", "https://api.lever.co/v0/postings/beispiel?mode=json"),
        ("lever", "https://api.eu.lever.co/v0/postings/euro?mode=json"),
    ]


def test_career_domain_cnamed_to_an_ats_reads_the_vendor_feed(monkeypatch):
    names = {
        "jobs.example.de": ("secure.recruitee.com", ["jobs.example.de"], []),
        "karriere.example.de": ("lb.example.net", ["karriere.example.de"], []),
    }
    monkeypatch.setattr(commoncrawl.socket, "gethostbyname_ex", names.__getitem__)
    assert vendor_feed("jobs.example.de") == ("recruitee", "https://jobs.example.de/api/offers/")
    assert vendor_feed("karriere.example.de") is None


def factorial_page(title, *facts, place, team=""):
    """A job page as every tenant's site renders it (recorded 27 December 2026)."""

    def item(text, icon="m-1"):
        return f"<li class='flex'><span class='{icon}'></span><span>{text}\n</span></li>"

    items = "".join(map(item, facts)) + item(place, "self-start m-1") + (item(team) if team else "")
    return (
        f"<title>{title[:12]}</title><h1>{title}\n\n</h1><ul>{items}</ul><div class='styledText'>"
        f"<h1>Aufgaben</h1><p>Gewürze mischen</p></div><ul>{items}</ul>"
        "<a href='/apply/x-1'>Jetzt bewerben</a>"
    )


def test_factorial_reads_the_sitemaps_open_jobs():
    board = "https://beispiel.factorialhr.de"
    start = (
        "<title>Beispiel - Werk GmbH - Stellenangebote, Büros und Team</title><div id='jobs'></div>"
    )
    pages = {
        "koch-m-w-d-11": factorial_page(
            "Koch (m/w/d) für die Kantine",
            "Befristet",
            "Teilzeit",
            "2.700,50 €\n-\n3.300 €\nMonatlich",
            place="Hybrid\n(Belm, Niedersachsen, Deutschland)",
            team="Praktikum",  # A team's name says nothing about the contract.
        ),
        "vertrieb-12": factorial_page(
            "Vertrieb", "Praktikum", "Vollzeit", place="Sachsen, Sachsen, Deutschland"
        ),
        "support-13": factorial_page("Support", "Unbefristet", place="Remote"),
        "alt-14": "<title>Beispiel</title><p>Dieses Stellenangebot existiert nicht mehr.</p>",
    }
    # The sitemap names the tenant's internal host.
    sitemap = "<urlset><url><loc>https://beispiel.eu3.factorialhr.de</loc></url>" + "".join(
        f"<url>\n<loc>https://beispiel.eu3.factorialhr.de/job_posting/{slug}</loc></url>"
        for slug in pages
    )

    class Fetch:
        async def get(self, url, headers=None):
            path = url.removeprefix(board)
            text = {"/": start, "/sitemap.xml": sitemap}.get(path) or pages[path.split("/")[2]]
            return httpx.Response(200, text=text)

    def crawl():
        return asyncio.run(Factorial().crawl(Fetch(), f"{board}/", "x"))

    result = crawl()
    cook, sales, support = result.jobs
    assert result.complete  # The closed one is no gap.
    assert (cook.source_job_id, cook.company_name) == ("11", "Beispiel - Werk GmbH")
    assert cook.title == "Koch (m/w/d) für die Kantine"  # Not the shortened <title>.
    assert cook.canonical_url == f"{board}/job_posting/koch-m-w-d-11"
    assert cook.description == "<h1>Aufgaben</h1><p>Gewürze mischen</p>"
    assert (cook.salary_min, cook.salary_max) == (Decimal("2700.50"), Decimal("3300"))
    assert (cook.salary_currency, cook.salary_period) == ("EUR", "month")
    [place] = cook.locations
    assert (place.city, place.region, place.country) == ("Belm", "Niedersachsen", "DE")
    assert cook.remote_hint == "hybrid" and "Praktikum" not in cook.offer_hint
    assert "Teilzeit" in cook.employment_hint and "Praktikum" in sales.offer_hint
    # A state is no town: Bavaria has a village called Sachsen.
    assert [(p.city, p.country) for p in sales.locations] == [("", "Deutschland")]
    assert (support.remote_hint, support.locations) == ("remote", [])

    # Changed markup closes nothing: an open page that no longer reads is a gap.
    pages["koch-m-w-d-11"] = pages["koch-m-w-d-11"].replace("styledText", "prose")
    result = crawl()
    assert len(result.jobs) == 2 and not result.complete
    start = "<title>FactorialHR - El Software</title>"
    with pytest.raises(ValueError):
        crawl()


def test_factorial_boards_come_from_the_index_and_from_a_link():
    from jobsearch.cli import document_boards

    index = [
        "de,factorialhr,beispiel)/job_posting/koch-11 2026 {}",
        "de,factorialhr,eu3,beispiel)/ 2026 {}",
        "de,factorialhr,www)/preise 2026 {}",
        "de,factorialhr)/karriere 2026 {}",
        "de,factorialhr)/karriere/jobs 2026 {}",
        "ch,factorial,muster)/ 2026 {}",
    ]
    expected = [
        ("factorial", "https://beispiel.factorialhr.de/"),
        ("factorial", "https://muster.factorial.ch/"),
    ]
    assert [(b.ats_type, b.board_url) for b in boards(index)] == expected
    links = "https://beispiel.factorialhr.de/job_posting/koch-11 https://muster.factorial.ch/"
    assert [(b.ats_type, b.board_url) for b in document_boards(links)] == expected
