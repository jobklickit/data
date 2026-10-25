"""Decode public sitemap files with a bound on expanded size, including .xml.gz."""

import zlib


def decode_sitemap_content(content: bytes, max_bytes: int) -> bytes:
    if len(content) > max_bytes:
        raise ValueError("Sitemap exceeds the configured byte budget")
    if not content.startswith(b"\x1f\x8b"):
        return content
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        result = decoder.decompress(content, max_bytes + 1)
    except zlib.error:
        raise ValueError("Invalid compressed sitemap") from None
    if len(result) > max_bytes or decoder.unconsumed_tail:
        raise ValueError("Expanded sitemap exceeds the configured byte budget")
    if not decoder.eof or decoder.unused_data:
        raise ValueError("Incomplete or concatenated compressed sitemap")
    return result
