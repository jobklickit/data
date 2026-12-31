"""Find repeated ad templates within an employer without a role or language dictionary."""

import re
from collections import defaultdict
from itertools import groupby

import numpy as np
from sqlalchemy import text

from jobsearch.ingestion.opportunities import GENDER, HOURS, LEVEL

SNIPPETS = text("SELECT id, snippet FROM jobs WHERE id = ANY(:ids) AND closed_at IS NULL")
WORDS = re.compile(r"[\w+#]+")
SEPARATORS = " –—-|:,"


def tokens(title):
    return tuple(GENDER.sub(" ", title).split())


def patterns(words):
    """Leave a single gap of up to three words. Keep both sides as part of the key."""
    if not 4 <= len(words) <= 18:
        return
    for size in range(1, min(3, len(words) - 3) + 1):
        for start in range(len(words) - size + 1):
            gap = words[start : start + size]
            if not all(word.strip(SEPARATORS) for word in gap):
                continue
            before, after = words[:start], words[start + size :]
            fixed = " ".join(before + after)
            if len(fixed) >= 12 and len(WORDS.findall(fixed)) >= 3:
                yield (before, after)


def candidates(ix):
    """Discard singleton patterns employer by employer. Only compare location representatives."""
    rows = np.flatnonzero((ix.opportunity == np.arange(ix.count)) & ~ix.staffing)
    rows = rows[np.argsort(ix.company[rows], kind="stable")]
    for company, members in groupby(rows, key=ix.company.__getitem__):
        if ix.company_counts[company] < 2 or not ix.company_names[company].strip():
            continue
        buckets = defaultdict(list)
        for row in members:
            title = ix.title_at(row)
            if title.count(" ") < 3:
                continue
            level = LEVEL.match(title)
            conditions = (
                ix.offer[row],
                ix.remote[row],
                ix.entry[row],
                ix.full_time[row],
                ix.part_time[row],
                level[1] if level else "",
                tuple(HOURS.findall(title)),
            )
            words = tokens(title)
            for pattern in patterns(words):
                buckets[conditions, pattern].append((int(row), words))
        for (_, pattern), items in buckets.items():
            if len(items) >= 2 and any(words != items[0][1] for _, words in items):
                yield pattern, [row for row, _ in items]


def phrases(snippet):
    words = WORDS.findall(snippet.casefold())
    return set(zip(words, words[1:], strict=False))


def display_groups(db, ix):
    """Group only for presentation. Each candidate must resemble the same anchor ad."""
    proposals = list(candidates(ix))
    if not proposals:
        return ix.opportunity
    # More matching title words first, then the template covering the most vacancies.
    proposals.sort(key=lambda p: (-sum(map(len, p[0])), -len(p[1]), p[0]))
    rows = sorted({row for _, members in proposals for row in members})
    snippets = {}
    for start in range(0, len(rows), 5000):
        batch = rows[start : start + 5000]
        ids = ix.ids(batch)
        found = dict(db.execute(SNIPPETS, {"ids": ids}).all())
        snippets.update((row, found.get(uid, "")) for row, uid in zip(batch, ids, strict=True))
    groups = np.arange(ix.count, dtype=np.int32)
    sizes = np.bincount(ix.opportunity, minlength=ix.count)
    used = set()
    for _, members in proposals:
        available = [r for r in members if r not in used]
        if len(available) < 2:
            continue
        # A fixed number of anchors bounds comparisons for broad employer templates.
        clusters = []
        for row in sorted(available, key=ix.id_rank.__getitem__):
            terms = phrases(snippets[row])
            if len(terms) < 10:
                continue
            for anchor, cluster in clusters:
                if 2 * len(terms & anchor) >= 0.75 * (len(terms) + len(anchor)):
                    cluster.append(row)
                    break
            else:
                if len(clusters) < 8:
                    clusters.append((terms, [row]))
        for _, cluster in clusters:
            if len(cluster) < 2 or sizes[cluster].sum() > 100:
                continue
            if len({tokens(ix.title_at(row)) for row in cluster}) < 2:
                continue
            groups[cluster] = cluster[0]
            used.update(cluster)
    return groups[ix.opportunity]


def word(char):
    return not char.isspace() and char not in "()[]{},|/:;"


def label_variants(members):
    """Derive the visible label from passing titles only. Retain all original titles.
    Compare characters, then back off to word boundaries, so brackets stay in the heading."""
    if len(members) < 2:
        return
    titles = [" ".join(GENDER.sub(" ", item["title"]).split()) for item in members]
    if {item.get("language") for item in members} == {"Deutsch", "Englisch"} and (
        len({item["title"] for item in members}) == 2
    ):
        # One vacancy in two languages, see translations.py: the titles say the same.
        for item in members:
            item["family_title"], item["title_variant"] = members[0]["title"], item["language"]
        return
    shortest = min(map(len, titles))
    left = right = 0
    # Lowercase per character: whole strings can change length ("İ" becomes two characters).
    while left < shortest and len({t[left].lower() for t in titles}) == 1:
        left += 1
    while left and any(left < len(t) and word(t[left - 1]) and word(t[left]) for t in titles):
        left -= 1
    while right < shortest - left and len({t[-1 - right].lower() for t in titles}) == 1:
        right += 1
    while right and any(right < len(t) and word(t[-1 - right]) and word(t[-right]) for t in titles):
        right -= 1
    variants = [t[left : len(t) - right].strip(SEPARATORS) for t in titles]
    if not all(variants):
        return
    before = titles[0][:left].rstrip()
    after = titles[0][len(titles[0]) - right :].lstrip()
    # Brackets and a comma after the gap stay attached; other separators go.
    head = before if before.endswith(("(", "[")) else before.rstrip(SEPARATORS)
    tail = after if after.startswith((")", "]", ",")) else after.lstrip(SEPARATORS)
    if not head.strip() and not tail.strip():
        return
    # "…" marks the gap. One side alone shows it only when that side ends mid-phrase
    # ("Fachinformatiker für …"), not after a separator ("AI Trainers Network").
    gap_before = "" if head.endswith(("(", "[")) else " "
    gap_after = "" if tail.startswith((")", "]", ",")) else " "
    if head and tail:
        heading = head + gap_before + "…" + gap_after + tail
    elif head:
        heading = head + (gap_before + "…" if head == before else "")
    else:
        heading = ("…" + gap_after if tail == after else "") + tail
    for item, variant in zip(members, variants, strict=True):
        item["family_title"] = heading.strip()
        item["title_variant"] = variant
