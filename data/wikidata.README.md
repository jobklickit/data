# Offline location bootstrap

`wikidata_places.json` is a bounded snapshot of 46 German cities/towns, with extra
coverage in Baden-Württemberg. It contains 278 distinct unambiguous names/aliases
and 274 explicitly listed postal codes as of 24 October 2026. These figures describe
this snapshot, not completeness of Wikidata or Germany's postal register.

Every coordinate is a **city point** from Wikidata property P625. Even when a postal
code is explicitly associated with a city, the coordinate remains a city point; it is
not a postal-area centroid, a workplace address, or an entrance suitable for precise
door-to-door routing. Search should display the coordinate precision accordingly.

Postal-code ranges such as Berlin's `10115–14199` are deliberately not expanded.
Only complete five-digit codes explicitly enumerated by the source are imported.
The blank `postal_code` key denotes a city-only lookup row. Known ambiguous aliases
such as unqualified "Frankfurt" are omitted, while qualified city names remain.

The snapshot stores only labels, useful aliases, coordinates, explicit postal codes,
entity revision IDs, source URLs, and curated German state codes. Full entity data,
people-related statements, descriptions, and references are not retained.

Structured Wikidata data is [CC0](https://www.wikidata.org/wiki/Wikidata:Licensing).
Each record links to the exact JSON entity endpoint used. State codes and the bounded
list of places are curated in `wikidata_place_seeds.json`; adding an item requires
reviewing its identity and state code, not simply accepting a name search result.

The regular setup imports this checked-in snapshot into PostgreSQL, so an empty
database does not require a manual GeoNames download or a live geocoding request.
Imports preserve existing, more detailed coordinates for real postal codes.

Administrative refreshes use the documented
[Wikidata Linked Data Interface](https://www.wikidata.org/wiki/Wikidata:Data_access)
through the same polite client as other data imports. Wikidata's robots.txt explicitly
allows formatted `Special:EntityData/*.json` resources. Its SPARQL endpoint and `/w/`
API paths are disallowed for robots and are not used. A real contact URL remains
required for live requests. Failures retain the previous complete snapshot.

For wider coverage, extend the curated snapshot or import a separately obtained open
German postal dataset. No online geocoding or live Wikidata calls run during search.
