"""Decode public sitemap files with a bound on expanded size, including .xml.gz."""

import zlib

from jobsearch.sources.base import FeedError


def decode_sitemap_content(content: bytes, max_bytes: int) -> bytes:
    if len(content) > max_bytes:
        raise FeedError("Sitemap exceeds the configured byte budget")
    if not content.startswith(b"\x1f\x8b"):
        return content
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        result = decoder.decompress(content, max_bytes + 1)
    except zlib.error:
        raise FeedError("Invalid compressed sitemap") from None
    if len(result) > max_bytes or decoder.unconsumed_tail:
        raise FeedError("Expanded sitemap exceeds the configured byte budget")
    if not decoder.eof or decoder.unused_data:
        raise FeedError("Incomplete or concatenated compressed sitemap")
    return result
