import pytest

from jobsearch.ingestion.normalize import normalize
from jobsearch.ingestion.privacy import clean_text, strip_shortcodes
from jobsearch.sources.base import Location, SourceJob
from jobsearch.sources.urls import safe_url


def job(title="Ausbildung Fachinformatiker (m/w/d)", **kwargs):
    return SourceJob(
        "1",
        title,
        "Test GmbH",
        "<p>Computer installieren.</p>",
        "https://example.org/jobs/1",
        **kwargs,
    )


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Duales Studium Informatik", "dual"),
        ("Ausbildung Mechatroniker", "ausbildung"),
        ("Werkstudent IT", "werkstudent"),
        ("Internship Design", "praktikum"),
        ("Trainee Logistik", "trainee"),
        ("Senior Developer", "job"),
    ],
)
def test_offer_types(title, expected):
    normalized = normalize(job(title), "personio", [Location("Berlin", country="DE")])
    assert normalized.fields["offer_type"] == expected
    assert normalized.fields["entry_level"] == (expected != "job")


def test_contacts_removed_before_hash_snippet_and_snapshot():
    raw = job()
    raw.description = (
        "<p>Computer installieren, jobs@example.org.</p>"
        "<h2>Deine Ansprechpartnerin</h2><p>Erika Beispiel</p>"
        "<p>erika.beispiel@example.org +49 30 12345678</p>"
    )
    cleaned = normalize(raw, "personio", [Location("Berlin", country="DE")])
    assert "Erika" not in str(cleaned.snapshot())
    assert "erika.beispiel" not in str(cleaned.snapshot())
    assert "+49" not in str(cleaned.snapshot())
    assert "jobs@example.org" in cleaned.fields["description_text"]


def test_personal_email_phone_and_active_content_removed():
    text = clean_text("<script>secret()</script><p>IT max@example.org +49 30 12345678</p>")
    assert text == "IT"


def test_ansprechperson_contact_heading_is_removed_before_generic_snapshot_and_snippet():
    raw = job()
    raw.description = (
        "<p>Praktikum in der Verwaltung.</p><h2>Ansprechperson</h2><p>Erika Beispiel</p>"
    )
    cleaned = normalize(raw, "generic", [Location("Göppingen", country="DE")])
    assert "Praktikum in der Verwaltung" in cleaned.fields["snippet"]
    assert "Erika" not in str(cleaned.snapshot())


def test_metadata_changes_invalidate_hash():
    a = normalize(job(), "personio", [Location("Berlin", country="DE")])
    b = normalize(job(remote_hint="remote"), "personio", [Location("Berlin", country="DE")])
    assert a.fields["exact_hash"] == b.fields["exact_hash"]
    assert a.fields["content_hash"] != b.fields["content_hash"]


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.linkedin.com/a",
        "https://de.indeed.com/a",
        "https://www.stepstone.de/a",
        "https://localhost/",
        "https://127.0.0.1/",
        "http://example.org/",
        "https://user:secret@example.org/",
        "https://example.org:8443/",
    ],
)
def test_reject_unsafe_or_commercial_destinations(url):
    with pytest.raises(ValueError):
        safe_url(url)


def test_remove_tracking_keep_job_identity():
    assert safe_url("https://example.org/careers?gh_jid=12&utm_source=x#apply") == (
        "https://example.org/careers?gh_jid=12"
    )


def test_titles_lose_decorative_symbols_but_keep_names_and_brackets():
    from jobsearch.ingestion.normalize import clean_title

    assert clean_title("➥ Rettungssanitäter (m/w/d) ab 01.04.2027") == (
        "Rettungssanitäter (m/w/d) ab 01.04.2027"
    )
    assert clean_title("🚀 Sales Manager – Berlin ✨") == "Sales Manager – Berlin"
    assert clean_title("★ | Werkstudent IT") == "Werkstudent IT"
    assert clean_title("(Senior) Engineer 360° C++/C#") == "(Senior) Engineer 360° C++/C#"
    assert clean_title("[Ausbildung] Koch") == "[Ausbildung] Koch"
    assert clean_title(
        "Ausbildung zum An\u00adla\u00adgen\u00adme\u00adcha\u00adni\u00adker SHK"
    ) == ("Ausbildung zum Anlagenmechaniker SHK")


def test_location_text_keeps_offices_outside_supported_countries():
    from jobsearch.ingestion.normalize import normalize
    from jobsearch.sources.base import Location, SourceJob

    raw = SourceJob(
        source_job_id="2844992",
        title="Junior Business Development Manager (m/w/d) Italien in Kopenhagen",
        company_name="Brüning Group Danmark ApS",
        description="Aufgaben",
        canonical_url="https://example.jobs.personio.de/job/2844992",
        locations=[Location("Dänemark Remote"), Location("Bremen"), Location("Rom, Italien")],
    )
    resolved = [Location("Bremen", country="DE", region="DE-HB")]
    assert normalize(raw, "personio", resolved).fields["location_text"] == (
        "Bremen; Dänemark Remote; Rom, Italien"
    )


def test_snippet_starts_at_the_tasks_and_keeps_line_breaks():
    from jobsearch.ingestion.normalize import SNIPPET, snippet

    ad = (
        "Wer wir sind\nWir sind Marktführer seit 30 Jahren.\n"
        "Ihre Aufgaben\nLogdaten auswerten\nKI-Ansätze bewerten\nIhr Profil\nStudium"
    )
    assert snippet(ad) == "Logdaten auswerten\nKI-Ansätze bewerten\nIhr Profil\nStudium"
    # The heading can share its line with the first task.
    shared = "Über uns\nTolles Team\nDeine Aufgaben: Recherche und Bewertung"
    assert snippet(shared) == "Recherche und Bewertung"
    assert snippet("Was dich erwartet\nCode schreiben").startswith("Code schreiben")
    # jobs.msf.de: the heading is the ad's own, in lower case and with two nouns.
    msf = "MSF is a relief organisation.\nPharmacist\ntasks and responsibilities\nOrder medicines"
    assert snippet(msf) == "Order medicines"
    for heading in ("Your tasks and responsibilities:", "Key Responsibilities", "What you’ll do"):
        assert snippet(f"About us\n{heading}\nWrite code") == "Write code"
    assert snippet("About us\nDuties as assigned") == "About us\nDuties as assigned"
    # Without a tasks heading: from the start, as before.
    assert snippet("Wir suchen dich\nfür unser Team") == "Wir suchen dich\nfür unser Team"
    # A mention inside a sentence is no heading.
    sentence = "Wir übernehmen Aufgaben im Team\nMehr"
    assert snippet(sentence) == sentence
    long = snippet("Ihre Aufgaben\n" + "Software entwickeln und testen. " * 30)
    assert len(long) <= SNIPPET + 2 and long.endswith(" …") and "  " not in long
    cut = snippet("Ihre Aufgaben\n" + "x" * 270 + "\nIhr Profil\nStudium")
    assert cut == "x" * 270 + " …"  # the cut-off next heading isn't left dangling


def test_nul_inside_a_word_is_dropped():
    # karriere.autoklaiber.de; PostgreSQL text cannot hold it (Dec 2026).
    assert clean_text("<p>Fachgerechte Ausf\x00ührung</p>") == "Fachgerechte Ausführung"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # regional-personal.at, Jan 2027: escaped HTML between WPBakery tags. The encoded block
        # alone filled the embedding's window, and a crane operator matched "Migräne".
        (
            '&lt;p&gt;[vc_row type="in_container" bg_color="#122945"][vc_column width="1\\/2"]'
            "&lt;/p&gt;&lt;h1&gt;[job_title]&lt;/h1&gt;[vc_raw_html]JTNDdWwlMjBjbGFzcw==[/vc_raw_html]"
            "[vc_column_text]&lt;p&gt;Wir suchen einen Kranführer.&lt;/p&gt;[/vc_column_text]"
            "[/vc_column][/vc_row]",
            "Wir suchen einen Kranführer.",
        ),
        # Divi and Fusion, also with typographic quotes and a self-closing tag.
        (
            "[et_pb_section fb_built=”1″][et_pb_text]Maschinen warten[/et_pb_text]"
            "[fusion_separator style_type=“none” /][/et_pb_section]",
            "Maschinen warten",
        ),
        ("[highlight]Aufgaben[/highlight] Kunden beraten", "Aufgaben\nKunden beraten"),
        # A heading in an attribute stays, a button's label does not.
        (
            "[vc_custom_heading text=\"Ihre Aufgaben\" title_color='x'][vc_column_text]Kran führen"
            '[/vc_column_text][nectar_btn text="Jetzt bewerben!"]',
            "Ihre Aufgaben\nKran führen",
        ),
    ],
)
def test_page_builder_markup_is_removed(raw, expected):
    assert clean_text(raw) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Entwickler [m/w/d] [Remote]",
        "Techniker [all_genders]",
        "Gehalt [brutto = 3000 €]",
        "Kenntnisse in Java [optional], Python [/]",
        "Offene Klammer [vc_row type=",
    ],
)
def test_brackets_an_employer_wrote_stay(text):
    assert strip_shortcodes(text) == text


@pytest.mark.parametrize(
    "heading",
    [
        '[vc_custom_heading text="Ihr Ansprechpartner"]',
        '[vc_custom_heading text="Kontakt"]',
        '[vc_tta_section tab_id="1" title="Bei Fragen hilft"]',
        '[nectar_btn text="Frau Muster anrufen"]',
        '[team_member subtitle="Dein Kontakt"]',
    ],
)
def test_a_contact_heading_in_a_shortcode_still_ends_the_ad(heading):
    ad = f"[vc_row][vc_column_text]Kran führen.[/vc_column_text]{heading}"
    ad += "[vc_column_text]Alex Muster[/vc_column_text][/vc_row]"
    assert clean_text(ad) == "Kran führen."


@pytest.mark.parametrize(
    "text",
    [
        '[a b="' + " " * 200_000,
        "[a" + " " * 200_000,
        "[a " + "=" * 200_000,
        '[a b="' * 30_000,
        "[vc_raw_html]" * 20_000,
        '[a b="' + "text=“" * 30_000 + '"]',
        '[a b="' + "text " * 40_000 + '"]',
    ],
    ids=range(7),
)
def test_shortcode_search_stays_linear(text):
    import time

    started = time.perf_counter()
    strip_shortcodes(text)
    assert time.perf_counter() - started < 1
