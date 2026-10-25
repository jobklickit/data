import pytest

from jobsearch.ingestion.normalize import normalize
from jobsearch.ingestion.privacy import clean_text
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
