"""Offline German place lookup from a small, versioned Wikidata snapshot.

Only setup/administrative refreshes access Wikidata. Search and job normalization use
PostgreSQL exclusively. Wikidata coordinates are city points, never street-address
or postal-area centroids. The bundled coverage is intentionally finite and explicit.
"""

import json
import math
import re
import unicodedata
from collections import defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from jobsearch.db.models import Place
from jobsearch.sources.base import Fetcher

SNAPSHOT_PATH = Path(__file__).resolve().parents[2] / "data" / "wikidata_places.json"
SEEDS_PATH = Path(__file__).resolve().parents[2] / "data" / "wikidata_place_seeds.json"
ENTITY_URL = "https://www.wikidata.org/wiki/Special:EntityData/{entity_id}.json"
ENTITY_ID = re.compile(r"Q[1-9]\d*")
POSTAL_CODE = re.compile(r"\d{5}")


def _name_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _current_claims(entity: dict[str, Any], property_id: str) -> list[dict[str, Any]]:
    claims = [
        c
        for c in entity.get("claims", {}).get(property_id, [])
        if c.get("rank") != "deprecated"
        and "P582" not in c.get("qualifiers", {})
        and c.get("mainsnak", {}).get("snaktype") == "value"
    ]
    preferred = [c for c in claims if c.get("rank") == "preferred"]
    return preferred or claims


def _claim_values(entity: dict[str, Any], property_id: str) -> list[Any]:
    return [
        c["mainsnak"].get("datavalue", {}).get("value")
        for c in _current_claims(entity, property_id)
    ]


def explicit_postcodes(values: list[str]) -> list[str]:
    """Accept enumerated codes, but never expand a range or take its endpoints."""
    result: set[str] = set()
    for value in values:
        parts = re.split(r"\s*[,;]\s*", value.strip())
        if parts and all(POSTAL_CODE.fullmatch(part) for part in parts):
            result.update(parts)
    return sorted(result)


def parse_entity(payload: dict[str, Any], seed: dict[str, str]) -> dict[str, Any]:
    entity_id = seed["id"]
    if not ENTITY_ID.fullmatch(entity_id):
        raise ValueError("Invalid Wikidata entity ID")
    entity = payload["entities"][entity_id]
    if not any(
        isinstance(value, dict) and value.get("id") == "Q183"
        for value in _claim_values(entity, "P17")
    ):
        raise ValueError("Wikidata item is not currently in Germany")
    labels = entity.get("labels", {})
    label = (labels.get("de") or labels.get("mul") or {}).get("value", "").strip()
    if not label:
        raise ValueError("A German place label is required")
    names = {label}
    for language in ("de", "mul", "en"):
        translated = entity.get("labels", {}).get(language, {}).get("value", "").strip()
        if translated:
            names.add(translated)
        names.update(
            alias.get("value", "").strip() for alias in entity.get("aliases", {}).get(language, [])
        )
    if _name_key(seed["name"]) not in {_name_key(name) for name in names}:
        raise ValueError("Seed label does not identify the returned Wikidata item")
    names = {name for name in names if 3 <= len(name) <= 100 and "\n" not in name}
    names.add(label)
    coordinates = [
        value
        for value in _claim_values(entity, "P625")
        if isinstance(value, dict) and value.get("globe", "").rsplit("/", 1)[-1] == "Q2"
    ]
    points = {(float(value["latitude"]), float(value["longitude"])) for value in coordinates}
    if len(points) != 1:
        raise ValueError("A single current Earth coordinate is required")
    lat, lon = next(iter(points))
    if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid Wikidata coordinate")
    return {
        "wikidata_id": entity_id,
        "name": label,
        "names": sorted(names, key=_name_key),
        "postal_codes": explicit_postcodes(
            [value for value in _claim_values(entity, "P281") if isinstance(value, str)]
        ),
        "country": "DE",
        "region": seed["region"],
        "lat": lat,
        "lon": lon,
        "precision": "city_point",
        "source_url": ENTITY_URL.format(entity_id=entity_id),
        "source_revision": entity.get("lastrevid"),
    }


def load_snapshot(path: Path = SNAPSHOT_PATH) -> dict[str, Any]:
    snapshot = json.loads(path.read_text())
    if snapshot.get("schema_version") != 1 or not snapshot.get("places"):
        raise ValueError("Unsupported or empty Wikidata location snapshot")
    for row in snapshot["places"]:
        if row.get("country") != "DE" or row.get("precision") != "city_point":
            raise ValueError("Only German city points are accepted")
        if not ENTITY_ID.fullmatch(row["wikidata_id"]):
            raise ValueError("Invalid entity ID in location snapshot")
        lat, lon = row["lat"], row["lon"]
        if not (
            math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180
        ):
            raise ValueError("Invalid coordinate in location snapshot")
        if not all(POSTAL_CODE.fullmatch(value) for value in row["postal_codes"]):
            raise ValueError("Only explicit five-digit postal codes are accepted")
    return snapshot


def snapshot_rows(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate rows for the existing Place model without hiding known name collisions."""
    owners: dict[str, set[str]] = defaultdict(set)
    for row in snapshot["places"]:
        for name in row["names"]:
            owners[_name_key(name)].add(row["wikidata_id"])
    result = {}
    for row in snapshot["places"]:
        names: dict[str, str] = {}
        for name in row["names"]:
            key = _name_key(name)
            if key and len(owners[key]) == 1:
                names.setdefault(key, name)
        for name in names.values():
            for code in ["", *row["postal_codes"]]:
                result[(code, name)] = dict(
                    postal_code=code,
                    city=name,
                    region=row["region"],
                    lat=row["lat"],
                    lon=row["lon"],
                )
    return sorted(result.values(), key=lambda row: (row["city"], row["postal_code"]))


def bootstrap_places(db: Session, path: Path = SNAPSHOT_PATH) -> int:
    """Idempotently import bundled data; preserve existing detailed postal coordinates."""
    rows = snapshot_rows(load_snapshot(path))
    for start in range(0, len(rows), 250):
        statement = insert(Place).values(rows[start : start + 250])
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[Place.postal_code, Place.city],
                set_={key: getattr(statement.excluded, key) for key in ("region", "lat", "lon")},
                # GeoNames and future address datasets have real postal codes. Never replace
                # their more precise coordinates with a Wikidata city point.
                where=Place.postal_code == "",
            )
        )
    return len(rows)


@lru_cache(maxsize=1)
def _city_point_keys() -> set[tuple[str, str, float, float]]:
    return {
        (row["postal_code"], _name_key(row["city"]), row["lat"], row["lon"])
        for row in snapshot_rows(load_snapshot())
    }


def is_wikidata_city_point(city: str, postal_code: str, lat: float, lon: float) -> bool:
    return (postal_code, _name_key(city), lat, lon) in _city_point_keys()


async def refresh_snapshot(
    client: Fetcher,
    path: Path = SNAPSHOT_PATH,
    seeds_path: Path = SEEDS_PATH,
) -> dict[str, Any]:
    """Refresh through a polite client; retain the old complete snapshot on any failure.

    The caller must use an RFC 9309-compatible robots matcher: Wikidata explicitly allows
    `/wiki/Special:EntityData/*.` while denying less-specific Special pages and `/w/`.
    Its SPARQL endpoint is disallowed for robots and is deliberately never used here.
    """
    seeds = json.loads(seeds_path.read_text())["places"]
    records = []
    for seed in seeds:
        response = await client.get(ENTITY_URL.format(entity_id=seed["id"]))
        if response.status_code != 200:
            raise ValueError("Expected a complete Wikidata JSON entity response")
        records.append(parse_entity(response.json(), seed))
    snapshot = {
        "schema_version": 1,
        "source": "Wikidata",
        "source_license": "CC0-1.0",
        "retrieved_at": datetime.now(UTC).isoformat(),
        "coverage": "Selected German cities; not a complete German postal register",
        "places": records,
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)
    _city_point_keys.cache_clear()
    return snapshot
