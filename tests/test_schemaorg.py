import json
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from jobsearch.sources.schemaorg import parse_document, parse_job_postings
from jobsearch.web.presentation import salary_label

FIXTURES = Path(__file__).parent / "fixtures" / "schemaorg"
NOW = datetime(2026, 10, 24, tzinfo=UTC)
URL = "https://example.org/karriere/jobs/42"


def document(node):
    return ('<script type="application/ld+json">' + json.dumps(node) + "</script>").encode()


def posting(**changes):
    return {
        "@type": "JobPosting",
        "title": "IT Praktikum",
        "description": "Computer einrichten.",
        "url": URL,
        **changes,
    }


@pytest.mark.parametrize("quantity", [{"value": "0.00"}, {"minValue": 0.0, "maxValue": 0.0}])
def test_zero_monthly_salary_is_unknown(quantity):
    # Softgarden posting 64925236 lists AVR pay but supplies two zero bounds.
    salary = {
        "@type": "MonetaryAmount",
        "currency": "EUR",
        "value": {"@type": "QuantitativeValue", **quantity, "unitText": "MONTH"},
    }
    (job,) = parse_job_postings(document(posting(baseSalary=salary)), URL, "Registry")
    assert job.salary_min is job.salary_max is None
    assert job.salary_currency is job.salary_period is None


def test_zero_salary_placeholder_does_not_hide_a_real_bound():
    salary = {"value": {"value": 0, "minValue": "0", "maxValue": 5000}}
    (job,) = parse_job_postings(document(posting(baseSalary=salary)), URL, "Registry")
    assert job.salary_min is None and job.salary_max == 5000


@pytest.mark.parametrize("low, high", [("98'000", "108'000"), ("98’000", "108’000")])
def test_swiss_salary_is_read_and_shown_in_francs(low, high):
    # Kinderspital Zürich (stellen.kispi-jobs.ch, 2026-12): grouped amounts, one-item lists.
    salary = {
        "currency": ["CHF"],
        "value": {"minValue": low, "maxValue": high, "unitText": ["YEAR"]},
    }
    (job,) = parse_job_postings(document(posting(baseSalary=salary)), URL, "Registry")
    assert (job.salary_min, job.salary_max) == (Decimal(98000), Decimal(108000))
    assert job.salary_currency == "CHF" and job.salary_period == "year"
    assert salary_label(asdict(job)) == "98.000–108.000 CHF / Jahr"


def test_salary_with_several_currencies_does_not_pick_one():
    salary = {"currency": ["CHF", "EUR"], "value": {"value": "1'2"}}
    (job,) = parse_job_postings(document(posting(baseSalary=salary)), URL, "Registry")
    assert job.salary_min is None  # an apostrophe that groups no thousands is no amount
    salary["value"] = {"value": 98000}
    (job,) = parse_job_postings(document(posting(baseSalary=salary)), URL, "Registry")
    assert job.salary_min == 98000 and job.salary_currency is None


def test_graph_arrays_references_addresses_salary_and_explicit_expiry():
    parsed = parse_document((FIXTURES / "graph.html").read_bytes(), URL, "Registry", now=NOW)
    assert parsed.recognized and parsed.complete
    assert parsed.expired_count == 1 and parsed.expired_source_ids == ["old-1"]
    assert len(parsed.jobs) == 1
    job = parsed.jobs[0]
    assert job.source_job_id == "it-42"
    assert job.company_name == "Beispiel Technik GmbH"
    assert job.canonical_url == URL
    assert job.apply_url == "https://example.org/bewerben/42"
    assert job.posted_at == datetime(2026, 10, 20, tzinfo=UTC)
    assert job.salary_min == Decimal("1100.25") and job.salary_max == Decimal("1350.75")
    assert job.salary_currency == "EUR" and job.salary_period == "month"
    assert job.valid_through == datetime(2035, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
    assert [loc.city for loc in job.locations] == ["Stuttgart", "Karlsruhe"]
    assert job.locations[0].street_address == "Beispielstraße 1"
    assert job.locations[0].country == "DE" and job.locations[0].lat == 48.7758
    assert "Synthetic Contact" not in str(asdict(job))
    assert "personal@example.org" not in str(asdict(job))


def test_native_microdata_fallback_keeps_nested_scopes_and_canonical():
    jobs = parse_job_postings((FIXTURES / "microdata.html").read_bytes(), URL, "Registry")
    assert len(jobs) == 1
    job = jobs[0]
    assert job.source_job_id == "lager-99" and job.company_name == "Beispiel Lager"
    assert job.canonical_url == "https://example.org/karriere/99"
    assert job.locations[0].city == "Mannheim" and job.locations[0].postal_code == "68159"
    assert job.salary_min == Decimal("14.50") and job.salary_period == "hour"


def test_malformed_json_does_not_hide_valid_microdata_but_stays_incomplete():
    body = (
        b'<script type="application/ld+json">{broken</script>'
        + (FIXTURES / "microdata.html").read_bytes()
    )
    parsed = parse_document(body, URL, "Registry", now=NOW)
    assert len(parsed.jobs) == 1 and parsed.recognized and not parsed.complete


@pytest.mark.parametrize(
    "node",
    [
        posting(title=""),
        posting(description=""),
        posting(validThrough="not-a-date"),
        posting(url="https://linkedin.com/jobs/1"),
        posting(datePosted="bad"),
    ],
)
def test_invalid_or_unsafe_postings_cannot_certify_enumeration(node):
    parsed = parse_document(document(node), URL, "Registry", now=NOW)
    assert parsed.recognized and not parsed.complete and not parsed.jobs
    assert parsed.expired_source_ids == []


def test_empty_js_shell_is_not_a_verified_empty_board():
    parsed = parse_document(b'<div id="app"></div><script src="jobs.js"></script>', URL, "Registry")
    assert not parsed.recognized and not parsed.complete and not parsed.jobs


def test_duplicate_fallback_identity_with_different_jobs_is_uncertain():
    first, second = posting(title="Ausbildung IT"), posting(title="Praktikum IT")
    parsed = parse_document(document([first, second]), URL, "Registry", now=NOW)
    assert len(parsed.jobs) == 1 and not parsed.complete


def test_remote_country_restriction_retains_no_invented_coordinates():
    parsed = parse_document(
        document(
            posting(
                jobLocationType="TELECOMMUTE",
                applicantLocationRequirements={"@type": "Country", "name": "Germany"},
            )
        ),
        URL,
        "Registry",
        now=NOW,
    )
    job = parsed.jobs[0]
    assert "remote" in job.remote_hint
    assert job.locations[0].city == "Deutschland" and job.locations[0].country == "DE"
    assert job.locations[0].lat is None and job.locations[0].street_address is None


def test_remote_applicant_countries_outside_germany_are_retained():
    node = posting(
        jobLocationType="TELECOMMUTE",
        jobLocation={"address": {"addressLocality": "Berlin", "addressCountry": "DE"}},
        applicantLocationRequirements=[
            {"@type": "Country", "name": "United States"},
            {"@type": "Country", "name": "Canada"},
        ],
    )
    [job] = parse_job_postings(document(node), URL, "Registry")
    assert [loc.city for loc in job.locations] == ["United States", "Canada"]
    [job] = parse_job_postings(
        document(posting(jobLocation={"address": {"addressCountry": "US"}})), URL, "Registry"
    )
    assert [loc.country for loc in job.locations] == ["US"]


def test_text_address_keeps_place_and_postal_code():
    # job.kafa-textilpflege.de (2026-11): "address": "72270 Baiersbronn"
    for text, city, code in (
        ("72270 Baiersbronn", "Baiersbronn", "72270"),
        ("Murgstr. 21, 72270 Baiersbronn", "Baiersbronn", "72270"),
        ("Baiersbronn", "Baiersbronn", None),
    ):
        place = {"@type": "Place", "address": text}
        job = parse_document(document(posting(jobLocation=place)), URL, "R", now=NOW).jobs[0]
        assert (job.locations[0].city, job.locations[0].postal_code) == (city, code)


def test_expiration_date_includes_the_entire_named_day():
    body = document(posting(validThrough="2026-10-24"))
    assert len(parse_document(body, URL, "Registry", now=NOW).jobs) == 1
    parsed = parse_document(body, URL, "Registry", now=datetime(2026, 10, 25, tzinfo=UTC))
    assert parsed.jobs == [] and parsed.expired_source_ids == [URL]


@pytest.mark.parametrize(
    "salary",
    [
        {"currency": "EUR", "value": {"minValue": 20, "maxValue": 10}},
        {"currency": "EUR", "value": -1},
        {"currency": "EUR", "value": "NaN"},
        {"currency": "EUR", "value": True},
    ],
)
def test_invalid_salary_does_not_invent_pay_or_drop_valid_job(salary):
    job = parse_document(document(posting(baseSalary=salary)), URL, "Registry", now=NOW).jobs[0]
    assert job.salary_min is None and job.salary_max is None


def test_estimated_salary_is_not_presented_as_employer_base_salary():
    job = parse_document(
        document(posting(estimatedSalary={"currency": "EUR", "value": 99999})),
        URL,
        "Registry",
        now=NOW,
    ).jobs[0]
    assert job.salary_min is None


def test_large_structured_listing_is_bounded_and_explicitly_incomplete():
    nodes = [
        posting(identifier=str(i), url=f"https://example.org/karriere/{i}") for i in range(2001)
    ]
    parsed = parse_document(document(nodes), URL, "Registry", now=NOW)
    assert len(parsed.jobs) == 2000
    assert not parsed.complete and "structured_record_budget" in parsed.warnings


def test_current_posting_wins_over_an_expired_copy_of_the_same_source_id():
    nodes = [posting(identifier="42"), posting(identifier="42", validThrough="2000-01-01")]
    parsed = parse_document(document(nodes), URL, "Registry", now=NOW)
    assert len(parsed.jobs) == 1 and parsed.expired_count == 1
    assert parsed.expired_source_ids == []


def test_identifier_that_is_an_employer_url_does_not_merge_postings():
    from jobsearch.sources.schemaorg import _identity

    node = {"identifier": {"value": "https://ZMVZ-Nord.softgarden.io/#organization"}}
    assert _identity(node, "https://x.softgarden.io/job/1", "https://x.softgarden.io/job/1") == (
        "https://x.softgarden.io/job/1",
        "https://x.softgarden.io/job/1",
    )
    assert _identity({"identifier": {"value": 64228263}}, "https://a.de/j", "https://a.de/j")[
        0
    ] == ("64228263")


def test_json_ld_with_raw_control_characters_still_parses():
    page = (
        '<script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting",'
        '"title":"Mechaniker (m/w/d)","description":"Aufgaben:\tWartung\nund Pflege",'
        '"hiringOrganization":{"@type":"Organization","name":"Altenberend"},'
        '"jobLocation":{"@type":"Place","address":{"@type":"PostalAddress",'
        '"addressLocality":"Bielefeld","addressCountry":"DE"}}}</script>'
    )
    document = parse_document(page, "https://a.example/job/mechaniker/", "Altenberend")
    assert [job.title for job in document.jobs] == ["Mechaniker (m/w/d)"]


def test_navigation_reuses_one_tree_and_limits_links(monkeypatch):
    from jobsearch.sources import schemaorg

    original = schemaorg.BeautifulSoup
    calls = []

    def parse(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(schemaorg, "LexborHTMLParser", None)
    monkeypatch.setattr(schemaorg, "BeautifulSoup", parse)
    body = b'<a href="/jobs/1">One</a>' * 5002
    parsed, links = schemaorg.parse_page(body, URL, "Registry", links=True)
    assert not parsed.recognized and len(links) == 5001
    assert calls == [1]


def test_legacy_html_and_microdata_keep_original_parser(monkeypatch):
    from jobsearch.sources import schemaorg

    def unexpected(content):
        pytest.fail("Legacy or microdata page reached Lexbor")

    monkeypatch.setattr(schemaorg, "LexborHTMLParser", unexpected)
    legacy = b'<meta charset="windows-1252"><a href="/jobs/b\xfcro">Office</a>'
    assert schemaorg.parse_page(legacy, URL, "R", links=True)[1] == ["/jobs/büro"]
    assert parse_document((FIXTURES / "microdata.html").read_bytes(), URL, "R").recognized


def test_lexbor_matches_original_extraction(monkeypatch):
    from jobsearch.sources import schemaorg

    if schemaorg.LexborHTMLParser is None:
        pytest.skip("Lexbor is installed in the standalone crawler build")
    pages = [
        (FIXTURES / "graph.html").read_bytes(),
        (FIXTURES.parent / "generic/careers.html").read_bytes(),
        b'<meta charset="utf-8"><a href="/jobs?x=1&amp;y=2">Job</a>',
        b'<link rel="canonical" href="/jobs/42">' + document(posting(url=None)),
        b'<script type="application/ld+json">{</script><a href="/jobs">Jobs</a>',
        b'<a href="/jobs/1">One</a>' * 5002,
    ]
    with monkeypatch.context() as fallback:
        fallback.setattr(schemaorg, "LexborHTMLParser", None)
        expected = [schemaorg.parse_page(p, URL, "R", links=True, now=NOW) for p in pages]

    def unexpected(*args):
        pytest.fail("Eligible HTML fell back to BeautifulSoup")

    monkeypatch.setattr(schemaorg, "BeautifulSoup", unexpected)
    assert [schemaorg.parse_page(p, URL, "R", links=True, now=NOW) for p in pages] == expected


@pytest.mark.parametrize(
    ("employer", "expected"),
    [
        ('"Kreisklinik Beispiel gGmbH"', "Kreisklinik Beispiel gGmbH"),
        ('{"@type":"Organization","name":"Beispiel AG"}', "Beispiel AG"),
        ('"https://beispiel.de/#organization"', "beispiel.de"),
        ('"' + "Wir sind ein Klinikum der Maximalversorgung. " * 6 + '"', "beispiel.de"),
        ('{"@type":"Organization","name":"optional","url":"http://unnötig"}', "beispiel.de"),
        ('"Unternehmen Beispiel"', "Unternehmen Beispiel"),
    ],
)
def test_employer_as_plain_text_but_not_a_url_or_a_paragraph(employer, expected):
    page = (
        '<script type="application/ld+json">{"@type":"JobPosting","title":"Pflegefachkraft",'
        f'"description":"Pflege im Team","hiringOrganization":{employer}}}</script>'
    )
    document = parse_document(page, "https://beispiel.de/jobs/1", "beispiel.de")
    assert [job.company_name for job in document.jobs] == [expected]
