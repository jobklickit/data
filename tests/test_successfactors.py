import asyncio
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from jobsearch.sources.http import CrawlDenied, RobotsDisallowed
from jobsearch.sources.successfactors import SuccessFactors

FIXTURES = Path(__file__).parent / "fixtures"
ORIGIN = "https://employer.example.org"
JOB = ORIGIN + "/Germany/job/Berlin-Junior-IT/42-de_DE/"


def posting(*, identifier="role-42", expired=False):
    record = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "identifier": {"value": identifier},
        "title": "Junior IT Support",
        "description": "Du reparierst Computer und richtest die Arbeitsplätze im Team ein.",
        "url": JOB,
        "jobLocation": {"address": {"addressLocality": "Berlin", "addressCountry": "DE"}},
    }
    if expired:
        record["validThrough"] = "2000-01-01"
    return ("<script type='application/ld+json'>" + json.dumps(record) + "</script>").encode()


def sitemap(*urls, index=False):
    root, child = ("sitemapindex", "sitemap") if index else ("urlset", "url")
    entries = "".join(f"<{child}><loc>{url}</loc></{child}>" for url in urls)
    return (
        f'<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</{root}>'.encode()
    )


class Fetcher:
    def __init__(self, resources, known=None):
        self.resources = resources
        self.known_sources = known or {}
        self.requests = []

    async def get_unconditional(self, url, *, same_origin=False):
        assert same_origin
        self.requests.append(url)
        resource = self.resources[url]
        if isinstance(resource, Exception):
            raise resource
        if isinstance(resource, httpx.Response):
            return resource
        status, content = resource if isinstance(resource, tuple) else (200, resource)
        return httpx.Response(status, content=content, request=httpx.Request("GET", url))


def run(fetcher, url=ORIGIN + "/sitemap.xml", budget=100):
    return asyncio.run(SuccessFactors(max_pages=budget).crawl(fetcher, url, "Employer"))


def test_reduced_recorded_sap_microdata_has_german_location_and_posting_date():
    document = SuccessFactors.parse(
        (FIXTURES / "successfactors_sap.html").read_bytes(),
        "https://careers.sap.com/job/Walldorf/1445663233/",
        "SAP",
    )
    assert document.complete
    assert len(document.jobs) == 1
    job = document.jobs[0]
    assert job.posted_at == datetime(2026, 10, 8, tzinfo=UTC)
    assert job.locations[0].city == "Walldorf"
    assert job.locations[0].country == "DE"
    assert job.locations[0].postal_code == "69190"
    assert job.canonical_url.startswith("https://careers.sap.com/job/")


def test_reduced_recorded_vector_shell_is_partial_without_fake_job_text():
    content = (FIXTURES / "successfactors_vector_shell.html").read_bytes()
    result = run(Fetcher({ORIGIN + "/sitemap.xml": sitemap(JOB), JOB: content}))
    assert not result.complete
    assert result.jobs == []
    assert "unusable_job_html" in result.warnings


def test_nested_sitemaps_and_duplicate_links_are_bounded_and_deduplicated():
    child = ORIGIN + "/jobs.xml"
    fetcher = Fetcher(
        {
            ORIGIN + "/sitemap.xml": sitemap(child, child, index=True),
            child: sitemap(JOB, JOB),
            JOB: posting(),
        }
    )
    result = run(fetcher)
    assert result.complete
    assert len(result.jobs) == 1
    assert result.jobs[0].source_job_id == "role-42"
    assert fetcher.requests == [ORIGIN + "/sitemap.xml", child, JOB]


def test_static_ssr_job_without_schema_is_supported():
    content = b"""<h1>Ausbildung IT</h1><span class="jobGeoLocation">Berlin, DE, 10115</span>
    <span class="jobdescription">Du lernst Computer zu reparieren
    und Netzwerke einzurichten.</span>"""
    result = run(Fetcher({JOB: content}), url=JOB)
    assert result.complete
    assert len(result.jobs) == 1
    assert result.jobs[0].source_job_id == JOB
    assert result.jobs[0].locations[0].country == "DE"


def test_page_budget_counts_sitemaps_and_job_details_and_marks_partial():
    other = ORIGIN + "/job/Other/43/"
    fetcher = Fetcher({ORIGIN + "/sitemap.xml": sitemap(JOB, other), JOB: posting()})
    result = run(fetcher, budget=2)
    assert not result.complete
    assert len(result.jobs) == 1
    assert len(fetcher.requests) == 2
    assert "page_limit" in result.warnings


def test_known_job_urls_are_rechecked_when_missing_from_sitemap():
    fetcher = Fetcher({ORIGIN + "/sitemap.xml": sitemap(), JOB: posting()}, known={JOB: "role-42"})
    result = run(fetcher)
    assert result.complete
    assert len(result.jobs) == 1
    assert JOB in fetcher.requests


@pytest.mark.parametrize("status", [404, 410])
def test_verified_missing_known_job_closes_only_that_source_and_stays_partial(status):
    fetcher = Fetcher(
        {ORIGIN + "/sitemap.xml": sitemap(JOB), JOB: (status, b"")}, known={JOB: "known-42"}
    )
    result = run(fetcher)
    assert not result.complete
    assert result.closed_source_ids == ["known-42"]
    assert result.closed_urls == [JOB]
    assert result.jobs == []


def test_expired_structured_record_is_not_resurrected_by_ssr_fallback():
    content = posting(expired=True) + (
        b'<h1>Junior IT</h1><span class="jobdescription">'
        b"A sufficiently long description is still present on this expired page.</span>"
    )
    result = run(Fetcher({JOB: content}, known={JOB: "known-42"}), url=JOB)
    assert result.jobs == []
    assert set(result.closed_source_ids) == {"role-42", "known-42"}


def test_out_of_origin_and_restricted_links_are_never_fetched():
    external = "https://different.example.org/job/Other/1/"
    blocked = ORIGIN + "/services/job/42/"
    fetcher = Fetcher({ORIGIN + "/sitemap.xml": sitemap(external, blocked)})
    result = run(fetcher)
    assert not result.complete
    assert fetcher.requests == [ORIGIN + "/sitemap.xml"]
    assert result.jobs == []


@pytest.mark.parametrize(
    "content",
    [
        b"<html>Not a sitemap</html>",
        b"<invalid",
        b'<!DOCTYPE x [<!ENTITY y SYSTEM "file:///etc/passwd">]><urlset>&y;</urlset>',
    ],
)
def test_invalid_or_entity_bearing_sitemap_does_not_close_whole_board(content):
    result = run(Fetcher({ORIGIN + "/sitemap.xml": content}))
    assert not result.complete
    assert result.jobs == []
    assert result.closed_source_ids == []


def test_unexpected_304_never_looks_like_empty_complete_board():
    result = run(Fetcher({ORIGIN + "/sitemap.xml": (304, b"")}))
    assert not result.complete
    assert "unexpected_not_modified" in result.warnings


def test_recursive_sitemap_cycle_does_not_repeat_requests():
    fetcher = Fetcher({ORIGIN + "/sitemap.xml": sitemap(ORIGIN + "/sitemap.xml", index=True)})
    result = run(fetcher)
    assert result.jobs == []
    assert not result.complete
    assert fetcher.requests == [ORIGIN + "/sitemap.xml"]


def test_encoded_restricted_path_is_not_requested_as_a_workaround():
    blocked = ORIGIN + "/s%65rvices/job/42/"
    fetcher = Fetcher({ORIGIN + "/sitemap.xml": sitemap(blocked)})
    result = run(fetcher)
    assert not result.complete
    assert fetcher.requests == [ORIGIN + "/sitemap.xml"]


def test_raised_not_found_has_the_same_scoped_closure_as_returned_response():
    response = httpx.Response(404, request=httpx.Request("GET", JOB))
    error = httpx.HTTPStatusError("not found", request=response.request, response=response)
    result = run(Fetcher({JOB: error}, known={JOB: "known-42"}), url=JOB)
    assert result.closed_source_ids == ["known-42"]
    assert result.closed_urls == [JOB]
    assert not result.complete


def test_new_discoveries_and_oldest_known_pages_share_a_limited_budget():
    new = [ORIGIN + f"/job/New/{index}/" for index in range(3)]
    old = [ORIGIN + f"/job/Previous/{index}/" for index in range(5)]
    resources = {ORIGIN + "/sitemap.xml": sitemap(*new)}
    resources.update({url: posting(identifier=f"new-{index}") for index, url in enumerate(new)})
    resources.update({url: posting(identifier=f"old-{index}") for index, url in enumerate(old)})
    fetcher = Fetcher(resources, known={url: f"old-{index}" for index, url in enumerate(old)})
    result = run(fetcher, budget=4)
    assert fetcher.requests == [ORIGIN + "/sitemap.xml", new[0], new[1], old[0]]
    assert not result.complete


def test_redirected_public_job_uses_final_url_identity_not_old_numeric_url():
    old = ORIGIN + "/job/Public-title/1392678033/"
    current = ORIGIN + "/job/Public-title/501-de_DE/"
    content = b"""<h1>Ausbildung IT</h1><span class="jobGeoLocation">Berlin, DE, 10115</span>
    <span class="jobdescription">Du lernst Computer zu reparieren
    und Netzwerke einzurichten.</span>"""
    response = httpx.Response(200, content=content, request=httpx.Request("GET", current))
    result = run(Fetcher({old: response}), url=old)
    assert result.complete
    assert result.jobs[0].source_job_id == current
    assert result.jobs[0].canonical_url == current


def test_redirected_fallback_posting_preserves_its_known_membership_id():
    old = ORIGIN + "/job/Old-name/old-id/"
    content = b"""<h1>Ausbildung IT</h1><span class="jobGeoLocation">Berlin, DE, 10115</span>
    <span class="jobdescription">Du lernst Computer zu reparieren
    und Netzwerke einzurichten.</span>"""
    response = httpx.Response(200, content=content, request=httpx.Request("GET", JOB))
    result = run(Fetcher({old: response}, known={old: old}), url=old)
    assert [(job.source_job_id, job.canonical_url) for job in result.jobs] == [(old, JOB)]


def test_redirect_does_not_rewrite_an_explicit_new_employer_requisition_id():
    old = ORIGIN + "/job/Old-name/old-id/"
    response = httpx.Response(
        200, content=posting(identifier="new-requisition"), request=httpx.Request("GET", JOB)
    )
    result = run(Fetcher({old: response}, known={old: "old-requisition"}), url=old)
    assert [job.source_job_id for job in result.jobs] == ["new-requisition"]


def test_source_access_denial_stops_before_retrying_each_known_page():
    seed = ORIGIN + "/sitemap.xml"
    fetcher = Fetcher(
        {seed: CrawlDenied("Robots unavailable")},
        known={ORIGIN + f"/job/Old/{index}/": str(index) for index in range(10)},
    )
    result = run(fetcher)
    assert fetcher.requests == [seed]
    assert not result.complete and not result.jobs and not result.closed_source_ids
    assert "source_access_denied" in result.warnings


@pytest.mark.parametrize("compress", [False, True])
def test_xml_gz_sitemap_accepts_actual_gzip_and_plain_xml(compress):
    url = ORIGIN + "/sitemap.xml.gz"
    content = sitemap(JOB)
    if compress:
        content = gzip.compress(content)
    result = run(Fetcher({url: content, JOB: posting()}), url=url)
    assert result.complete
    assert len(result.jobs) == 1


def test_search_page_url_cannot_silently_expand_into_a_global_sitemap():
    fetcher = Fetcher({})
    with pytest.raises(ValueError, match="explicit public sitemap"):
        run(fetcher, url=ORIGIN + "/search/?locationsearch=Germany")
    assert fetcher.requests == []


def test_expired_plus_invalid_record_does_not_close_entire_known_page():
    content = posting(identifier="verified-expired", expired=True) + (
        b'<script type="application/ld+json">'
        b'{"@type":"JobPosting","title":"Incomplete active record"}</script>'
    )
    result = run(Fetcher({JOB: content}, known={JOB: "different-known-id"}), url=JOB)
    assert not result.complete
    assert result.closed_source_ids == ["verified-expired"]
    assert result.closed_urls == []


@pytest.mark.parametrize("expiry", ["not-a-date", "2000-01-01"])
def test_ssr_without_schema_cannot_bypass_invalid_or_expired_valid_through(expiry):
    content = (
        f'<meta itemprop="validThrough" content="{expiry}"><h1>Junior IT</h1>'
        '<span class="jobdescription">Du lernst Computer zu reparieren'
        " und Netzwerke einzurichten.</span>"
    ).encode()
    result = run(Fetcher({JOB: content}, known={JOB: "known-42"}), url=JOB)
    assert result.jobs == []
    if expiry == "not-a-date":
        assert not result.complete
        assert result.closed_urls == []
    else:
        assert result.complete
        assert result.closed_urls == [JOB]


def test_invalid_jsonld_cannot_be_replaced_with_unverified_html_metadata():
    content = (
        b'<script type="application/ld+json">{not valid JSON}</script><h1>Junior IT</h1>'
        b'<span class="jobdescription">Du lernst Computer zu reparieren'
        b" und Netzwerke einzurichten.</span>"
    )
    result = run(Fetcher({JOB: content}), url=JOB)
    assert not result.complete
    assert result.jobs == []


def test_microdata_without_title_takes_the_pages_og_title():
    # Reduced from jobs.vonovia.de (2026-11): JobPosting microdata, title only in og:title.
    content = b"""<html><head><meta property="og:title" content="Baumpfleger (m/w/d) - Berlin">
    </head><body><div itemscope itemtype="http://schema.org/JobPosting">
    <span itemprop="jobLocation" itemscope itemtype="http://schema.org/Place">
    <span itemprop="address" itemscope itemtype="http://schema.org/PostalAddress">
    <meta itemprop="addressLocality" content="Berlin"><meta itemprop="addressCountry" content="DE">
    </span></span><meta itemprop="datePosted" content="Wed Oct 07 00:00:00 UTC 2026">
    <span itemprop="description">Du pflegst Baeume in Berlin und sorgst fuer Gruenanlagen.</span>
    </div></body></html>"""
    document = SuccessFactors.parse(content, JOB, "Vonovia")
    assert [job.title for job in document.jobs] == ["Baumpfleger (m/w/d) - Berlin"]
    assert document.jobs[0].locations[0].city == "Berlin"


def rmk_page(address: str) -> bytes:
    # Markup of karriere.ukdd.de and karriere.bethel.de, 2026-12-22 (texts shortened).
    return f"""<html><head><meta property="og:title" content="Physiotherapeut (m/w/d)"></head>
<body><div itemscope itemtype="http://schema.org/JobPosting">
<span itemprop="jobLocation" itemscope itemtype="http://schema.org/Place">
<span itemprop="address" itemscope itemtype="http://schema.org/PostalAddress">
<meta itemprop="streetAddress" content="{address}"></span></span>
<meta itemprop="hiringOrganization" content="Universitätsklinikum Carl Gustav Carus">
<span itemprop="title">Physiotherapeut (m/w/d)</span>
<span itemprop="description">Sie behandeln Patientinnen und Patienten im Team.</span>
</div></body></html>""".encode()


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("Dresden, DE", [("Dresden", None, "DE")]),
        ("Bielefeld, DE, 33617", [("Bielefeld", "33617", "DE")]),
        ("Fetscherstraße 74, 01307 Dresden", []),  # a street is no town
    ],
)
def test_employer_and_place_stated_as_plain_microdata_text(address, expected):
    url = "https://karriere.ukdd.de/job/Dresden-Physiotherapeut/1/"
    job = SuccessFactors.parse(rmk_page(address), url, "karriere.ukdd.de").jobs[0]
    assert job.company_name == "Universitätsklinikum Carl Gustav Carus"
    assert [(loc.city, loc.postal_code, loc.country) for loc in job.locations] == expected


def ukm_page(url: str, title: str = "Technologe (MT) / Assistent (BTA) (gn*)") -> bytes:
    # Markup of jobs-sf.ukmuenster.de, 2026-12-22 (texts shortened).
    return f"""<html><head><title>{title} Stellendetails | Universitätsklinikum Münster</title>
<meta property="og:title" content="{title}"><link rel="canonical" href="{url}"></head>
<body><h1>{title}</h1><div itemscope itemtype="http://schema.org/JobPosting">
<span itemprop="description">Projektbefristet, in Teilzeit mit 19,25 Stunden.</span></div>
</body></html>""".encode()


def test_renamed_posting_keeps_one_entry_and_closes_its_duplicates():
    # https://jobs-sf.ukmuenster.de/job/…/12947-de_DE/: renamed, and both URLs answer.
    old = ORIGIN + "/job/Medizinisch-technischer-Assistent/12947"
    current = ORIGIN + "/job/Medizinischer-Technologe/12947-de_DE/"
    listed = ORIGIN + "/job/Muenster-Medizinischer-Technologe-NW-48149/1466631833/"
    other = ORIGIN + "/job/Andere-Stelle/12995-de_DE/"
    fetcher = Fetcher(
        {
            ORIGIN + "/sitemap.xml": sitemap(listed, other),
            listed: ukm_page(current),
            other: ukm_page(other, "Assistenzarzt (gn*)"),
        },
        known={old: old, current: current},  # as stored: oldest observation first
    )
    result = run(fetcher)
    assert [job.source_job_id for job in result.jobs] == [current, other]
    assert {job.company_name for job in result.jobs} == {"Universitätsklinikum Münster"}
    assert (result.closed_source_ids, result.closed_urls) == ([old], [old])
    # Neither stored URL is read again: the sitemap's redirect already showed the posting.
    assert fetcher.requests == [ORIGIN + "/sitemap.xml", listed, other]


def test_removed_postings_close_and_a_disallowed_error_page_does_not_stop_the_board():
    empty, error, live = (ORIGIN + f"/job/Stelle/{n}-de_DE/" for n in (1001, 1002, 1003))
    frame = '<title>Stellendetails | Klinikum</title><link rel="canonical" href="{}/job///">'
    fetcher = Fetcher(
        {
            ORIGIN + "/sitemap.xml": sitemap(),
            empty: frame.format(ORIGIN).encode(),
            error: RobotsDisallowed(f"robots.txt disallows {ORIGIN}/errorpage/"),
            live: ukm_page(live),
        },
        known={url: url for url in (empty, error, live)},
    )
    result = run(fetcher)
    assert [job.source_job_id for job in result.jobs] == [live]
    assert result.closed_source_ids == [empty]  # An error page may be a passing fault.
    assert "page_disallowed" in result.warnings and not result.complete
