## Purpose

jobdata is the job database behind jobklick.it. jobklick.it and its users are the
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
  No aggregator portals (StepStone, Indeed, etc.).
- First exception (decided Nov 2026, for coverage): a page listed in an employer's job
  post-type sitemap (`job-sitemap.xml`, `stellenanzeigen-sitemap.xml`, …) may be read
  as text when it has no JobPosting. So may a page in the plain sitemap of a dedicated job
  host (`jobs.`/`karriere.`/`bewerbung.`…) that lists nothing but job pages and its start
  page (ATS sites such as MHM HR; widened Nov 2026). The sitemap is the inventory; only generic page
  parts are used (title, Organization name, main text), never site-specific selectors.
  An optional on-device model may add fields, but only values found verbatim in the page.
- Second exception (decided Dec 2026): a job's own page that a page of the employer's site
  links to, read with the same generic parts. The title or main heading must carry "(m/w/d)" or
  the like; open applications, filled jobs, job portals and pages unchanged for a year stay out.
  It closes on a 404, or when nothing links to it in two successful crawls in a row.
  The Impressum only adds the address of a town the ad itself names; it is no workplace by itself.
- Third exception (decided Dec 2026): Factorial career sites (`*.factorialhr.de`, `*.factorial.ch`)
  are read by their markup (`sources/factorial.py`), because one vendor generates the same pages
  for many employers. The sitemap is the inventory. A page that no longer fits is a gap, never a
  closed job. Not a precedent for a single employer's site.
- No HTML scraping beyond that, so sites with all jobs on one page stay out: scraped markup
  breaks constantly (lesson from kiwi-cook).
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
- Don't hard-code counts (boards, jobs) in docs; reference data/sources.yaml
  or the stats endpoint instead.
