# Data sources and crawling policy

The index links to the original employer or ATS posting. Full cleaned descriptions
are internal search inputs; the website and public API expose snippets and metadata.
The website also shows [employer logos](#employer-logos).
There is no paid placement. The code's license is [PolyForm Noncommercial 1.0.0](../LICENSE.md). Vendor software,
model weights and geographic datasets retain their own terms; public access to a feed
does not establish unrestricted rights to republish its descriptions.

## Implemented job sources

The registry is one generated, versioned file, [`data/sources.yaml`](../data/sources.yaml).
`make sources` (`jobdata extract`) writes it from the raw inputs in `sources/`, and
`jobdata seed` loads it into the database:

| Input in `sources/` | Boards it adds | `discovery_source` |
| --- | --- | --- |
| [`links.txt`](../sources/links.txt) and other `*.txt`: career pages kept by hand (versioned) | the board behind each link | `txt:<file>` |
| `commoncrawl/*.cdx`, `join/*.cdx` (also `.cdx.gz`, `.cdx.zip`) | ATS boards and career hosts | `commoncrawl:<file>`, `join:<date>` |
| `wdc/<release>/part_*.gz` | career hosts with JobPosting data | `wdc:<release>` |
| `moved/<date>.cdx`: where listed sites redirected to, from the crawl logs | ATS boards and career hosts | `moved:<date>` |
| `*.pdf`: directories of companies | the career hosts beside each website | `pdf:<file>` |
| `*.csv`: a database export | boards the database knows and no file gives | as exported |

Everything in `sources/` except `links.txt` is gitignored and is not copied into the image
or to the server. The list only grows: an input is read once (its `discovery_source` then
has rows; text and CSV files every time) and adds the boards not listed yet, so the rows
outlive their raw files. Text files are read first, so a link kept by hand wins over what
discovery makes of the same host. Seeding only adds boards: one a crawl disabled stays
disabled, and its name and type stay what the crawl made of them. Boards and sites to keep
out are listed in [`data/exclusions.txt`](../data/exclusions.txt), see
[below](#aggregators-and-exclusions). The boards first in the list, whose
`discovery_source` is a web address, were checked by hand in October 2026; they are a
starting sample, not complete coverage of German employers or entry-level sectors. A board
may close, move, or return no suitable German positions after verification.

To include existing boards, save a CSV with the columns `name`, `ats_type`,
`board_url` and `discovery_source` as `sources/database.csv`. Run `make sources`
to add missing boards to the registry.

Small endpoint probes were performed on 23–24 October 2026. Every real crawl checks the
current robots policy again; a historical successful probe does not authorize access.

| Source | Interface | Observed behavior and current limits |
| --- | --- | --- |
| Personio | `https://{slug}.jobs.personio.de/xml?language=de`, also `.com` | Public XML returned 200 on both host variants. ETag revalidation returned 304. Candidate hosts that disallowed crawling were excluded. The adapter reads job IDs, text, office locations and available employment hints. |
| Greenhouse | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | Public JSON returned 200 for verified seed tokens; several candidate tokens returned 404 and were excluded. The adapter requires descriptions and checks the reported board count. Talent-pool posts are omitted. |
| Bundesagentur für Arbeit | `/pc/v6/jobs`, then `/pc/v4/jobdetails/{base64(refnr)}` | One v6 search using `X-API-Key: jobboerse-jobsuche` returned 200. Actual fields include `ergebnisliste`, `referenznummer`, `firma` and `stellenlokationen`. V4 details were documentation-verified, not live-verified here. Access remains unresolved and the adapter is disabled by default. |
| Generic JobPosting | Registered career-page or sitemap URL; JSON-LD, then microdata | Bounded same-origin discovery; no JavaScript execution or remote JSON-LD context requests. The [Christophsbad sitemap](https://jobs.christophsbad-klinikgruppe.de/sitemap.xml.gz) and a structured posting were verified. The `.gz` URL returned plain XML in the probe; genuine gzip is also byte-bounded. Generic inventory is always partial. |
| SAP SuccessFactors | Explicit public sitemap or `/job/` URL | A [SAP Werkstudent posting](https://careers.sap.com/job/Walldorf-Working-Student-%28fmd%29-Audit-Support%2C-Product-Onboarding-and-Automation-in-IT-Security-69190/1445663233/) provided server-rendered microdata. The seed covers that individual posting only. Java-style UTC dates and standard public-page location markup are supported; no authenticated API or internal services are used. |
| softgarden | `https://{tenant}.career.softgarden.de/jobs.feed.json`; older `{tenant}.softgarden.io` tenants via `/de/vacancies` | The feed is a schema.org `DataFeed` of complete `JobPosting` items with an ETag; robots allowed all paths in the 27 October 2026 probe. Some tenants redirect to a custom domain, whose robots policy then applies. `.softgarden.io` tenants are first tried at `{tenant}.career.softgarden.de/jobs.feed.json` (often redirected to the employer's own domain); only where that answers 400/404 is their server-rendered vacancy list crawled by the generic adapter, which stays partial. This also keeps request volume down: during a crawl, Cloudflare in front of softgarden.io answered 403 to page-by-page crawling of many tenants, so all `*.softgarden.io` tenants now share one request slot and interval (robots.txt stays per tenant). The block persisted on 1 November 2026: after the first 403, no other `*.softgarden.io` tenant is asked again during that crawl. |
| Recruitee | `https://{slug}.recruitee.com/api/offers/` | Public JSON of published offers with locations, salary and remote/hybrid flags; robots disallowed only `/v/` in the 28 October 2026 probe. Vendor documentation announces token authentication from 10 February 2027, after which this route needs re-verification. |
| d.vinci | `https://{slug}.dvinci-easy.com` or `.dvinci-hr.com` + `/jobPublication/list.json` | Public JSON of published jobs; robots allowed it. The feed also contains each job's responsible recruiter (name, e-mail, phone); the adapter reads only listed job fields and never that object. The employer is `jobOpening.company`; `orgUnit` is mostly a department, a town or "Global" and counts only when the site's address shares a word with it, otherwise the site address names the employer (all feeds read 23 December 2026). |
| Teamtailor | `https://{slug}.teamtailor.com/jobs.rss?per_page=500` | Public RSS with locations, department and remote status; robots disallowed only app/messaging paths in the 28 October 2026 probe. Without `per_page` the feed stops at 100 items, so a full 500-item page is treated as partial. Regional `{slug}.na/.au.teamtailor.com` tenants are not discovered. |
| Workable | `https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true` | Public widget JSON of published jobs with descriptions and country codes; `apply.workable.com` robots allowed all paths in the 28 October 2026 probe. Hidden locations are skipped. |
| Lever | `https://api.lever.co/v0/postings/{slug}?mode=json`; EU tenants `api.eu.lever.co` | Public JSON of every published posting with description sections, locations and country; `api.lever.co` robots allowed all paths with a one-second crawl delay in the 31 October 2026 probe. The feed carries no employer name, so the board keeps its slug. Live check: 120 postings for `sonarsource`, equal to the feed. |
| Ashby | Board page `https://jobs.ashbyhq.com/{slug}` (`window.__appData`), then `/{slug}/{id}` | The board page embeds the job list (title, location names, workplace type); each job page carries JSON-LD JobPosting. `jobs.ashbyhq.com` robots disallows `/api/`, `/b/` and `/meeting/`; the API host answered 401, so it is not used. All tenants share one host. Postings whose listed places all name a non-DACH country are not fetched, and at most 200 job pages are read per board. Live check (31 October 2026): 38 of 41 voize postings, the other three listed abroad. |
| JOIN | Company page `https://join.com/companies/{slug}` (`__NEXT_DATA__`), then its job pages; companies from `https://join.com/companies/sitemap.xml` | The company page embeds the job list; each job page carries JSON-LD JobPosting. About one company page in four carries the list in `island-page-data` instead of `__NEXT_DATA__` (seen 30 November 2026: 14 of some 60 boards failed on it, among them DaVita with 55 postings); both are read. robots.txt names the company sitemap and disallowed only `/*/lp/` in the 20 November 2026 probe; the job sitemaps answer with a Cloudflare challenge and are not used. All companies share one host. Live check (20 November 2026): 11 postings for `hurra`, equal to its list pages. |
| Factorial | Start page `https://{slug}.factorialhr.de/` (or `.factorial.ch`), `/sitemap.xml`, then `/job_posting/{title}-{id}` | No feed and no JobPosting: the third exception in CLAUDE.md, because every tenant has the same generated pages. robots.txt allowed all paths on the 22 hosts checked in the 27 December 2026 probe (`Disallow: /` in October). Factorial's terms (read the same day) forbid its customers to compile or mine Factorial's own content; they do not mention the public job pages. The sitemap is the inventory: it matched the start page's list on 24 of 29 boards; four employers hide that list while their job pages stay open, and one sitemap still named closed jobs, whose pages say so and have no link to apply. Read per job: title, contract, hours, place, remote/hybrid, pay on German pages, description. No posting date is stated. A state given as the town ("Sachsen, Sachsen, Deutschland") counts as the country only. |
| BITE | `https://jobs.b-ite.com/sitemap.xml.gz` | One shared sitemap (432 postings on 28 October 2026) of server-rendered JSON-LD pages across employers; crawled by the generic adapter (partial). |
| Workday | Tenant host `https://{tenant}.wd{n}.myworkdayjobs.com/`; its robots.txt names `/{site}/siteMap.xml` for each career site | Robots allows the career sites and names their sitemaps (probed 22 November 2026 on Agilent and Roche; the 401 of 28 October no longer applies). A sitemap lists every open posting of some tenants (Roche: 1,197 URLs, equal to the board's own total) but not of all (Lindt: 100 of 282, 24 December 2026), and each job page carries JSON-LD JobPosting, so the generic adapter reads the tenant from its bare host (partial): 84 of Agilent's 100 postings in one run. Workday answers 429 after about a hundred requests and then for more than ten minutes, robots.txt included, so a large board fills over several crawls, at most `GENERIC_MAX_JOB_PAGES` pages each. WDC 2024-12 lists about 95 tenants; others are added by link (`make add`). A link that filters its list (`/{site}?hiringCompany=<id>`, `locationsCountry=<id>`, `q=<text>`) is read by the `workday` adapter instead: `POST /wday/cxs/{tenant}/{site}/jobs`, the request the career page itself makes, then the page of each new or changed job, at most 200. Robots allowed that path in the 24 December 2026 probe; Lindt & Sprüngli (Schweiz) AG listed 19 jobs there, 11 of them in the sitemap. There is no Common Crawl pattern. |
| rexx, concludis | Portal root (rexx) or the per-tenant list page `/prj/lst/<hash>/…htm` (concludis) | Server-rendered detail pages with JSON-LD, crawled by the generic adapter (partial). rexx `…intranet…` portals are skipped. onlyfy and umantis pages carry no structured data and are not yet supported. |

Primary interface references: [Personio XML feeds](https://developer.personio.de/docs/retrieving-open-job-positions),
[Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html),
and the community-maintained [BundesAPI documentation](https://github.com/bundesAPI/jobsuche-api).
BundesAPI documents an unofficial interface; it is not an access agreement with BA.

### BA status

BA's API-host robots endpoint returned 403. Its published terms restrict robots and
API-based data collection and describe distribution through selected cooperation
partners. Live ingestion must remain disabled until an appropriate permitted access
route is established. See [BA terms, sections 2a and 6b](https://www.arbeitsagentur.de/nutzungsbedingungen).

The provisional adapter has separate `BA_ENABLED` and `BA_ACCESS_CONFIRMED` gates,
requests offer types 1, 4 and 34, and retains Baden-Württemberg locations. These gates
do not override robots checks or the source's terms. Statewide search completeness is
unverified, pagination is bounded, and every BA result is deliberately marked partial.
It therefore cannot close jobs by inferred disappearance. Listings without a usable
external original-posting URL are omitted; BA is never used as a public URL fallback.
An occasional BA detail 404 does not establish closure.

### Generic and SuccessFactors freshness

A generic source may also start from a JSON job index (e.g. Breuninger's
`/de/joboffers.json`): every same-origin job-path URL in it becomes a detail candidate,
and the detail pages' JSON-LD is parsed as usual.

Pages that a career page links to in one job folder (20 or more below `/jobs/`,
`/stellenangebote/` or similar) count as job pages with the budget `GENERIC_MAX_JOB_PAGES`:
jobs.fielmann.com links to 1,571 jobs and lists none in a sitemap, so 30 were read (24 December
2026). In a sample of 40 sites that hit the page limit, 16 had such a folder.
Other generic discovery is capped by `GENERIC_MAX_PAGES` (50) and `GENERIC_MAX_DEPTH` (2);
SuccessFactors has a separate page budget (500). Parsing and link frontiers have
additional limits. Pages a sitemap lists as jobs have their own budget,
`GENERIC_MAX_JOB_PAGES` (2,000) within `GENERIC_MAX_JOB_MINUTES` (60) per crawl: a sitemap of
job pages only, or 20 and more job pages in one top folder of a mixed one. All sitemaps are
read first, then new postings, then the ones seen longest ago, so a larger board fills over
several crawls. Until 23 December 2026 the same first 500 were read every time, and a single
menu page in the sitemap cut the budget to 50: `karriere.rewe.de` listed 9,571 postings and
the index held 792, `karriere.penny.de` 3,856 and 741. A site that answers 429 is left alone
until the next crawl. A new site whose first 50 listed pages hold no posting is given up for
that crawl (`job_pages_barren`). Discovery and oldest-known posting rechecks share the budget so
existing entries do not consume every slot before new jobs are inspected. A cap is
not a promise to ingest every sitemap entry in one crawl.

Generic crawls always remain partial. SuccessFactors claims completeness only for
the configured posting/sitemap scope when enumeration and every required page are
usable. Neither an empty JavaScript shell nor malformed structured data is evidence
that an employer has no vacancies. Both adapters bypass per-resource conditional
validators: a cached detail's 304 body cannot reconstruct a whole board inventory.

Confirmed 404/410 responses for known posting URLs and explicit `validThrough` expiry
can close those source memberships without closing the rest of the board. A posting that
a job sitemap no longer lists closes too, once every sitemap of the site was read; the pages
themselves need not all fit the budget. Stored
expiry deadlines are also reconciled during offline crawl maintenance; this is not
a background scheduler. A live source observation takes precedence over conflicting
closure evidence in the same crawl. Canonical jobs remain open when another eligible
source is still open.

## Board discovery (Common Crawl)

Personio and Greenhouse boards are discovered from the
[Common Crawl](https://commoncrawl.org/) URL index instead of being added by hand.
Both `index.commoncrawl.org` and `data.commoncrawl.org` disallow robots, so the
application never fetches them; an operator downloads the relevant index blocks once
per Common Crawl release (about 15 MB), as with GeoNames:

```sh
curl -sSfO https://data.commoncrawl.org/cc-index/collections/CC-MAIN-2026-43/indexes/cluster.idx
uv run jobdata cc-ranges cluster.idx --crawl CC-MAIN-2026-43 | sh > sources/commoncrawl/CC-MAIN-2026-43.cdx
make sources
```

`cc-ranges` prints `curl` commands for only the index blocks covering
`*.jobs.personio.de/.com`, `(job-)boards.greenhouse.io`, softgarden, Recruitee, d.vinci, rexx, concludis, Teamtailor, Workable, Lever, Ashby and Factorial. `extract` lists each
distinct board (Personio prefers the `.de` host; Greenhouse boards hosted in the EU, `job-boards.eu.greenhouse.io`, answer on the same API) with that `discovery_source`; existing
registry rows, including disabled ones, are never changed. CC-MAIN-2026-43 yielded 2,272
Personio, 3,839 Greenhouse, 71 softgarden-feed and 274 softgarden.io boards. Teamtailor and
Workable were added later (CC-MAIN-2026-43: 675 and 3,819 tenants). Workday
(robots 401 then; readable since, see the table above) and `*.successfactors.eu` (robots `Disallow: /`) tenants are not usable;
neither are SmartRecruiters (`api.smartrecruiters.com` disallows all but LinkedInBot),
the Ashby API (robots 401; its public board pages are read instead) or JOIN (job sitemap
behind a Cloudflare challenge), as probed on 28 October 2026. CC-MAIN-2026-43 lists 267
Lever and 1,080 Ashby boards. Probed on 31 October 2026 and not adopted: BambooHR (4 DACH
postings among 368 on 50 sampled boards), Rippling (no description on public pages),
SmartRecruiters job pages (microdata without description), Pinpoint and Kenjo
(robots `Disallow: /`), crt.sh certificate search (robots `Disallow: /`).
Discovered boards adopt the employer name their feed reports after a crawl. Older releases add boards the newest one missed,
and each new release adds many: on 23 December 2026 the ATS blocks of CC-MAIN-2026-47 and -51
gave 5,833 and 3,705 boards not listed before. Of 213 sampled from -47, 123 answered (28
softgarden boards only ran out of the probe's 60 seconds); the d.vinci, softgarden, Personio
and Recruitee boards with jobs mostly named DACH places, the 6 Workable ones none.

Discovered boards are crawled like seeded ones, with the same robots and rate rules.
A board whose feed answers 404/410 on two crawls in a row is disabled with status `gone`
instead of being requested again. So is a hosted tenant whose robots.txt redirects to its
vendor's own site (`x.recruitee.com/robots.txt → recruitee.com/careers_not_hosted`,
error `TenantGone`): the tenant no longer exists, and an unreadable robots.txt is never
crawled anyway. `crawl_runs.error_code` records the reason, so either set can be revived:

```sql
UPDATE companies SET enabled = true, last_crawl_status = NULL
WHERE last_crawl_status = 'gone' AND id IN (
  SELECT company_id FROM crawl_runs WHERE error_code = 'TenantGone');  -- or 'HTTPStatusError'
``` Boards crawl concurrently: `CRAWL_GLOBAL_CONCURRENCY × 4` workers for boards with a
host of their own, and four more per shared host (the Greenhouse, Workable, Ashby and Lever
APIs, join.com, softgarden.io), so a shared host's backlog never holds up the others. HTTP
stays capped by the global limit and per-origin intervals: a shared host is still requested
at most every two seconds, which makes its board count × requests per board × 2 s the
shortest a full crawl can take.

### Employer career sites (Web Data Commons)

Career sites that are not on a supported ATS are found through
[Web Data Commons](https://webdatacommons.org/structureddata/), which publishes the
schema.org `JobPosting` data it extracts from Common Crawl. Its download host allowed
all robots in the 28 October 2026 probe; the operator still downloads the files once
per release (2024-12: 14 files, 4.9 GB) and the application only reads them:

```sh
curl -sSf --create-dirs -o 'sources/wdc/2024-12/part_#1.gz' 'https://data.dws.informatik.uni-mannheim.de/structureddata/2024-12/quads/classspecific/JobPosting/part_[0-13].gz'
make sources
```

Every `.de`/`.at`/`.ch` host, and every other host for its pages whose own `addressCountry`
names Germany, Austria or Switzerland (`jobs.ikea.com`, `karriere.marbach.com`; one of the 14
2024-12 files alone added 387 such hosts to 596 DACH-domain ones), with at least
`--min-postings` (default 1) JobPosting pages
and at most `--max-employers` (5; both are options of `jobdata extract`) distinct `hiringOrganization` names becomes a generic
board at its bare origin (2024-12: 9,725 hosts). The employer limit keeps job boards,
newspapers and staffing portals out: they name many employers and are not original
postings. Hosts already registered
and hosts of supported ATS vendors are skipped. Releases imported before 31 October 2026
only covered DACH domains; `data/sources.yaml` was built with the others included.

A generic board registered at a bare origin starts from the `Sitemap:` records in
the site's robots.txt, else `/sitemap.xml`, then its home page, so a JavaScript job
list with a sitemap of JSON-LD pages (e.g. Universitätsklinikum Tübingen) is still
read. The release is about two years old: moved or closed sites fail or are disabled
as `gone` like any other board.

`make crawl` runs `make sources` first, so a new file in `sources/`
is in the registry of the next crawl. The Common Crawl folder holds the cluster index and
the `*.cdx` lines, reduced to one line per host and first path segment.

### Documents (PDF, text)

Two kinds of documents go into `sources/` as they are.

**A list of links kept by hand** (`*.txt`, read on every run; text after a `#` is a comment).
`make add` reads the site for up to 45 seconds as a crawl would and names jobs it found. Then
it appends the link to `sources/links.txt` (run it, paste the link, Enter), lists its board in
the registry and says what became of it: added and read as which ATS or as a website, already
listed and from which source (the listed board is checked then), excluded, or a job portal. A
site without jobs is only added with `ANYWAY=1`, and a note says when part of the link is lost,
such as a filter. A board added
this way is never judged as a job portal, whatever it names (the BITE sitemap). The
adapter comes from the link: one to a supported ATS (`sipgate.jobs.personio.de`,
`boards.greenhouse.io/acme`, Lever, Ashby, Workable, JOIN, Recruitee, Factorial, …) becomes that vendor's
feed, as in Common Crawl discovery. A Workday link becomes the
tenant's host, or that one list when the link filters it. Any other link becomes a generic board that starts at the
page named, without its query string; a bare host starts from its sitemap. The crawl then
switches a career host that points at a supported ATS to the vendor feed (`jobs.bbraun.com`
is SuccessFactors). A second link on a host already listed is skipped, and so is a job
portal (`BLOCKED_DOMAINS`).

**A directory of companies** (`*.pdf`, read once with poppler's `pdftotext`, on the machine
that runs the extraction, not in the image). A directory names company homepages, and those
carry no postings. So each website is replaced by the career hosts that exist beside it
(`www.agilent.com`: `careers.agilent.com`; `karriere.`, `careers.`, `career.`, `jobs.`,
`job.`, `stellen.`, `bewerbung.`), asked from DNS alone, which is not an HTTP request. Hosts
with the same answer are one site and listed once; a zone that answers for every name is
skipped. A website without such a host is dropped; links to a job host, a career page or an ATS stay.
An address broken across two lines and e-mail domains are not read. Each host found is only
a candidate, like every discovered board.

| Document | Probe | Result |
| --- | --- | --- |
| BIOPRO Baden-Württemberg, Branchenübersicht (PDF, 1,046 pages) | 22 November 2026, 968 websites. Homepages: 20 sampled with the generic adapter. Career hosts: 25 sampled the same way | No posting from any of the 20 homepages (12 read without structured job data, 4 redirect from `www.` to the bare domain, 3 failed TLS, 1 redirects its robots.txt); the same run read 55 postings from 4 of 10 career hosts from Common Crawl. By DNS 76 companies have a career host; of 25 hosts sampled, 3 gave 30 postings as generic sites, 5 point at a supported ATS (SuccessFactors, d.vinci, Recruitee) and are read through its feed, 12 failed (redirect to the main site, TLS, robots). `careers.agilent.com` has no structured job data. **67 career hosts are registered** (aliases of one site once, hosts already in the registry and catch-all zones left out), the homepages are not. |

**Sites that moved** (`moved/<date>.cdx`, read once). A listed site that redirects to another
host fails as `MovedAway` in every crawl, and the crawl log names the target. Those targets in
CDX form (`de,example,karriere)/ `) go through the same patterns as Common Crawl; employers
outside `.de`/`.at`/`.ch` go to `links.txt`. The logs of 17–22 December 2026 gave 76 boards
and 16 more through `links.txt`.

WDC releases are yearly. Career sites newer than the release come from the current
Common Crawl URL index: `cc-ranges --career-sites` prints the commands for its whole
DACH part (CC-MAIN-2026-43: 13.6 GB) and `extract` lists every career subdomain
(`karriere.`, `jobs.`, `stellen.`, `bewerbung.` and similar) as a generic board, plus
career paths on main sites (`pulvermueller.de/karriere/stellenangebote`) when a host has
at least two indexed URLs under `/karriere`, `/jobs`, `/stellenangebote`, `/stellen` or
`/career(s)`; the board starts at the deepest list path seen. Stream it instead of
storing it: `cc-ranges … --career-sites | sh | jobdata extract - --source commoncrawl:…`. The
URL index has no page content, so such a host is only a candidate; a site without
structured job data yields nothing.

Many employers run their career subdomain on an ATS under a CNAME
(`jobs.schrunz.de → secure.recruitee.com`). In a 600-host sample of CC-MAIN-2026-43 career
subdomains, 364 had a CNAME: 23 Recruitee, 23 softgarden, 14 SuccessFactors (`jobs2web.com`),
6 d.vinci and 3 Teamtailor, plus 85 BITE and 34 rexx hosts that the generic adapter already
reads. After each discovery import, and on `jobdata retype`, every generic board whose
host resolves to Recruitee, softgarden, d.vinci or Teamtailor switches to that
vendor's feed on the employer's own host (`/api/offers/`, `/jobs.feed.json`, …; all four
answered there on 31 October 2026). Hosts on SuccessFactors Recruiting Marketing
(`*.jobs2web.com`) switch to the `successfactors` adapter at `/sitemap.xml`: on 4 November
2026 `jobs.vonovia.de` listed 540 job pages there, robots allowed them, and each page
carried JobPosting microdata whose title is only in `og:title`, which the adapter takes.
The 100-page budget keeps such boards partial. A partial generic crawl becomes a complete feed, so closed
jobs drop out. Only type and URL change; `enabled` stays. Feed IDs differ from the generic
URL keys, so the first feed crawl closes the board's earlier jobs and stores each posting as
a new job once. DNS lookups are not HTTP requests; the feed
request itself goes through the usual robots and rate rules.

JOIN company pages (`join.com/companies/{slug}`) come from JOIN's own company sitemap
(`https://join.com/companies/sitemap.xml`, named in its robots.txt, which only disallows
`/*/lp/`). The Common Crawl index files downloaded for CC-MAIN-2026-43 held no JOIN
company URL, and the development database had no JOIN board on 20 November 2026.
`make discover-join` writes the day's list to the
gitignored `sources/join/<date>.cdx`; it runs before `make sources` and so before
`make crawl`, which register companies not known yet, so the list is as old as the last crawl rather than the
last Common Crawl release. A failed download only skips the refresh. Checked on
20 November 2026: 17 of 18 sampled companies listed open jobs, all but two in Germany or
Switzerland, and the adapter read 11 postings for `hurra`, equal to its three list pages.
The sitemap's `lastmod` says nothing about open jobs. The job sitemaps
(`sitemap-jobs-index.xml`) still answer with a Cloudflare challenge and are not used.
The embedded job list (`__NEXT_DATA__`, 5 per page) leads to job pages with JSON-LD.
All JOIN companies share one host and its two-second interval. Each visit reads all
listing pages within the crawl budget. An open, unexpired posting can reuse its last
detail read when the board URL and full listing entry still match. Reuse never extends
the original check time. The next visit after 48 hours fetches the detail again, or
sooner if `CRAWL_STABLE_MAX_HOURS` is lower. Zero disables reuse. Description edits
absent from the listing can remain unseen until that refresh. Incomplete listings
do not close missing jobs.

Personio tenants on both domains share a worker queue and a minimum interval of 0.5
seconds between requests. A 429 doubles the interval up to eight seconds and shares
the retry deadline. Each 20 successful responses reduce the interval by 20 percent
down to the minimum. Each tenant retains its own robots policy and crawl delay.

### Job pages only a career page links to

Many small employers give each job a page without JobPosting and without a job sitemap. The
generic adapter reads such a page as text (`pagetext.linked_vacancy`) when another page of the
site, one that is no job ad itself, links to it. The conditions are in CLAUDE.md. The place is
the town the title or a label ("Einsatzort:") names, else a postcode and town in the text. An ad
with none of these is compared with the site's Impressum, one more request per site: an address
there counts if the ad names its town ("Vollzeit | Unterthingau"), and only then. The publishing
date is the page's own `article:published_time` or `datePublished`, if any.

Measured on 23 December 2026 on 600 random generic sites without an open job, at most 14 pages
each; 520 could be read. 73 of them (14 percent) had 172 such ads. By hand: three belonged to
another employer (a portal, excluded since, and a shopping centre's shops), about five were
second copies (another language or working time). 17 are training places that name no starting
year, so a free place can't be confirmed from outside. 89 name no place by title, label or
postcode; about 36 of them name the town of an Impressum address. 39 name no town at all
(vibema.de) and stay without a place, as do ads that name a town the Impressum doesn't list
(arnsbergerbund.de: office in Arnsberg, job in Wesel). At 28 of 33 employers whose ads state a
place, the Impressum has the same one; the other five have several sites. Not covered: sites
that keep all jobs on one page or name them without "(m/w/d)", and ads whose text shows no sign
of hiring. Of 48 such pages with "(m/w/d)" in the title or heading, about ten were portals,
application forms, overviews, copies or out of date.

### Aggregators and exclusions

A discovered generic board whose crawl names more than five employers is a job board,
not an employer site. It is disabled with status `aggregator` before anything is
stored, whichever discovery found it. A hosted ATS tenant (Lever, Greenhouse, …) reports
one name for all its postings, so this check can't see an aggregator there; such boards
are listed in `data/exclusions.txt`, one link per line (`make exclude` adds one with its
reason and date): seeding disables them and extraction
leaves them out of `data/sources.yaml`, so discovery cannot re-add them. A link to a supported
ATS keeps that one board out; any other link keeps its whole host out, with the hosts below it. Jobgether (Lever, found in CC-MAIN-2026-43, excluded November 2026) reposts
other companies' jobs "on behalf of a partner company". Svetness Personal Training
(Greenhouse, CC-MAIN-2026-39, excluded November 2026) is no aggregator but published about
5,000 near-identical "Personal Trainer" postings, none in Germany, Austria or Switzerland.

Job markets of newspapers and trade magazines (`jobs.<publisher>.de`) slip past the employer
count: their pages carry no JobPosting, so page text names only the market itself. Three
rules keep them out (November 2026):

- **Employer index.** Their white-label platforms publish a sitemap of the employers they
  advertise for (`CompaniesProfilesSiteMap.xml`, `sitemap-advertiser.xml`,
  `sitemap-company-profiles.xml`); a discovered generic board that lists one is disabled as
  `aggregator`. Checked with the generic adapter on 15 such markets and 15 employer career
  hosts: every employer index belonged to a market, none to an employer.
- **Blocklist.** Markets seen in results or crawls are in `BLOCKED_DOMAINS`
  (`sources/urls.py`) by job host, since the publisher is an employer too. Discovery never
  registers them; a registered one is disabled at its next crawl and its jobs close.
- **Overview pages.** A page-text page whose title says it lists jobs ("Buchhalter Jobs |
  WochenSpiegel", "Stellenangebote", "Offene Stellen") or whose path is a job archive
  (`/job-kategorie/`) is no posting; a gender marker such as "(m/w/d)" always counts as one.
  Checked against 964 page-text titles from production results: 225 rejected, none a posting.

A market with none of these signs still gets through until it is added to the blocklist.

Job hosts without JobPosting markup: some ATSs (MHM HR: `jobs.caritas-hamm.de`,
`karriere.ludwigshafen.de`, `jobs.bsh-group.de`, …) serve only job pages on their own host and
list them, plus the start page, in a plain `sitemap.xml`. Since November 2026 such a sitemap
counts as a job sitemap: its pages are read as text and its listing closes postings it no
longer lists. Their root often redirects to a login that robots.txt disallows, so the board
URL is the sitemap. Caritasverband Hamm (checked 2026-11-05) is registered that way.

For eligible sitemap pages without JobPosting markup, the crawler compares the title,
main headings, role links, application links and evidence of duties or requirements.
A clear overview can retire an old posting at that URL. Its links go through the usual
origin, scope, depth and page limits. Weak or incomplete evidence produces a
`text_uncertain_*` warning and leaves an existing posting alone. Exact placeholder
titles such as “Test Job” are excluded even in structured data. No additional inference
service is required.

Pages read before this check stay stored when their evidence is weak or their site no longer
answers. Each crawl therefore starts by closing stored ads it would not accept today, on any
board: sign-up, login and legal pages by their title (“Register | Kienbaum”), empty open
applications, and ads without a workplace in a language or script DACH does not use.

Every source skips an open application whose text is under 200 characters or Lorem ipsum,
and closes a stored copy. A vacancy without a description stays. An ad that opens with Lorem
ipsum is skipped whatever its title: those are templates and theme demos, no vacancies. An ad that names no workplace
and is clearly written in another language than German, English, French or Italian is skipped
too, judged by its text because feeds don't state a language. With a workplace it stays.
`jobdata prepare` applies these rules to stored ads.

Page builder markup that a WordPress site leaves in its JobPosting (`[vc_row …]`,
`[et_pb_section …]`, `[fusion_text]`) is removed from the description; headings in its
attributes stay, and one that announces a contact still ends the text. A plugin's suggestion in
the employer field (“optional”, “Musterfirma”) gives way to the board's name.
`jobdata prepare` cleans stored ads too; run `embed` or `postprocess` after it, because the
changed ads leave semantic search until they have a new embedding.

Visitors propose further employers at `/vorschlagen`, and employers ask for removal at
`/entfernen`. Both pages open a prefilled email to the contact address; nothing is
stored. Vet suggestions against these rules. Act on a removal only when the sender's
address is on the employer's own domain: add a link to the board to `data/exclusions.txt`
(and take it out of `sources/links.txt`), then run `make sources` and seed.
The next crawl closes the open jobs of every disabled board.

### Employer logos

A logo comes only from the posting itself: `hiringOrganization.logo`, next to the employer's
name in the same JobPosting. That covers JOIN, softgarden's feed and sites with their own
JobPosting data. JOIN's company page repeats name and logo in one Organization record, which is
read too: unchanged JOIN jobs are not opened again, so until 23 December 2026 their employers
stayed without a logo. It is stored per board and employer (`employer_logos`), so employers with the
same name never share one, and shown only for that employer's jobs from that board. When
several boards carry the same job, only the board whose posting is shown counts. Site
icons are not used: in a sample of 57 employer sites (22 December 2026), 42 stated a logo and
36 of those were usable, while some icons belonged to a parent company or to the job site. The
feeds of Personio, Recruitee, Workable, Greenhouse, Lever, Teamtailor and d.vinci stated none in
a small probe the same day. Ashby states one, but on `app.ashbyhq.com`, which answers robots.txt
with an HTML page, so it is not fetched.

After saving a board, the crawler fetches a new or changed logo through the same polite client
(robots.txt, 403s and pauses hold), never from `*.softgarden.io`, where one 403 would end the
crawl of every tenant, at most 20 per board and crawl, and checks it again after 30
days. PNG, JPEG, GIF, WebP and SVG up to 150 KB are kept unchanged; the type is read from the content.
The same picture for four employers on four boards counts as a platform's placeholder and is
hidden. A failed logo never affects the board and never replaces a stored picture. A board whose
feed is unchanged (304) gets its logo when the feed next changes. The site serves its own copy under `/logos/`, so
a visitor's browser never contacts the employer's server, and shows the initial without one.

A stated logo is wrong if the source's data is: one job site in the sample stated its own
picture for an employer, which the placeholder rule can't see on a single board. To take one down, copy the
picture's address and run `jobdata remove-logo <address>` on the server. It disappears for every
employer that states this picture and is not fetched again. Browsers may keep it for a day.

### Asking for access

Employers we cannot read and want are kept by hand in
[`data/outreach.txt`](../data/outreach.txt): link, state (`ask`, `asked`, `granted`,
`refused`), date and what blocks the board. No names or addresses of people; the mail
thread is the record. `make dashboard` reads the configured database and writes
the gitignored `data/dashboard.html`, which is never served: boards by the outcome of their
last crawl, the failed ones board by board, and one table of access to request, with a
mail draft for each `ask`. That table holds the lines of `outreach.txt` and, as `ask`, every
board the crawl found refused by robots.txt or a 403 (most postings ever seen first) plus
one row per shared platform whose 403 kept its boards from being requested
(`PlatformBlocked`). A board written to gets a line in `outreach.txt`, which then replaces
the crawl's row. The exclusions with their reasons close the page.

A grant is no switch in the crawler, and a disallow is never read past. The employer
either allows `User-agent: OffeneJobsuche` in its robots.txt, which the next crawl reads,
or names a feed, which goes to `make add`. A refusal goes to `make exclude`.

Only `RobotsDisallowed` and `Forbidden` (any 403, for robots.txt or a page) are changed by
asking. Until 30 November 2026 a 403 was one `HTTPStatusError` among others, and a
disallow was filed as `CrawlDenied` together with unreadable robots.txt
(`RobotsUnavailable` since) and long cooldowns (`Throttled`). A generic board whose start
page is allowed while robots.txt disallows the pages behind it ends `partial`; its run then
carries the warning `robots_disallowed`, and the page lists it to ask when it has no open
job (awo-ulm.de, bbb-ingenieure.de and pgn-architekten.de in the crawl of 30 November 2026).
Before the split: of eight Personio boards filed that way, seven allowed every path
in their robots.txt that day and two feeds fetched answered 200 with postings.

## Shared HTTP behavior

- A real `CRAWLER_CONTACT_URL` is required. The User-Agent identifies `OffeneJobsuche`
  and includes that URL. No browser impersonation, login, CAPTCHA solving or protection
  circumvention is implemented.
- Robots uses the selected agent group, longest matching rule, `Allow` precedence on
  ties and wildcard matching. Missing 404/410 policies permit access; up to five
  robots redirects are followed (RFC 9309), and the policy found there applies to the
  original host; unavailable, denied or unexpected policies stop the request.
- A site whose robots.txt only redirects to a page of its `www.` twin is read at the twin,
  under the twin's robots.txt: currenta.de sends every address to `www.currenta.de/`. 257
  boards failed for this in the crawl of 24 December 2026; 25 of 30 sampled could be read
  with the rule, and 7 gave postings within 40 seconds.
- A redirect to `http://` is followed over `https://`; nothing is requested unencrypted. 683
  boards had failed there; 24 of 30 sampled could be read, 3 gave postings within 40 seconds.
- Requests are serialized per origin. The default minimum interval is two seconds,
  and larger source crawl-delays are respected. `CRAWL_GLOBAL_CONCURRENCY` caps
  requests across origins at 64 by default in Python. The standalone Compose
  worker sets it to the maximum of 96.
- [Stable boards](crawler.md#how-repeat-passes-save-work) become eligible again
  after 24 hours following two unchanged complete passes and 72 hours following five.
- Boards without a potentially European opening normally wait seven days.
  Generic sites with no recorded jobs can wait 14 or 28 days after repeated
  [empty searches](crawler.md#how-repeat-passes-save-work).
- HTTP 429/502/503/504 receive bounded exponential backoff with jitter or `Retry-After`.
  Long cooldowns stop that crawl instead of repeatedly hitting the source.
- For whole-board feeds, ETag/Last-Modified validators are committed only with a
  successfully parsed complete snapshot; a 304 refreshes known membership dates.
  Generic/SuccessFactors multi-resource crawls request bodies unconditionally.
- A site and its `www.` host are one origin for same-origin discovery, each under its own
  robots.txt. Discovery lists hosts without `www.`: of 25 boards sampled on 30 November 2026
  that had failed as `MovedAway`, 22 only redirected there. With the rule 16 of the 25
  were read and 5 gave postings (17, at a budget of 8 pages).
- Redirects are checked individually. Private destinations and configured commercial
  job-board domains, including LinkedIn, StepStone and Indeed, are rejected. A domain
  denylist cannot identify every commercial board; registry and destination review
  remain necessary when adding sources.
- Responses and redirects are bounded. Logs retain status/error classes, not response
  bodies, contact data, API credentials or job descriptions.

## Offline geographic data

`jobdata import-places` imports operator-obtained GeoNames `DE`, `AT` or `CH`
`.zip`/`.txt` files into PostgreSQL; workplaces in all three countries are accepted.
The dataset is [CC BY 4.0 with attribution](https://download.geonames.org/export/zip/).
Each import replaces the country's lookup rows. German company postcodes and Swiss
rows without an accuracy marker are excluded. Setup and crawling preserve imported
geodata; no geographic dataset is bundled or automatically downloaded.

Search and normalization make no live geocoding requests. A `postal_centroid` uses
matching postal lookup points; a `city_centroid` averages distinct points for a city.
These are approximate coordinates, not employer workplace entrances or precise
postal-area geometry. Unknown postcodes remain unknown, and ambiguous names require
more specific input. Unsupported localities can still reduce ingestion coverage.

## Documented for later; not implemented

| Source | Documented public interface | Verification caveat |
| --- | --- | --- |
| SmartRecruiters | `https://api.smartrecruiters.com/v1/companies/{slug}/postings`, then `/{postingId}` | API-host robots disallowed crawling. A documented endpoint alone does not satisfy this project's access policy. [Vendor documentation](https://developers.smartrecruiters.com/docs/endpoints). |

| Following links from a company page to its job board | Fetch a homepage, its career page, and read the outbound links for a supported ATS | Measured on the BIOPRO directory, 22 November 2026: of 40 homepages without a career host, 31 could be read, 20 had a career page and 1 led to a supported ATS (Personio); the others list jobs as plain HTML. From 25 career hosts, no link led to a board not already found by its CNAME; `careers.agilent.com` links to Workday (`myworkdayjobs.com`), which is read through the sitemaps its robots.txt names. A lower bound: only `<a>` and iframe links of the homepage and two career pages were read. At extraction that is about 2,000 requests for some 25 boards; inside the generic adapter it would cost none, since those pages are fetched anyway. Measured, not built. |

Scheduled source polling and nationwide completeness
remain future work.

### Vector / SAP SuccessFactors investigation

Small probes on 24 October 2026 checked the employer's
[career site](https://jobs.vector.com/global), which links its vacancies to
`https://join.vector.com/default/?locale=en_GB`. The destination's HTML references
SAP SuccessFactors assets and a custom career-site component. A custom-looking
employer website therefore does not necessarily mean a custom recruitment backend.

The public [sitemap](https://join.vector.com/sitemap.xml) returned 48 job URLs,
including 32 with a `/Germany/job/` path. These are discovery candidates, not verified
active-job counts or evidence of complete coverage. An inspected internship URL
redirected to a different job identifier. Its raw HTML contained an empty
`schema.org/JobPosting` microdata shell with a JavaScript loader: no description
properties or JSON-LD job data were present. A generic structured-data parser alone
would not ingest that sample.

Both hosts' robots policies were checked using this project's descriptive User-Agent.
The [vacancy host's policy](https://join.vector.com/robots.txt) permits the checked
public sitemap/job paths but disallows `/services/` and application/account paths.
Do not use a blocked service endpoint to fill the empty page shell. A supported,
permitted description feed or public-page extraction route still needs verification.
Vector is registered as `successfactors` with `enabled: false`. The adapter exists,
but this source remains disabled until a usable permitted route is verified.

## Privacy and extraction limits

Structured contact fields are not selected for ingestion. HTML is converted to text;
personal emails and telephone patterns are removed, and recognized contact sections
are discarded before snapshots, hashes, snippets, embeddings or attribute extraction.
Allowlisted generic recruiting mailboxes may remain. This redactor is heuristic, not
a universal personal-name recognizer: new sources and unusual prose need fixture review.
Recorded tests retain reduced, cleaned excerpts rather than raw feed bodies.

Optional crawl-time model enrichment sends only the cleaned selected job text to the
operator-configured provider. It is disabled by default; hosted processing is a separate
data flow from local search. A provider's free pricing does not remove its usage terms
or establish that it is suitable for confidential data. Neither deterministic rules nor
an exact evidence quote proves that every classification is semantically correct.
See [attribute semantics](attributes.md) and [architecture](architecture.md).
