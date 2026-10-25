# Data sources and crawling policy

The index links to the original employer or ATS posting. Full cleaned descriptions
are internal search inputs; the website and public API expose snippets and metadata.
There is no paid placement. No project license has been selected. Vendor software,
model weights and geographic datasets retain their own terms; public access to a feed
does not establish unrestricted rights to republish its descriptions.

## Implemented job sources

The versioned [`data/companies.yaml`](../data/companies.yaml) contains **23 registered
boards, 22 enabled in the seed**: the original 20 Personio/Greenhouse boards, a generic
Christophsbad board, a one-posting SAP SuccessFactors pilot, and a disabled Vector
entry. Every crawl refreshes registry names/type/discovery metadata and adds new seed
rows, preserving existing enabled states and crawl history. This is a starting sample,
not complete coverage of German employers or entry-level sectors. A board may close, move, or return
no suitable German positions after verification.

Small endpoint probes were performed on 23–24 October 2026. Every real crawl checks the
current robots policy again; a historical successful probe does not authorize access.

| Source | Interface | Observed behavior and current limits |
| --- | --- | --- |
| Personio | `https://{slug}.jobs.personio.de/xml?language=de`, also `.com` | Public XML returned 200 on both host variants. ETag revalidation returned 304. Candidate hosts that disallowed crawling were excluded. The adapter reads job IDs, text, office locations and available employment hints. |
| Greenhouse | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | Public JSON returned 200 for verified seed tokens; several candidate tokens returned 404 and were excluded. The adapter requires descriptions and checks the reported board count. Talent-pool posts are omitted. |
| Bundesagentur für Arbeit | `/pc/v6/jobs`, then `/pc/v4/jobdetails/{base64(refnr)}` | One v6 search using `X-API-Key: jobboerse-jobsuche` returned 200. Actual fields include `ergebnisliste`, `referenznummer`, `firma` and `stellenlokationen`. V4 details were documentation-verified, not live-verified here. Access remains unresolved and the adapter is disabled by default. |
| Generic JobPosting | Registered career-page or sitemap URL; JSON-LD, then microdata | Bounded same-origin discovery; no JavaScript execution or remote JSON-LD context requests. The [Christophsbad sitemap](https://jobs.christophsbad-klinikgruppe.de/sitemap.xml.gz) and a structured posting were verified. The `.gz` URL returned plain XML in the probe; genuine gzip is also byte-bounded. Generic inventory is always partial. |
| SAP SuccessFactors | Explicit public sitemap or `/job/` URL | A [SAP Werkstudent posting](https://careers.sap.com/job/Walldorf-Working-Student-%28fmd%29-Audit-Support%2C-Product-Onboarding-and-Automation-in-IT-Security-69190/1445663233/) provided server-rendered microdata. The seed covers that individual posting only. Java-style UTC dates and standard public-page location markup are supported; no authenticated API or internal services are used. |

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

Generic discovery is capped by `GENERIC_MAX_PAGES` (50) and `GENERIC_MAX_DEPTH` (2);
SuccessFactors has a separate page budget (100). Parsing and link frontiers have
additional limits. Discovery and oldest-known posting rechecks share the budget so
existing entries do not consume every slot before new jobs are inspected. A cap is
not a promise to ingest every sitemap entry in one crawl.

Generic crawls always remain partial. SuccessFactors claims completeness only for
the configured posting/sitemap scope when enumeration and every required page are
usable. Neither an empty JavaScript shell nor malformed structured data is evidence
that an employer has no vacancies. Both adapters bypass per-resource conditional
validators: a cached detail's 304 body cannot reconstruct a whole board inventory.

Confirmed 404/410 responses for known posting URLs and explicit `validThrough` expiry
can close those source memberships without closing the rest of the board. Stored
expiry deadlines are also reconciled during offline crawl maintenance; this is not
a background scheduler. A live source observation takes precedence over conflicting
closure evidence in the same crawl. Canonical jobs remain open when another eligible
source is still open.

## Shared HTTP behavior

- A real `CRAWLER_CONTACT_URL` is required. The User-Agent identifies `OffeneJobsuche`
  and includes that URL. No browser impersonation, login, CAPTCHA solving or protection
  circumvention is implemented.
- Robots uses the selected agent group, longest matching rule, `Allow` precedence on
  ties and wildcard matching. Missing 404/410 policies permit access; unavailable,
  denied or unexpected policies stop the request.
- Requests are serialized per origin. The default minimum interval is two seconds,
  with a global concurrency cap of two and any larger source crawl-delay respected.
- HTTP 429/502/503/504 receive bounded exponential backoff with jitter or `Retry-After`.
  Long cooldowns stop that crawl instead of repeatedly hitting the source.
- For whole-board feeds, ETag/Last-Modified validators are committed only with a
  successfully parsed complete snapshot; a 304 refreshes known membership dates.
  Generic/SuccessFactors multi-resource crawls request bodies unconditionally.
- Redirects are checked individually. Private destinations and configured commercial
  job-board domains, including LinkedIn, StepStone and Indeed, are rejected. A domain
  denylist cannot identify every commercial board; registry and destination review
  remain necessary when adding sources.
- Responses and redirects are bounded. Logs retain status/error classes, not response
  bodies, contact data, API credentials or job descriptions.

## Offline geographic data

[`data/wikidata_places.json`](../data/wikidata_places.json) is a versioned, reduced
snapshot of **46 selected German cities**, their checked names/aliases, coordinates,
and any explicit five-digit postal codes. Source item URLs and revisions are retained.
Wikidata structured data is [CC0](https://www.wikidata.org/wiki/Wikidata:Licensing).
This designation applies to the geographic data, not to this project's software.

The snapshot loads into PostgreSQL during seeding and before a crawl, so no manual
GeoNames download is required to get started. Search and normalization make no live
geocoding requests. A `city_point` is an approximate locality coordinate: it is neither
an employer's workplace entrance nor a postal-area centroid. Postal ranges are not
expanded, unknown postcodes remain unknown, and observed name collisions are not
silently merged. Unsupported localities can still reduce ingestion coverage.

Administrative refreshes use the permitted JSON linked-data interface
`https://www.wikidata.org/wiki/Special:EntityData/{QID}.json`, through the same polite
HTTP client. The more specific JSON allowance in
[Wikidata robots.txt](https://www.wikidata.org/robots.txt) matters. Its disallowed
SPARQL and `/w/` interfaces are not used as workarounds. Refreshing retains the old
complete snapshot if any requested item fails validation. See Wikidata's
[data-access documentation](https://www.wikidata.org/wiki/Wikidata:Data_access).

`jobsearch import-places` also accepts an operator-obtained GeoNames `DE.zip` or
`DE.txt` for wider postal coverage. That dataset is [CC BY 4.0 with attribution](https://download.geonames.org/export/zip/).
An import is optional. The application does not automatically fetch a disallowed
download endpoint or describe the bundled Wikidata sample as a national postal register.

## Documented for later; not implemented

| Source | Documented public interface | Verification caveat |
| --- | --- | --- |
| Lever | `https://api.lever.co/v0/postings/{slug}?mode=json`; EU host `api.eu.lever.co` | A bounded global request returned JSON; both robots policies specified a one-second delay. [Vendor documentation](https://github.com/lever/postings-api). |
| Ashby | `https://api.ashbyhq.com/posting-api/job-board/{slug}` | Robots probe returned 401, so no posting request followed. [Vendor documentation](https://developers.ashbyhq.com/docs/public-job-posting-api). |
| Recruitee | `https://{slug}.recruitee.com/api/offers/` | Sample boards redirected; no usable feed was live-verified. The [authentication documentation](https://docs.recruitee.com/reference/authentication-1) requires tokens from 10 February 2027 and distinguishes XML feeds. |
| SmartRecruiters | `https://api.smartrecruiters.com/v1/companies/{slug}/postings`, then `/{postingId}` | API-host robots disallowed crawling. A documented endpoint alone does not satisfy this project's access policy. [Vendor documentation](https://developers.smartrecruiters.com/docs/endpoints). |
| Workable | Public account endpoint redirects toward `https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true` | The tested account returned 404; a populated feed remains unverified. [Vendor documentation](https://help.workable.com/hc/en-us/articles/115012771647-Using-the-Workable-API-to-create-a-careers-page). |

Common Crawl company discovery, scheduled source polling and nationwide completeness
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

## Optional map data

Leaflet 1.9.4, CSS and marker images are [vendored locally](../src/jobsearch/web/static/vendor/leaflet/README.txt)
under its BSD license. Map display starts only after an explicit action and loads
tiles from OpenStreetMap with attribution and an origin-only referrer. The provider
receives the browser's IP address and requested map area. The
[OSM tile usage policy](https://operations.osmfoundation.org/policies/tiles/) and
[OpenStreetMap attribution](https://www.openstreetmap.org/copyright) apply.
Radius circles show geographic distance, not road distance or public transport time.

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
