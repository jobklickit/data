"""Employer career-site discovery from operator-obtained Web Data Commons files.

WDC publishes the schema.org JobPosting quads it extracts from Common Crawl
(https://webdatacommons.org/structureddata/). An operator downloads the class-specific
`part_*.gz` files once per release; this module only reads those local files.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from jobsearch.ingestion.geocode import country_code

# N-Quad and the page (graph) it was extracted from.
QUAD = re.compile(r"^(\S+) <([^>]+)> (.+) <(https?://([a-z0-9.-]+\.[a-z]+)(?::\d+)?/[^>]*)>\s+\.$")
DACH_TLD = (".de", ".at", ".ch")
# A literal ("DE", "Deutschland"@de) without quotes and language tag.
LITERAL = re.compile(r'^"(.*)"(?:@[a-zA-Z-]+)?$')
JOB_TYPE = re.compile(r"<https?://schema\.org/JobPosting>")
# Hosts our dedicated adapters already read through the vendor feed.
ATS_HOSTS = re.compile(r"\.(?:jobs\.personio\.(?:de|com)|career\.softgarden\.de|concludis\.de)$")


@dataclass(frozen=True)
class Site:
    host: str
    postings: int
    employers: int


def sites(lines: Iterable[str]) -> list[Site]:
    """Per host: JobPosting pages and distinct hiringOrganization names.

    One employer's career site names one or a few organizations; a job board or
    staffing portal names many, which is how the caller tells them apart. A host outside
    .de/.at/.ch counts only pages whose own addressCountry is in DACH (jobs.ikea.com).
    """
    pages = defaultdict(set)
    names = defaultdict(set)
    # Blank nodes are scoped to one page, and WDC writes a page's quads together; only
    # that page's state is held, not every place/address name in a multi-GB release.
    # ponytail: an ungrouped file would lose some names or countries, never memory.
    current = host = None
    job, hiring, countries, node_names = False, [], [], {}

    def flush():
        if not job:
            return
        # A Country node stands for its name.
        named = [LITERAL.sub(r"\1", node_names.get(value, value)) for value in countries]
        if host.endswith(DACH_TLD) or any(country_code(value) for value in named):
            pages[host].add(current)
            names[host].update(node_names[node] for node in hiring if node in node_names)
            names[host].update(value for value in hiring if value.startswith('"'))

    for line in lines:
        if not (match := QUAD.match(line)):
            continue
        subject, predicate, value, page, page_host = match.groups()
        if page != current:
            flush()
            current, host = page, page_host
            job, hiring, countries, node_names = False, [], [], {}
        if predicate.endswith("rdf-syntax-ns#type") and JOB_TYPE.match(value):
            job = True
        elif predicate.endswith("/hiringOrganization"):
            hiring.append(value.casefold() if value.startswith('"') else value)
        elif predicate.endswith("/addressCountry"):
            literal = LITERAL.match(value)
            countries.append(literal[1] if literal else value)
        elif predicate.endswith("schema.org/name") and subject.startswith("_:"):
            node_names[subject] = value.casefold()
    flush()
    return sorted(
        (
            Site(site, len(urls), len(names[site]))
            for site, urls in pages.items()
            if not ATS_HOSTS.search(site)
        ),
        key=lambda item: (-item.postings, item.host),
    )
