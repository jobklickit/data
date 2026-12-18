"""Small server-rendered search view models, using public metadata and actual ranks."""

from decimal import Decimal
from urllib.parse import urlencode

from jobsearch.attributes import TAXONOMY
from jobsearch.search import REGION_LABELS, SearchFilters

OFFERS = {
    "job": "Arbeit",
    "ausbildung": "Ausbildung",
    "dual": "Duales Studium",
    "praktikum": "Praktikum",
    "werkstudent": "Werkstudent",
    "trainee": "Trainee",
}
REMOTE = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "Vor Ort", "unknown": "k. A."}
EMPLOYMENT = {"full_time": "Vollzeit", "part_time": "Teilzeit"}
SORT_OPTIONS = [
    ("relevance", "Beste Passung"),
    ("last_seen", "Zuletzt gesehen"),
    ("title_asc", "Stelle A–Z"),
    ("title_desc", "Stelle Z–A"),
    ("company_asc", "Arbeitgeber A–Z"),
    ("company_desc", "Arbeitgeber Z–A"),
    ("location_asc", "Ort A–Z"),
    ("location_desc", "Ort Z–A"),
    ("remote_asc", "Arbeitsmodell A–Z"),
    ("remote_desc", "Arbeitsmodell Z–A"),
    ("salary_asc", "Gehalt aufsteigend"),
    ("salary_desc", "Gehalt absteigend"),
]


def table_sort_controls(filters: SearchFilters) -> dict:
    controls = {}
    for key, label in [
        ("rank", "Passung"),
        ("title", "Stelle"),
        ("company", "Arbeitgeber"),
        ("location", "Ort"),
        ("remote", "Arbeitsmodell"),
        ("salary", "Gehalt nach Währung, Zeitraum und Betrag"),
    ]:
        active = (
            filters.sort == "relevance" if key == "rank" else filters.sort.startswith(key + "_")
        )
        descending = active and filters.sort.endswith("_desc")
        next_sort = (
            "relevance"
            if key == "rank"
            else key + ("_asc" if descending else "_desc" if active else "_asc")
        )
        controls[key] = {
            "url": search_url(filters, sort=next_sort, page=1),
            "label": f"Nach {label} sortieren",
            "aria_sort": ("descending" if descending else "ascending") if active else "none",
            "direction": "desc" if descending else "asc",
        }
    return controls


def search_url(filters: SearchFilters, **changes) -> str:
    params = filters.model_dump(exclude_none=True)
    params.update(changes)
    return "/?" + urlencode(
        {key: value for key, value in params.items() if value is not None}, doseq=True
    )


def location_filter_rows(filters: SearchFilters, *, excluded: bool = False) -> list[dict]:
    """Keep each extra city and its radius together for external form controls."""
    names = filters.excluded_locations if excluded else filters.locations
    radii = filters.excluded_location_radii if excluded else filters.location_radii
    return [
        {"index": index, "location": location, "radius_km": radius}
        for index, (location, radius) in enumerate(zip(names, radii, strict=True))
    ]


def salary_label(job: dict) -> str:
    low, high = job.get("salary_min"), job.get("salary_max")
    if low is None and high is None:
        return "k. A."

    def amount(value):
        return f"{Decimal(str(value)):,.0f}".replace(",", ".")

    if low is not None and high is not None:
        text = amount(low) if low == high else f"{amount(low)}–{amount(high)}"
    elif low is not None:
        text = "ab " + amount(low)
    else:
        text = "bis " + amount(high)
    currency = {"EUR": "€"}.get(job.get("salary_currency"), job.get("salary_currency") or "")
    period = {
        "year": "Jahr",
        "yearly": "Jahr",
        "annual": "Jahr",
        "YEAR": "Jahr",
        "month": "Monat",
        "monthly": "Monat",
        "MONTH": "Monat",
        "hour": "Std.",
        "hourly": "Std.",
        "HOUR": "Std.",
        "day": "Tag",
        "week": "Woche",
    }.get(job.get("salary_period"))
    return " ".join(value for value in [text, currency, "/ " + period if period else ""] if value)


def place_label(first: str, names: list[str]) -> str:
    """Name up to three places, starting with the nearest or searched one."""
    shown = [first, *(name for name in names if name != first)]
    rest = len(shown) - 3
    return " / ".join(shown[:3]) + (f" + {rest} weitere" if rest > 0 else "")


def decorate_job(job: dict, filters: SearchFilters, position: int) -> dict:
    locations = list(
        dict.fromkeys(city.strip() for city in job["location_text"].split(";") if city.strip())
    )
    first_location = locations[0] if locations else "Nicht angegeben"
    if filters.location:
        first_location = next(
            (city for city in locations if city.casefold() == filters.location.strip().casefold()),
            first_location,
        )
    location_label = place_label(first_location, locations)
    ranks = job.get("ranking", {})
    explanations = []
    if ranks.get("vector_rank") is not None:
        similarity = ranks.get("similarity")
        explanations.append(
            f"Semantische Suche: Rang {ranks['vector_rank']}"
            + (
                f", Ähnlichkeit {similarity:.2f}".replace(".", ",")
                if similarity is not None
                else ""
            )
            + "."
        )
    if ranks.get("text_rank") is not None:
        explanations.append(f"Stichwortsuche: Rang {ranks['text_rank']}.")
    if not explanations:
        label = (
            "Zuletzt gesehen" if filters.sort == "relevance" else dict(SORT_OPTIONS)[filters.sort]
        )
        explanations.append("Sortierung: " + label + ".")
    return {
        **job,
        "offer_label": OFFERS.get(job["offer_type"], "Arbeit"),
        "employment_label": " / ".join(
            EMPLOYMENT.get(value, value) for value in job["employment_type"]
        )
        or "k. A.",
        "remote_label": REMOTE.get(job["remote_type"], "k. A."),
        "salary_label": salary_label(job),
        "location_label": location_label,
        "location_names": locations,
        "rank_label": f"#{position}"
        if (filters.q.strip() or filters.similar_to) and filters.sort == "relevance"
        else "—",
        "ranking_explanation": explanations,
        "degree_label": "Keine Angabe",
        "detail_url": f"/jobs/{job['id']}" + search_url(filters).removeprefix("/"),
        "select_url": search_url(filters, selected=str(job["id"])),
        "similar_url": search_url(filters, similar_to=job["id"], q="", page=1, sort="relevance"),
        "bookmark_data": {
            "title": job["title"][:500],
            "company_name": job["company_name"][:300],
            "location_text": location_label[:500],
            "canonical_url": job["canonical_url"],
            "id": str(job["id"]),
            "last_seen_at": job["last_seen_at"].isoformat(),
        },
    }


def filter_chips(filters: SearchFilters, source_title: str | None = None) -> list[dict[str, str]]:
    chips = []

    def add(label, **changes):
        chips.append({"label": label, "url": search_url(filters, page=1, **changes)})

    if filters.similar_to and not filters.q.strip():
        add(
            f"Ähnlich wie „{source_title}“" if source_title else "Ähnliche Stellen", similar_to=None
        )
    default_radius = SearchFilters.model_fields["radius_km"].default
    custom_radius = filters.radius_km != default_radius
    origin = filters.location or ("Browserstandort" if filters.latitude is not None else "")
    if origin:
        # Removing the origin also clears its radius. Extra places have independent radii.
        add(
            origin if custom_radius else f"{origin} · {default_radius} km",
            location="",
            latitude=None,
            longitude=None,
            radius_km=default_radius,
        )
    if custom_radius:
        label = f"Umkreis: {filters.radius_km} km"
        if not origin:
            label += " (Ort fehlt)"
        add(label, radius_km=default_radius)
    for names_key, radii_key, prefix in (
        ("locations", "location_radii", ""),
        ("excluded_locations", "excluded_location_radii", "Ausgeschlossen: "),
    ):
        names, radii = getattr(filters, names_key), getattr(filters, radii_key)
        for index, (location, radius) in enumerate(zip(names, radii, strict=True)):
            add(
                f"{prefix}{location} · {radius} km",
                **{
                    names_key: names[:index] + names[index + 1 :],
                    radii_key: radii[:index] + radii[index + 1 :],
                },
            )
    for name, prefix in (("regions", "Region: "), ("excluded_regions", "Ausgeschlossen: ")):
        values = getattr(filters, name)
        for region in values:
            add(
                prefix + REGION_LABELS[region],
                **{name: [value for value in values if value != region]},
            )
    if filters.include_remote_anywhere:
        add("Auch vollständig Remote", include_remote_anywhere=False)
    if filters.exclude_location_mode == "job":
        add("Ausgeschlossene Orte: ganze Anzeige ausblenden", exclude_location_mode="workplace")
    if filters.located_only:
        add("Nur mit Kartenpunkt", located_only=False)
    default_similarity = SearchFilters.model_fields["min_similarity"].default
    if filters.q.strip() and filters.min_similarity != default_similarity:
        add(
            f"Ähnlichkeit ≥ {filters.min_similarity:.2f}".replace(".", ","),
            min_similarity=default_similarity,
        )
    scope = {"both": "Text", "title": "Titel", "description": "Beschreibung"}[filters.text_scope]
    for name, prefix in (("required_text", "enthält"), ("excluded_text", "ohne")):
        values = getattr(filters, name)
        for index, term in enumerate(values):
            add(f"{scope} {prefix}: „{term}“", **{name: values[:index] + values[index + 1 :]})
    if filters.countries != ["DE", "AT", "CH"]:
        label = "ganz Europa" if filters.countries == ["ANY"] else ", ".join(filters.countries)
        add(f"Länder: {label}", countries=["DE", "AT", "CH"])
    for name, prefix in (("companies", "Unternehmen"), ("excluded_companies", "Ohne Unternehmen")):
        values = getattr(filters, name)
        for index, company in enumerate(values):
            add(f"{prefix}: {company}", **{name: values[:index] + values[index + 1 :]})
    if filters.text_scope != "both" and (filters.required_text or filters.excluded_text):
        add(
            "Textfilter nur in "
            + ("Titeln" if filters.text_scope == "title" else "Beschreibungen"),
            text_scope="both",
        )
    offers = list(
        dict.fromkeys(([filters.offer_type] if filters.offer_type else []) + filters.offer_types)
    )
    for offer in offers:
        add(
            OFFERS[offer],
            offer_type=None,
            offer_types=[value for value in offers if value != offer],
        )
    modes = list(dict.fromkeys(([filters.remote] if filters.remote else []) + filters.remote_modes))
    for mode in modes:
        add(REMOTE[mode], remote=None, remote_modes=[value for value in modes if value != mode])
    hours = list(
        dict.fromkeys(
            ([filters.employment_type] if filters.employment_type else [])
            + filters.employment_types
        )
    )
    for schedule in hours:
        add(
            EMPLOYMENT[schedule],
            employment_type=None,
            employment_types=[value for value in hours if value != schedule],
        )
    if filters.entry_level:
        add("Berufseinstieg", entry_level=False)
    if filters.salary_known:
        add("Gehalt angegeben", salary_known=False)
    if filters.exclude_staffing:
        add("Ohne Personaldienstleister", exclude_staffing=False)
    if filters.posted_days:
        add(f"Veröffentlicht: {filters.posted_days} Tage", posted_days=None)
    if filters.seen_days:
        add(f"Gesehen: {filters.seen_days} Tage", seen_days=None)
    for name in ("attributes", "attributes_absent"):
        values = getattr(filters, name)
        for code in values:
            label = TAXONOMY[code].label
            if name == "attributes_absent":
                label = "Ohne Studium" if code == "education.university" else "Nicht: " + label
            add(label, **{name: [value for value in values if value != code]})
    return chips
