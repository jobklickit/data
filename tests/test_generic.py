import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from jobsearch.sources import generic
from jobsearch.sources.generic import Generic

FIXTURES = Path(__file__).parent / "fixtures"
SEED = "https://example.org/karriere"


class RecordedFetcher:
    def __init__(self, pages, known_sources=None):
        self.pages = pages
        self.known_sources = known_sources or {}
        self.calls = []

    async def get(self, url, headers=None):
        raise AssertionError("Multi-resource crawl must bypass stale individual validators")

    async def get_unconditional(self, url, *, same_origin=False):
        assert same_origin
        self.calls.append(url)
        entry = self.pages[url]
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, httpx.Response):
            return entry
        status, body = entry if isinstance(entry, tuple) else (200, entry)
        return httpx.Response(status, content=body, request=httpx.Request("GET", url))


def job_body(identifier="42", **changes):
    data = {
        "@type": "JobPosting",
        "identifier": identifier,
        "title": "IT Praktikum",
        "description": "Computer einrichten.",
        "url": SEED + "/jobs/" + identifier,
        **changes,
    }
    return ('<script type="application/ld+json">' + json.dumps(data) + "</script>").encode()


def test_career_links_are_bounded_same_origin_and_do_not_spider_detail_pages(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    fetcher = RecordedFetcher(
        {
            SEED: (FIXTURES / "generic/careers.html").read_bytes(),
            SEED + "/jobs/42": job_body() + b'<a href="/karriere/private">Not discovery</a>',
            SEED + "/jobs/99": (404, b"gone"),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert len(result.jobs) == 1 and not result.complete and not result.unchanged
    assert fetcher.calls == [SEED, SEED + "/jobs/42", SEED + "/jobs/99"]
    assert result.closed_source_ids == []  # Never close arbitrary unrecognized URLs by inference.


def test_explicit_sitemap_index_follows_submaps_but_only_job_page_urls(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    seed = "https://example.org/sitemap.xml"
    fetcher = RecordedFetcher(
        {
            seed: (FIXTURES / "generic/sitemap.xml").read_bytes(),
            SEED + "/jobs.xml": (FIXTURES / "generic/jobs.xml").read_bytes(),
            "https://example.org/products.xml": b"<urlset><url><loc>https://example.org/products/1</loc></url></urlset>",
            SEED + "/jobs/42": job_body(),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, seed, "Example"))
    assert len(result.jobs) == 1 and not result.complete
    assert len(fetcher.calls) == 4


def test_page_and_depth_budgets_cannot_claim_a_complete_board(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=1, generic_max_depth=2)
    )
    fetcher = RecordedFetcher({SEED: (FIXTURES / "generic/careers.html").read_bytes()})
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert fetcher.calls == [SEED] and not result.complete
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=0)
    )
    fetcher.calls.clear()
    assert not asyncio.run(Generic().crawl(fetcher, SEED, "Example")).complete
    assert fetcher.calls == [SEED]


def test_per_resource_304_and_empty_shell_never_mean_unchanged_complete_board():
    for body in [(304, b""), b'<div id="app"></div>']:
        result = asyncio.run(Generic().crawl(RecordedFetcher({SEED: body}), SEED, "Example"))
        assert not result.complete and not result.unchanged and not result.jobs


def test_existing_source_404_410_and_explicit_expiry_close_only_matching_memberships():
    gone, expired = SEED + "/jobs/gone", SEED + "/jobs/expired"
    fetcher = RecordedFetcher(
        {
            SEED: b"<h1>Karriere</h1>",
            gone: (410, b"gone"),
            expired: job_body("expired", validThrough="2000-01-01"),
        },
        known_sources={gone: "prior-gone-id", expired: "expired"},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert result.closed_source_ids == ["expired", "prior-gone-id"]
    assert result.closed_urls == sorted([expired, gone])
    assert not result.complete


def test_transient_failure_or_unrecognized_html_does_not_close_existing_jobs():
    transient, shell = SEED + "/jobs/transient", SEED + "/jobs/shell"
    fetcher = RecordedFetcher(
        {SEED: b"<h1>Karriere</h1>", transient: (503, b"later"), shell: b'<div id="app"></div>'},
        known_sources={transient: "one", shell: "two", "https://other.example.org/jobs/1": "other"},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert result.closed_source_ids == [] and not result.complete
    assert "https://other.example.org/jobs/1" not in fetcher.calls


def test_known_memberships_cannot_starve_new_job_discovery(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=3, generic_max_depth=2)
    )
    old = {SEED + f"/jobs/old-{i}": f"old-{i}" for i in range(10)}
    listing = b"".join(f'<a href="{url}">Existing job</a>'.encode() for url in old)
    pages = {
        SEED: listing + b'<a href="/karriere/jobs/new">New job</a>',
        SEED + "/jobs/new": job_body("new"),
    }
    pages.update({url: job_body(identifier) for url, identifier in old.items()})
    fetcher = RecordedFetcher(pages, known_sources=old)
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert [job.source_job_id for job in result.jobs] == ["new", "old-0"]
    assert len(fetcher.calls) == 3 and not result.complete
    assert "discovery_page_budget" in result.warnings


def test_large_anchor_lists_have_a_separate_bounded_frontier(monkeypatch):
    monkeypatch.setattr(
        generic,
        "settings",
        lambda: SimpleNamespace(generic_max_pages=2, generic_max_depth=2, generic_max_job_pages=3),
    )
    body = b"".join(f'<a href="/karriere/jobs/{i}">{i}</a>'.encode() for i in range(5001))
    ads = {f"{SEED}/jobs/{i}": job_body(str(i)) for i in range(5001)}
    fetcher = RecordedFetcher({SEED: body} | ads)
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert len(fetcher.calls) == 1 + 3 and not result.complete
    assert {"discovery_link_budget", "job_page_budget"} <= set(result.warnings)


def test_a_career_page_linking_to_many_jobs_gives_them_the_job_budget(monkeypatch):
    # jobs.fielmann.com: 1,571 jobs linked, none in a sitemap, 30 read (Dec 2026).
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=5, generic_max_depth=2)
    )
    host = "https://example.org"
    seed, folder = host + "/de/stellenangebote", host + "/de/stellenangebote/detail/"
    menu = {f"{host}/de/karriere/info-{n}": b"<p>Info</p>" for n in range(30)}
    ads = {f"{folder}{n}-optiker": job_body(str(n), url=f"{folder}{n}-optiker") for n in range(60)}
    links = "".join(f'<a href="{url}">x</a>' for url in [*menu, *ads])
    fetcher = RecordedFetcher({seed: links.encode()} | menu | ads)
    result = asyncio.run(Generic().crawl(fetcher, seed, "Example"))
    assert len(result.jobs) == 60
    # The menu keeps to the small budget; the page the crawl starts from counts too.
    assert len(menu.keys() & set(fetcher.calls)) == 4


def test_opaque_child_sitemap_names_are_followed_without_broad_html_crawling(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=4, generic_max_depth=2)
    )
    seed = "https://example.org/sitemap.xml"
    child = "https://example.org/sitemap-1.xml"
    fetcher = RecordedFetcher(
        {
            seed: f"<sitemapindex><sitemap><loc>{child}</loc></sitemap></sitemapindex>".encode(),
            child: (FIXTURES / "generic/jobs.xml").read_bytes(),
            SEED + "/jobs/42": job_body(),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, seed, "Example"))
    assert len(result.jobs) == 1 and fetcher.calls == [seed, child, SEED + "/jobs/42"]


def test_redirected_fallback_posting_keeps_known_id_even_when_new_url_was_discovered_first():
    old, new = SEED + "/jobs/old", SEED + "/jobs/current"
    body = job_body(identifier="", url=new)
    redirect = httpx.Response(200, content=body, request=httpx.Request("GET", new))
    fetcher = RecordedFetcher(
        {SEED: f'<a href="{new}">Current job</a>'.encode(), new: body, old: redirect},
        known_sources={old: old},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert fetcher.calls == [SEED, new, old]
    assert [(job.source_job_id, job.canonical_url) for job in result.jobs] == [(old, new)]
    assert result.closed_source_ids == []


def test_verified_expired_redirect_closes_the_known_source_identity():
    old, new = SEED + "/jobs/old", SEED + "/jobs/current"
    response = httpx.Response(
        200,
        content=job_body(identifier="", url=new, validThrough="2000-01-01"),
        request=httpx.Request("GET", new),
    )
    fetcher = RecordedFetcher({old: response}, known_sources={old: "original-id"})
    result = asyncio.run(Generic().crawl(fetcher, old, "Example"))
    assert result.jobs == [] and not result.complete
    assert set(result.closed_source_ids) == {new, "original-id"}
    assert result.closed_urls == [old]


def test_expired_record_plus_invalid_record_does_not_close_entire_known_generic_page():
    body = job_body("expired", validThrough="2000-01-01") + (
        b'<script type="application/ld+json">'
        b'{"@type":"JobPosting","title":"Missing fields"}</script>'
    )
    result = asyncio.run(
        Generic().crawl(
            RecordedFetcher({SEED: body}, known_sources={SEED: "known"}), SEED, "Example"
        )
    )
    assert result.closed_source_ids == ["expired"]
    assert result.closed_urls == []


def test_json_index_links_are_detail_candidates():
    from jobsearch.sources.generic import _links

    index = (
        b'{"filter": {"city": ["Stuttgart"]}, "results": ['
        b'{"title": "Koch", "city": "Stuttgart",'
        b' "detaillink": "https://www.example.de/de/stellenangebot/1/"},'
        b'{"title": "Fremd", "detaillink": "https://other.example/de/stellenangebot/2/"},'
        b'{"title": "Shop", "detaillink": "https://www.example.de/de/damen/"},'
        b'{"fieldofwork": "Ausbildung / Studium", "detaillink": "/de/stellenangebot/3/"}]}'
    )
    seed = "https://www.example.de/de/joboffers.json"
    assert _links(index, seed, seed) == (
        [
            "https://www.example.de/de/stellenangebot/1/",
            "https://www.example.de/de/stellenangebot/3/",
        ],
        False,
    )


def test_bare_origin_starts_from_robots_sitemaps_and_survives_a_broken_home_page(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    root = "https://example.org/"
    sitemap = "https://example.org/jobs-sitemap.xml"

    class RobotsFetcher(RecordedFetcher):
        async def sitemaps(self, url):
            return ["https://elsewhere.org/sitemap.xml", sitemap]

    fetcher = RobotsFetcher(
        {
            sitemap: f"<urlset><url><loc>{SEED}/jobs/42</loc></url></urlset>".encode(),
            SEED + "/jobs/42": job_body(),
            root: (500, b"down"),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, root, "Example"))
    assert len(result.jobs) == 1
    # A posting its job sitemap lists comes before the (broken) home page.
    assert fetcher.calls == [sitemap, SEED + "/jobs/42", root]


def test_missing_guessed_sitemap_is_not_reported_as_unavailable():
    import asyncio

    import httpx

    from jobsearch.sources.generic import Generic

    class Portal:
        known_sources = {}

        async def sitemaps(self, url):
            return []

        async def get(self, url, headers=None):
            request = httpx.Request("GET", url)
            if url.endswith("/sitemap.xml"):
                raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(404))
            return httpx.Response(200, text="<html><body>Karriere</body></html>", request=request)

    result = asyncio.run(Generic().crawl(Portal(), "https://portal.example.de/", "x"))
    assert "resource_unavailable" not in result.warnings


def test_rexx_detail_pages_count_as_job_links():
    from jobsearch.sources.generic import _candidate

    seed = "https://ihk-rheinhessen-portal.rexx-systems.com/stellenangebote.html"
    detail = (
        "https://ihk-rheinhessen-portal.rexx-systems.com/Teamleiterin-Ausbildung-mwd-de-j76.html"
    )
    assert _candidate(detail, seed, seed) == detail
    assert _candidate("/impressum.html", seed, seed) is None


def test_job_post_type_sitemaps_are_visited_before_other_children():
    index = b"""<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <sitemap><loc>https://k.example/post-sitemap.xml</loc></sitemap>
    <sitemap><loc>https://k.example/page-sitemap.xml</loc></sitemap>
    <sitemap><loc>https://k.example/stellenanzeigen-sitemap.xml</loc></sitemap>
    </sitemapindex>"""
    links, _ = generic._links(index, "https://k.example/sitemap_index.xml", "https://k.example/")
    assert links[0] == "https://k.example/stellenanzeigen-sitemap.xml"


KITA = "https://kitafrankfurt.de"
POSTING = KITA + "/stellenanzeigen/paedagogische-fachkraft-nied-32-std-12508/"


def kita_site(listed, extra=None):
    urls = "".join(f"<url><loc>{url}</loc></url>" for url in listed)
    pages = {
        KITA + "/sitemap_index.xml": f"""<sitemapindex>
        <sitemap><loc>{KITA}/page-sitemap.xml</loc></sitemap>
        <sitemap><loc>{KITA}/stellenanzeigen-sitemap.xml</loc></sitemap></sitemapindex>""".encode(),
        KITA + "/stellenanzeigen-sitemap.xml": f"<urlset>{urls}</urlset>".encode(),
        KITA + "/page-sitemap.xml": b"<urlset></urlset>",
        KITA + "/stellenanzeigen/": (FIXTURES / "generic/text-archive.html").read_bytes(),
        KITA + "/stellenanzeigen/kategorie/": (FIXTURES / "generic/text-archive.html").read_bytes(),
        POSTING: (FIXTURES / "generic/text-posting.html").read_bytes(),
        KITA + "/stellenanzeigen/strukturiert/": job_body(),
    }
    pages.update(extra or {})
    return pages


def test_job_sitemap_page_without_jobposting_is_read_as_text(monkeypatch):
    from jobsearch import local_model

    monkeypatch.setattr(local_model, "posting_fields", lambda text: {})
    listed = [
        KITA + "/stellenanzeigen/",
        KITA + "/stellenanzeigen/kategorie/",
        POSTING,
        KITA + "/stellenanzeigen/strukturiert/",
    ]
    fetcher = RecordedFetcher(kita_site(listed))
    result = asyncio.run(Generic().crawl(fetcher, KITA + "/sitemap_index.xml", "kitafrankfurt"))
    jobs = {job.source_job_id: job for job in result.jobs}
    # Archive root and CollectionPage are skipped; the JobPosting page is parsed as before.
    assert sorted(jobs) == ["42", POSTING]
    assert jobs["42"].title == "IT Praktikum"
    job = jobs[POSTING]
    assert job.title == "Pädagogische Fachkraft (w/m/d)"
    assert job.company_name == "KITA Frankfurt" and job.canonical_url == POSTING
    # Neither the Organization address, the stripped footer nor a phone number is a place.
    assert job.locations == []
    assert "Pädagogische Fachkraft (w/m/d) für unser Kinderzentrum" in job.description
    assert "Stellenanzeigen" not in job.description  # nav stripped
    assert {"text_extracted", "text_extraction_skipped"} <= set(result.warnings)
    assert not result.complete


def test_text_posting_takes_a_stated_postcode_or_the_local_model_fields(monkeypatch):
    from jobsearch import local_model
    from jobsearch.sources.base import Location

    page = (
        b"<title>PTA (m/w/d) - Drachen Apotheke in Murnau</title>"
        b'<meta property="og:site_name" content="Drachen Apotheke">'
        b"<main><p>" + b"Wir suchen Verstaerkung. " * 14 + b"</p>"
        b"<p>Drachen Apotheke, Obermarkt 1, 82418 Murnau</p></main>"
    )
    listed = [KITA + "/stellenanzeigen/pta/", KITA + "/stellenanzeigen/pka/"]
    pages = kita_site(listed, {listed[0]: page, listed[1]: page})
    monkeypatch.setattr(local_model, "posting_fields", lambda text: {})
    result = asyncio.run(
        Generic().crawl(RecordedFetcher(pages), KITA + "/sitemap_index.xml", "Board")
    )
    job = result.jobs[0]
    assert job.title == "PTA (m/w/d)" and job.company_name == "Drachen Apotheke"
    assert job.locations == [Location(city="Murnau", postal_code="82418", country="DE")]

    fields = {"location": "Murnau, Deutschland", "employment": "Vollzeit"}
    monkeypatch.setattr(local_model, "posting_fields", lambda text: fields)
    result = asyncio.run(
        Generic().crawl(RecordedFetcher(pages), KITA + "/sitemap_index.xml", "Board")
    )
    assert result.jobs[0].locations == [Location(city="Murnau, Deutschland")]
    assert result.jobs[0].employment_hint == "Vollzeit"


def test_fully_read_job_sitemap_closes_unlisted_known_postings_under_its_path(monkeypatch):
    from jobsearch import local_model

    monkeypatch.setattr(local_model, "posting_fields", lambda text: {})
    old, elsewhere = KITA + "/stellenanzeigen/besetzt/", KITA + "/karriere/jobs/7"
    extra = {old: b"<p>Diese Stelle ist besetzt.</p>", elsewhere: b"<p>Karriere</p>"}
    known = {old: "old-id", elsewhere: "other-id", POSTING: POSTING}
    pages = kita_site([POSTING, KITA + "/stellenanzeigen/strukturiert/"], extra)
    result = asyncio.run(
        Generic().crawl(
            RecordedFetcher(pages, known_sources=known), KITA + "/sitemap_index.xml", "Board"
        )
    )
    assert result.closed_urls == [old] and result.closed_source_ids == ["old-id"]
    assert POSTING in {job.source_job_id for job in result.jobs} and not result.complete

    # The listing counts, not whether the budget reached every page it names.
    def crawl(site, **limits):
        monkeypatch.setattr(
            generic, "settings", lambda: SimpleNamespace(generic_max_depth=2, **limits)
        )
        fetcher = RecordedFetcher(site, known_sources=known)
        return asyncio.run(Generic().crawl(fetcher, KITA + "/sitemap_index.xml", "Board"))

    assert crawl(pages, generic_max_pages=3, generic_max_job_pages=1).closed_urls == [old]
    # A sitemap that failed or was not reached may be the one that lists it.
    failed = pages | {KITA + "/page-sitemap.xml": (500, b"")}
    assert crawl(failed, generic_max_pages=9, generic_max_job_pages=9).closed_urls == []
    assert crawl(pages, generic_max_pages=2, generic_max_job_pages=9).closed_urls == []


def big_site(count, menu=("/karriere", "/unternehmen")):
    """karriere.rewe.de: thousands of postings and a few menu pages in one plain sitemap."""
    host = "https://karriere.markt.de"
    postings = [f"{host}/jobs/markt/{number}/verkaeufer.html" for number in range(count)]
    urls = "".join(f"<url><loc>{url}</loc></url>" for url in [host + m for m in menu] + postings)
    pages = {url: job_body(url, url=url) for url in postings}
    pages |= {host + path: b"<p>Karriere</p>" for path in menu}
    return (
        host + "/sitemap.xml",
        postings,
        pages | {host + "/sitemap.xml": f"<urlset>{urls}</urlset>".encode()},
    )


def test_postings_beside_menu_pages_get_the_job_budget_new_ones_first(monkeypatch):
    limits = SimpleNamespace(generic_max_pages=3, generic_max_depth=2, generic_max_job_pages=30)
    monkeypatch.setattr(generic, "settings", lambda: limits)
    seed, postings, pages = big_site(40)
    fetcher = RecordedFetcher(pages)
    first = asyncio.run(Generic().crawl(fetcher, seed, "Markt"))
    assert len(first.jobs) == 30 and "job_page_budget" in first.warnings
    # The next crawl reads the ten it has not seen, then the ones seen longest ago.
    known = {job.canonical_url: job.source_job_id for job in first.jobs}
    fetcher = RecordedFetcher(pages, known_sources=known)
    second = asyncio.run(Generic().crawl(fetcher, seed, "Markt"))
    read = [url for url in fetcher.calls if url in postings]
    assert set(postings) - set(known) <= set(read)
    assert list(known)[0] in read
    assert {job.canonical_url for job in first.jobs + second.jobs} == set(postings)
    assert second.closed_urls == []  # a plain sitemap never closes by omission


def test_a_long_sitemap_without_postings_is_given_up_early(monkeypatch):
    seed, postings, pages = big_site(200)
    pages |= dict.fromkeys(postings, b"<p>Jobs in Ihrer Stadt</p>")
    fetcher = RecordedFetcher(pages)
    result = asyncio.run(Generic().crawl(fetcher, seed, "Markt"))
    assert "job_pages_barren" in result.warnings and not result.jobs
    assert sum(url in postings for url in fetcher.calls) <= generic.MAX_BARREN_PAGES


def test_overview_pages_are_no_postings():
    from jobsearch.sources.pagetext import listing_page

    # Titles from production's top results (Nov 2026).
    for title, url in [
        ("Lehrberufe - Karriere", "https://karriere.caverion.at/ausbildung/lehrberufe/"),
        ("Unsere Ausbildungsberufe", KITA + "/ausbildung/"),
        ("Stellen bei compassio", "https://karriere.compassio.de/stellen/"),
        ("Aktuelle Stellenangebote", "https://karriere.tegeler-gruppe.de/stellenangebote/"),
        ("Stellenangebote Pflege- & Funktionsdienst", "https://karriere.skbs.de/jobs/pflege"),
        ("Softwareentwickler Jobs", "https://jobs.rnz.de/stellenangebote/softwareentwickler-in"),
        ("Pflege-Jobs für Pflegefachkräfte in Harz Jobbörse", "https://jobs.example.de/a/b"),
        ("TOP 5 JOBS Buchhaltung", "https://karriere.otti.at/top-5-jobs-buchhaltung/"),
        ("Offene Stellen", "https://karriere.ehrmann.de/jobs/offene-stellen/"),
        ("Freie Stellen – Stadt Schaffhausen", "https://jobs.stadt-schaffhausen.ch/freie-stellen/"),
        ("unbefristet", "https://pfinztal.de/job-dauer/unbefristet/"),
        ("Projekt Petra", "https://karriere.projekt-petra.de/job-kategorie/erzieher"),
    ]:
        assert listing_page(title, url), title
    for title, url in [
        ("Buchhalter Teilzeit (m/w/d) Job in Düsseldorf Stellenangebot", KITA + "/job/1"),
        ("Jobs im Lager (w|m|d)", KITA + "/job/2"),
        ("Erzieherinnen bzw. Erzieher (w, m, d) mit staatlicher Anerkennung", KITA + "/job/3"),
        ("Stellvertretende Kitaleitung", KITA + "/stellen/kitaleitung"),
        ("Lehrberuf Elektrotechnik", KITA + "/lehrberufe/elektrotechnik/"),
        ("Hausmeister", KITA + "/karriere/hausmeister"),
        ("Minijob im Service", KITA + "/jobs/minijob"),
        ("Steuerassistenz – Mühlviertler Alm Jobs", KITA + "/jobs/steuerfachassistenz/"),
        ("Bürokauffrau*mann – Mühlviertler Alm Jobs", KITA + "/jobs/buerokauffraumann/"),
    ]:
        assert not listing_page(title, url), title


def test_text_title_prefix_and_postcode_rules():
    from jobsearch.sources.pagetext import _title, postcode_places

    assert (
        _title("Hausmeister (m/w/d) - Hönninger – Bauunternehmung", ["Hönninger – Bauunternehmung"])
        == "Hausmeister (m/w/d)"
    )
    assert _title("Koch - Service | Gasthof", ["Anderer Name"]) == "Koch - Service | Gasthof"
    assert postcode_places("Tel. 069 212 48793 Streik-Hotline") == []
    assert postcode_places("in 60311 Frankfurt am Main arbeiten")[0].city == "Frankfurt am Main"
    # A house number on the line above is not a phone number (karriere.autoruppert.de).
    assert postcode_places("Ort:\nLandwehr 1\n36100 Petersberg")[0].city == "Petersberg"
    assert generic._prefix([KITA + "/job/a/", KITA + "/job/b"]) == "/job/"
    assert generic._prefix([KITA + "/job/a/"]) == "/job/" and generic._prefix([KITA + "/a"]) is None


def test_menu_pages_cannot_crowd_out_postings_a_job_sitemap_lists(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=4, generic_max_depth=2)
    )
    root = "https://example.org/"
    index = "https://example.org/sitemap_index.xml"
    jobs_map = "https://example.org/job-sitemap.xml"
    postings = [f"{SEED}/jobs/{n}" for n in range(6)]

    class RobotsFetcher(RecordedFetcher):
        async def sitemaps(self, url):
            return [index]

        async def get_unconditional(self, url, *, same_origin=False):
            self.pages.setdefault(url, (404, b""))  # Menu pages: content doesn't matter.
            return await super().get_unconditional(url, same_origin=same_origin)

    menu = "".join(f'<a href="/karriere/info-{n}/">Info</a>' for n in range(60))
    pages = {
        index: f"<sitemapindex><sitemap><loc>{jobs_map}</loc></sitemap></sitemapindex>".encode(),
        root: f"<html><body>{menu}</body></html>".encode(),
        jobs_map: (
            "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in postings) + "</urlset>"
        ).encode(),
        **{u: job_body(str(n)) for n, u in enumerate(postings)},
    }
    fetcher = RobotsFetcher(pages)
    asyncio.run(Generic().crawl(fetcher, root, "Example"))
    assert set(postings) <= set(fetcher.calls)  # All six, although discovery allows only four.


def test_a_sitemap_of_job_urls_only_gets_the_job_budget_but_no_text_extraction(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=2, generic_max_depth=2)
    )
    sitemap = "https://example.org/sitemap.xml.gz"  # BITE: not named like a job sitemap.
    postings = [f"https://example.org/jobposting/{n}" for n in range(5)]
    plain = "https://example.org/jobposting/plain"
    pages = {
        sitemap: (
            "<urlset>"
            + "".join(f"<url><loc>{u}</loc></url>" for u in [*postings, plain])
            + "</urlset>"
        ).encode(),
        **{u: job_body(str(n)) for n, u in enumerate(postings)},
        plain: b"<html><head><title>Koch (m/w/d) - Example</title></head><body><main>"
        + b"Wir suchen einen Koch. " * 40
        + b"</main></body></html>",
    }
    fetcher = RecordedFetcher(pages)
    result = asyncio.run(Generic().crawl(fetcher, sitemap, "Example"))
    assert set(postings) | {plain} <= set(fetcher.calls)  # Beyond the 2-page discovery budget.
    assert len(result.jobs) == 5 and "text_extracted" not in result.warnings


def test_a_job_hosts_plain_sitemap_is_read_as_text_without_its_start_page(monkeypatch):
    """MHM HR (jobs.caritas-hamm.de): no JobPosting, a plain sitemap.xml of the job pages
    plus the start page. On a job host that counts as a job sitemap; elsewhere it doesn't."""
    from jobsearch import local_model

    monkeypatch.setattr(local_model, "posting_fields", lambda text: {})
    host = "https://jobs.caritas.example"
    postings = [f"{host}/84{n}-erzieher-m-w-d/de/job.html" for n in range(2)]
    gone = f"{host}/700-kuechenhilfe-m-w-d/job.html"
    page = (
        b"<html><head><title>Erzieher (m/w/d) | Bewerbungsportal</title>"
        b'<meta property="og:site_name" content="Bewerbungsportal"></head><body>'
        b'<main><div id="CookieBanner">Wir setzen Cookies ein.</div>'
        + b"Wir suchen eine engagierte Fachkraft fuer unsere Kita. " * 10
        + b"</main></body></html>"
    )
    sitemap = (
        "<urlset>"
        + "".join(f"<url><loc>{u}</loc></url>" for u in [f"{host}/index", *postings])
        + "</urlset>"
    ).encode()
    pages = {
        f"{host}/sitemap.xml": sitemap,
        **dict.fromkeys(postings, page),
        gone: b"<p>Diese Stelle ist besetzt.</p>",
    }
    result = asyncio.run(
        Generic().crawl(
            RecordedFetcher(pages, known_sources={gone: "gone-id"}),
            f"{host}/sitemap.xml",
            "Caritasverband",
        )
    )
    assert sorted(job.source_job_id for job in result.jobs) == postings  # not /index
    job = result.jobs[0]
    assert (job.title, job.company_name) == ("Erzieher (m/w/d)", "Caritasverband")
    assert "Cookies" not in job.description
    assert result.closed_source_ids == ["gone-id"]  # the whole host is the job listing

    # Still listed, stored earlier as a posting, but an overview page: it closes.
    overview = f"{host}/stellenangebote/pflege"
    listing = page.replace(b"Erzieher (m/w/d) | Bewerbungsportal", b"Pflege Jobs | Portal")
    result = asyncio.run(
        Generic().crawl(
            RecordedFetcher(
                {
                    **pages,
                    f"{host}/sitemap.xml": sitemap.replace(
                        b"</urlset>", f"<url><loc>{overview}</loc></url></urlset>".encode()
                    ),
                    overview: listing,
                },
                known_sources={overview: "overview-id"},
            ),
            f"{host}/sitemap.xml",
            "Caritasverband",
        )
    )
    assert sorted(job.source_job_id for job in result.jobs) == postings
    assert "overview-id" in result.closed_source_ids

    # A job host's sitemap that also lists other pages (WordPress page sitemap: imprint,
    # "Job-Alarm" form; karriere.asbauer.de) is no job listing: nothing is read as text.
    mixed = sitemap.replace(
        b"</urlset>",
        f"<url><loc>{host}/impressum/</loc></url><url><loc>{host}/job-alarm/</loc></url></urlset>".encode(),
    )
    result = asyncio.run(
        Generic().crawl(
            RecordedFetcher({**pages, f"{host}/sitemap.xml": mixed, f"{host}/job-alarm/": page}),
            f"{host}/sitemap.xml",
            "Caritasverband",
        )
    )
    assert result.jobs == [] and "text_extracted" not in result.warnings

    # The same sitemap on an ordinary host stays exploration: no text postings.
    other = {u.replace(host, "https://www.caritas.example"): v for u, v in pages.items()}
    result = asyncio.run(
        Generic().crawl(RecordedFetcher(other), "https://www.caritas.example/sitemap.xml", "C")
    )
    assert result.jobs == []


def test_a_sitemap_of_advertised_employers_marks_a_job_market():
    """Newspaper job markets (jobs.rnz.de, jobs.rnf.de) list the employers they advertise for;
    an employer's own career site never does."""
    host = "https://jobs.zeitung.example"
    index = f"{host}/sitemap.xml"
    for child, flagged in [
        ("CompaniesProfilesSiteMap.xml", True),
        ("sitemap-advertiser.xml", True),
        ("company-sitemap.xml", False),  # "about the company" pages
    ]:
        pages = {
            index: (
                f"<sitemapindex><sitemap><loc>{host}/{child}</loc></sitemap></sitemapindex>"
            ).encode(),
            f"{host}/{child}": b"<urlset></urlset>",
        }
        result = asyncio.run(Generic().crawl(RecordedFetcher(pages), index, "Zeitung"))
        assert (generic.EMPLOYER_INDEX_WARNING in result.warnings) is flagged, child


def test_a_known_posting_that_moved_to_another_origin_for_good_is_closed(monkeypatch):
    """karriere.blutspende.de/offer-redirect/?offerApiId=… answers 301 to the vendor's host:
    the stored posting can never be read here again. A temporary redirect closes nothing."""
    from jobsearch.sources.http import CrawlDenied, MovedAway

    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    moved, away = SEED + "/jobs/old-link", SEED + "/jobs/maintenance"
    fetcher = RecordedFetcher(
        {
            SEED: b'<a href="/karriere/jobs/42">Job</a>',
            SEED + "/jobs/42": job_body(),
            moved: MovedAway("Redirect leaves the configured source origin"),
            away: CrawlDenied("Redirect leaves the configured source origin"),
        },
        known_sources={moved: "moved-id", away: "away-id"},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert [job.source_job_id for job in result.jobs] == ["42"]
    assert result.closed_source_ids == ["moved-id"] and result.closed_urls == [moved]


def test_an_offer_path_is_a_job_page_only_on_a_job_host():
    """JobShop: karriere.bsdwest.de/offer/<title>/<id>, 56 postings in its sitemap."""
    host = "https://karriere.example.org"
    assert generic._candidate(host + "/offer/fahrer-m-w-d/0f6c", host + "/sitemap.xml", host + "/")
    assert not generic._candidate(host + "/transfusionsmedizin", host + "/sitemap.xml", host + "/")
    shop = "https://www.example.org"
    assert not generic._candidate(shop + "/offer/sofa/0f6c", shop + "/sitemap.xml", shop + "/")


def test_job_pages_behind_an_allowed_start_page_say_when_robots_or_a_platform_stops_them(
    monkeypatch,
):
    """awo-ulm.de/karriere is allowed and /karriere/jobangebote is not (crawl of 30 Nov 2026):
    the board ends partial, and only the warning says that asking could change it. A page
    the platform's earlier 403 keeps us from requesting ends the board instead."""
    import pytest

    from jobsearch.sources.http import Forbidden, PlatformBlocked, RobotsDisallowed

    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    start = b'<a href="/karriere/jobs/42">Job</a><a href="/karriere/jobs/43">Job</a>'
    pages = {SEED: start, SEED + "/jobs/42": job_body()}
    denied = {**pages, SEED + "/jobs/43": RobotsDisallowed("robots.txt disallows it")}
    result = asyncio.run(Generic().crawl(RecordedFetcher(denied), SEED, "Example"))
    assert len(result.jobs) == 1 and "robots_disallowed" in result.warnings
    for refusal in (PlatformBlocked("answered 403 earlier"), Forbidden("Bot check")):
        blocked = {**pages, SEED + "/jobs/43": refusal}
        with pytest.raises(type(refusal)):
            asyncio.run(Generic().crawl(RecordedFetcher(blocked), SEED, "Example"))


def test_light_discovery_caps_navigation_but_preserves_known_postings(monkeypatch):
    monkeypatch.setattr(generic, "settings", lambda: SimpleNamespace(generic_max_pages=50))
    pages = {SEED: "".join(f'<a href="{SEED}/{n}">Jobs</a>' for n in range(12)).encode()}
    pages.update({f"{SEED}/{n}": b"<html>Overview</html>" for n in range(12)})
    fetcher = RecordedFetcher(pages)
    fetcher.light_discovery = True
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert len(fetcher.calls) == 8
    assert "discovery_page_budget" in result.warnings
    assert "structured_data_invalid" not in result.warnings
    fetcher = RecordedFetcher(pages, {f"{SEED}/11": "known"})
    fetcher.light_discovery = True
    asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert len(fetcher.calls) == 13


def test_broken_job_markup_is_distinct_from_an_ordinary_empty_page():
    fetcher = RecordedFetcher({SEED: b'<script type="application/ld+json">{bad</script>'})
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert "structured_data_invalid" in result.warnings


def test_excess_advertised_sitemaps_prevent_extended_backoff():
    seed = "https://example.org/"
    maps = [f"{seed}map{n}.xml" for n in range(6)]

    class ManyMaps(RecordedFetcher):
        async def sitemaps(self, url):
            return maps

    fetcher = ManyMaps({seed: b"Empty", **dict.fromkeys(maps, b"<urlset/>")})
    result = asyncio.run(Generic().crawl(fetcher, seed, "Example"))
    assert fetcher.calls == maps[:5] + [seed]
    assert "discovery_sitemap_budget" in result.warnings


def test_classification_depends_on_content_not_overview_slugs():
    from jobsearch.sources.pagetext import classify_page

    for url in [
        "https://karriere.caverion.at/ausbildung/lehrberufe/",
        "https://persowerk.com/cs/blog/test-job/bewerben-uebersicht-cz/",
        "https://karriere.heldele.de/ausbildung-studium/ausbildung",
        "https://example.org/jobs/123",
    ]:
        body = "<p>" + "Elektrotechnik " * 30 + "</p>"
        overview = "<title>Ausbildung</title><h2>Koch (m/w/d)</h2><h2>PTA (m/w/d)</h2>" + body
        assert classify_page(overview.encode(), url, "Test").kind == "overview"
        related = '<a href="/job/1">Koch (m/w/d)</a><a href="/job/2">PTA (m/w/d)</a>'
        vacancy = (
            "<title>Karriere als Elektriker</title><h1>Karriere als Elektriker</h1>"
            "<h2>Ihre Aufgaben</h2>" + body + "<h2>Ihr Profil</h2>" + body + related
        )
        assert classify_page(vacancy.encode(), url, "Test").kind == "vacancy"
        assert (
            classify_page(("<title>Ausbildung</title>" + body).encode(), url, "Test").kind
            == "uncertain"
        )


def test_overview_follows_scoped_links_and_uncertainty_keeps_existing_jobs():
    sitemap = KITA + "/job-sitemap.xml"
    index = KITA + "/ausbildung-studium/ausbildung"
    weak = KITA + "/jobs/weak"
    short = KITA + "/jobs/short"
    placeholder = KITA + "/cs/blog/test-job/bewerben-uebersicht-cz/"
    detail = KITA + "/jobs/1"
    urls = [index, weak, short, placeholder]
    pages = {
        sitemap: (
            "<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"
        ).encode(),
        index: b'<title>Ausbildung</title><a href="/jobs/1">PTA (m/w/d)</a>'
        b'<a href="https://elsewhere.org/job/2">Koch (m/w/d)</a>',
        weak: b"<title>Info</title>" + b"Unser Team " * 40,
        short: b"<title>Ingenieur (m/w/d)</title>Loading...",
        placeholder: job_body("test", title="Test Job", url=placeholder),
        detail: job_body("real", url=detail),
    }
    known = {index: "old", weak: "weak", short: "short", placeholder: "test"}
    result = asyncio.run(Generic().crawl(RecordedFetcher(pages, known), sitemap, "Firma"))
    assert [job.canonical_url for job in result.jobs] == [detail]
    assert result.closed_source_ids == ["old", "test"]
    assert {"text_uncertain_weak_evidence", "text_uncertain_insufficient_text"} <= set(
        result.warnings
    )
    pages[placeholder] = job_body("real", title="Test Engineer", url=placeholder)
    pages[index] = job_body("second", url=detail)
    result = asyncio.run(Generic().crawl(RecordedFetcher(pages), sitemap, "Firma"))
    assert {job.canonical_url for job in result.jobs} == {detail, placeholder}


def test_a_throttling_site_is_left_alone_for_the_rest_of_the_crawl():
    seed, postings, pages = big_site(60)
    pages |= {url: (429, b"") for url in postings[5:]}
    fetcher = RecordedFetcher(pages)
    result = asyncio.run(Generic().crawl(fetcher, seed, "Markt"))
    assert "throttled" in result.warnings and len(result.jobs) == 5
    assert sum(url in postings for url in fetcher.calls) == 6


def linked_ad(title, body="", head=""):
    return (
        f"<head><title>Firma</title>{head}</head><h1>{title}</h1>"
        f"<p>Wir suchen ab sofort. {body}</p>"
        f"<h2>Aufgaben</h2><p>{'Maschinen warten und Kollegen anleiten. ' * 10}</p>"
        "<h2>Profil</h2><p>Abgeschlossene Ausbildung.</p>"
    ).encode()


def test_ads_the_career_page_links_to_are_read_as_text_and_reported_once_unlinked():
    seed = "https://firma.de/karriere"
    ad, gone, filled, start, story = (
        f"{seed}/{name}" for name in ("schlosser", "dreher", "fahrer", "initiativ", "team")
    )
    pages = {
        seed: "".join(f'<a href="{url}">Mehr</a>' for url in (ad, filled, start, story)).encode(),
        ad: linked_ad("Schlosser (m/w/d)", "Einsatzort: 50667 Köln"),
        gone: linked_ad("Dreher (m/w/d)"),  # still answers, but nothing links to it
        filled: linked_ad("Fahrer (m/w/d) – bereits besetzt"),
        start: linked_ad("Initiativbewerbung (m/w/d)"),
        story: linked_ad("Unsere Kolleg*innen"),
    }
    fetcher = RecordedFetcher(pages, {gone: "gone", filled: "filled", ad: "ad"})
    result = asyncio.run(Generic().crawl(fetcher, seed, "Firma"))
    assert [(job.source_job_id, job.title) for job in result.jobs] == [("ad", "Schlosser (m/w/d)")]
    assert result.jobs[0].locations[0].postal_code == "50667"
    assert result.unlinked_source_ids == ["filled", "gone"] and result.closed_source_ids == []
    # A dead link elsewhere changes nothing; a page that fails for now may have linked to it.
    for status, unlinked in ((404, ["gone"]), (503, [])):
        pages[seed] = f'<a href="{ad}">Mehr</a><a href="{seed}/seite-2">2</a>'.encode()
        pages[f"{seed}/seite-2"] = (status, b"")
        result = asyncio.run(Generic().crawl(RecordedFetcher(pages, {gone: "gone"}), seed, "Firma"))
        assert len(result.jobs) == 1 and result.unlinked_source_ids == unlinked
    # A career page that names no ad at all may be broken: nothing is reported.
    pages[seed] = b"Wartung"
    fetcher = RecordedFetcher(pages, {gone: "gone"})
    result = asyncio.run(Generic().crawl(fetcher, seed, "Firma"))
    assert result.jobs == [] and result.unlinked_source_ids == []


def test_the_impressum_gives_the_address_of_a_town_the_ad_names():
    seed, imprint = "https://firma.de/karriere", "https://firma.de/impressum"
    ads = {
        f"{seed}/dreher": linked_ad("Dreher (m/w/d)", "Vollzeit, Wetter (Ruhr) und Schwelm."),
        "https://firma.de/koch-m-w-d/": linked_ad(
            "Koch (m/w/d)", "Für den Raum Wesel. Der Arnsberger Bund."
        ),
    }
    home = "".join(f'<a href="{url}">Mehr</a>' for url in (*ads, "/impressum")).encode()
    pages = ads | {
        seed: home,
        imprint: b"<p>Weg 1<br>58300 Wetter (Ruhr)</p><p>58332 Schwelm</p><p>59759 Arnsberg</p>"
        b"<p>HRB 17128</p><p>Vollzeit</p>",
    }

    def places():
        fetcher = RecordedFetcher(pages)
        jobs = asyncio.run(Generic().crawl(fetcher, seed, "Firma")).jobs
        assert len(jobs) == 2 and fetcher.calls.count(imprint) == 1
        return {job.title[:4]: [place.postal_code for place in job.locations] for job in jobs}

    assert places() == {"Dreh": ["58300", "58332"], "Koch": []}
    pages[imprint] = (503, b"")  # The ads count without it too.
    assert places() == {"Dreh": [], "Koch": []}


def test_a_hostile_impressum_cannot_multiply_the_work_per_ad():
    from jobsearch.sources.pagetext import MAX_AD_SEARCH, imprint_places, named_places

    names = ["Ort" + chr(97 + a) + chr(97 + b) for a in range(26) for b in range(26)]
    places = imprint_places("".join(f"<p>10115 {name}</p>" for name in names).encode())
    assert [place.city for place in places] == names[:50]
    assert named_places("x " * MAX_AD_SEARCH + names[0], places) == []


def test_a_linked_ad_needs_its_own_employer_a_marker_and_a_change_within_a_year():
    from datetime import UTC, datetime

    from jobsearch.sources.pagetext import linked_vacancy, stated_places

    def read(title, url="https://firma.de/karriere/1", head=""):
        now = datetime(2026, 12, 23, tzinfo=UTC)
        return linked_vacancy(linked_ad(title, head=head), url, "Firma", now=now)

    stamp = '<meta property="article:{}_time" content="{}T08:00:00+01:00">'
    old = stamp.format("published", "2022-10-24")
    assert read("Koch (m/w/d)", head=old).reason == "unchanged_for_a_year"
    kept = read("Koch (m/w/d)", head=old + stamp.format("modified", "2026-11-02"))
    assert kept.job.posted_at.year == 2022
    assert read("Koch").reason == "no_marker"
    page = linked_ad("Koch (m/w/d)").replace(b"<title>", b"<title>Koch (m/w/d) in Herford | ")
    job = linked_vacancy(page, "https://firma.de/karriere/1", "Firma").job
    assert (job.title, job.locations[0].city) == ("Koch (m/w/d)", "Herford")
    assert read("Koch (m/w/d)", "https://jobportal.hs-ruhrwest.de/Job/1").reason == "portal_host"

    office = "Kontakt: Südfeldstraße 3\n31832 Springe"
    assert stated_places("Verkäuferin (m/w/d) in Ingolstadt", office)[0].city == "Ingolstadt"
    assert stated_places("Disponent (m/w/d)", "Standort: Gießen\n" + office)[0].city == "Gießen"
    assert stated_places("Techniker*in Verfahrenstechnik in Vollzeit", office)[0].city == "Springe"
    assert stated_places("Techniker (m/w/d)", "die IATF 16949 Erstzertifizierung") == []
