# Retrieval evaluation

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
