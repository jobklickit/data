"""Show the German and the English ad of one vacancy as one result.

A model cannot tell such a pair: its vectors are no closer than those of two different jobs of
the employer. The layout and the names survive a translation: measured on 650k ads, nearly all
pairs found here were translations. Both ads stay in the index, each with its own link.
"""

import re
from difflib import SequenceMatcher
from functools import lru_cache

import numpy as np
from sqlalchemy import text

from jobsearch.title_groups import tokens

TEXTS = text("SELECT id, description_text FROM jobs WHERE id = ANY(:ids) AND closed_at IS NULL")
# How German (positive) or English (negative) an ad's beginning is, for the query that reads
# every job anyway. ponytail: these two languages only; French and Italian ads stay apart.
LANGUAGE = " ".join(
    f"{sign} (strpos(j.snippet, ' {word} ') > 0)::int"
    for sign, words in (
        ("+", "und der die mit für wir den"),
        ("-", "and the of with to for our"),
    )
    for word in words.split()
)
CLEAR = 2  # that many more words of one language than of the other
DAY = 86_400_000_000
MOST = 40  # ads per language, employer, place and day; more is a template, not a translation
MOST_LINES = 400  # alignment takes memory for every pair of lines, and other sites write the ads
# Written alike in both languages: numbers, abbreviations and what English capitalizes inside a
# sentence. German capitalizes every noun, so only the English ad tells which words are names.
NAME = re.compile(
    r"(?<=[a-zäöüß,;()] )[A-ZÄÖÜ][\w&/+-]*\w"
    r"|(?<![\w.,-])\w*(?:\d|[A-Z][A-Z])[\w.&/+-]*(?<![.,/-])"
)
WORD = re.compile(r"[^\W_](?:[\w.,&/+-]*[^\W_])?[+#]*")


def language(ix, row: int) -> str | None:
    sign = ix.language[row]
    return None if abs(sign) < CLEAR else "Deutsch" if sign > 0 else "Englisch"


def layout(description: str) -> tuple[int, ...]:
    lines = [len(line.strip()) for line in description.splitlines() if line.strip()]
    return tuple(lines[:MOST_LINES])


@lru_cache(20_000)  # an index reload meets mostly the same ads
def alignment(a: tuple[int, ...], b: tuple[int, ...]) -> float:
    """Share of both texts whose lines pair up in order with a similar length."""
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 0.35 * max(len(a), len(b)):
        return 0.0
    x, y = np.array(a, float), np.array(b, float)
    x *= y.sum() / x.sum()  # German is the longer language
    both = x[:, None] + y
    gain = np.maximum(0, 1 - np.abs(x[:, None] - y) / (6 + both / 2) / 0.35) * both / 2
    best = np.zeros(len(y) + 1)
    for row in gain:
        best[1:] = np.maximum(best[1:], best[:-1] + row)
        best = np.maximum.accumulate(best)
    return float(best[-1] / y.sum())


def scores(german: list[str], english: list[str]) -> np.ndarray:
    """0 to 2 per pair: how well the lines align, plus the share of names found in both."""
    layouts = [layout(ad) for ad in german]
    words = [set(WORD.findall(ad)) for ad in german]
    names = [{name for name in NAME.findall(ad) if len(name) > 1} for ad in english]
    result = np.zeros((len(german), len(english)))
    for j, ad in enumerate(english):
        # Names in several of the English ads belong to the employer, not to this vacancy.
        own = names[j].difference(*(names[:j] + names[j + 1 :]))
        lines = layout(ad)
        for i in range(len(german)):
            shared = len(own & words[i])
            result[i, j] = alignment(layouts[i], lines)
            result[i, j] += shared / max(len(own), 1) * min(1, shared / 5)
    return result


def pairs(score: np.ndarray, german: list, english: list):
    """Positions of ads that are each other's best match, by a clear lead or with one title."""
    for i, j in enumerate(score.argmax(axis=1)):
        rival = max(np.delete(score[i], j).max(initial=0), np.delete(score[:, j], i).max(initial=0))
        total = score[i, j]
        if total <= rival or total < 0.7:
            continue
        if (total >= 1.05 and total - rival >= 0.25) or SequenceMatcher(
            None, " ".join(german[i]), " ".join(english[j])
        ).ratio() >= 0.85:
            yield i, int(j)


def candidates(ix):
    """Rows of one employer, place, kind of offer and day that are in both languages."""
    rows = np.flatnonzero(
        (np.abs(ix.language) >= CLEAR)
        & ~ix.staffing
        & (ix.posted > 0)
        & (ix.company_counts[ix.company] > 1)
    )
    keys = [ix.company[rows], ix.place[rows], ix.offer[rows], ix.posted[rows] // DAY]
    order = np.lexsort([ix.id_rank[rows], *keys])
    if not len(order):
        return
    rows = rows[order]
    starts = np.flatnonzero(
        np.r_[True, np.logical_or.reduce([np.diff(key[order]) != 0 for key in keys])]
    )
    signs = ix.language[rows]
    mixed = (np.minimum.reduceat(signs, starts) < 0) & (np.maximum.reduceat(signs, starts) > 0)
    names = list(ix.places)
    for start, end in zip(starts[mixed], np.append(starts[1:], len(rows))[mixed], strict=True):
        group = rows[start:end]
        german, english = group[ix.language[group] > 0], group[ix.language[group] < 0]
        if max(len(german), len(english)) <= MOST and (
            ix.company_names[ix.company[group[0]]].strip()
            and (names[ix.place[group[0]]] or "").strip()
        ):
            yield german.tolist(), english.tolist()


def join_translations(db, ix, groups: np.ndarray) -> np.ndarray:
    """The display groups with those of a vacancy's two ads joined."""
    proposals = list(candidates(ix))
    groups = groups.copy()
    sizes = np.bincount(groups, minlength=ix.count)
    # A few proposals at a time: together their descriptions are some 30 MB.
    for start in range(0, len(proposals), 200):
        batch = proposals[start : start + 200]
        rows = [row for german, english in batch for row in german + english]
        found = dict(db.execute(TEXTS, {"ids": ix.ids(rows)}).all())
        ads = {row: found.get(uid) or "" for row, uid in zip(rows, ix.ids(rows), strict=True)}
        for german, english in batch:
            score = scores([ads[row] for row in german], [ads[row] for row in english])
            titles = [[tokens(ix.title_at(row)) for row in side] for side in (german, english)]
            for i, j in pairs(score, *titles):
                a, b = groups[german[i]], groups[english[j]]
                if a != b and sizes[a] + sizes[b] <= 100:
                    groups[groups == b] = a
                    sizes[a] += sizes[b]
    return groups
