"""Search quality probe against a running jobdata (default: production's public web search).

Prints per query: hit count, latency, and how many of the top 10 look like listing pages
rather than postings. Stays under the web rate limit (20/min).

    uv run python scripts/probe_search.py [base_url] [query ...]
"""

import json
import re
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

QUERIES = [
    "Pflege",
    "Softwareentwickler",
    "Marketing Manager",
    "Buchhaltung",
    "Erzieherin",
    "Backend-Entwicklung Python",
    "Projektmanagerin Teilzeit",
    "Personalreferentin",
]
# ponytail: heuristic for the report only, not a filter: titles/URLs of overview pages.
LISTING = re.compile(
    r"\bjobs?\b\s*(?:[|&–-]|in\b|$)|stellenangebote|jobbörse|karriere(?:chancen|portal)|"
    r"offene stellen|^stellen bei|/job-(?:kategorie|dauer|art)/|/stellenangebote/[^/]+/?$",
    re.I,
)


def probe(base: str, query: str) -> None:
    started = time.monotonic()
    request = Request(
        f"{base}/web/search?{urlencode({'q': query})}", headers={"User-Agent": "jobklick.it-probe"}
    )
    with urlopen(request, timeout=30) as response:
        data = json.load(response)
    seconds = time.monotonic() - started
    top = data["results"][:10]
    junk = [
        hit for hit in top if LISTING.search(hit["title"]) or LISTING.search(hit["canonical_url"])
    ]
    hits = data["candidate_count"]
    print(f"{query:30} {hits:>6} hits {seconds:5.2f}s  listing-like in top 10: {len(junk)}")
    for hit in junk:
        print(f"    {hit['title'][:60]:60} {hit['canonical_url'][:70]}")


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else "https://data.jobklick.it"
    for query in sys.argv[2:] or QUERIES:
        probe(base.rstrip("/"), query)
        time.sleep(3.5)
