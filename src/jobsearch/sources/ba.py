import base64
from datetime import datetime
from urllib.parse import quote, urlencode

import httpx

from jobsearch.config import settings
from jobsearch.sources.base import CrawlResult, Fetcher, Location, SourceJob
from jobsearch.sources.http import CrawlDenied
from jobsearch.sources.urls import safe_url

BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"


class BA:
    """Disabled pending permitted access. Search response schema verified on 2026-10-23."""

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        config = settings()
        if not (config.ba_enabled and config.ba_access_confirmed):
            raise CrawlDenied("BA access has not been confirmed")
        headers = {"X-API-Key": "jobboerse-jobsuche"}
        jobs = []
        for offer in (1, 4, 34):
            for page in range(1, config.ba_page_limit + 1):
                params = urlencode(
                    dict(angebotsart=offer, wo="Baden-Württemberg", page=page, size=100)
                )
                response = await fetcher.get(BASE + "/pc/v6/jobs?" + params, headers=headers)
                data = response.json()
                rows = data["ergebnisliste"]
                for row in rows:
                    ref = row["referenznummer"]
                    code = quote(base64.b64encode(ref.encode()).decode(), safe="")
                    try:
                        detail = await fetcher.get(
                            BASE + "/pc/v4/jobdetails/" + code, headers=headers
                        )
                        raw = self.parse({**row, **detail.json()}, offer)
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code != 404:
                            raise
                        # A transient detail 404 is not evidence that a listing closed.
                        raw = self.parse(row, offer)
                    if raw:
                        jobs.append(raw)
                total = data.get("maxErgebnisse")
                if len(rows) < 100 or (total is not None and page * 100 >= total):
                    break
        # Statewide query semantics have not been live-verified. Never infer disappearance
        # from this bounded, provisional BA scope; ATS reconciliation is authoritative.
        return CrawlResult(jobs, complete=False)

    @staticmethod
    def parse(row: dict, offer: int) -> SourceJob | None:
        external = row.get("externeUrl")
        if not external:
            return None  # BA-only destinations do not meet the original-posting requirement.
        try:
            canonical = safe_url(external)
        except ValueError:
            return None
        locations = []
        for raw in row.get("stellenlokationen", []):
            address = raw.get("adresse", {})
            if address.get("region") != "BADEN_WUERTTEMBERG":
                continue
            locations.append(
                Location(
                    city=address.get("ort", ""),
                    postal_code=address.get("plz"),
                    country="DE",
                    region=address["region"],
                    lat=raw.get("breite"),
                    lon=raw.get("laenge"),
                    precision="source" if raw.get("breite") is not None else "unknown",
                    street_address=" ".join(
                        str(address.get(key) or "") for key in ("strasse", "hausnummer")
                    ).strip()
                    or None,
                )
            )
        if not locations:
            return None
        posted = row.get("datumErsteVeroeffentlichung")
        return SourceJob(
            source_job_id=row["referenznummer"],
            title=row["stellenangebotsTitel"],
            company_name=row.get("firma", ""),
            description=row.get("stellenangebotsBeschreibung", ""),
            canonical_url=canonical,
            locations=locations,
            offer_hint={1: "", 4: "ausbildung", 34: "praktikum"}[offer],
            employment_hint=" ".join(
                label
                for key, label in (
                    ("arbeitszeitVollzeit", "Vollzeit"),
                    ("arbeitszeitTeilzeitFlexibel", "Teilzeit"),
                )
                if row.get(key)
            ),
            posted_at=datetime.fromisoformat(posted.replace("Z", "+00:00")) if posted else None,
            is_staffing_agency=row.get("zeitarbeit"),
        )
