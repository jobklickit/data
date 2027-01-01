"""Open jobs as columns in the API's memory: filters, counts and sort orders of a search
without the database.

The index columns take about 300 bytes a job and its vector 432; any
combination of filters is a few array operations. PostgreSQL stays the only datastore: it
answers keyword matches and the rows of the page shown.
"""

import ctypes
import gc
import hashlib
import logging
import math
import os
import pickle
import re
import stat
import threading
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from heapq import nsmallest
from itertools import islice
from pathlib import Path
from uuid import UUID

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from jobsearch.config import settings
from jobsearch.ingestion.geocode import REGION_IDS, region_code
from jobsearch.title_groups import display_groups
from jobsearch.translations import LANGUAGE, join_translations

logger = logging.getLogger(__name__)

# A meaning search compares bits first, then the vectors of the WIDE jobs with the fewest
# differing sign bits. Vectors are kept as int8 here: comparing 2000 in PostgreSQL took
# thousands of scattered page reads a search. Measured on 133k jobs, 40 queries: 98 of the
# true top 100 are found and 97 % of the top 1000 (91 and 64 % with those 2000).
WIDE = 32000
CHUNK = 5000
NEVER = np.iinfo(np.int64).min
# Words a title filter finds in every spelling: "PhD" also in "Ph.D.", "Postdoc" in "Post-Doc".
# Kept to these: ignoring all separators would find "phd" in "Graph-Datenbank". A PhD starts a
# word ("Lymphdrainage" is none); the check follows "ph" so that the scan can look for that.
PHD, POSTDOC = r"ph(?<![a-z]ph)(?:d|[. -]{1,2}d\b)\.?", r"post[ -]?doc"
SPELLED = re.compile(f"({PHD}|{POSTDOC})")

JOBS = text(f"""
    SELECT uuid_send(j.id),
           (extract(epoch FROM j.last_seen_at) * 1000000)::bigint,
           (extract(epoch FROM j.posted_at) * 1000000)::bigint,
           j.offer_type, j.remote_type, j.entry_level, j.is_staffing_agency IS TRUE,
           'full_time' = ANY (j.employment_type), 'part_time' = ANY (j.employment_type),
           coalesce(nullif(j.salary_min, 0), nullif(j.salary_max, 0))::float8,
           j.salary_currency, j.salary_period,
           j.countries, j.company_name, lower(j.location_text), lower(j.title),
           j.content_hash, j.opportunity_key, {LANGUAGE},
           (extract(epoch FROM least(j.posted_at, j.first_seen_at)) * 1000000)::bigint
    FROM jobs j WHERE j.closed_at IS NULL
""")
# Each job's number in the keyword table. Its own read: joined to the query above, it was
# one index lookup per job (4 GB of page reads at 133k jobs).
NUMBERS = text("SELECT uuid_send(job_id), n FROM job_search")
# The other tables are read whole, without a join to jobs (each join read the jobs table
# from disk once more); rows of closed jobs find no row here and are dropped.
LOCATIONS = text("SELECT uuid_send(job_id), lat, lon, region FROM job_locations")
ATTRIBUTES = text("SELECT uuid_send(job_id), code, status FROM job_attributes")
# Which boards list a job, for the publisher cap (search.publisher_groups).
SOURCES = text("SELECT uuid_send(job_id), company_id FROM job_sources")
# Job titles that several employers use, most employers first: the search box suggests them. By
# employers, not jobs: one staffing firm lists hundreds of "Staplerfahrer".
TITLES = text("""
    SELECT normalized_title, mode() WITHIN GROUP (ORDER BY title)
    FROM jobs WHERE closed_at IS NULL AND length(normalized_title) BETWEEN 3 AND 60
    GROUP BY normalized_title HAVING count(DISTINCT lower(company_name)) >= 3
    ORDER BY count(DISTINCT lower(company_name)) DESC, normalized_title
""")
VECTORS = """
    SELECT uuid_send(job_id), content_hash, vector_send(embedding)
    FROM job_embeddings WHERE model_key = :key
"""


class Codes(dict):
    """Value -> small integer, in order of first appearance."""

    def __missing__(self, value):
        self[value] = len(self)
        return self[value]

    def of(self, values) -> np.ndarray:
        return np.fromiter((self[value] for value in values), np.int32, len(values))


def spelled(core: str, title: str) -> str:
    """A normalized (lowercase) title in the spelling of an original one: "it-berater" from
    "Junior IT-Berater (m/w/d)" is "IT-Berater"."""
    words = {word.lower(): word for word in title.split()}
    return " ".join(words.get(word, word) for word in core.split())


def halves(ids: bytes) -> tuple[np.ndarray, np.ndarray]:
    """uuids as two unsigned integers each; (high, low) orders like PostgreSQL's uuid."""
    pairs = np.frombuffer(ids, ">u8").reshape(-1, 2)
    return pairs[:, 0].astype(np.uint64), pairs[:, 1].astype(np.uint64)


def pack(values: np.ndarray) -> np.ndarray:
    """Sign bits of centred vectors, as 64-bit words."""
    return np.packbits(values > 0, axis=-1).view(np.uint64)


def quantized(vectors: np.ndarray) -> np.ndarray:
    """Vectors as int8, each scaled to its own largest value. Cosines stay within about
    0.0005 of the stored vectors'; the scale itself drops out of them."""
    largest = np.abs(vectors).max(axis=1, keepdims=True)
    return np.rint(vectors / np.maximum(largest, 1e-30) * 127).astype(np.int8)


def unit(lines: np.ndarray) -> np.ndarray:
    """int8 vectors as floats of length one."""
    values = lines.astype(np.float32)
    # For up to 1024 int8 values the sum of squares fits exactly in float32.
    if values.shape[1] <= 1024:
        lengths = np.sqrt(np.einsum("ij,ij->i", values, values))
    else:
        lengths = np.linalg.norm(values, axis=1)
    values /= np.maximum(lengths[:, None], 1e-30)
    return values


class Index:
    """One value per open job ("row") unless noted. Text columns are codes into a Codes."""

    count: int
    high: np.ndarray  # the job id's upper and lower 64 bits
    low: np.ndarray
    by_high: np.ndarray  # rows ordered by `high`, and those values: id -> row
    sorted_high: np.ndarray
    id_rank: np.ndarray  # position in id order, the tie-break of every sort
    # Rows by when the job came in: posted, or first seen if that was earlier (half of the
    # jobs "posted" today are older ones whose employer moved the date) or no date is stated.
    newest: np.ndarray
    number: np.ndarray  # job_search.n, -1 without a row there
    numbers: np.ndarray  # the same sorted, and their rows: n -> row
    by_number: np.ndarray
    last_seen: np.ndarray  # microseconds since 1970
    posted: np.ndarray  # NEVER if unknown
    offer: np.ndarray
    remote: np.ndarray
    entry: np.ndarray
    staffing: np.ndarray
    full_time: np.ndarray
    part_time: np.ndarray
    amount: np.ndarray  # stated salary, NaN if none
    currency: np.ndarray
    period: np.ndarray
    language: np.ndarray  # above 0 German, below 0 English, see translations.LANGUAGE
    company: np.ndarray  # lowercased name
    place: np.ndarray  # lowercased location_text
    opportunity: np.ndarray  # representative row per group, independent of rank
    display_group: np.ndarray  # website only: also recurring title patterns, translated ads
    content: np.ndarray  # hash of content_hash: has the job changed since its vector bits?
    offers: Codes
    remotes: Codes
    currencies: Codes
    periods: Codes
    companies: Codes
    company_names: list[str]  # original spelling per case-insensitive company code
    company_counts: np.ndarray
    common_titles: list[str]  # see TITLES
    places: Codes
    titles: bytes  # lowercased, UTF-8, separated by NUL
    title_start: np.ndarray  # where each row's title starts in `titles`
    no_country: np.ndarray
    countries: dict[str, np.ndarray]  # country code -> rows with a workplace there
    attributes: dict[tuple, np.ndarray]  # (code, status) -> rows
    # One entry per workplace (job_locations row):
    location_row: np.ndarray
    lat: np.ndarray  # NaN without a point
    lon: np.ndarray
    region: np.ndarray  # German state ID, 0 if unknown
    has_location: np.ndarray
    has_point: np.ndarray
    source_row: np.ndarray  # one entry per job_sources row: the job, and the board listing it
    source_board: np.ndarray
    # Meaning search. Vectors and their bits are shared by successive indexes, so a reload
    # needs no second copy: `line` says where a job's are, -1 without a current vector.
    line: np.ndarray
    vectors: np.ndarray  # int8, see quantized
    bits: np.ndarray  # signs of (vector - mean)
    mean: np.ndarray | None  # None without vectors
    # Filled while serving: sort orders, resolved place names, reusable matches.
    orders: dict[str, np.ndarray]
    origins: dict[str, tuple[float, float]]
    matches: dict[
        tuple, np.ndarray | tuple[np.ndarray, np.ndarray] | tuple[np.ndarray, np.ndarray, dict]
    ]

    def rows_of(self, high: np.ndarray, low: np.ndarray) -> np.ndarray:
        """The row of each uuid, -1 for jobs this index does not hold."""
        if not self.count:
            return np.full(len(high), -1, np.int32)
        at = np.minimum(np.searchsorted(self.sorted_high, high), self.count - 1)
        rows = self.by_high[at]
        return np.where((self.high[rows] == high) & (self.low[rows] == low), rows, -1)

    def rows_of_numbers(self, numbers) -> np.ndarray:
        """The row of each job_search.n, as a keyword query returns them; -1 for a job
        stored after this index was loaded."""
        numbers = np.asarray(numbers, np.int32)
        if not len(self.numbers):
            return np.full(len(numbers), -1, np.int32)
        at = np.minimum(np.searchsorted(self.numbers, numbers), len(self.numbers) - 1)
        return np.where(self.numbers[at] == numbers, self.by_number[at], -1)

    def ids(self, rows) -> list[UUID]:
        high, low = self.high[rows].tolist(), self.low[rows].tolist()
        return [UUID(int=(h << 64) | lo) for h, lo in zip(high, low, strict=True)]

    def flag(self, rows) -> np.ndarray:
        """Row numbers as a yes/no column."""
        out = np.zeros(self.count, bool)
        out[rows] = True
        return out

    def suggest_companies(self, text: str, limit: int = 10) -> list[tuple[str, int]]:
        """Search distinct employers instead of grouping the jobs table on each keystroke."""
        term = text.strip().lower()
        if not term:
            return []
        matches = (
            (name != term, not name.startswith(term), -int(self.company_counts[code]), name, code)
            for name, code in self.companies.items()
            if term in name
        )
        return [
            (self.company_names[code], -negative_count)
            for _, _, negative_count, _, code in nsmallest(limit, matches)
        ]

    def suggest_titles(self, text: str, limit: int = 6) -> list[str]:
        """Common job titles for what is being typed: that very title, then up to `limit` more.
        Some start with it, then come compounds ("Arzt": Facharzt, Oberarzt) and titles with it
        further on. A compound stands alone, as "Facharzt für Neurologie", "… für Radiologie"
        and so on would take every place."""
        term = text.strip().lower()
        if not term:
            return []
        # Under four letters only the start of a word: "it" is in every "Mitarbeiter".
        part = re.escape(term)
        word = re.compile(rf"[\w-]*{part}[\w-]*" if len(term) >= 4 else rf"(?<!\w){part}", re.I)
        typed, starts, others = [], [], []
        seen = set()
        for title in self.common_titles:
            found = word.search(title)
            if not found:
                continue
            if not found[0].lower().startswith(term):
                title = found[0].strip("-")
            # "Koch/Köchin", "Koch*in" and "Koch in" (a town followed) are "Koch".
            name = re.split(r"\s*[/*:]|\s+in$", title.lower())[0]
            if name in seen:
                continue
            seen.add(name)
            if name == term:
                typed.append(title[: len(name)])
            else:
                (starts if title.lower().startswith(term) else others).append(title)
        return typed + [*starts[:3], *others[:3], *starts[3:], *others[3:]][:limit]

    def title_at(self, row: int) -> str:
        """One lowercased title without decoding the entire index."""
        start = int(self.title_start[row])
        stop = int(self.title_start[row + 1]) - 1 if row + 1 < self.count else len(self.titles)
        return self.titles[start:stop].decode()

    def title_has(self, term: str) -> np.ndarray:
        """Jobs whose lowercased title contains the term, literally but for SPELLED words."""
        needle = term.lower()
        if "\0" in needle or not needle:
            return np.zeros(self.count, bool)
        pattern = "".join(
            (PHD if part.startswith("ph") else POSTDOC) if spelled % 2 else re.escape(part)
            for spelled, part in enumerate(SPELLED.split(needle))
        )
        # Through the end of the title: a one-letter term is one match per job.
        matches = re.finditer(pattern.encode() + rb"[^\0]*", self.titles)
        found = np.fromiter((m.start() for m in matches), np.intp)
        return self.flag(np.searchsorted(self.title_start, found, "right") - 1)

    def at_employer(self, name: str) -> np.ndarray:
        """Jobs of the employers with these words in their name, or none when the words may mean
        a kind of job: more than a third as many jobs elsewhere have them in the title. So "Hela"
        and "DRK" are employers, "Koch", "SAP" and "Bau" are not."""
        needle = name.lower()
        words = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)")
        codes = [
            code
            for company, code in self.companies.items()
            if needle in company and words.search(company)
        ]
        if not codes:
            return np.zeros(self.count, bool)
        own = np.isin(self.company, codes)
        jobs = int(own.sum())
        titles = map(self.title_at, np.flatnonzero(self.title_has(needle) & ~own))
        elsewhere = sum(1 for _ in islice(filter(words.search, titles), jobs // 3 + 1))
        return own if elsewhere * 3 <= jobs else np.zeros(self.count, bool)

    def within(self, lat: float, lon: float, radius_km: float) -> np.ndarray:
        """Workplaces (location rows) inside the circle; the same box and great-circle
        distance the SQL filter used."""
        latitude_delta = radius_km / 110
        maximum_latitude = min(90, abs(lat) + latitude_delta)
        longitude_delta = radius_km / (110 * max(0.01, math.cos(math.radians(maximum_latitude))))
        box = (
            (self.lat >= lat - latitude_delta)
            & (self.lat <= lat + latitude_delta)
            & (self.lon >= lon - longitude_delta)
            & (self.lon <= lon + longitude_delta)
        )
        rows = np.flatnonzero(box)
        for start in range(0, len(rows), CHUNK):
            batch = rows[start : start + CHUNK]
            latitude, longitude = self.lat[batch], self.lon[batch]
            a = (
                np.sin(np.radians(latitude - lat) / 2) ** 2
                + math.cos(math.radians(lat))
                * np.cos(np.radians(latitude))
                * np.sin(np.radians(longitude - lon) / 2) ** 2
            )
            distance = 6371 * 2 * np.arcsin(np.sqrt(np.minimum(1.0, a)))
            box[batch] = distance <= radius_km
        return box

    def since(self, column: np.ndarray, days: int) -> np.ndarray:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        return column >= int(cutoff.timestamp() * 1_000_000)

    def order(self, db: Session, sort: str) -> np.ndarray:
        """Every row in the order of a sort key, as ORDER BY gave it: missing values last,
        equal keys by job id. Computed on first use (text keys ask the database how it
        collates them) and kept for this index's life."""
        if sort in ("relevance", "newest"):
            return self.newest
        if sort not in self.orders:
            column, direction = sort.rsplit("_", 1)
            if column == "salary":
                key = self.amount
            elif column == "remote":
                position = {"hybrid": 0.0, "remote": 1.0, "onsite": 2.0}
                key = np.array([position.get(name, np.nan) for name in self.remotes])[self.remote]
            elif column == "title":
                titles = self.titles.decode().split("\0") if self.count else []
                ranks = collated(db, set(titles) - {""})
                key = np.array([ranks.get(title, np.nan) for title in titles], float)
            else:
                names, codes = (
                    (self.companies, self.company)
                    if column == "company"
                    else (self.places, self.place)
                )
                key = ranked(db, names, blank=np.nan)[codes]
            missing = ~np.isfinite(key)
            keys = [self.id_rank, np.where(missing, np.inf, -key if direction == "desc" else key)]
            if column == "salary":
                # First jobs with an amount; within them by currency, then period, then amount.
                keys += [
                    ranked(db, self.periods)[self.period],
                    ranked(db, self.currencies)[self.currency],
                    np.isnan(self.amount),
                ]
            self.orders[sort] = np.lexsort(keys).astype(np.int32)
        return self.orders[sort]

    def nearest(self, vector, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Of these rows, the WIDE most likely closest to the query vector (all of them when
        there are no more), and their cosine similarities to it."""
        rows = rows[self.line[rows] >= 0]
        if self.mean is None or not len(rows):
            return rows[:0], np.empty(0, np.float32)
        query = np.asarray(vector, np.float32)
        query = query / np.linalg.norm(query)
        words = self.bits.shape[1]
        if len(rows) > WIDE and words:
            signs = pack((query - self.mean)[: words * 64])
            # Keep the original uint64 reduction and partition order, including ties.
            # Gather only a batch of sign bits at once. np.take returns a private copy.
            differing = np.empty(len(rows), np.uint64)
            for start in range(0, len(rows), CHUNK):
                batch = slice(start, start + CHUNK)
                bits = np.take(self.bits, self.line[rows[batch]], axis=0)
                bits ^= signs
                differing[batch] = np.bitwise_count(bits).sum(axis=1)
            rows = rows[np.argpartition(differing, WIDE)[:WIDE]]
        batches = [self.line[rows[at : at + CHUNK]] for at in range(0, len(rows), CHUNK)]
        return rows, np.concatenate(
            [unit(np.take(self.vectors, lines, axis=0)) @ query for lines in batches]
        )


def collated(db: Session, values) -> dict:
    """Position of each text in the database's sort order."""
    values = list(values)
    order = db.execute(
        text("SELECT o FROM unnest(cast(:values AS text[])) WITH ORDINALITY u(t, o) ORDER BY t"),
        {"values": values},
    ).scalars()
    return {values[o - 1]: float(rank) for rank, o in enumerate(order)}


def ranked(db: Session, names: Codes, blank: float = 0.0) -> np.ndarray:
    """Sort position per code; a missing value sorts last, an empty one where `blank` says
    (NaN: like a missing one)."""
    ranks = collated(db, [name for name in names if name])
    ranks[""] = blank if np.isnan(blank) else -1.0
    return np.array([ranks.get(name, np.inf) for name in names], float)


def grouped(keys: Codes, codes: list, rows: list) -> dict:
    """Rows per key, from (code, row) pairs collected in chunks."""
    if not codes:
        return {}
    code, row = np.concatenate(codes), np.concatenate(rows, dtype=np.int32)
    order = np.argsort(code, kind="stable")
    bounds = np.searchsorted(code[order], np.arange(len(keys) + 1))
    return {key: row[order[bounds[i] : bounds[i + 1]]] for key, i in keys.items()}


def chunks(db: Session, statement, parameters=None):
    # Streamed in chunks as columns: all rows at once were 250 MB of tuples at 130k jobs.
    result = db.execute(statement, parameters or {}, execution_options={"stream_results": True})
    for chunk in result.partitions(CHUNK):
        yield list(zip(*chunk, strict=True))


def opportunity_rows(keys: np.ndarray, places: np.ndarray) -> np.ndarray:
    """Keep ambiguous groups (multiple requisitions at one place) separate.
    Bound expansion of a page even if a feed repeats one template everywhere."""
    rows = np.arange(len(keys), dtype=np.int32)
    order = np.lexsort((places, keys))
    ordered = keys[order]
    starts = np.r_[True, ordered[1:] != ordered[:-1]] if len(rows) else np.empty(0, bool)
    first = np.flatnonzero(starts)
    counts = np.diff(np.append(first, len(rows)))
    repeated = ~starts & (places[order] == np.roll(places[order], 1))
    ambiguous = np.logical_or.reduceat(repeated, first) | (counts > 100)
    grouped_rows = np.repeat(order[first], counts)
    mask = ~np.repeat(ambiguous, counts) & (ordered != b"")
    rows[order[mask]] = grouped_rows[mask]
    return rows


def load(db: Session, previous: "Index | None" = None) -> Index:
    """Read every open job. `previous` (the index being replaced) lends its vector bits for
    jobs whose content has not changed, so a reload does not read the embeddings again."""
    started = time.monotonic()
    ix = Index()
    # Per chunk only arrays and one bytes object are kept: long-lived small objects (a list
    # of every title, say) cost several times the index in memory the process never returns.
    ids, columns, titles = [], [], []
    offers, remotes, currencies, periods, companies, places = (Codes() for _ in range(6))
    country, country_codes, country_rows, stateless = Codes(), [], [], []
    ix.company_names = []

    def company_code(name: str) -> int:
        code = companies[name.lower()]
        if code == len(ix.company_names):
            ix.company_names.append(name)
        return code

    count = 0
    for c in chunks(db, JOBS):
        ids.append(b"".join(c[0]))
        columns.append(
            (
                np.array(c[1], np.int64),
                np.array([NEVER if at is None else at for at in c[2]], np.int64),
                offers.of(c[3]),
                remotes.of(c[4]),
                np.array(c[5], bool),
                np.array(c[6], bool),
                np.array(c[7], bool),
                np.array(c[8], bool),
                np.array([np.nan if amount is None else amount for amount in c[9]], float),
                currencies.of(c[10]),
                periods.of(c[11]),
                np.fromiter(map(company_code, c[13]), np.int32, len(c[13])),
                places.of(c[14]),
                np.array([hash(content) for content in c[16]], np.int64),
                np.array(c[18], np.int8),
                np.array(c[19], np.int64),
                np.array([key or b"" for key in c[17]], "S16"),
            )
        )
        workplaces = [len(codes) for codes in c[12]]
        rows = np.arange(count, count + len(c[0]), dtype=np.int32)
        country_rows.append(np.repeat(rows, workplaces))
        country_codes.append(country.of([code for codes in c[12] for code in codes]))
        stateless.append(np.array(workplaces) == 0)
        titles.append("\0".join(c[15]).encode())
        count += len(c[0])
    ix.count = count
    ix.high, ix.low = halves(b"".join(ids))
    del ids
    kinds = (
        [np.int64] * 2
        + [np.int32] * 2
        + [bool] * 4
        + [float]
        + [np.int32] * 4
        + [np.int64, np.int8, np.int64]
    )
    (
        ix.last_seen,
        ix.posted,
        ix.offer,
        ix.remote,
        ix.entry,
        ix.staffing,
        ix.full_time,
        ix.part_time,
        ix.amount,
        ix.currency,
        ix.period,
        ix.company,
        ix.place,
        ix.content,
        ix.language,
        arrived,
        opportunity_keys,
    ) = (
        [np.concatenate(column) for column in zip(*columns, strict=True)]
        if columns
        else [np.empty(0, kind) for kind in [*kinds, "S16"]]
    )
    del columns
    ix.company_counts = np.bincount(ix.company)
    ix.common_titles = [spelled(core, title) for core, title in db.execute(TITLES)]
    ix.opportunity = opportunity_rows(opportunity_keys, ix.place)
    del opportunity_keys
    ix.offers, ix.remotes, ix.currencies, ix.periods, ix.companies, ix.places = (
        offers,
        remotes,
        currencies,
        periods,
        companies,
        places,
    )
    ix.by_high = np.argsort(ix.high, kind="stable").astype(np.int32)
    ix.sorted_high = ix.high[ix.by_high]
    ix.id_rank = np.empty(count, np.int32)
    # The high half already orders UUIDs unless two jobs share that half.
    by_id = ix.by_high
    if np.any(ix.sorted_high[1:] == ix.sorted_high[:-1]):
        by_id = np.lexsort((ix.low, ix.high))
    ix.id_rank[by_id] = np.arange(count, dtype=np.int32)
    ix.newest = np.lexsort((ix.id_rank, -arrived)).astype(np.int32)
    del arrived
    ix.number = np.full(count, -1, np.int32)
    for c in chunks(db, NUMBERS):
        rows = ix.rows_of(*halves(b"".join(c[0])))
        ix.number[rows[rows >= 0]] = np.array(c[1], np.int32)[rows >= 0]
    ix.by_number = np.argsort(ix.number, kind="stable").astype(np.int32)
    ix.by_number = ix.by_number[ix.number[ix.by_number] >= 0]
    ix.numbers = ix.number[ix.by_number]
    ix.titles = b"\0".join(titles)
    del titles
    ends = np.flatnonzero(np.frombuffer(ix.titles, np.uint8) == 0)
    ix.title_start = np.concatenate(([0], ends + 1))
    ix.mean = None
    ix.no_country = np.concatenate(stateless) if stateless else np.empty(0, bool)
    ix.countries = grouped(country, country_codes, country_rows)
    ix.orders = {"last_seen": np.lexsort((ix.id_rank, -ix.last_seen)).astype(np.int32)}
    ix.origins, ix.matches = {}, {}
    del ends, country_codes, country_rows, stateless

    ix.display_group = join_translations(db, ix, display_groups(db, ix))

    # Drop each table's temporary chunks before reading the next one.
    load_locations(db, ix)
    load_metadata(db, ix)
    load_vectors(db, ix, previous)
    logger.info("Search index: %d jobs in %.1f s", count, time.monotonic() - started)
    return ix


def load_locations(db: Session, ix: Index) -> None:
    parts: list[tuple] = []

    @lru_cache(None)
    def region(name):  # a German state's code, or nothing
        return REGION_IDS.get(region_code(name) or "", 0)

    for c in chunks(db, LOCATIONS):
        rows = ix.rows_of(*halves(b"".join(c[0])))
        known = rows >= 0
        parts.append(
            (
                rows[known],
                np.array(c[1], float)[known],
                np.array(c[2], float)[known],
                np.fromiter(map(region, c[3]), np.uint8, len(rows))[known],
            )
        )
    if parts:
        ix.location_row, ix.lat, ix.lon, ix.region = (
            np.concatenate(part) for part in zip(*parts, strict=True)
        )
    else:
        ix.location_row = np.empty(0, np.int32)
        ix.lat = ix.lon = np.empty(0, float)
        ix.region = np.empty(0, np.uint8)
    ix.has_location = ix.flag(ix.location_row)
    ix.has_point = ix.flag(ix.location_row[~np.isnan(ix.lat)])


def load_metadata(db: Session, ix: Index) -> None:
    listed, boards = [np.empty(0, np.int32)], [np.empty(0, np.int32)]
    for c in chunks(db, SOURCES):
        rows = ix.rows_of(*halves(b"".join(c[0])))
        listed.append(rows[rows >= 0])
        boards.append(np.array(c[1], np.int32)[rows >= 0])
    ix.source_row, ix.source_board = np.concatenate(listed), np.concatenate(boards)

    del listed, boards

    statuses, status_codes, status_rows = Codes(), [], []
    for c in chunks(db, ATTRIBUTES):
        rows = ix.rows_of(*halves(b"".join(c[0])))
        status_codes.append(statuses.of(list(zip(c[1], c[2], strict=True)))[rows >= 0])
        status_rows.append(rows[rows >= 0])
    ix.attributes = grouped(statuses, status_codes, status_rows)


def vector_chunks(db: Session, ix: Index, key: str):
    if ix.mean is None:
        yield from chunks(db, text(VECTORS), {"key": key})
        return
    # Hundreds of thousands of new ads can still be waiting for their first embedding.
    # Limit the UUID list and its encoded SQL parameter. Nearby IDs share index pages.
    statement = text(VECTORS + " AND job_id = ANY (:ids)")
    missing = ix.by_high[ix.line[ix.by_high] < 0]
    for start in range(0, len(missing), CHUNK):
        ids = ix.ids(missing[start : start + CHUNK])
        yield from chunks(db, statement, {"key": key, "ids": ids})


def load_vectors(db: Session, ix: Index, previous: Index | None) -> None:
    """The vector of each job's current content. Lines `previous` uses for the same content
    are kept; others go to lines it does not use, because searches still read them there."""
    config = settings()
    dimensions, words = config.embedding_dimensions, config.embedding_dimensions // 64
    ix.line = np.full(ix.count, -1, np.int32)
    ix.vectors = np.zeros((0, dimensions), np.int8)
    ix.bits = np.zeros((0, words), np.uint64)
    ix.mean = None
    taken = np.empty(0, np.int32)
    if previous is not None and previous.mean is not None and previous.count:
        # Stored bits and query bits must share one mean, so it stays for the process's life.
        ix.mean, ix.vectors, ix.bits = previous.mean, previous.vectors, previous.bits
        old = previous.rows_of(ix.high, ix.low)
        kept = (old >= 0) & (previous.content[old] == ix.content)
        ix.line[kept] = previous.line[old[kept]]
        taken = previous.line[previous.line >= 0]
        del old, kept
    unused = np.ones(len(ix.vectors), bool)
    unused[taken] = False
    free = np.flatnonzero(unused)
    missing = int((ix.line < 0).sum())
    if missing > len(free):
        # Room for a quarter more jobs: memory never written to costs nothing.
        size = len(ix.vectors)
        more = missing - len(free) + max(ix.count // 4, CHUNK)
        vectors = np.zeros((size + more, dimensions), np.int8)
        bits = np.zeros((size + more, words), np.uint64)
        # Fancy indexing all taken lines at once makes a third copy of the vectors.
        for start in range(0, len(taken), CHUNK):
            batch = taken[start : start + CHUNK]
            vectors[batch] = ix.vectors[batch]
            bits[batch] = ix.bits[batch]
        ix.vectors, ix.bits = vectors, bits
        free = np.concatenate([free, np.arange(size, size + more)])
    used = 0
    for c in vector_chunks(db, ix, config.model_key):
        rows = ix.rows_of(*halves(b"".join(c[0])))
        # Only a vector of the job's current content counts (a stale one waits for the crawl).
        current = rows >= 0
        current[current] = (
            np.array([hash(content) for content in c[1]])[current] == ix.content[rows[current]]
        )
        # vector_send: two 16-bit integers, then big-endian floats.
        sent = np.frombuffer(b"".join(c[2]), np.uint8).reshape(len(rows), -1)[current, 4:]
        lines = free[used : used + len(sent)]
        ix.vectors[lines] = quantized(np.ascontiguousarray(sent).view(">f4").astype(np.float32))
        ix.line[rows[current]] = lines
        used += len(sent)
    new = free[:used]
    batches = [new[start : start + CHUNK] for start in range(0, used, CHUNK)]
    if ix.mean is None and used:
        total = np.zeros(dimensions, np.float32)
        for lines in batches:
            total += unit(ix.vectors[lines]).sum(axis=0)
        ix.mean = total / np.float32(used)
    for lines in batches:
        ix.bits[lines] = pack((unit(ix.vectors[lines]) - ix.mean)[:, : words * 64])


# The index the API serves from, replaced as a whole by keep_fresh. Elsewhere (tests, the
# command line) there is none and every search loads its own, exact and slow.
_serving: Index | None = None
_starting = False  # the API runs and has not finished its first load
_load_seconds = 0.0  # what the last load took


class Loading(Exception):
    """The API has started, its first index load has not finished: no search yet."""


def current(db: Session) -> Index:
    if _serving is None and _starting:
        raise Loading
    return _serving or load(db)


def serve(db: Session) -> None:
    """Load once and keep: for a process that searches one snapshot many times (evaluation)."""
    global _serving
    _serving = load(db)


def origins() -> dict:
    """Places a search named, already resolved to points, for as long as one index serves."""
    if _serving is None:
        return {}
    if len(_serving.origins) > 10_000:
        _serving.origins.clear()
    return _serving.origins


def fingerprint(db: Session) -> int:
    """Changes whenever a row of the indexed tables was written (PostgreSQL's own counters)."""
    return db.execute(
        text(
            "SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0)::bigint"
            " FROM pg_stat_user_tables WHERE schemaname = current_schema() AND relname IN"
            " ('jobs', 'job_locations', 'job_attributes', 'job_embeddings', 'job_search')"
        )
    ).scalar_one()


_seen: int | None = None


def refresh() -> None:
    """Load the index if there is none or the data changed. Never raises: a failed reload
    keeps the previous index."""
    from jobsearch.db import session

    global _serving, _seen, _load_seconds
    try:
        with session() as db:
            now = fingerprint(db)
            if _serving is None and (cached := from_cache()) is not None:
                _serving, _seen = cached, now
            elif _serving is None or now != _seen:
                started = time.monotonic()
                _serving, _seen = load(db, _serving), now
                _load_seconds = time.monotonic() - started
                to_cache(_serving)
        release()
    except Exception:
        logger.exception("Search index refresh failed; serving the previous one")


def cache_key() -> bytes:
    """A cached index is only valid for the code that built it."""
    here = Path(__file__).parent
    return hashlib.sha256(
        b"".join(
            (here / name).read_bytes()
            for name in ("index.py", "title_groups.py", "translations.py", "ingestion/geocode.py")
        )
    ).digest()


def from_cache() -> "Index | None":
    path = settings().dev_index_cache
    if not path:
        return None
    try:
        # Unpickling runs code: only a file that this user wrote and no one else can change.
        info = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            return None
        with Path(path).open("rb") as f:
            key, ix = pickle.load(f)
    except (OSError, EOFError, pickle.UnpicklingError, ValueError):
        return None
    if key != cache_key():
        return None
    logger.info("Search index: %d jobs from %s", ix.count, path)
    return ix


def to_cache(ix: Index) -> None:
    if path := settings().dev_index_cache:
        Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = f"{path}.{os.getpid()}"
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            pickle.dump((cache_key(), ix), f, protocol=5)
        os.replace(temporary, path)


def release() -> None:
    """Hand the memory of a load's leftovers and of the replaced index back to the system.
    glibc keeps it otherwise: 400 MB resident instead of 210 MB at 400k jobs (measured)."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass  # not glibc (macOS): nothing to trim


def start(stop: threading.Event) -> None:
    """Load the index in a background thread and keep it fresh until `stop` is set. The
    API starts without waiting for the initial scan. Searches raise Loading
    until it is there."""
    global _starting
    _starting = True
    threading.Thread(target=keep_fresh, args=(stop,), daemon=True, name="search-index").start()


def keep_fresh(stop: threading.Event) -> None:
    """Reload whenever the data changed, checked every index_refresh_seconds, or less often
    when reloads are slow: they take at most a tenth of the time. A load reads whole tables;
    during a crawl that kept a small server's disk busy and its page cache cold for searches.
    A job appears in searches at most that much later than it was stored; a closed one is
    dropped at once when its page is read."""
    global _serving, _seen, _starting
    refresh()
    # A failed first load is tried again soon, not after the full interval.
    while not stop.wait(
        max(settings().index_refresh_seconds, 9 * _load_seconds) if _serving else 15
    ):
        refresh()
    _serving = _seen = None
    _starting = False
