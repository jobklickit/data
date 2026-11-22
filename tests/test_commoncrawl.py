from jobsearch.sources.commoncrawl import boards, range_commands


def test_boards_from_cdx_lines_dedupe_and_prefer_german_personio_host():
    lines = [
        'de,personio,jobs,acme)/job/1 2026 {"languages": "deu"}',
        "com,personio,jobs,acme)/ 2026 {}",
        "com,personio,jobs,other)/ 2026 {}",
        "io,greenhouse,job-boards)/celonis/jobs/123 2026 {}",
        "io,greenhouse,boards)/embed/job_board?for=x 2026 {}",
        "io,greenhouse,boards)/hellofresh 2026 {}",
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


def test_crawl_order_interleaves_source_types():
    from types import SimpleNamespace

    from jobsearch.ingestion.crawl import interleave

    rows = [SimpleNamespace(ats_type=t, id=i) for i, t in enumerate("gggpp")]
    assert [row.ats_type for row in interleave(rows)] == list("gpgpg")


def test_crawl_imports_each_discovery_file_once(tmp_path, monkeypatch):
    from jobsearch import cli

    (tmp_path / "commoncrawl").mkdir()
    (tmp_path / "commoncrawl/CC-MAIN-2026-43.cdx").write_text("")
    (tmp_path / "join").mkdir()
    (tmp_path / "join/2026-11-20.cdx").write_text("")
    (tmp_path / "wdc/2024-12").mkdir(parents=True)
    (tmp_path / "wdc/2024-12/part_0.gz").write_bytes(b"")
    (tmp_path / "wdc/empty").mkdir()
    calls = []
    monkeypatch.setattr(cli, "discover", lambda files, source: calls.append(source) or {})
    monkeypatch.setattr(cli, "retype", dict)
    cli.discover_pending(tmp_path)
    cli.discover_pending(tmp_path)
    assert calls == ["commoncrawl:CC-MAIN-2026-43", "join:2026-11-20", "wdc:2024-12"]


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
