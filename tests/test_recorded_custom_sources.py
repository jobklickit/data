"""Small recorded employer metadata fixtures; no live network calls."""

from datetime import UTC, datetime
from pathlib import Path

from jobsearch.sources.schemaorg import parse_document

URL = (
    "https://jobs.christophsbad-klinikgruppe.de/jobposting/a2a33b2ca48733726e43aafb3ab7bfaddb0a8901"
)


def test_recorded_employer_jsonld_preserves_original_metadata_without_fabricated_pay():
    fixture = Path(__file__).parent / "fixtures" / "christophsbad_jobposting.html"
    document = parse_document(
        fixture.read_bytes(),
        URL,
        "Christophsbad Klinikgruppe",
        now=datetime(2026, 10, 24, tzinfo=UTC),
    )

    assert document.recognized and document.complete
    assert len(document.jobs) == 1
    job = document.jobs[0]
    assert job.source_job_id == "a2a33b2ca48733726e43aafb3ab7bfaddb0a8901"
    assert job.title == "Praktikum Verwaltung (m/w/d)"
    assert job.company_name == "Christophsbad GmbH & Co. Fachkrankenhaus KG"
    assert job.canonical_url == URL
    assert len(job.description.split()) == 8
    assert [(loc.city, loc.postal_code, loc.country.lower()) for loc in job.locations] == [
        ("Göppingen", "73035", "de")
    ]
    assert [(loc.lat, loc.lon) for loc in job.locations] == [(48.7012774, 9.6422155)]
    assert job.salary_min is None and job.salary_max is None
