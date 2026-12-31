"""`make dashboard`: the operator's page. Where boards are lost, whom we ask for access,
who is kept out. Written to a local file and never served: /web/stats stays as it is."""

from collections import defaultdict
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit

from sqlalchemy import text

from jobsearch.db import session
from jobsearch.sources.http import politeness_slot
from jobsearch.stats import stored_summary

STATES = ("ask", "asked", "granted", "refused")
# What to do about a `companies.last_crawl_status`; anything else is listed without a hint.
HINTS = {
    "success": "Read in full.",
    "partial": "Read in part: page budgets (GENERIC_MAX_PAGES, GENERIC_MAX_JOB_PAGES).",
    "never crawled": "Waiting for a crawl.",
    "failed:RobotsDisallowed": "robots.txt says no. Only asking changes it: put the ones "
    "worth it into data/outreach.txt.",
    "failed:Forbidden": "The site answered 403. Never worked around: ask, like a robots.txt "
    "refusal.",
    "failed:RobotsUnavailable": "robots.txt answered 429/5xx or HTML. Often throttling; "
    "retried every crawl.",
    "failed:Throttled": "Asked us to wait longer than a crawl does. Fewer parallel requests "
    "to that platform (SHARED_PLATFORMS).",
    "failed:CrawlDenied": "Unspecific denial; crawls before 30 Nov 2026 also filed robots.txt "
    "and throttling here. The next crawl says which.",
    "failed:MovedAway": "Redirects to another site for good (a www. twin is followed since "
    "30 Nov 2026). Register the target (make add).",
    "failed:HTTPStatusError": "The board answered an error; 404/410 twice disables it.",
    "partial:robots_disallowed": "Start page read, pages behind it disallowed by robots.txt. "
    "Those without an open job are listed to ask.",
    "skipped:PlatformBlocked": "Not requested in its last crawl: the platform its boards share "
    "had answered 403. Jobs shown are from the last crawl that got through.",
    "gone": "404/410; disabled after the second in a row.",
    "aggregator": "Names too many employers; disabled as a job portal.",
}
REFUSALS = {
    "failed:Forbidden": "answered 403",
    "failed:RobotsDisallowed": "robots.txt disallows",
    "partial:robots_disallowed": "robots.txt disallows the pages behind the start page",
}
QUIET = (
    "success",
    "partial",
    "never crawled",
    "partial:robots_disallowed",
)  # every other status is listed board by board
LISTED = 1000  # ponytail: rows per status on the page; the rest is a query away
# No recipient: addresses stay out of the repository, the mail thread is the record.
# "Wir" throughout, and no closing line: the mail program adds the signature.
MAIL_SUBJECT = "Dürfen wir Ihre Stellenanzeigen auf jobklick.it verlinken?"
MAIL_BODY = """Guten Tag,

wir betreiben jobklick.it, eine kostenlose, nicht-kommerzielle Jobsuche. Wir zeigen nur \
Titel, einen kurzen Auszug und den Link zur Originalanzeige auf Ihrer Karriereseite; \
beworben wird allein bei Ihnen.

Ihre Stellen unter {link} können wir derzeit nicht einlesen.

Dürfen wir sie abrufen? Am einfachsten ist ein Jobfeed (XML/JSON) oder \
schema.org/JobPosting auf den Anzeigenseiten. Sperrt Ihre robots.txt Crawler, genügt dort \
ein Eintrag für unseren:

User-agent: OffeneJobsuche
Allow: /

Möchten Sie das nicht, reicht eine kurze Antwort, und wir rufen Ihre Seite nicht ab.

Vielen Dank!
"""


def host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def outreach(path: Path) -> list[dict]:
    """data/outreach.txt: `link state date  # what blocks it`, one employer per line."""
    rows = []
    for line in path.read_text().splitlines() if path.exists() else ():
        fields, _, note = line.partition("#")
        if len(parts := fields.split()) >= 2 and parts[1] in STATES:
            rows.append(
                dict(link=parts[0], state=parts[1], date=" ".join(parts[2:]), note=note.strip())
            )
    return rows


def kept_out(path: Path) -> list[tuple[str, str]]:
    """data/exclusions.txt as (link, the comment lines above it)."""
    rows, why = [], []
    for line in path.read_text().splitlines() if path.exists() else ():
        if line.startswith("#"):
            why.append(line.lstrip("# "))
        elif line.strip():
            rows.append((line.split("#")[0].strip(), " ".join(why)))
            why = []
        else:
            why = []  # A blank line ends a comment block: the file header is no reason.
    return rows


def boards() -> tuple[dict, list[dict]]:
    # A board that its platform's 403 kept us from requesting keeps its old
    # companies.last_crawl_status; only its latest run says it was skipped.
    with session() as db:
        rows = db.execute(
            text("""
            select c.name, c.ats_type, c.board_url, c.enabled,
                   case when l.error_code = 'PlatformBlocked' then 'skipped:PlatformBlocked'
                        when l.error_code = 'robots_disallowed' then 'partial:robots_disallowed'
                        else coalesce(c.last_crawl_status, 'never crawled') end as status,
                   coalesce(to_char(coalesce(l.started_at, c.last_crawled_at), 'YYYY-MM-DD'), '')
                       as crawled,
                   coalesce(s.open_jobs, 0) as open_jobs, coalesce(r.best_seen, 0) as best_seen
            from companies c
            left join (select company_id, count(*) as open_jobs from job_sources
                       where closed_at is null group by 1) s on s.company_id = c.id
            left join (select company_id, max(seen_count) as best_seen, max(id) as run_id
                       from crawl_runs group by 1) r on r.company_id = c.id
            left join crawl_runs l on l.id = r.run_id
            """)
        ).mappings()
        return stored_summary(db), [dict(row) for row in rows]


def table(head: tuple, rows: list[tuple]) -> str:
    def cell(value) -> str:
        if isinstance(value, int):
            return f'<td class="n">{value:,}</td>'
        value = str(value)
        if value.startswith(("https://", "mailto:")):  # a mail draft is long: label it
            label = "Mail draft" if value[0] == "m" else value
            return f'<td><a href="{escape(value)}">{escape(label)}</a></td>'
        return f"<td>{escape(value)}</td>"

    return (
        "<table><tr>"
        + "".join(f"<th>{escape(h)}</th>" for h in head)
        + "</tr>"
        + "".join("<tr>" + "".join(map(cell, row)) + "</tr>" for row in rows)
        + "</table>"
    )


def render(summary: dict, rows: list[dict], asked: list[dict], out: list[tuple[str, str]]) -> str:
    by_status: dict[str, list[dict]] = defaultdict(list)
    by_host: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_status[row["status"]].append(row)
        by_host[host(row["board_url"])].append(row)
    funnel = [
        (
            status,
            len(group),
            sum(r["enabled"] for r in group),
            sum(r["open_jobs"] > 0 for r in group),
            sum(r["open_jobs"] for r in group),
            HINTS.get(status, ""),
        )
        for status, group in sorted(by_status.items(), key=lambda item: -len(item[1]))
    ]

    def now(link: str) -> str:
        found = by_host.get(host(link), [])
        if not found:
            return "not in the registry"
        return f"{sum(r['open_jobs'] for r in found):,} open jobs; " + ", ".join(
            sorted({r["status"] for r in found})
        )

    def draft(link: str) -> str:
        body = quote(MAIL_BODY.format(link=link))
        return f"mailto:?subject={quote(MAIL_SUBJECT)}&body={body}"

    order = {state: n for n, state in enumerate(STATES)}
    ledger = [
        (
            row["state"],
            row["date"],
            row["link"],
            row["note"],
            now(row["link"]),
            draft(row["link"]) if row["state"] == "ask" else "",
        )
        for row in sorted(asked, key=lambda row: (order[row["state"]], row["date"]))
    ]
    listed = {host(row["link"]) for row in asked} | {host(link) for link, _ in out}
    # A failed board has no open jobs to rank by: the most it ever showed in one crawl.
    # A platform's 403 is one request to the platform, not one per board behind it.
    platforms: dict[str, list[dict]] = defaultdict(list)
    for status in ("skipped:PlatformBlocked", "failed:Forbidden"):
        for r in by_status[status]:
            slot = politeness_slot(f"https://{urlsplit(r['board_url']).netloc}")
            if status[0] == "s" or slot in platforms:  # the tenant whose 403 blocked the rest
                platforms[slot].append(r)
    behind = {id(r) for group in platforms.values() for r in group}
    candidates = sorted(
        (
            r
            for s in REFUSALS
            for r in by_status[s]
            if host(r["board_url"]) not in listed
            and id(r) not in behind
            # Disallowed pages beside postings we do read (vCards, forms) need no mail.
            and not (s[0] == "p" and r["open_jobs"])
        ),
        key=lambda r: -r["best_seen"],
    )
    # Found by the crawl, so `ask` without a line in outreach.txt: one table of whom to write.
    ledger += [
        (
            "ask",
            r["crawled"],
            r["board_url"],
            f"{REFUSALS[r['status']]}; most seen: {r['best_seen']:,}",
            now(r["board_url"]),
            draft(r["board_url"]),
        )
        for r in candidates[:LISTED]
    ]
    ledger += [
        (
            "ask",
            max(r["crawled"] for r in group),
            slot,
            f"the platform answered 403; {len(group):,} boards behind it were not requested",
            f"{sum(r['open_jobs'] for r in group):,} open jobs from earlier crawls",
            draft(slot),
        )
        for slot, group in platforms.items()
        if host(slot) not in listed
    ]
    failed = "".join(
        f"<details><summary>{escape(status)}: {len(group):,} boards"
        + (f", first {LISTED:,}" if len(group) > LISTED else "")
        + "</summary>"
        + table(
            ("Board", "Type", "Link", "Most seen", "Open jobs", "Last crawl"),
            [
                (
                    r["name"],
                    r["ats_type"],
                    r["board_url"],
                    r["best_seen"],
                    r["open_jobs"],
                    r["crawled"],
                )
                for r in sorted(group, key=lambda r: -r["best_seen"])[:LISTED]
            ],
        )
        + "</details>"
        for status, group in sorted(by_status.items(), key=lambda item: -len(item[1]))
        if status not in QUIET
    )
    reading = sum(r["open_jobs"] > 0 for r in rows)
    tiles = [
        ("Open jobs", summary.get("open_jobs")),
        ("in DE/AT/CH", summary.get("default_country_jobs")),
        ("Employer names", summary.get("employer_names")),
        ("Boards with open jobs", reading),
        ("Boards without", len(rows) - reading),
    ]
    numbers = "".join(
        f"<div><dt>{escape(k)}</dt><dd>{v:,}</dd></div>" for k, v in tiles if v is not None
    )
    states = ", ".join(f"{sum(r['state'] == s for r in asked)} {s}" for s in STATES)
    return f"""<!doctype html><meta charset="utf-8"><title>jobdata: coverage</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root {{ color-scheme: light dark; font: 14px/1.45 system-ui, sans-serif; }}
body {{ margin: 24px auto; max-width: 1100px; padding: 0 16px; }}
table {{ border-collapse: collapse; width: 100%; margin: 8px 0 28px; }}
th, td {{ text-align: left; padding: 4px 10px 4px 0; border-bottom: 1px solid #8884;
  vertical-align: top; overflow-wrap: anywhere; }}
.n {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
dl {{ display: flex; flex-wrap: wrap; gap: 8px 32px; }} dd {{ margin: 0; font-size: 22px; }}
p {{ max-width: 75ch; }} summary {{ cursor: pointer; padding: 3px 0; }}
</style>
<h1>Coverage</h1>
<p>Index counts as of the last stored statistics ({escape(str(summary.get("captured_at")))});
boards as of now ({datetime.now(UTC):%Y-%m-%d %H:%M} UTC).</p>
<dl>{numbers}</dl>
<h2>Where boards are lost</h2>
{table(("Last crawl", "Boards", "Enabled", "With open jobs", "Open jobs", "Meaning"), funnel)}
<h2>Access to request</h2>
<p>In data/outreach.txt: {states}. Below them, as <code>ask</code>, every board the crawl
found refused and that is in neither outreach.txt nor exclusions.txt:
{len(candidates):,} by robots.txt or a 403 (most postings ever seen first; crawls record
this since 30 Nov 2026, earlier 403s are among failed:HTTPStatusError until re-crawled) and
{len(platforms):,} shared platforms. Once written to, give the board a line in outreach.txt.
A grant needs no switch here: the site allows <code>User-agent: OffeneJobsuche</code> in
its robots.txt or names a feed (make add). A refusal goes to make exclude.</p>
{table(("State", "Date", "Link", "What blocks it", "In the index now", "Draft"), ledger)}
<h2>Boards that failed</h2>
<p>By the outcome of the last crawl, most postings ever seen first.</p>
{failed}
<h2>Kept out ({len(out)} by hand, {len(by_status["aggregator"]):,} as job portals)</h2>
{table(("Link", "Why"), out)}
"""


def write(
    out: Path = Path("data/dashboard.html"),
    outreach_file: Path = Path("data/outreach.txt"),
    exclusions_file: Path = Path("data/exclusions.txt"),
) -> Path:
    summary, rows = boards()
    out.write_text(render(summary, rows, outreach(outreach_file), kept_out(exclusions_file)))
    return out


def demo() -> None:
    board = dict(name="a", ats_type="generic", enabled=True, best_seen=9, open_jobs=0)
    board["crawled"] = "2026-11-30"
    tenant = {**board, "status": "skipped:PlatformBlocked", "open_jobs": 2}
    denied = {**board, "status": "failed:RobotsDisallowed"}
    rows = [
        {**board, "board_url": "https://www.a.de/jobs", "status": "success", "open_jobs": 4},
        {**board, "board_url": "https://b.de/", "status": "failed:Forbidden"},
        {**denied, "board_url": "https://c.de/"},
        {**tenant, "board_url": "https://x.softgarden.io/de/vacancies"},
        {**tenant, "board_url": "https://y.softgarden.io/de/vacancies"},
        {**board, "board_url": "https://z.softgarden.io/de", "status": "failed:Forbidden"},
        {**board, "board_url": "https://d.de/karriere", "status": "partial:robots_disallowed"},
        {
            **board,
            "board_url": "https://e.de/",
            "status": "partial:robots_disallowed",
            "open_jobs": 3,
        },
    ]
    asked = [dict(link="https://a.de/", state="ask", date="2026-11-30", note="<shell>")]
    page = render({"open_jobs": 4}, rows, asked, [("https://c.de/", "portal")])
    assert "4 open jobs; success" in page  # outreach row matched to its board without www
    assert "&lt;shell&gt;" in page and "mailto:?subject=" in page
    # A 403 is asked like vector.com, in the same table; c.de is excluded and is not.
    # d.de reads nothing behind its start page and is asked too; e.de has postings and is not.
    assert "<td>answered 403; most seen: 9</td>" in page and "2 by robots.txt or a 403" in page
    # a.de, b.de, d.de and softgarden.io once: the tenant that drew its 403 is no row of its own.
    assert page.count("mailto:?subject=") == 4
    assert "3 boards behind it were not requested" in page and "4 open jobs from" in page
    assert "<summary>failed:Forbidden: 2 boards</summary>" in page
    assert "<summary>success" not in page
    assert "0 asked" in page and "1 ask," in page


if __name__ == "__main__":
    demo()
