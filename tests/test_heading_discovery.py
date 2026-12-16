import json
import sys

import pytest

from jobsearch.heading_discovery import diagnose, discover, main


def doc(text, company="Example"):
    return {"description_text": text, "company_name": company}


def test_rank_by_distinct_listings_and_companies():
    docs = {
        "a": doc("Was bringen Sie mit?\nTeamgeist\nWas bringen Sie mit?\nNeugier"),
        "b": doc("WAS BRINGEN SIE MIT:\nSQL", " example "),
        "c": doc("Aufgaben\nTesten\nWas bringen Sie mit:\nPython", "Another"),
        "d": doc("Was du bei uns lernst:\nLesen"),
    }
    result = discover(docs)
    assert result["headings"] == [
        dict(
            heading="was bringen sie mit",
            jobs=3,
            employers=2,
            fallback=2,
            hint="requirements",
            examples=["a", "b", "c"],
        )
    ]
    assert result["listings"]["c"]["status"] == "tasks_only"
    assert result["listings"]["d"]["candidates"]["was du bei uns lernst"]["hint"] == "tasks"
    assert result["headings"] == discover(dict(reversed(docs.items())))["headings"]


def test_unknown_before_list_and_exclusions():
    row = diagnose(
        doc(
            "Unser Alltag\n• Tests schreiben\n• Code prüfen\nTelefon: 1234\n"
            "Verantwortungsbewusstsein und Zuverlässigkeit\n"
            "Aufgaben\nTesten\nProfil\nNeugier\nWir bieten\nRabatte"
        )
    )
    assert row["status"] == "both"
    assert row["candidates"] == {
        "unser alltag": dict(line=1, hint="unknown", signals=["before_list"])
    }
    assert row["known"] == {"tasks": 1, "requirements": 1, "other": 1}


def test_fallback_diagnostics():
    docs = {
        "a": doc("Filter\nSuchen\nAbstand\nWas bringen Sie mit?\nTest"),
        "b": doc("Aufgaben\nProfil\nBenefits\nRabatte"),
        "c": doc("Heute " * 60),
        "d": doc("Wir bieten\nRabatte"),
    }
    result = discover(docs, min_jobs=1)
    assert result["statuses"] == {"fallback": 4}
    assert result["headings"] == []
    assert result["fallback_flags"] == dict(
        possible_search_page=1,
        short_text=3,
        possible_unknown_heading=1,
        empty_section=1,
        few_line_breaks=1,
        only_stop_headings=1,
    )


def test_cli_keeps_snapshot_and_refuses_overwrite(tmp_path, monkeypatch):
    snapshot = tmp_path / "snapshot.json"
    data = {"docs": {"one": doc("Aufgaben\nCode prüfen")}}
    snapshot.write_text(json.dumps(data))
    monkeypatch.setattr(sys, "argv", ["discover", "--snapshot", str(snapshot)])
    main()
    assert json.loads((tmp_path / "headings.json").read_text())["statuses"] == {"tasks_only": 1}
    with pytest.raises(SystemExit):
        main()
    assert json.loads(snapshot.read_text()) == data


def test_creative_heading_stays_unclassified():
    row = diagnose(doc("Hier zeigst du, was du drauf hast:\nObst präsentieren"))
    assert row["candidates"]["hier zeigst du, was du drauf hast"]["hint"] == "unknown"
