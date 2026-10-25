import copy
import csv
import hashlib
import json

import pytest

from jobsearch.postcodes import (
    ATTRIBUTION,
    EXPECTED_ASSET_SHA256,
    FIELDS,
    PRECISION,
    RELEASE_URL,
    SOURCE_LICENSE,
    convert_geojson,
    geometry_bounds,
    main,
    postcode_rows,
)


def polygon(west=8, south=48, east=10, north=50):
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, south], [east, south], [east, north], [west, north], [west, south]]
        ],
    }


def feature(postcode="01067", relation="100", geometry=None):
    # Property names/shape follow upstream bin/import.js (postcode, rel), not a
    # fabricated town directory. Geometry is a small synthetic offline fixture.
    return {
        "type": "Feature",
        "properties": {"postcode": postcode, "rel": relation},
        "geometry": geometry if geometry is not None else polygon(),
    }


def collection(*features):
    return {"type": "FeatureCollection", "features": list(features)}


def test_postcode_strings_duplicates_and_source_provenance_are_preserved():
    document = collection(feature(relation="200"), feature(relation="100", geometry=polygon(9, 49)))
    rows = postcode_rows(document, "a" * 64)
    assert [row["postal_code"] for row in rows] == ["01067", "01067"]
    assert [row["osm_relation_id"] for row in rows] == ["100", "200"]
    assert rows[0]["lat"] == "49.500000" and rows[0]["lon"] == "9.500000"
    assert rows[0]["precision"] == PRECISION == "postal_area_bbox_center"
    assert rows[0]["license"] == SOURCE_LICENSE == "ODbL-1.0"
    assert rows[0]["attribution"] == ATTRIBUTION
    assert rows[0]["source_release_url"] == RELEASE_URL
    assert rows[0]["expected_source_asset_sha256"] == EXPECTED_ASSET_SHA256
    assert rows[0]["input_sha256"] == "a" * 64
    assert rows[0]["source_verification"] == "unverified_uncompressed_input"
    assert "city" not in rows[0] and "region" not in rows[0]
    assert tuple(rows[0]) == FIELDS


def test_multipolygon_uses_all_parts_not_a_fake_area_centroid_or_interior_guarantee():
    geometry = {
        "type": "MultiPolygon",
        "coordinates": [
            polygon(8, 48, 9, 49)["coordinates"],
            polygon(12, 52, 13, 53)["coordinates"],
        ],
    }
    row = postcode_rows(collection(feature(geometry=geometry)), "0" * 64)[0]
    assert (row["west"], row["south"], row["east"], row["north"]) == (
        "8.000000",
        "48.000000",
        "13.000000",
        "53.000000",
    )
    assert row["lon"] == "10.500000" and row["lat"] == "50.500000"
    # This deliberately falls between the islands, outside either polygon.
    assert row["precision"] == "postal_area_bbox_center"


def test_holes_winding_and_optional_altitude_do_not_change_the_xy_envelope():
    geometry = polygon()
    geometry["coordinates"][0].reverse()
    geometry["coordinates"].append([[8.2, 48.2], [8.3, 48.2], [8.3, 48.3], [8.2, 48.2]])
    for ring in geometry["coordinates"]:
        for position in ring:
            position.append(100)
    assert geometry_bounds(geometry) == (8, 48, 10, 50)


@pytest.mark.parametrize(
    "geometry",
    [
        None,
        {"type": "Point", "coordinates": [9, 49]},
        {"type": [], "coordinates": []},
        {"type": "Polygon", "coordinates": []},
        {"type": "MultiPolygon", "coordinates": [[]]},
        {"type": "Polygon", "coordinates": [[[8, 48], [9, 48], [9, 49]]]},
        {"type": "Polygon", "coordinates": [[[8, 48], [9, 48], [9, 49], [8, 49]]]},
        polygon(8, 48, 8, 49),
        polygon(float("nan"), 48),
        polygon(8, 48, 181, 49),
        polygon(8, 48, 9, 91),
        polygon(True, 48),
        polygon("8", 48),
    ],
)
def test_invalid_or_unsupported_geometry_is_rejected(geometry):
    with pytest.raises(ValueError):
        geometry_bounds(geometry)


@pytest.mark.parametrize(
    "properties",
    [
        {"postcode": 1067, "rel": "100"},
        {"postcode": "01067"},
        {"postcode": "01067", "rel": "=SUM(1)"},
    ],
)
def test_invalid_properties_cannot_silently_become_postal_or_relation_ids(properties):
    invalid = feature()
    invalid["properties"] = properties
    with pytest.raises(ValueError):
        postcode_rows(collection(invalid), "a" * 64)


def test_duplicate_relation_fails_even_when_postcodes_differ():
    with pytest.raises(ValueError, match="duplicate OSM relation"):
        postcode_rows(collection(feature(), feature("10115")), "a" * 64)


def test_converter_hashes_input_and_writes_review_csv_without_importing(tmp_path, capsys):
    source, output = tmp_path / "input.geojson", tmp_path / "review.csv"
    raw = json.dumps(collection(feature()), ensure_ascii=False).encode()
    source.write_bytes(raw)
    assert main([str(source), str(output)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "rows": 1,
        "precision": PRECISION,
        "database_imported": False,
    }
    with output.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["postal_code"] == "01067"
    assert rows[0]["input_sha256"] == hashlib.sha256(raw).hexdigest()
    assert not list(tmp_path.glob(".postcodes-*"))
    with pytest.raises(FileExistsError):
        convert_geojson(source, output)


def test_bad_later_feature_never_leaves_partial_output_or_replaces_previous_artifact(tmp_path):
    source, output = tmp_path / "input.geojson", tmp_path / "review.csv"
    invalid = copy.deepcopy(feature())
    invalid["geometry"]["coordinates"][0][2][0] = 999
    source.write_text(json.dumps(collection(feature(), invalid)))
    with pytest.raises(ValueError):
        convert_geojson(source, output)
    assert not output.exists()
    output.write_text("previous review artifact")
    with pytest.raises(ValueError):
        convert_geojson(source, output, overwrite=True)
    assert output.read_text() == "previous review artifact"
    assert not list(tmp_path.glob(".postcodes-*"))


def test_file_size_and_nonfinite_json_are_bounded_before_any_output(tmp_path):
    source, output = tmp_path / "input.geojson", tmp_path / "review.csv"
    source.write_text(json.dumps(collection(feature())))
    with pytest.raises(ValueError, match="max_bytes"):
        convert_geojson(source, output, max_bytes=10)
    source.write_text('{"type":"FeatureCollection","features":[],"bad":NaN}')
    with pytest.raises(ValueError, match="Non-finite"):
        convert_geojson(source, output)
    assert not output.exists()
    with pytest.raises(ValueError, match="must differ"):
        convert_geojson(source, source, overwrite=True)
