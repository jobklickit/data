from jobsearch.sources.wdc import Site, sites

T = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
HIRING = "<http://schema.org/hiringOrganization>"
NAME = "<http://schema.org/name>"


def page(host, n, org):
    url = f"<https://{host}/jobs/{n}>"
    return [
        f"_:j{host}{n} {T} <http://schema.org/JobPosting> {url}   .",
        f"_:j{host}{n} {HIRING} _:o{host}{n} {url}   .",
        f'_:o{host}{n} {NAME} "{org}" {url}   .',
    ]


def test_sites_count_postings_and_distinct_employers():
    lines = [
        *page("karriere.example.de", 1, "Example GmbH"),
        *page("karriere.example.de", 2, "EXAMPLE GmbH"),
        *page("jobboard.ch", 1, "A AG"),
        *page("jobboard.ch", 2, "B AG"),
        *page("firma.jobs.personio.de", 1, "Firma"),
        *page("example.com", 1, "US Inc"),
        "garbage",
    ]
    assert sites(lines) == [Site("jobboard.ch", 2, 2), Site("karriere.example.de", 2, 1)]
