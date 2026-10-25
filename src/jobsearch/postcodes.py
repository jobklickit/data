"""Optional offline postcode-area conversion for review, never a database import.

Input is yetzt/postleitzahlen's uncompressed GeoJSON shape. Output points are
bounding-box centers, which need not lie inside their postcode area. No town,
state, workplace accuracy or complete postal-register coverage is inferred.
"""

import argparse
import csv
import hashlib
import json
import math
import os
import re
from collections.abc import Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile

RELEASE_URL = "https://github.com/yetzt/postleitzahlen/releases/tag/2026.02"
ASSET_URL = (
    "https://github.com/yetzt/postleitzahlen/releases/download/2026.02/postleitzahlen.geojson.br"
)
EXPECTED_ASSET_SHA256 = "3ead6646869a389ccd17a00bd4179b287d2a8440f3499f16983cb86aaee99dbd"
SOURCE_LICENSE = "ODbL-1.0"
ATTRIBUTION = "OpenStreetMap contributors; https://www.openstreetmap.org/copyright"
PRECISION = "postal_area_bbox_center"
DEFAULT_MAX_BYTES = 500 * 1024 * 1024
MAX_FEATURES = 100_000
FIELDS = (
    "postal_code",
    "lat",
    "lon",
    "precision",
    "osm_relation_id",
    "west",
    "south",
    "east",
    "north",
    "license",
    "attribution",
    "source_release_url",
    "expected_source_asset_sha256",
    "input_sha256",
    "source_verification",
)


def _position(value: object) -> tuple[float, float]:
    if not isinstance(value, list) or len(value) not in {2, 3}:
        raise ValueError("Positions must have longitude/latitude and optional altitude")
    numbers = []
    for part in value:
        if isinstance(part, bool) or not isinstance(part, (int, float)):
            raise ValueError("Position coordinates must be finite numbers")
        try:
            number = float(part)
        except OverflowError as exc:
            raise ValueError("Position coordinate is out of range") from exc
        if not math.isfinite(number):
            raise ValueError("Position coordinates must be finite numbers")
        numbers.append(number)
    lon, lat = numbers[:2]
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise ValueError("Longitude/latitude is out of range")
    return lon, lat


def geometry_bounds(geometry: object) -> tuple[float, float, float, float]:
    """Validate polygon structure and return its XY envelope, not topology."""
    if not isinstance(geometry, dict):
        raise ValueError("Feature geometry must be Polygon or MultiPolygon")
    kind, coordinates = geometry.get("type"), geometry.get("coordinates")
    if kind not in ("Polygon", "MultiPolygon") or not isinstance(coordinates, list):
        raise ValueError("Feature geometry must be Polygon or MultiPolygon")
    polygons = [coordinates] if kind == "Polygon" else coordinates
    if not polygons:
        raise ValueError("Geometry must contain polygons")
    west, south, east, north = math.inf, math.inf, -math.inf, -math.inf
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise ValueError("Polygon must contain an exterior ring")
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4:
                raise ValueError("Linear rings must contain at least four positions")
            if ring[0] != ring[-1]:
                raise ValueError("Linear rings must be closed")
            unique = set()
            for raw in ring:
                lon, lat = _position(raw)
                unique.add((lon, lat))
                west, south = min(west, lon), min(south, lat)
                east, north = max(east, lon), max(north, lat)
            if len(unique) < 3:
                raise ValueError("Linear rings need at least three distinct XY positions")
    if west == east or south == north:
        raise ValueError("Geometry must have nonzero longitude and latitude extent")
    return west, south, east, north


def postcode_rows(document: object, input_sha256: str) -> list[dict[str, str]]:
    """Validate every feature before producing an output artifact."""
    if not re.fullmatch(r"[0-9a-f]{64}", input_sha256):
        raise ValueError("Input SHA-256 must identify the uncompressed source bytes")
    if not isinstance(document, dict) or document.get("type") != "FeatureCollection":
        raise ValueError("Input must be a GeoJSON FeatureCollection")
    features = document.get("features")
    if not isinstance(features, list) or not features or len(features) > MAX_FEATURES:
        raise ValueError(f"Input must contain between one and {MAX_FEATURES} features")
    rows: list[dict[str, str]] = []
    relations: set[str] = set()
    for index, feature in enumerate(features, start=1):
        if not isinstance(feature, dict) or feature.get("type") != "Feature":
            raise ValueError(f"Feature {index}: invalid GeoJSON feature")
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            raise ValueError(f"Feature {index}: missing properties")
        postcode, relation = properties.get("postcode"), properties.get("rel")
        if not isinstance(postcode, str) or not re.fullmatch(r"[0-9]{5}", postcode):
            raise ValueError(f"Feature {index}: postcode must be a five-digit string")
        if not isinstance(relation, str) or not re.fullmatch(r"[1-9][0-9]{0,14}", relation):
            raise ValueError(f"Feature {index}: rel must be a positive OSM relation ID string")
        if relation in relations:
            raise ValueError(f"Feature {index}: duplicate OSM relation ID")
        relations.add(relation)
        try:
            west, south, east, north = geometry_bounds(feature.get("geometry"))
        except ValueError as exc:
            raise ValueError(f"Feature {index}: {exc}") from exc
        rows.append(
            {
                "postal_code": postcode,
                "lat": f"{(south + north) / 2:.6f}",
                "lon": f"{(west + east) / 2:.6f}",
                "precision": PRECISION,
                "osm_relation_id": relation,
                "west": f"{west:.6f}",
                "south": f"{south:.6f}",
                "east": f"{east:.6f}",
                "north": f"{north:.6f}",
                "license": SOURCE_LICENSE,
                "attribution": ATTRIBUTION,
                "source_release_url": RELEASE_URL,
                "expected_source_asset_sha256": EXPECTED_ASSET_SHA256,
                "input_sha256": input_sha256,
                # The converter cannot verify the compressed-to-uncompressed chain.
                "source_verification": "unverified_uncompressed_input",
            }
        )
    return sorted(rows, key=lambda row: (row["postal_code"], int(row["osm_relation_id"])))


def _reject_constant(value: str) -> None:
    raise ValueError("Non-finite JSON numeric constants are not permitted")


def convert_geojson(
    source: Path,
    destination: Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    overwrite: bool = False,
) -> int:
    """Write a validated CSV atomically; never touch application/Place tables."""
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive")
    if source.resolve() == destination.resolve():
        raise ValueError("Source and destination must differ")
    if destination.exists() and not overwrite:
        raise FileExistsError("Destination exists; use --overwrite to replace it")
    with source.open("rb") as stream:
        if os.fstat(stream.fileno()).st_size > max_bytes:
            raise ValueError("Uncompressed GeoJSON exceeds max_bytes")
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("Uncompressed GeoJSON exceeds max_bytes")
    try:
        document = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Input must be valid uncompressed UTF-8 GeoJSON") from exc
    rows = postcode_rows(document, hashlib.sha256(raw).hexdigest())
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=destination.parent,
            prefix=".postcodes-",
            suffix=".csv",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        if destination.exists() and not overwrite:
            raise FileExistsError("Destination exists; use --overwrite to replace it")
        temporary.replace(destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return len(rows)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Uncompressed yetzt postcode GeoJSON")
    parser.add_argument("output", type=Path, help="Review CSV; no database import")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        count = convert_geojson(
            args.input, args.output, max_bytes=args.max_bytes, overwrite=args.overwrite
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"rows": count, "precision": PRECISION, "database_imported": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
