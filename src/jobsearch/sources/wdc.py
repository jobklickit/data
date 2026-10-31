"""Employer career-site discovery from operator-obtained Web Data Commons files.

WDC publishes the schema.org JobPosting quads it extracts from Common Crawl
(https://webdatacommons.org/structureddata/). An operator downloads the class-specific
`part_*.gz` files once per release; this module only reads those local files.
"""

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

# N-Quad whose graph (the page it was extracted from) is on a DACH host.
QUAD = re.compile(
    r"^(\S+) <([^>]+)> (.+) <(https?://([a-z0-9.-]+\.(?:de|at|ch))(?::\d+)?/[^>]*)>\s+\.$"
)
JOB_TYPE = re.compile(r"<https?://schema\.org/JobPosting>")
# Hosts our dedicated adapters already read through the vendor feed.
ATS_HOSTS = re.compile(r"\.(?:jobs\.personio\.de|career\.softgarden\.de|concludis\.de)$")


@dataclass(frozen=True)
class Site:
    host: str
    postings: int
    employers: int


def sites(lines: Iterable[str]) -> list[Site]:
    """Per host: JobPosting pages and distinct hiringOrganization names.

    One employer's career site names one or a few organizations; a job board or
    staffing portal names many, which is how the caller tells them apart.
    """
    pages = defaultdict(set)
    names = defaultdict(set)
    # Blank nodes are scoped to one page, and WDC writes a page's quads together; only
    # that page's names are held, not every place/address name in a multi-GB release.
    # ponytail: an ungrouped file would lose some employer names, never memory.
    current, hiring, node_names = None, [], {}

    def resolve():
        for node, host in hiring:
            if node in node_names:
                names[host].add(node_names[node])

    for line in lines:
        if not (match := QUAD.match(line)):
            continue
        subject, predicate, value, page, host = match.groups()
        if page != current:
            resolve()
            current, hiring, node_names = page, [], {}
        if predicate.endswith("rdf-syntax-ns#type") and JOB_TYPE.match(value):
            pages[host].add(page)
        elif predicate.endswith("/hiringOrganization"):
            if value.startswith('"'):
                names[host].add(value.casefold())
            else:
                hiring.append((value, host))
        elif predicate.endswith("schema.org/name") and subject.startswith("_:"):
            node_names[subject] = value.casefold()
    resolve()
    return sorted(
        (
            Site(host, len(urls), len(names[host]))
            for host, urls in pages.items()
            if not ATS_HOSTS.search(host)
        ),
        key=lambda site: (-site.postings, site.host),
    )
