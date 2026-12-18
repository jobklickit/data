from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from jobsearch.search import SearchFilters
from jobsearch.web.presentation import (
    decorate_job,
    filter_chips,
    location_filter_rows,
    salary_label,
    search_url,
    table_sort_controls,
)


def test_salary_display_preserves_currency_and_period_instead_of_assuming_annual_euros():
    assert salary_label({}) == "k. A."
    assert (
        salary_label({"salary_min": 1150, "salary_currency": "EUR", "salary_period": "month"})
        == "ab 1.150 € / Monat"
    )
    assert (
        salary_label({"salary_max": 20, "salary_currency": "USD", "salary_period": "hour"})
        == "bis 20 USD / Std."
    )
    assert salary_label({"salary_min": 42000, "salary_max": 48000}) == "42.000–48.000"


def test_removing_one_negative_attribute_preserves_query_and_other_filters_and_resets_page():
    filters = SearchFilters(
        q="IT & Technik <script>",
        page=3,
        location="Stuttgart",
        radius_km=50,
        attributes=["benefit.training"],
        attributes_absent=["education.university", "extra.travel"],
        seen_days=7,
        salary_known=True,
        sort="last_seen",
    )
    chip = next(item for item in filter_chips(filters) if item["label"] == "Ohne Studium")
    query = parse_qs(urlsplit(chip["url"]).query)
    assert query["q"] == [filters.q]
    assert query["location"] == ["Stuttgart"]
    assert query["page"] == ["1"]
    assert query["attributes"] == ["benefit.training"]
    assert query["attributes_absent"] == ["extra.travel"]
    assert query["seen_days"] == ["7"]
    assert query["salary_known"] == ["True"]
    assert query["sort"] == ["last_seen"]


def test_removing_work_model_chip_clears_the_legacy_value_without_losing_other_choices():
    filters = SearchFilters(remote="hybrid", remote_modes=["hybrid", "remote"], page=4)
    chips = filter_chips(filters)
    assert [chip["label"] for chip in chips] == ["Hybrid", "Remote"]
    query = parse_qs(urlsplit(chips[0]["url"]).query)
    assert "remote" not in query
    assert query["remote_modes"] == ["remote"]
    assert query["page"] == ["1"]


def test_sorting_a_column_toggles_direction_and_preserves_location_and_other_filters():
    filters = SearchFilters(
        q="Computern ohne Studium",
        latitude=48.47,
        longitude=8.93,
        radius_km=50,
        attributes=["benefit.training"],
        remote_modes=["hybrid", "onsite"],
        sort="company_asc",
        page=4,
    )
    controls = table_sort_controls(filters)
    query = parse_qs(urlsplit(controls["company"]["url"]).query)
    assert query["sort"] == ["company_desc"]
    assert query["page"] == ["1"]
    assert query["q"] == [filters.q]
    assert query["latitude"] == ["48.47"] and query["longitude"] == ["8.93"]
    assert query["radius_km"] == ["50"]
    assert query["remote_modes"] == ["hybrid", "onsite"]
    assert query["attributes"] == ["benefit.training"]
    assert controls["company"]["aria_sort"] == "ascending"
    changed = SearchFilters.model_validate({**filters.model_dump(), "sort": "company_desc"})
    next_control = table_sort_controls(changed)["company"]
    assert next_control["aria_sort"] == "descending"
    assert parse_qs(urlsplit(next_control["url"]).query)["sort"] == ["company_asc"]


def geography_filters(**changes):
    values = {
        "q": "Praktisch & IT",
        "page": 3,
        "latitude": 48.47,
        "longitude": 8.93,
        "radius_km": 40,
        "locations": ["Berlin", "Stuttgart", "Stuttgart"],
        "location_radii": [10, 75, 25],
        "excluded_locations": ["München", "Berlin", "München"],
        "excluded_location_radii": [5, 50, 20],
        "regions": ["DE-BW", "DE-BY"],
        "excluded_regions": ["DE-HE"],
        "include_remote_anywhere": True,
        "located_only": True,
        "exclude_location_mode": "job",
        "required_text": ["IT & Support", "Netzwerk"],
        "excluded_text": ["Senior", "Zeitarbeit"],
        "text_scope": "title",
        "sort": "salary_desc",
    }
    return SearchFilters.model_validate({**values, **changes})


def chip_query(filters, label):
    chip = next(item for item in filter_chips(filters) if item["label"] == label)
    return parse_qs(urlsplit(chip["url"]).query)


def test_removing_middle_duplicate_city_keeps_each_remaining_radius_paired_by_index():
    filters = geography_filters()
    query = chip_query(filters, "Stuttgart · 75 km")
    assert query["locations"] == ["Berlin", "Stuttgart"]
    assert query["location_radii"] == ["10", "25"]
    assert query["excluded_locations"] == filters.excluded_locations
    assert query["excluded_location_radii"] == ["5", "50", "20"]
    assert query["regions"] == ["DE-BW", "DE-BY"]
    assert query["excluded_regions"] == ["DE-HE"]
    assert query["latitude"] == ["48.47"] and query["longitude"] == ["8.93"]
    assert query["radius_km"] == ["40"]
    assert query["page"] == ["1"] and query["q"] == [filters.q]
    assert query["sort"] == ["salary_desc"]


def test_removing_excluded_city_does_not_remove_its_other_radius_or_positive_locations():
    filters = geography_filters()
    query = chip_query(filters, "Ausgeschlossen: München · 5 km")
    assert query["excluded_locations"] == ["Berlin", "München"]
    assert query["excluded_location_radii"] == ["50", "20"]
    assert query["locations"] == filters.locations
    assert query["location_radii"] == ["10", "75", "25"]
    assert query["exclude_location_mode"] == ["job"]
    assert query["required_text"] == filters.required_text
    assert query["page"] == ["1"]


def test_region_chips_name_the_state_and_remove_only_the_chosen_polarity():
    filters = geography_filters()
    query = chip_query(filters, "Region: Baden-Württemberg")
    assert query["regions"] == ["DE-BY"]
    assert query["excluded_regions"] == ["DE-HE"]
    assert query["include_remote_anywhere"] == ["True"]
    query = chip_query(filters, "Ausgeschlossen: Hessen")
    assert "excluded_regions" not in query
    assert query["regions"] == filters.regions


def test_literal_text_chips_preserve_other_terms_and_scope_without_query_interpretation():
    filters = geography_filters(required_text=["IT & Support", "100%_literal <script>"])
    query = chip_query(filters, "Titel enthält: „IT & Support“")
    assert query["required_text"] == ["100%_literal <script>"]
    assert query["excluded_text"] == ["Senior", "Zeitarbeit"]
    assert query["text_scope"] == ["title"]
    query = chip_query(filters, "Titel ohne: „Senior“")
    assert query["required_text"] == filters.required_text
    assert query["excluded_text"] == ["Zeitarbeit"]
    query = chip_query(filters, "Textfilter nur in Titeln")
    assert query["text_scope"] == ["both"]
    assert query["required_text"] == filters.required_text
    assert query["excluded_text"] == filters.excluded_text


@pytest.mark.parametrize(
    ("label", "key", "expected"),
    [
        ("Auch vollständig Remote", "include_remote_anywhere", "False"),
        ("Nur mit Kartenpunkt", "located_only", "False"),
        ("Ausgeschlossene Orte: ganze Anzeige ausblenden", "exclude_location_mode", "workplace"),
    ],
)
def test_geography_policy_chips_change_only_the_policy_and_reset_page(label, key, expected):
    filters = geography_filters()
    query = chip_query(filters, label)
    assert query[key] == [expected]
    assert query["locations"] == filters.locations
    assert query["regions"] == filters.regions
    assert query["excluded_locations"] == filters.excluded_locations
    assert query["page"] == ["1"]


def test_radius_chip_resets_only_the_main_radius():
    filters = geography_filters(location="Stuttgart")
    query = chip_query(filters, "Umkreis: 40 km")
    assert query["location"] == ["Stuttgart"]
    assert query["radius_km"] == ["25"]
    assert query["page"] == ["1"]
    assert query["location_radii"] == ["10", "75", "25"]
    assert query["excluded_location_radii"] == ["5", "50", "20"]
    assert query["q"] == [filters.q]
    removed = chip_query(filters, "Stuttgart")
    assert "location" not in removed and removed["radius_km"] == ["25"]
    assert chip_query(geography_filters(), "Umkreis: 40 km")["latitude"] == ["48.47"]


def test_radius_without_origin_is_explicit_and_default_radius_is_not_redundant():
    assert not filter_chips(SearchFilters())
    filters = SearchFilters(radius_km=50)
    assert chip_query(filters, "Umkreis: 50 km (Ort fehlt)")["radius_km"] == ["25"]
    assert [chip["label"] for chip in filter_chips(SearchFilters(location="Bonn"))] == [
        "Bonn · 25 km"
    ]


def test_removing_browser_origin_keeps_other_geographic_choices_and_remote_union():
    filters = geography_filters()
    query = chip_query(filters, "Browserstandort")
    assert query["radius_km"] == ["25"]
    assert "latitude" not in query and "longitude" not in query
    assert query["locations"] == filters.locations
    assert query["location_radii"] == ["10", "75", "25"]
    assert query["regions"] == filters.regions
    assert query["include_remote_anywhere"] == ["True"]


def test_paired_rows_and_sort_urls_preserve_every_new_filter():
    filters = geography_filters()
    assert location_filter_rows(filters)[1] == {
        "index": 1,
        "location": "Stuttgart",
        "radius_km": 75,
    }
    assert location_filter_rows(filters, excluded=True)[2] == {
        "index": 2,
        "location": "München",
        "radius_km": 20,
    }
    query = parse_qs(urlsplit(table_sort_controls(filters)["company"]["url"]).query)
    preserved = parse_qs(urlsplit(search_url(filters, page=1, sort="company_asc")).query)
    assert query == preserved
    for name in (
        "locations",
        "excluded_locations",
        "regions",
        "excluded_regions",
        "required_text",
        "excluded_text",
    ):
        assert query[name] == getattr(filters, name)
    assert query["location_radii"] == ["10", "75", "25"]
    assert query["excluded_location_radii"] == ["5", "50", "20"]


def test_last_extra_location_removes_its_radius_parameter_as_well():
    filters = geography_filters(locations=["Berlin"], location_radii=[10])
    query = chip_query(filters, "Berlin · 10 km")
    assert "locations" not in query and "location_radii" not in query
    assert query["excluded_locations"] == filters.excluded_locations


def test_every_compound_filter_chip_produces_a_valid_search_without_stale_radius_arrays():
    filters = geography_filters(
        attributes=["benefit.training"],
        attributes_absent=["education.university"],
        remote_modes=["remote", "hybrid"],
    )
    lists = {key for key, value in filters.model_dump().items() if isinstance(value, list)}
    for chip in filter_chips(filters):
        query = parse_qs(urlsplit(chip["url"]).query)
        params = {key: values if key in lists else values[-1] for key, values in query.items()}
        restored = SearchFilters.model_validate(params)
        assert restored.page == 1
        assert len(restored.locations) == len(restored.location_radii)
        assert len(restored.excluded_locations) == len(restored.excluded_location_radii)


def test_offer_type_chips_union_legacy_and_plural_choices_without_duplicate_labels():
    filters = geography_filters(
        offer_type="ausbildung",
        offer_types=["praktikum", "ausbildung", "job"],
        employment_types=["full_time", "part_time"],
    )
    labels = [chip["label"] for chip in filter_chips(filters)]
    assert labels.count("Ausbildung") == 1
    query = chip_query(filters, "Ausbildung")
    assert "offer_type" not in query
    assert query["offer_types"] == ["praktikum", "job"]
    assert query["employment_types"] == ["full_time", "part_time"]
    assert query["locations"] == filters.locations and query["location_radii"] == ["10", "75", "25"]
    assert (
        query["regions"] == filters.regions
        and query["excluded_regions"] == filters.excluded_regions
    )
    assert (
        query["required_text"] == filters.required_text
        and query["excluded_text"] == filters.excluded_text
    )
    assert query["page"] == ["1"]
    query = chip_query(filters, "Praktikum")
    assert "offer_type" not in query
    assert query["offer_types"] == ["ausbildung", "job"]


def test_hours_chips_union_legacy_and_plural_and_keep_other_filter_groups():
    filters = geography_filters(
        employment_type="full_time",
        employment_types=["part_time", "full_time"],
        offer_type="ausbildung",
        offer_types=["praktikum"],
    )
    labels = [chip["label"] for chip in filter_chips(filters)]
    assert labels.count("Vollzeit") == 1
    query = chip_query(filters, "Vollzeit")
    assert "employment_type" not in query
    assert query["employment_types"] == ["part_time"]
    assert query["offer_type"] == ["ausbildung"] and query["offer_types"] == ["praktikum"]
    assert query["locations"] == filters.locations
    assert query["excluded_location_radii"] == ["5", "50", "20"]
    assert query["exclude_location_mode"] == ["job"]
    assert query["page"] == ["1"]
    query = chip_query(filters, "Teilzeit")
    assert "employment_type" not in query
    assert query["employment_types"] == ["full_time"]


@pytest.mark.parametrize(
    ("legacy", "value", "plural", "label"),
    [
        ("offer_type", "ausbildung", "offer_types", "Ausbildung"),
        ("employment_type", "part_time", "employment_types", "Teilzeit"),
    ],
)
def test_removing_last_legacy_group_choice_clears_both_parameter_forms(
    legacy, value, plural, label
):
    filters = geography_filters(**{legacy: value})
    query = chip_query(filters, label)
    assert legacy not in query and plural not in query
    assert query["regions"] == filters.regions and query["sort"] == ["salary_desc"]


def test_multi_offer_and_hours_chip_urls_revalidate_and_sort_preserves_both_groups():
    filters = geography_filters(
        offer_type="ausbildung",
        offer_types=["ausbildung", "praktikum", "werkstudent"],
        employment_type="full_time",
        employment_types=["full_time", "part_time"],
    )
    lists = {key for key, value in filters.model_dump().items() if isinstance(value, list)}
    for chip in filter_chips(filters):
        query = parse_qs(urlsplit(chip["url"]).query)
        params = {key: values if key in lists else values[-1] for key, values in query.items()}
        restored = SearchFilters.model_validate(params)
        assert restored.page == 1
    query = parse_qs(urlsplit(table_sort_controls(filters)["title"]["url"]).query)
    assert query["offer_type"] == ["ausbildung"]
    assert query["offer_types"] == ["ausbildung", "praktikum", "werkstudent"]
    assert query["employment_type"] == ["full_time"]
    assert query["employment_types"] == ["full_time", "part_time"]


def test_detail_url_preserves_the_entire_validated_search_and_page_without_selection_leaks():
    filters = SearchFilters.model_validate(
        {
            **geography_filters(
                offer_types=["ausbildung", "praktikum"],
                employment_types=["full_time", "part_time"],
                remote_modes=["hybrid", "remote"],
                attributes=["benefit.training"],
                attributes_absent=["education.university"],
            ).model_dump(),
            "selected": "another-selection",
            "api_key": "not-a-filter",
            "unknown": "not-a-filter-either",
        }
    )
    job = {
        "id": UUID("99999999-8888-4777-8666-555555555555"),
        "title": "Ausbildung IT",
        "company_name": "Beispiel GmbH",
        "canonical_url": "https://example.org/jobs/42",
        "location_text": "Stuttgart; Berlin",
        "offer_type": "ausbildung",
        "employment_type": ["full_time"],
        "remote_type": "hybrid",
        "last_seen_at": datetime(2026, 10, 25, tzinfo=UTC),
        "snippet": "Computer einrichten und Netzwerke kennenlernen.",
        "source": "personio",
    }
    decorated = decorate_job(job, filters, position=4)
    similar = parse_qs(urlsplit(decorated["similar_url"]).query)
    expected = parse_qs(urlsplit(search_url(filters)).query)
    expected.pop("q")
    expected.update(similar_to=[str(job["id"])], page=["1"], sort=["relevance"])
    assert similar == expected
    detail = urlsplit(decorated["detail_url"])
    assert detail.path == "/jobs/99999999-8888-4777-8666-555555555555"
    assert not detail.fragment
    query = parse_qs(detail.query)
    assert query == parse_qs(urlsplit(search_url(filters)).query)
    assert query["q"] == [filters.q] and query["page"] == ["3"]
    assert query["locations"] == ["Berlin", "Stuttgart", "Stuttgart"]
    assert query["location_radii"] == ["10", "75", "25"]
    assert query["excluded_locations"] == ["München", "Berlin", "München"]
    assert query["excluded_location_radii"] == ["5", "50", "20"]
    assert query["regions"] == ["DE-BW", "DE-BY"]
    assert query["required_text"] == ["IT & Support", "Netzwerk"]
    assert query["excluded_text"] == ["Senior", "Zeitarbeit"]
    assert query["text_scope"] == ["title"]
    assert query["offer_types"] == ["ausbildung", "praktikum"]
    assert query["employment_types"] == ["full_time", "part_time"]
    assert query["attributes_absent"] == ["education.university"]
    assert not {"selected", "unknown", "api_key", "description_text"} & query.keys()
    selection = parse_qs(urlsplit(decorated["select_url"]).query)
    assert selection["selected"] == [str(job["id"])]
    assert decorated["source"] == "personio" and decorated["snippet"] == job["snippet"]
    assert "description_text" not in decorated


def test_removing_similar_job_keeps_the_location():
    filters = SearchFilters(similar_to=UUID(int=1), location="Hamburg", radius_km=50, page=2)
    chip = filter_chips(filters, "Cloud Engineer")[0]
    assert chip["label"] == "Ähnlich wie „Cloud Engineer“"
    params = parse_qs(urlsplit(chip["url"]).query)
    assert "similar_to" not in params
    assert params["location"] == ["Hamburg"] and params["radius_km"] == ["50"]
    assert params["page"] == ["1"]


def test_place_label_names_three_places_starting_with_the_chosen_one():
    from jobsearch.web.presentation import place_label

    names = ["Norway", "Remote - Europe", "Germany", "Remote", "Thailand"]
    assert place_label("Germany", names) == "Germany / Norway / Remote - Europe + 2 weitere"
    assert place_label("Norway", names[:2]) == "Norway / Remote - Europe"
