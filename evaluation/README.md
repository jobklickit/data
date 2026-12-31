# Retrieval evaluation

## Job description sections

Compare the frozen original heading rules with the expanded parser from the
repository root. This check needs neither a database nor an embedding model.

```sh
make benchmark-sections
make benchmark-sections ARGS="--snapshot evaluation/runs/pilot/snapshot.json"
```

[The labeled examples](sections.yaml) specify the expected task and requirement
lines, in order. Missing lists mean that the section should be empty. Add a
case when a new heading or boundary causes a regression. The report lists
cases with any mismatch. Precision and recall count complete lines in the
correct section, with duplicates counted separately. A misplaced line counts
against both scores. Extra lines count content outside either expected list.
These examples exercise known patterns and do not estimate accuracy on unseen ads.

The optional snapshot adds coverage and mean description length in characters.
The parser recognizes German, English, French and Italian headings, including
inline text after a colon. It stops at recognized benefits, company and application
sections and can resume at a later tasks or requirements heading. Ambiguous
German headings use nearby benefits terms as a hint. If neither section has
content, embedding inputs retain the original description.

The two `possible_noise` counts flag descriptions containing possible
boilerplate phrases, once in extracted content alone and once including the
fallback. These are diagnostics. For example, a recruiter may legitimately
review applications. Check retrieval quality separately on the same snapshot
using the embedding replay instructions below.

### Discover missing headings

Run this on a saved snapshot to find recurring phrases and inspect extraction
gaps. It uses cleaned descriptions and needs no database, LLM or network.

```sh
make discover-headings ARGS="--snapshot evaluation/runs/pilot/snapshot.json"
```

The terminal shows the first twelve suggestions. The full report goes to
`headings.json` beside the snapshot. Keep the report private with the snapshot
because it includes phrases from listings. To rerun with a different threshold,
choose a new output file. Existing reports are preserved.

```sh
make discover-headings ARGS="--snapshot evaluation/runs/pilot/snapshot.json --min-jobs 3 --out evaluation/runs/pilot/headings-3.json"
```

- `headings` ranks unknown phrases by fallback count, distinct employer names
  and distinct listings. The default minimum is two listings. Each listing
  counts once per phrase. Suggested categories come from wording. Other
  signals include colons, questions, capitalization and lists. Check the
  example IDs against the snapshot before adding a rule.
- `listings` covers every job ID, including one-off candidates. It records
  extraction status, recognized heading counts, diagnostic flags and the
  first occurrence of each candidate, numbered from one among nonblank lines.
- `fallback_flags` counts overlapping clues for descriptions where neither
  section yielded content. Short means under 200 characters. Longer texts
  with at most three lines get a separate flag. Three distinct search controls
  suggest a search page. Those listings stay in the diagnostics and are
  excluded from the heading rankings.

These are review suggestions. Discovery never changes parsing or ingestion.
Turn verified examples into regression cases in `sections.yaml` before
expanding the rules.

### Learn section boundaries offline

Train a linear-chain conditional random field (CRF) and a multinomial
logistic regression baseline on the same frozen snapshot. Both use local
CPU training with SciPy. Inference uses NumPy. Keep the output directory
private since the vocabulary and review file contain text from the snapshot.
Choose a fresh output directory for each run.

```sh
make train-sections ARGS="--snapshot evaluation/runs/pilot/snapshot.json --out evaluation/runs/trial"
make benchmark-sections ARGS="--snapshot evaluation/runs/pilot/snapshot.json --section-model evaluation/runs/trial/crf.npz"
```

The taggers classify each nonblank line as `tasks`, `requirements` or
`other`. Known inline headings are separated from their content. Features
include neighboring words and headings, word prefixes and suffixes, position,
length and punctuation. The CRF also learns label transitions. The model
files are `crf.npz` and `logistic.npz`. No crawler configuration changes.

Training holds out roughly one fifth of employer names by stable hash after
case and whitespace normalization. Missing names are skipped. Exact duplicate
line sequences are removed from training, including matches in the held-out
set. Employer aliases and similar templates can still cross the split.

The existing rules supply **weak labels** only when both sections have
content and no ambiguous headings occur. Each training ad is used twice,
once with headings and once without. In `metrics.json`, compare per-label
precision, recall and F1 on held-out examples with headings (`weak`) and
after removing recognized heading lines (`without_headings`). These scores
measure agreement with the rules. Real ads with missing headings may differ.
Timing includes feature extraction and decoding on pre-split lines.

For independent evaluation, copy `review.jsonl` and replace null entries in
`tags` for selected ads with one label per line. Use `other` for headings,
benefits and application instructions. Include ads that defeated the rules.
Keep IDs and lines unchanged. Add `--labels path/to/reviewed.jsonl` when
training on the same snapshot in a new directory. Only completely labeled ads
are scored under `reviewed`. Manual labels never enter training.

The section benchmark includes standalone and fallback results. To test the
impact on embeddings, use the following command on a separate evaluation
snapshot. The fallback keeps any successful rule extraction and calls the
tagger only when both sections are missing. Omit `--fallback-only` to test
the tagger alone. Only focused and requirements-first inputs are affected.

```sh
make benchmark-embeddings ARGS="--snapshot evaluation/runs/holdout/snapshot.json --section-model evaluation/runs/trial/crf.npz --fallback-only --onnx-queries --out evaluation/runs/trial-ranking"
```

## Embedding benchmark

Run from the repository root. Download the configured model once if needed.
The benchmark uses local inference and leaves stored vectors untouched.

```sh
SEMANTIC_SEARCH=1 uv run --extra embeddings jobdata prepare-model
make benchmark-embeddings
```

The default uses the full-precision encoder for both queries and listings. To
reproduce [the reference run](embedding-baseline.json) with the API's int8
query encoder, build the local query model once and run the following comparison.

```sh
make query-model
make benchmark-embeddings ARGS="--onnx-queries --out evaluation/runs/reference"
```

[50 hand-written pairs](embedding-pairs.psv) provide 50 German text searches
and 50 similar-job searches. Each text search can hit either listing in its
pair. Each similar-job search starts with the first listing and looks for
the second among the other 99. A hit means a known match was retrieved.
Other useful results may also exist. MRR@10 averages the reciprocal rank of
the first known match, with zero for misses.

| Passage input | Text hit@1 | Text hit@10 | Similar hit@1 | Similar hit@10 |
|---|---:|---:|---:|---:|
| Current production passage | 44/50 | 50/50 | 0/50 | 6/50 |
| Role and full description | 44/50 | 50/50 | 1/50 | 20/50 |
| Role, tasks and requirements | 48/50 | 50/50 | 22/50 | 38/50 |
| Role, requirements and tasks | 48/50 | 50/50 | 20/50 | 36/50 |

Role includes the parsed title, seniority and offer type. The last two inputs
use the multilingual section rules above and fall back to the full description when
neither section yields text. Check `section_matches` in the report to see how
often focusing changed the input. All variants rank by exact cosine similarity
with no keyword boosts, similarity floor or search filters.

**This is a stress test for boilerplate.** Unrelated listings reuse fictional
employer paragraphs and every example has recognizable headings. Validate
the effect on real ads before changing production inputs.

### Compare similar-job ranking

```sh
make benchmark-embeddings ARGS="--rerank --onnx-queries --out evaluation/runs/similarity"
```

Add `--rerank` to any snapshot replay to compare each job ranking with
a second pass over its nearest 1,000 candidates. Text queries are unchanged.
The benchmark uses exact neighbors, leaves the similarity floor disabled
and skips publisher diversity so the comparison isolates the scoring change.
Review newly pooled candidates before comparing both rankings.

The website filters and excludes the source group before retrieving candidates.
The similarity percentage remains the raw cosine score. Relevance ordering
adds normalized title token overlap (`SIMILAR_TITLE_WEIGHT`, default 0.045),
a matching offer type (`SIMILAR_OFFER_WEIGHT`, 0.015) and a seniority adjustment
(`SIMILAR_SENIORITY_WEIGHT`, 0.01). Explicitly opposed levels incur a penalty.
Matching levels earn a bonus proportional to title overlap. Unknown levels are
neutral. Set weights to zero to disable individual signals. Explicit offer
filters still apply even when they differ from the source.

### Review real listings

Configure `DATABASE_URL` for a migrated database
(see [setup](../README.md#optional-semantic-search)). The benchmark computes
grouping keys locally from the sampled fields. It works during a partial
backfill without running `jobdata prepare` or generating database embeddings. After the query model setup above, run these commands.

```sh
make benchmark-embeddings ARGS="--sample 1000 --onnx-queries --out evaluation/runs/pilot"
make benchmark-embeddings ARGS="--review evaluation/runs/pilot --kind job"
make benchmark-embeddings ARGS="--review evaluation/runs/pilot --kind text"
make benchmark-embeddings ARGS="--score evaluation/runs/pilot"
```

Sampling takes one read-only transaction and releases it before encoding.
It selects 50–10,000 open listings tagged DE, AT, CH, EU or without country
tags, in hashed ID order, keeping one per nonempty opportunity key. The first
50 are source jobs. Text search uses the same 50 queries as the fixture.
A small sample may have no relevant jobs for some queries.

Review presents the union of each case's top tens once per candidate, hiding
the variant and rank. Judge duties, skills, seniority and explicit constraints.
For similar jobs, consider whether the same person would want to apply.
Grade 0 for irrelevant, 1 for partial, 2 for relevant or 3 for ideal.
Use `s` to skip and `q` to quit. Each grade is saved immediately. Repeat
the review command to resume.

Only fully graded cases count. **Precision@10** counts grades 2 and 3.
Cases with at least one grade above zero also contribute graded nDCG@10,
MRR@10 and recall@10, with grades 1–3 counted as positives for MRR and
recall. Recall is relative to the judged pool. Check `scored` and
`positive_pools` alongside averages.

Each run needs a fresh directory. Keep `evaluation/runs/` private. It contains
ad text in `snapshot.json`, ranked IDs and timings in `report.json`, optional
`grades.json` and aggregate `summary.json`. Replay the frozen corpus after
changing an input to avoid drift from the crawler.

```sh
make benchmark-embeddings ARGS="--snapshot evaluation/runs/pilot/snapshot.json --onnx-queries --out evaluation/runs/replay"
cp evaluation/runs/pilot/grades.json evaluation/runs/replay/
make benchmark-embeddings ARGS="--review evaluation/runs/replay"
```

Reuse grades only for the same snapshot. Review prompts for any new candidates.

## Full search evaluation

`make evaluate` reports keyword-only, vector-only and weighted hybrid RRF results for
the same PostgreSQL snapshot and the same filters. It uses the configured local model;
there are no hosted model calls and no live source requests. Every open canonical job
must have a current embedding. An empty or partly embedded corpus fails with an explanation.

The 20 starter queries include intended result types and human judging guidance. They
have **no relevance judgments yet**. Expected offer types are diagnostics, not a claim
that an apprenticeship about the wrong subject is a useful result. Unjudged runs emit
`relevance_metrics: null` and provide the returned job IDs for annotation.

## Make a judged comparison

1. Finish a crawl and embedding run. Keep that corpus unchanged while judging it.
2. Run `make evaluate` and retain the JSON report. Copy `corpus_fingerprint` into
   `evaluation/queries.yaml` (or a separate copy passed with `jobdata evaluate --file ...`).
3. For each query, judge the union of the first ten results from **all three** methods.
   Add `judgments` mapping canonical job UUIDs to integer grades: 0 = irrelevant,
   1 = partly useful, 2 = relevant, 3 = excellent. Review the original postings; use
   subject, seniority, education and any stated constraints, not just `offer_type`.
4. Add other known relevant corpus IDs, including relevant jobs missed by all methods.
   Recall is relative to these supplied positives, not an assertion of exhaustive relevance.
5. Run the evaluation again. The fingerprint covers IDs, normalized content and
   attribute code/method/status/version/evidence. Observation refresh times are excluded.
   A changed corpus fingerprint fails rather than silently
   comparing labels against different jobs. Missing/closed judged IDs and incomplete
   result pools are reported explicitly; those queries do not get quality scores.

Example addition to one query (replace these IDs with real corpus IDs):

```yaml
judgments:
  00000000-0000-0000-0000-000000000001: 3
  00000000-0000-0000-0000-000000000002: 0
```

The report includes nDCG@10 (graded relevance), MRR@10 (first positive), Recall@10
(supplied positives retrieved), judgment coverage, model/preprocessing identity, branch
weights and candidate limits. Aggregates include only fully judged queries with a
positive judgment. They state how many queries qualify. Unknown labels are never
silently treated as zero.

Query encoding is timed once per query. All subsequent retrieval methods reuse that
vector, even if the production query LRU is disabled; their timing excludes encoding.
These are diagnostic
single-run measurements, not production throughput or p95 estimates. Use repeated
measurements on the intended CPU and measure peak RSS separately for model selection.
The small set is a starting regression set, not evidence of general superiority.

When comparing models, use the same frozen jobs and judgments, re-embed the entire
corpus, and retain each report. Include the union of new models' top-ten results in
the judging pool before drawing conclusions. Model dimensions may require a generated
Alembic schema migration and a data rebuild; vectors from different models cannot mix.

Commute time is not evaluated here: current location/radius filters do not establish
car or scheduled public-transport journey time.

## Attribute extraction is a separate benchmark

`extraction.yaml` contains ten short, manually authored, contact-free postings with
expected present/absent/unknown/conflicting facets. Unspecified codes default to
unknown, not absent. Run the local rule diagnostic without a provider call:

```sh
uv run python -m jobsearch.extraction_evaluation evaluation/extraction.yaml
```

The scorer reports exact final code/status-pair precision and recall, claims in
categories labelled unknown, per-case errors and elapsed time. Opposing claims are
combined as `conflicting`, as they are in storage. An extractor failure counts as
missed known facts and exposes only the exception type. The report fingerprints
the fixture and vocabulary so a changed benchmark is not mistaken for a model gain.

An explicitly authorized provider comparison can pass a bounded extraction callback
to `evaluate_extraction`; the default is local rules only. Provider calls still need
the configured price assumptions, request limits and reservation ledger. Do not put
credentials in benchmark files or captured command output.

### Native Decisions comparison

The native backend is implemented separately from chat completions. Select
`EXTRACTION_BACKEND=decisions`, `EXTRACTION_MODEL=typesafe/jev-1.14` and
`EXTRACTION_DECISION_THRESHOLD=0.9`, using the same OpenRouter API key. It chooses
attribute status first, then selects an existing source span for each accepted claim.
Both choices must pass the threshold; conflicts need evidence for both polarities.
The benchmark should score the resulting accepted observations, not raw status guesses.
Unstated and low-scored choices are omitted, leaving attributes unknown.

Raw returned probabilities/confidence, selected choices and acceptance outcomes are
retained in the internal decision audit. Inspect abstention/coverage alongside precision
and recall: a stricter threshold can return fewer claims. A selected probability of
0.9 is not evidence of 90% empirical correctness, and exact source spans do not prove
that a classification follows from the text. Calibration needs independent labelled data.

[Chat diagnostics](extraction-benchmark.json) and the
[native Decisions benchmark](decisions-benchmark.json) are separate artifacts.
Retain provider/model identity, threshold, fixture/vocabulary fingerprints, costs,
failures and timing when comparing runs. Native Decisions and chat models can differ
in output interface and abstention behavior; they must share the same labelled target.

The recorded native run on 24 October 2026 used the same 0.9 status/evidence thresholds
and ten synthetic postings for both models. Scores below are **against the current
strict labels**, which are undergoing independent review:

| Native model | TP / FP / FN pairs | Precision | Recall | Requests | Reported total USD |
| --- | --- | --- | --- | --- | --- |
| `typesafe/jev-1.14` | 17 / 5 / 9 | 77.3% | 65.4% | 20 | 0.003065916 |
| `microsoft/microsoft-decision-1` | 19 / 11 / 7 | 63.3% | 73.1% | 22 | 0.001958502 |

Neither native run had a failed posting. Five and eleven claims respectively fell
in categories the current labels mark unknown. These are extraction-pair metrics,
not whole-job accuracy or proof that every disagreement is a hallucination. Inverse
labels and overlapping benefit categories need tighter definitions—for example,
whether a fixed-term contract explicitly negates permanent employment, or a ticket
benefit also counts as a broad financial benefit. Review those policies and labels
before ranking models.

Costs are the response-reported totals for those runs, not future price guarantees.
Latency was not measured. The data does not establish a winner or a calibrated
threshold; probability scores and matching excerpts do not establish semantic correctness.
The production defaults remain disabled with no configured provider/model/key.

These examples have been used to find and fix extraction errors. They are regression
and debugging data, **not a held-out test set**. A larger independent set and real
source samples are needed before preferring an extraction model. This benchmark
grades structured attribute extraction; it does not choose the embedding model or
establish semantic retrieval quality. See [architecture](../docs/architecture.md)
and [attribute semantics](../docs/attributes.md).

## Vacancy grouping

After migration and `jobdata prepare`, use a machine with the cached model and
the database configured to run
`uv run --extra embeddings jobdata evaluate > evaluation/report.json`.
Each retrieval method reports `raw_count`, `grouped_count` and
`distinct_before_grouping_at_20` (distinct groups among the first 20 raw hits).
The first grouped page contains up to 20 distinct groups in its first 20 slots.
The top ten judged results use the same representatives as the website.
Review collapsed locations manually for false positives. A smaller count alone
does not establish that the grouping is correct.

The first version requires a matching normalized employer, core title, seniority,
offer and employment types, work mode, entry flag, salary fields and description
after whitespace and case normalization. It skips descriptions under 200 characters,
staffing agencies, missing location text, groups above 100 and groups with a
repeated location label. Titles that embed a city retain it, so some repeated
postings will remain visible.

### Comparing skill overlap and focused input

On 2026-12-18 the 50 synthetic job pairs gave the following results with
`--onnx-queries --rerank`. Each cell counts anchors whose known partner was in
the first ten. The same stored fixture and encoder were used for both runs.

| Passage | Default reranker | SIMILAR_SKILL_WEIGHT=0.02 |
| --- | ---: | ---: |
| Current | 8/50 | 8/50 |
| Focused | 39/50 | 39/50 |
| Skills before focused text | 38/50 | 38/50 |

The overlap bonus uses the Dice coefficient over extracted skills from the
first 8,000 characters for the first 50 candidates. It stays off by default
because this comparison showed no gain in top-ten retrieval. The focused
variant keeps the normalized role, level, offer type, tasks and requirements.
It falls back to the full description when no section is recognized.

These paired examples do not measure relevance of all ten recommendations.
Review a frozen real sample before changing production. For an isolated trial,
set `EMBEDDING_INPUT=focused` for both worker and search. This uses a separate
model key and requires new vectors. The default `current` keeps the original
key. Do not mix input variants across services or run near-duplicate merging
on experimental vectors without validating its threshold.
