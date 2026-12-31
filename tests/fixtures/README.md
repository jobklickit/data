# Recorded adapter samples

`personio.xml` and `greenhouse.json` are reduced recordings of public employer feeds
retrieved during endpoint verification on 23–24 October 2026:

- Personio: `https://sipgate.jobs.personio.de/xml?language=de`
- Greenhouse: `https://boards-api.greenhouse.io/v1/boards/raisin/jobs?content=true`

Only selected job fields and short cleaned description excerpts should be retained.
Contact data is removed before a sample is committed. Do not add raw response bodies,
headers, cookies, applicant data, contact-person names, personal emails, or telephone numbers.
Descriptions belong to their publishers; the fixtures are for parser regression checks,
not a redistributable job dataset.

Tests use these local files and synthetic edge cases. Normal tests must never call live
APIs. To update recordings, first verify robots/source policies, make small identified
requests, clean them, truncate prose to minimal excerpts, and review the diff.


## Christophsbad employer JobPosting

`christophsbad_jobposting.html` records the actual JSON-LD shape from
[Praktikum Verwaltung](https://jobs.christophsbad-klinikgruppe.de/jobposting/a2a33b2ca48733726e43aafb3ab7bfaddb0a8901),
retrieved on 24 October 2026 with `OffeneJobsuche/0.1 (+https://jobklick.it)`.
The employer host's [robots.txt](https://jobs.christophsbad-klinikgruppe.de/robots.txt)
allowed the public detail URL and its advertised
[sitemap](https://jobs.christophsbad-klinikgruppe.de/sitemap.xml.gz), which returned
53 same-host job-detail links. Both resources returned HTTP 200. Despite its `.gz`
filename, the sitemap response was plain XML (`Content-Type: application/xml`).
Requests on the same host were separated by at least two seconds.

Only selected structured metadata is retained. The description is reduced to its
first eight cleaned words; contact sections, application/contact objects, images
and the full HTML page are not included. This is a small structural test fixture,
not a license to republish full employer descriptions. The recorded validity date
is tested with a fixed observation date. Coordinates and an amount of pay are not
invented from the employer's address or null `baseSalary.value`.
