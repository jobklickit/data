import pytest
from pydantic import ValidationError

from jobsearch.config import Settings


@pytest.mark.parametrize(
    "value", ["https://data.jobklick.it", "https://example.org:8443/", "http://localhost:8000"]
)
def test_canonical_origin_is_explicit_and_normalized(value):
    assert Settings(_env_file=None, public_base_url=value).public_base_url == value.rstrip("/")


@pytest.mark.parametrize(
    "value",
    [
        "http://example.org",
        "https://example.org/path",
        "https://user@example.org",
        "https://example.org?fake=1",
        "https://example.org#fake",
        "https://example.org:nope",
        'https://example.org"><x',
        "https://example.org\n",
        "javascript:alert(1)",
    ],
)
def test_discovery_origin_cannot_inject_paths_credentials_or_header_html_content(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, public_base_url=value)
