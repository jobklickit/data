# German towns and postcodes: coverage and sources

Research checked on **24 October 2026**. The application's bundled Wikidata snapshot
contains 46 selected municipalities. That is our seed coverage, not a limit on how
many German places exist in Wikidata.

## What “complete” would mean

A municipality (`Gemeinde`), settlement/district (`Ort`/`Ortsteil`), postal place name
and postcode (`PLZ`) are different things. One municipality can have several PLZ;
one PLZ can serve several places. Postcodes also exist for PO boxes and large
recipients. Preserve five-digit PLZ as text, including leading zeroes, and retain
the many-to-many relationships rather than selecting one postcode per municipality.
Postcode areas do not necessarily follow municipal boundaries. The
[official BKG postcode documentation](https://sgx.geodatenzentrum.de/web_public/gdz/dokumentation/deu/plz.pdf)
explains those boundary differences and distinguishes delivery areas from recipients
without an area.

No source below establishes a freely reusable, guaranteed complete and current
mapping of every German settlement to every relevant postcode with precise workplace
coordinates. National coverage should be described as such, rather than advertised
as a complete address register.

## Practical first expansion: GeoNames Germany postal dump

[Direct DE.zip download](https://download.geonames.org/export/zip/DE.zip),
[download index](https://download.geonames.org/export/zip/), and
[postal dataset format and terms](https://download.geonames.org/export/zip/readme.txt).

The small archive contains UTF-8, tab-separated `DE.txt`: country, PLZ, place name,
state and lower administrative names/codes, estimated WGS84 latitude/longitude, and
an accuracy marker. The existing `jobsearch import-places` command already reads this
format without a new dependency. Downloads work without a key; the index is rebuilt
daily. A new archive date does not prove that every underlying entry was updated.

The archive downloaded for this research was **383,955 bytes** (about 375 KiB):

| Measured property | Count |
| --- | ---: |
| Distinct `(PLZ, place-name)` records | 23,300 |
| Distinct five-digit PLZ strings | 10,815 |
| Distinct place-name strings | 19,624 |
| Records missing latitude or longitude | 0 |

These are counts in the downloaded file, **not independently verified counts of
current towns or delivery postcodes**. Some place-name entries are large recipients
or company names, for example recipients at `10875` and `50606`. State names mix
German and English aliases; normalize these before testing geographic ambiguity.

The archive SHA-256 was
`295dc0017d2da8c633c748a24df989a50f039dcd96187b3f0c6ebb30da10d15c`.
This identifies the inspected bytes; the current download URL changes over time.

The postal README explicitly disclaims accuracy, timeliness and completeness. Some
coordinates are inferred from place names or neighboring postcodes. Treat them as
approximate lookup points, not workplace addresses or guaranteed postcode centroids.
The observed accuracy marker was missing for 8,250 records. Keep uncertainty visible
when using these points for radius or future commute estimates.

The data is **CC BY 4.0**, with attribution to GeoNames. Preserve source, downloaded
date, checksum and attribution when importing. This describes the dataset's existing
license; it does not choose a software or combined-database license for this project.

## Official completeness check: Destatis GV-ISys

The [official municipality directory](https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/Gemeindeverzeichnis/_inhalt.html)
lists every politically independent German municipality, its official AGS/ARS codes
and the PLZ of its administrative seat. It publishes monthly update files and
quarterly/yearly editions in Excel or fixed-record text formats. The verified
[Q3 2026 GV100AD page](https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/Gemeindeverzeichnis/Administrativ/Archiv/GV100ADQ/GV100AD3QAktuell.html)
links a [ZIP download](https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/Gemeindeverzeichnis/Administrativ/Archiv/GV100ADQ/GV100AD3QAktuell.zip?__blob=publicationFile&v=17),
listed at 397 KB, with reference date 30 September 2026. The fixed-width format needs
its supplied record specification; it is not the GeoNames importer format.

Use this as a municipality-name/key backbone and a coverage audit, not as all PLZ
assignments. The official
[regional-units description](https://www.destatis.de/DE/Themen/Laender-Regionen/Regionales/Gemeindeverzeichnis/Administrativ/beschreibung-gebietseinheiten.pdf?__blob=publicationFile)
states that the complete internal PLZ directory cannot be supplied externally for
licensing reasons. The public directory does not enumerate every Ortsteil.
Destatis's [general reuse notice](https://www.destatis.de/DE/Service/Impressum/_inhalt.html)
permits reproduction/distribution with source credit unless a product says otherwise;
do not assume its separately stated GENESIS license automatically covers GV-ISys.

## OSM-derived alternative: OpenPLZ

[OpenPLZ's source documentation](https://www.openplzapi.org/en/sources/) explains its
combination of Destatis municipality records with OpenStreetMap street/postcode data.
Its [data repository](https://github.com/openpotato/openplzapi.data) publishes a
[processed German street CSV](https://raw.githubusercontent.com/openpotato/openplzapi.data/main/src/de/osm/streets.updated.csv).
The file was listed at **55,216,541 bytes** (about 52.7 MiB). A small range request
confirmed columns `Name,PostalCode,Locality,RegionalKey,Borough,Suburb`: useful for
locality/PLZ/municipality-key relationships, but the CSV does **not** contain
coordinates. Use the processed file rather than reproducing the multi-gigabyte
Germany OSM extraction on the job server.

The repository describes geometric matching errors and 119 municipality regional
keys absent from its street export, mostly places without buildings/proper roads.
[Its FAQ](https://www.openplzapi.org/en/faq/) targets half-yearly updates; the
[published data changelog](https://www.openplzapi.org/en/change-log-data/) listed German
streets dated 10 November 2025 when checked. Verify the actual data release rather
than assuming a current Git commit means refreshed source data.

The prepared dataset is **ODbL 1.0**, with attribution and database share-alike
conditions. Review the intended combination/distribution before adopting it; this
research does not select a license for our database. The older
`suche-postleitzahl.org/downloads` URL returned 404 and its legacy download hostname
did not resolve during these checks, so it is not a verified dependency to build on.

## Official place coordinates: BKG GN250

[BKG Geographische Namen GN250](https://gdz.bkg.bund.de/index.php/default/open-data/geographische-namen-1-250-000-gn250.html)
is a national geographic-name dataset, including settlements and other feature types,
point/bounding-box geometry and administrative identifiers. It is not a postal
directory. BKG describes about 170,000 entries across all feature classes, an annual
update cycle and reference date December 2024 in the September 2026 release.

The verified [UTM32s CSV ZIP](https://daten.gdz.bkg.bund.de/produkte/sonstige/gn250/aktuell/gn250.utm32s.csv.zip)
returned HTTP 200 with size **17,830,485 bytes**. It was not downloaded in this
research. Coordinates need conversion from the published CRS before WGS84 use.
The product uses **Datenlizenz Deutschland – Namensnennung 2.0**, including BKG's
required source and modification notices. This can complement official municipality
identifiers and town names, but cannot supply missing postcode assignments by itself.

## Optional postcode-area preparation: yetzt 2026.02

Checked on **26 October 2026**:
[yetzt/postleitzahlen release 2026.02](https://github.com/yetzt/postleitzahlen/releases/tag/2026.02)
provides compressed **postcode-area geometries**, not a town/municipality directory.
The [generator](https://github.com/yetzt/postleitzahlen/blob/main/bin/import.js)
retains only `postcode` and OSM relation ID `rel` in each feature's properties.
There are no town names, state assignments or street addresses to import from it.
The [source query](https://github.com/yetzt/postleitzahlen#source) also includes
German postcode areas in Jungholz/Kleinwalsertal and Büsingen.

The release's `postleitzahlen.geojson.br` metadata reports **24,406,354 bytes** and
SHA-256 `3ead6646869a389ccd17a00bd4179b287d2a8440f3499f16983cb86aaee99dbd`.
These identify the compressed asset, not an uncompressed GeoJSON file. The binary
could not be downloaded in this sandbox because of DNS failures; no full-release
conversion or postcode/feature count has been verified here. Tests use small,
explicitly synthetic fixtures with the upstream property/geometry structure.

The repository's [license](https://github.com/yetzt/postleitzahlen/blob/main/LICENSE.md)
and [data package](https://github.com/yetzt/postleitzahlen/blob/main/datapackage.json)
declare **ODbL 1.0**, with OpenStreetMap attribution. The converter records that source
license; it does not select a project or combined-database license. Adopting the data
into the public database remains a separate review/approval decision. No data is
bundled, automatically downloaded or imported into PostgreSQL.

The optional standard-library converter creates a review CSV:

```sh
uv run python -m jobsearch.postcodes /tmp/postleitzahlen.geojson /tmp/postcodes-review.csv
```

It accepts **uncompressed** UTF-8 GeoJSON only. A compressed `.br` file needs a
separate administrative preparation step. Existing Node 24 provides Brotli without
installing a Python geospatial/Brotli dependency:

```sh
curl -fsSL --max-time 120 --max-filesize 30000000 \
  https://github.com/yetzt/postleitzahlen/releases/download/2026.02/postleitzahlen.geojson.br \
  -o /tmp/postleitzahlen.geojson.br

node --input-type=module - /tmp/postleitzahlen.geojson.br /tmp/postleitzahlen.geojson <<'JS'
import { createHash } from 'node:crypto';
import { readFileSync, statSync, writeFileSync } from 'node:fs';
import { brotliDecompressSync } from 'node:zlib';
const [, , input, output] = process.argv;
if (statSync(input).size > 30_000_000) throw new Error('Compressed file too large');
const compressed = readFileSync(input);
const expected = '3ead6646869a389ccd17a00bd4179b287d2a8440f3499f16983cb86aaee99dbd';
if (createHash('sha256').update(compressed).digest('hex') !== expected) {
  throw new Error('Release checksum mismatch');
}
const geojson = brotliDecompressSync(compressed, { maxOutputLength: 500 * 1024 * 1024 });
writeFileSync(output, geojson, { flag: 'wx' });
JS

uv run python -m jobsearch.postcodes /tmp/postleitzahlen.geojson /tmp/postcodes-review.csv
```

The converter defaults to a 500 MiB input-file cap and 100,000 features. `--max-bytes`
can change the file cap; it is **not a RAM budget**. Standard-library JSON parsing
loads the file into memory and needs additional space for Python objects. Run large
preparation jobs on an administrative machine rather than beside the public search
worker. Output is written atomically after all features pass validation; existing
artifacts require explicit `--overwrite`. Invalid features fail the whole conversion.

Rows retain five-digit postcode strings, including leading zeroes, and remain
separate for distinct OSM relations sharing a postcode. Each has `lat`, `lon`, its
west/south/east/north envelope and `precision=postal_area_bbox_center`. This is the
center of the complete feature's numeric bounding box across all polygon parts;
it is **not an area centroid, town center, address or guaranteed point inside the
postcode area**. For disconnected areas it can lie between the parts. Coordinates
are approximate and unsuitable for door-to-door commute calculations.

Validation checks Polygon/MultiPolygon nesting, closed rings, coordinate types and
ranges, duplicate relation IDs and nonzero bounding-box extents. It does not certify
polygon topology, hole containment or current postal coverage. Winding and holes do
not change the bounding-box calculation; there is no projection or routing step.

Every row includes `license`, `attribution`, `source_release_url`, the expected
compressed release hash, and the actual uncompressed `input_sha256`. Because the
converter receives only the uncompressed file, it cannot prove that file came from
the pinned compressed asset. It labels `source_verification=unverified_uncompressed_input`
even when an operator separately performed the checksum/decompression step above.
Keep that preparation evidence with the review artifact.

This CSV intentionally does not match `jobsearch import-places`' GeoNames format.
The existing `Place` table cannot represent these area points' source/license/precision
and has mandatory town/state assumptions that this dataset cannot satisfy. A future
importer needs suitable provenance storage and a clear precedence policy before
postcode-radius lookup can use these records. Do not relabel them as cities or merge
them into the bundled CC0 Wikidata snapshot.

## Recommended order for this project

1. Expand offline lookup using the small GeoNames postal dump, keeping current
   Wikidata aliases and all source/precision information. Validate format, country,
   coordinates and state aliases before import; do not publish raw record counts as
   a town-completeness claim.
2. Compare municipality coverage against a pinned Destatis GV-ISys release. Report
   unmatched/ambiguous towns, known PLZ and geocoding coverage publicly.
3. Add OpenPLZ/OSM locality and district relationships or BKG name/coordinate data
   when their additional coverage justifies the import and license handling.

Wikidata remains useful for aliases, stable entity IDs and curated CC0 corrections.
Its [data-access documentation](https://www.wikidata.org/wiki/Wikidata:Data_access)
recommends choosing access methods to match the workload, and explains why fetching
individual entities is not suited to bulk discovery. Expanding beyond the selected
46 entities is possible, but does not establish a complete postal register.
