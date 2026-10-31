## Purpose

isru_isak is the job database behind jobklick.it. jobklick.it and its users are the
only consumers that count. Before adding a feature, name who needs it now; if the
answer is "a draft standard" or "might be useful", don't build it — ask first.

## Data is the product

- What matters: open jobs, share of dead/closed links, crawl success per source.
  A change that doesn't keep or improve these needs a reason.
- Freshness beats volume: a stale job is worse than a missing one.
- Verify adapter changes against one real board (compare the count with the
  board's own page), not only against recorded tests.

## Sources

- Only structured sources: ATS feeds/APIs, schema.org JobPosting (JSON-LD/microdata).
  No HTML scraping of pages without structured data, no aggregator portals
  (StepStone, Indeed, etc.). Scraped markup breaks constantly (lesson from kiwi-cook).
- robots.txt and terms are checked per source; never bypass a 403/disallow.
  New sources get a row in docs/sources.md with the probe date.

## Don't encode knowledge we can't verify

Extract only what the posting states. Unknown stays unknown; no inferred rules
per region, sector or law (lesson from wann: endless exceptions, no way to check them).

## Simplicity

- One PostgreSQL database and one Compose stack. No new services, queues or
  caches without a measured problem.
- Prefer deleting code to adding code. Don't add a new dependency for something a
  few lines can do.
- Don't hard-code counts (boards, jobs) in docs; reference data/companies.yaml
  or the stats endpoint instead.
