import gzip

import pytest

from jobsearch.sources.sitemaps import decode_sitemap_content


def test_accepts_actual_gzip_and_plain_xml_at_gzip_named_urls():
    xml = b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>'
    assert decode_sitemap_content(xml, 1024) == xml
    assert decode_sitemap_content(gzip.compress(xml), 1024) == xml


def test_expanded_sitemap_budget_is_enforced_before_allocating_unbounded_data():
    compressed = gzip.compress(b"a" * 20_000)
    assert len(compressed) < 1024
    with pytest.raises(ValueError, match="Expanded"):
        decode_sitemap_content(compressed, 1024)


def test_truncated_compressed_sitemap_is_rejected():
    with pytest.raises(ValueError, match="Incomplete"):
        decode_sitemap_content(gzip.compress(b"<urlset/>")[:-4], 1024)
