from jobsearch.sources.commoncrawl import boards, range_commands


def test_boards_from_cdx_lines_dedupe_and_prefer_german_personio_host():
    lines = [
        'de,personio,jobs,acme)/job/1 2026 {"languages": "deu"}',
        "com,personio,jobs,acme)/ 2026 {}",
        "com,personio,jobs,other)/ 2026 {}",
        "io,greenhouse,job-boards)/celonis/jobs/123 2026 {}",
        "io,greenhouse,boards)/embed/job_board?for=x 2026 {}",
        "io,greenhouse,boards)/hellofresh 2026 {}",
        "io,greenhouse,eu,job-boards)/avatrgmbh/jobs/4 2026 {}",
        "com,example)/careers 2026 {}",
    ]
    softgarden = boards(
        [
            "de,softgarden,career,hoenle)/jobs.feed.json 2026 {}",
            "io,softgarden,zmvz-nord)/job/67580912/zfa 2026 {}",
            "io,softgarden,zmvz-nord)/robots.txt 2026 {}",
            "io,softgarden,idle)/sign-in 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in softgarden] == [
        ("softgarden", "https://hoenle.career.softgarden.de/jobs.feed.json"),
        ("softgarden", "https://zmvz-nord.softgarden.io/de/vacancies"),
    ]
    assert [(b.ats_type, b.slug, b.board_url) for b in boards(lines)] == [
        (
            "greenhouse",
            "avatrgmbh",
            "https://boards-api.greenhouse.io/v1/boards/avatrgmbh/jobs?content=true",
        ),
        (
            "greenhouse",
            "celonis",
            "https://boards-api.greenhouse.io/v1/boards/celonis/jobs?content=true",
        ),
        (
            "greenhouse",
            "hellofresh",
            "https://boards-api.greenhouse.io/v1/boards/hellofresh/jobs?content=true",
        ),
        ("personio", "acme", "https://acme.jobs.personio.de/xml?language=de"),
        ("personio", "other", "https://other.jobs.personio.com/xml?language=de"),
    ]


def test_range_commands_include_block_before_prefix(tmp_path):
    index = tmp_path / "cluster.idx"
    index.write_text(
        "com,example)/ 1\tcdx-00001.gz\t0\t100\t1\n"
        "com,personio,jobs,b)/ 1\tcdx-00001.gz\t100\t50\t2\n"
        "com,zzz)/ 1\tcdx-00001.gz\t150\t50\t3\n"
    )
    commands = range_commands(index, "CC-MAIN-2026-43")
    # Blocks before and at the prefixes are adjacent: one range.
    assert "curl -sSf -r 0-199 " in commands[0] and len(commands) == 1
    assert commands[0].startswith("echo '[1/1] cdx-00001.gz") and ">&2;" in commands[0]
    assert all("CC-MAIN-2026-43/indexes/cdx-00001.gz" in command for command in commands)


def test_boards_on_a_shared_host_never_hold_up_the_others(monkeypatch, caplog):
    """More boards wait for one API host than there are workers; every board with a host
    of its own still finishes while the shared host answers nothing."""
    import asyncio
    from contextlib import asynccontextmanager, contextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock

    from jobsearch.ingestion import crawl as module

    def board(n, url):
        return SimpleNamespace(id=n, name=url, ats_type="x", board_url=url)

    shared = [board(n, f"https://api.vendor.example/boards/{n}") for n in range(40)]
    tenants = [board(100 + n, f"https://t{n}.softgarden.io/") for n in range(40)]
    own = [board(200 + n, f"https://jobs.employer{n}.example/") for n in range(40)]
    queues = module.lanes(shared + tenants + own)
    assert [list(queue) for queue in queues] == [own, shared, tenants]

    done, vendor_answers = [], asyncio.Event()

    async def crawl_board(client, config, position, total, company, timings):
        timings["http"] = 1.5
        timings["save"] = 0.125
        if company in own:
            done.append(company)
            if len(done) == len(own):
                vendor_answers.set()
        else:
            await vendor_answers.wait()
        if company in shared:
            return {"status": "failed"}
        return {"status": "success", "seen": 2, "accepted": 1 if company in own else None}

    @contextmanager
    def database():
        yield Mock(**{"execute.return_value": shared + tenants + own})

    @asynccontextmanager
    async def client(*args, **kwargs):
        yield None

    config = SimpleNamespace(
        crawl_empty_max_days=28,
        crawl_stable_max_hours=72,
        crawl_db_concurrency=1,
        crawl_global_concurrency=1,
    )
    monkeypatch.setattr(module, "session", database)
    monkeypatch.setattr(module, "settings", lambda: config)
    monkeypatch.setattr(module, "expire_stored_sources", lambda db: 0)
    monkeypatch.setattr(module, "dropped", lambda db: set())
    monkeypatch.setattr(module, "Validators", lambda: None)
    monkeypatch.setattr(module, "PoliteClient", client)
    monkeypatch.setattr(module, "crawl_board", crawl_board)
    caplog.set_level("INFO", logger=module.__name__)
    report = asyncio.run(asyncio.wait_for(module.crawl_all(), timeout=5))
    assert "Crawl limits: HTTP=1, DB=1" in caplog.text
    assert "boards/min" in caplog.text
    assert "Mean seconds per board: HTTP 1.500" in caplog.text
    assert "persistence 0.125" in caplog.text
    assert "Completed 100/120 boards" in caplog.text
    assert "Completed 120/120 boards, 160 jobs seen, 40 accepted" in caplog.text
    assert "'failed': 40" in caplog.text
    assert len(report) == 120 and len(done) == len(own)


def test_extract_reads_each_input_once_into_one_registry(tmp_path, monkeypatch):
    import gzip
    import zipfile

    import yaml

    from jobsearch import cli
    from jobsearch.sources import commoncrawl, urls

    root, out, exclusions = tmp_path / "sources", tmp_path / "sources.yaml", tmp_path / "ex.txt"
    (root / "commoncrawl").mkdir(parents=True)
    (root / "join").mkdir()
    (root / "wdc/2024-12").mkdir(parents=True)
    (root / "wdc/empty").mkdir()
    (root / "links.txt").write_text(
        "# kept by hand; see https://www.ignored.de/ in a comment\n"
        "https://karriere.example.de/sitemap.xml  # Example\n"
    )
    exclusions.write_text("# reposts others' jobs\nhttps://jobs.lever.co/jobgether\n")
    (root / "commoncrawl/CC-MAIN-2026-43.cdx").write_text(
        "co,lever,jobs)/jobgether/1 2026 {}\n"  # excluded
        "co,lever,jobs)/acme/1 2026 {}\n"
        "de,example,karriere)/ 2026 {}\n"  # its host is a link kept by hand
        "de,other,karriere)/ 2026 {}\n"
    )
    with zipfile.ZipFile(root / "join/2026-11-20.cdx.zip", "w") as archive:
        archive.writestr("2026-11-20.cdx", "com,join)/companies/bring\n")
    with gzip.open(root / "wdc/2024-12/part_0.gz", "wt") as handle:
        handle.write("")

    reads = []
    boards = commoncrawl.boards

    def counted(lines):  # a document asks per link, with a list; a CDX file is a stream
        reads.extend([1] * (not isinstance(lines, list)))
        return boards(lines)

    monkeypatch.setattr(commoncrawl, "boards", counted)
    first = cli.extract(root, out, exclusions)
    assert first["added"] == {
        "txt:links": 1,
        "commoncrawl:CC-MAIN-2026-43": 2,
        "join:2026-11-20": 1,
        "wdc:2024-12": 0,
    }
    registry = yaml.safe_load(out.read_text())

    def listed():
        return [
            (row["discovery_source"], row["board_url"])
            for row in yaml.safe_load(out.read_text())["boards"]
        ]

    assert listed() == [
        ("txt:links", "https://karriere.example.de/sitemap.xml"),
        ("commoncrawl:CC-MAIN-2026-43", "https://karriere.other.de/"),
        ("commoncrawl:CC-MAIN-2026-43", "https://api.lever.co/v0/postings/acme?mode=json"),
        ("join:2026-11-20", "https://join.com/companies/bring"),
    ]
    assert out.read_text().count("\n- {") == 4  # one line per board
    again = cli.extract(root, out, exclusions)
    assert len(reads) == 2 and again["boards"] == 4  # each CDX file was read once
    assert yaml.safe_load(out.read_text()) == registry

    # A board excluded later leaves the registry and is not found again; a host blocked
    # later stays listed (seed skips it) without stopping the run. A link added later joins.
    exclusions.write_text("https://jobs.lever.co/jobgether\nhttps://join.com/companies/bring\n")
    monkeypatch.setattr(urls, "BLOCKED_DOMAINS", urls.BLOCKED_DOMAINS | {"other.de"})
    with (root / "links.txt").open("a") as handle:
        handle.write("https://jobs.example.org/search/?q=&locationsearch=\n")
    later = cli.extract(root, out, exclusions)
    # The empty WDC release has no row to show it was read, so it is read again.
    assert later == {"boards": 4, "added": {"txt:links": 1, "wdc:2024-12": 0}}
    assert "companies/bring" not in out.read_text() and "karriere.other.de" in out.read_text()
    assert "board_url: 'https://jobs.example.org/search/'" in out.read_text()
    # Files named on the command line are read even into a source that has rows.
    stream = tmp_path / "more.cdx"
    stream.write_text("co,lever,jobs)/zeta/1 2026 {}\n")
    named = cli.extract(root, out, exclusions, [stream], "commoncrawl:CC-MAIN-2026-43")
    assert named["added"] == {"commoncrawl:CC-MAIN-2026-43": 1}

    # A database export: its rows keep their source, a site excluded by host stays out, and
    # a career host the database reads through its vendor feed is listed as that feed.
    exclusions.write_text("https://flagma.ch\n")
    (root / "database.csv").write_text(
        "name,ats_type,board_url,discovery_source\n"
        "Zeta,lever,https://api.lever.co/v0/postings/zeta?mode=json,commoncrawl:CC-MAIN-2026-43\n"
        '"Old, Inc",greenhouse,https://boards-api.greenhouse.io/v1/boards/old/jobs?content=true,'
        "commoncrawl:CC-MAIN-2026-39\n"
        "Flagma,generic,https://jobs.flagma.ch/,wdc:2024-12\n"
        "Example,recruitee,https://jobs.example.org/api/offers/,txt:links\n"
    )
    assert cli.extract(root, out, exclusions)["added"]["csv:database"] == 2
    assert ("commoncrawl:CC-MAIN-2026-39", "Old, Inc") in [
        (row["discovery_source"], row["name"]) for row in yaml.safe_load(out.read_text())["boards"]
    ]
    assert [url for _, url in listed() if "example.org" in url] == [
        "https://jobs.example.org/api/offers/"
    ]
    assert cli.extract(root, out, exclusions)["added"]["csv:database"] == 0


def test_add_says_what_became_of_the_link(tmp_path):
    from jobsearch import cli

    root, out, exclusions = tmp_path / "sources", tmp_path / "sources.yaml", tmp_path / "ex.txt"
    exclusions.write_text("https://flagma.ch\n")

    checked = []

    def check(ats_type, board_url):
        checked.append((ats_type, board_url))
        return (0, "no jobs found") if "leer" in board_url else (3, "3 jobs found")

    def add(link, **options):
        return cli.add(link, root, out, exclusions, check=check, **options)

    assert add("https://sipgate.jobs.personio.de/job/1") == (
        "Check: 3 jobs found.\n"
        "Added: https://sipgate.jobs.personio.de/xml?language=de (read as personio)."
    )
    assert add(" karriere.example.de/stellen ") == (
        "Check: 3 jobs found.\nAdded: https://karriere.example.de/stellen (read as website)."
    )
    assert add("https://sipgate.jobs.personio.de/") == (
        "Not added: https://sipgate.jobs.personio.de/xml?language=de is already listed "
        "(from txt:links).\nCheck: 3 jobs found."
    )
    # What is checked then is the board that is read, not the link refused.
    assert add("https://karriere.example.de/") == (
        "Not added: https://karriere.example.de/ is on a host already read as "
        "https://karriere.example.de/stellen (from txt:links).\nCheck: 3 jobs found."
    )
    assert checked[-1] == ("generic", "https://karriere.example.de/stellen")
    # A site without jobs joins only when told so.
    assert add("https://leer.example.org/jobs").startswith(
        "Not added: https://leer.example.org/jobs: no jobs found."
    )
    assert "leer" not in (root / "links.txt").read_text()
    assert add("https://leer.example.org/jobs", anyway=True).endswith("(read as website).")
    # A Workday link's filter is lost (Lindt, Dec 2026), and so is what follows a "#".
    for link in (
        "https://x.wd103.myworkdayjobs.com/de-DE/S?hiringCompany=1",
        "https://y.de/j#zip=1",
    ):
        assert add(link).startswith("Note: only https://")
    assert add("https://jobs.flagma.ch/x") == (
        "Not added: https://jobs.flagma.ch/x is excluded in data/exclusions.txt."
    )
    assert add("https://www.stepstone.de/jobs").startswith("Not added: not a link")
    assert (root / "links.txt").read_text().splitlines() == [
        "https://sipgate.jobs.personio.de/job/1",
        "https://karriere.example.de/stellen",
        "https://leer.example.org/jobs",
        "https://x.wd103.myworkdayjobs.com/de-DE/S?hiringCompany=1",
        "https://y.de/j#zip=1",
    ]


def test_exclude_keeps_a_board_out_and_says_so(tmp_path):
    from jobsearch import cli

    root, out, exclusions = tmp_path / "sources", tmp_path / "sources.yaml", tmp_path / "ex.txt"
    exclusions.write_text("")
    for link in ("https://karriere.example.de/stellen", "https://sipgate.jobs.personio.de/"):
        cli.add(link, root, out, exclusions, check=lambda *_: (1, "1 job found"))

    assert cli.exclude("example.de", "Reposts", root, out, exclusions) == (
        "Excluded: https://example.de/; 1 left the registry."
    )
    assert "# Reposts (" in exclusions.read_text()
    assert [row["board_url"] for row in cli.registry(out, exclusions)[0]] == [
        "https://sipgate.jobs.personio.de/xml?language=de"
    ]
    assert cli.exclude("https://jobs.example.de/x", "again", root, out, exclusions) == (
        f"Already excluded in {exclusions}."
    )
    assert cli.exclude("https://www.stepstone.de/jobs", "x", root, out, exclusions).startswith(
        "Not excluded"
    )


def test_document_boards_are_the_links_a_text_names():
    from jobsearch.cli import document_boards

    text = (
        "A. Handte GmbH  info(at)ahandte.de  www.ahandte.de\n"
        "Again: http://ahandte.de. www.stepstone.de www. localhost www.x\n"
        "https://Pulvermueller.de/karriere/stellenangebote?page=2#top\n"
        "https://sipgate.jobs.personio.de/job/123?language=de\n"
        "https://job-boards.greenhouse.io/hellofresh/jobs/1\n"
        "https://jobs.bbraun.com/search/?q=&locationsearch=\n"
        "https://jobs.caritas-hamm.de/sitemap.xml https://karriere.example.de\n"
        "https://agilent.wd5.myworkdayjobs.com/en-US/Agilent_Careers/job/DE-Waldbronn/X_1\n"
        "https://agilent.wd5.myworkdayjobs.com/Agilent_Careers\n"
        f"https://x.wd103.myworkdayjobs.com/de-DE/Jobs?hiringCompany={'6e' * 16}&source=abc\n"
    )
    assert [(board.ats_type, board.board_url) for board in document_boards(text)] == [
        ("generic", "https://www.ahandte.de/"),
        ("generic", "https://pulvermueller.de/karriere/stellenangebote"),
        ("personio", "https://sipgate.jobs.personio.de/xml?language=de"),
        ("greenhouse", "https://boards-api.greenhouse.io/v1/boards/hellofresh/jobs?content=true"),
        ("generic", "https://jobs.bbraun.com/search/"),
        ("generic", "https://jobs.caritas-hamm.de/sitemap.xml"),
        ("generic", "https://karriere.example.de/"),
        ("generic", "https://agilent.wd5.myworkdayjobs.com/"),
        # Its own list, filter included; not where the link was found (`source`).
        ("workday", f"https://x.wd103.myworkdayjobs.com/Jobs?hiringCompany={'6e' * 16}"),
    ]


def test_a_directory_homepage_becomes_the_career_hosts_beside_it(monkeypatch):
    from jobsearch import cli
    from jobsearch.cli import career_hosts, document_boards

    dns = {
        "careers.agilent.com": "1.1.1.1",
        "karriere.acme.de": "2.2.2.2",
        "careers.acme.de": "2.2.2.2",  # an alias of karriere.
        "jobs.acme.de": "2.2.2.3",
    }

    def resolve(host):
        if host.endswith(".wild.de"):  # a zone that answers for every name
            return host, [], ["9.9.9.9"]
        if host not in dns:
            raise OSError
        return host, [], [dns[host]]

    monkeypatch.setattr(cli.socket, "gethostbyname_ex", resolve)
    found = document_boards(
        "www.agilent.com www.acme.de/de/ www.nothing.de www.wild.de www.other.de/kontakt "
        "https://jobs.bbraun.com/ https://firma.de/karriere https://acme.jobs.personio.de/"
    )
    assert [board.board_url for board in career_hosts(found)] == [
        "https://careers.agilent.com/",
        "https://karriere.acme.de/",
        "https://jobs.acme.de/",
        "https://jobs.bbraun.com/",  # a job host, a page and an ATS board stay as named
        "https://firma.de/karriere",
        "https://acme.jobs.personio.de/xml?language=de",
    ]


def test_boards_without_possibly_european_jobs_are_rechecked_weekly_only():
    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql

    from jobsearch.db.models import Company
    from jobsearch.ingestion.crawl import recently_outside_europe
    from jobsearch.ingestion.geocode import EUROPE

    sql = str(
        select(Company.id)
        .where(recently_outside_europe())
        .compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "job_locations.country IN (" in sql and "'DE'" in sql and "'PL'" in sql
    assert "'US'" not in sql
    assert "job_locations.country = ''" in sql  # unknown country: maybe Europe, keep crawling
    assert "NOT (EXISTS (SELECT * \nFROM job_locations" in sql  # no workplace: keep crawling
    assert {"DE", "AT", "CH", "GB", "NO"} <= EUROPE and "US" not in EUROPE
    from jobsearch.ingestion.crawl import crawlable

    selected = str(
        select(Company.id)
        .where(crawlable())
        .compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    assert "IS NOT true" in selected  # NULL for never-crawled boards must not exclude them


def test_career_paths_on_main_domains_need_two_urls_and_prefer_the_list_path():
    found = boards(
        [
            "de,pulvermueller)/karriere 2026 {}",
            "de,pulvermueller)/karriere/ausbildung 2026 {}",
            "de,pulvermueller)/karriere/stellenangebote/anlagenmechaniker-shk 2026 {}",
            "de,blog-example,www)/karriere-tipps 2026 {}",
            "de,lonely)/jobs 2026 {}",
            "at,firma,www)/jobs/123 2026 {}",
            "at,firma,www)/jobs/456 2026 {}",
            "de,stepstone,www)/jobs/a 2026 {}",
            "de,stepstone,www)/jobs/b 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in found] == [
        ("generic", "https://pulvermueller.de/karriere/stellenangebote"),
        ("generic", "https://www.firma.at/jobs"),
    ]


def test_career_hosts_of_blocked_job_boards_are_never_registered():
    found = boards(
        [
            "de,meinestadt,jobs)/ 2026 {}",  # meinestadt.de is blocked, so is its job host
            "de,volksstimme,jobs)/stellenangebote/pflege 2026 {}",  # a newspaper's job market
            "de,caritas-hamm,jobs)/ 2026 {}",
            "de,myjobs)/jobs/a 2026 {}",  # ends in "jobs.de" but is not below it
            "de,myjobs)/jobs/b 2026 {}",
        ]
    )
    assert [b.board_url for b in found] == [
        "https://jobs.caritas-hamm.de/",
        "https://myjobs.de/jobs",
    ]
