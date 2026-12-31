import pytest
from pydantic import ValidationError
from starlette.requests import Request

from jobsearch.api import markdown


@pytest.mark.parametrize(
    ("accept", "expected"),
    [
        ("", False),
        ("*/*", False),
        ("text/html,application/xhtml+xml,*/*;q=0.8", False),
        ("text/markdown", True),
        ("text/markdown,text/html;q=0.5", True),
        ("text/markdown;q=0.5,text/html", False),
        ("text/markdown;q=0", False),
        ("text/markdown;q=nan", False),
        ("text/markdown;q=2", False),
        ("text/markdown;q=bad", False),
        ("text/markdown,*/*", True),
        ("text/markdown;q=0.5,text/*;q=0.8", False),
        ("TEXT/MARKDOWN;Q=1.0", True),
    ],
)
def test_markdown_negotiation_respects_media_type_and_quality(accept, expected):
    assert markdown.wants_markdown(accept) is expected


def test_markdown_does_not_execute_employer_html_or_link_syntax():
    value = markdown.text("<script>alert(1)</script>\n[x](javascript:alert(2))")
    assert "<script>" not in value
    assert "&lt;script&gt;" in value
    assert "[x](javascript:" not in value
    assert markdown.link("Originalanzeige", "javascript:alert(1)") == "Originalanzeige"
    assert markdown.link("Originalanzeige", "https://jobs.example.org/a(b)").endswith("a%28b%29>)")


def request(query):
    return Request({"type": "http", "query_string": query.encode(), "headers": []})


def test_markdown_query_parser_preserves_compound_filter_semantics():
    filters = markdown.query_filters(
        request(
            "regions=DE-BW&include_remote_anywhere=true&offer_types=ausbildung&offer_types=praktikum"
            "&locations=Stuttgart&locations=Berlin&location_radii=25&location_radii=10"
            "&required_text=Python&excluded_text=Rufbereitschaft"
        )
    )
    assert filters.regions == ["DE-BW"]
    assert filters.include_remote_anywhere
    assert filters.offer_types == ["ausbildung", "praktikum"]
    assert filters.locations == ["Stuttgart", "Berlin"]
    assert filters.location_radii == [25, 10]
    assert filters.required_text == ["Python"]
    assert filters.excluded_text == ["Rufbereitschaft"]


def test_markdown_query_parser_does_not_ignore_invalid_filter_values():
    with pytest.raises(ValidationError):
        markdown.query_filters(request("latitude=nope&longitude=9"))
