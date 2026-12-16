import math
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

import pytest
import yaml
from pydantic import ValidationError

from jobsearch import evaluation
from jobsearch.evaluation import (
    EvaluationQuery,
    EvaluationSuite,
    corpus_fingerprint,
    evaluate_cases,
    judge_pool,
    ranking_metrics,
)


def uid(number: int) -> str:
    return str(UUID(int=number))


def case(**values) -> EvaluationQuery:
    return EvaluationQuery.model_validate(
        {
            "id": "it",
            "query": "Computer praktisch lernen",
            "expected_offer_types": ["ausbildung"],
            "rationale": "IT-Ausbildung",
            **values,
        }
    )


def test_metrics_perfect_order_and_recall_denominator():
    judgments = {"a": 3, "b": 2, "c": 0, "d": 1}
    result = ranking_metrics(["a", "b", "d", "c"], judgments)
    assert result == {"ndcg@10": 1.0, "mrr@10": 1.0, "recall@10": 1.0}
    result = ranking_metrics(["c", "b", "a"], judgments, k=3)
    assert result["mrr@3"] == 0.5
    assert result["recall@3"] == pytest.approx(2 / 3)
    assert result["ndcg@3"] == pytest.approx(
        (3 / math.log2(3) + 7 / math.log2(4)) / (7 + 3 / math.log2(3) + 1 / math.log2(4))
    )


def test_empty_retrieval_is_zero_when_known_positives_exist():
    assert ranking_metrics([], {"a": 3}) == {
        "ndcg@10": 0.0,
        "mrr@10": 0.0,
        "recall@10": 0.0,
    }


@pytest.mark.parametrize(
    ("ranking", "judgments"),
    [
        (["unknown"], {"a": 3}),
        (["a", "a"], {"a": 3}),
        (["a"], {"a": 0}),
        (["a"], {"a": 4}),
        (["a"], {"a": True}),
    ],
)
def test_metrics_refuse_missing_invalid_or_ambiguous_labels(ranking, judgments):
    with pytest.raises(ValueError):
        ranking_metrics(ranking, judgments)


def test_pool_must_cover_all_methods_not_only_hybrid():
    query = case(judgments={uid(1): 3})
    runs = {
        "hybrid": {"results": [{"id": uid(1)}]},
        "keyword": {"results": [{"id": uid(2)}]},
    }
    result = judge_pool(query, runs, {uid(1), uid(2)})
    assert result["status"] == "incomplete_pool"
    assert result["pool_coverage"] == 0.5
    assert result["unjudged_ids"] == [uid(2)]
    assert result["metrics"] is None


def test_stale_labels_do_not_get_quality_scores():
    result = judge_pool(case(judgments={uid(1): 3}), {}, {uid(2)})
    assert result["status"] == "stale_judgments"
    assert result["metrics"] is None


def test_snapshot_requires_content_identity_but_not_query_order():
    assert corpus_fingerprint([("b", "hash-b"), ("a", "hash-a")]) == (
        corpus_fingerprint([("a", "hash-a"), ("b", "hash-b")])
    )
    assert corpus_fingerprint([("a", "hash-a")]) != corpus_fingerprint([("a", "changed")])


def test_snapshot_tracks_attribute_semantics_but_ignores_observation_refresh_time():
    jobs = [(uid(1), "same-description")]
    observation = {
        "job_id": uid(1),
        "code": "benefit.public_transit",
        "method": "rules",
        "status": "present",
        "version": "v1",
        "evidence": [{"text": "Jobticket"}],
        "observed_at": "2026-10-23",
    }
    original = corpus_fingerprint(jobs, attributes=[observation])
    assert original == corpus_fingerprint(
        jobs,
        attributes=[
            {
                **observation,
                "observed_at": "2026-10-24",
            }
        ],
    )
    for key, value in [
        ("status", "absent"),
        ("version", "v2"),
        ("method", "model"),
        ("evidence", [{"text": "Kein Jobticket"}]),
    ]:
        assert original != corpus_fingerprint(jobs, attributes=[{**observation, key: value}])


def test_judgments_require_explicit_frozen_corpus_and_unique_query_ids():
    with pytest.raises(ValidationError, match="corpus_fingerprint"):
        EvaluationSuite(queries=[case(judgments={uid(1): 3})])
    with pytest.raises(ValidationError, match="unique"):
        EvaluationSuite(queries=[case(), case()])


def test_unjudged_queries_get_diagnostics_without_fabricated_relevance(monkeypatch):
    def retrieve(db, encoder, filters, mode, *, grouped):
        assert grouped
        return {
            "distinct_before_grouping_at_20": 1,
            "raw_count": 2,
            "candidate_count": 1,
            "results": [
                {
                    "id": uid(1),
                    "title": "IT-Ausbildung",
                    "company_name": "Beispiel",
                    "offer_type": "ausbildung",
                    "canonical_url": "https://example.org/1",
                }
            ],
        }

    monkeypatch.setattr(evaluation, "search", retrieve)
    encoder = MagicMock()
    report = evaluate_cases(
        MagicMock(), encoder, EvaluationSuite(queries=[case()]), [(uid(1), "h")]
    )
    run = report["queries"][0]["runs"]["hybrid"]
    assert run["raw_count"] == 2
    assert run["grouped_count"] == run["distinct_before_grouping_at_20"] == 1
    assert report["fully_judged_queries"] == 0
    assert report["relevance_metrics"] is None
    assert report["queries"][0]["runs"]["hybrid"]["expected_offer_type_fraction"] == 1
    assert report["queries"][0]["judging"]["status"] == "unjudged"
    encoder.query.assert_called_once()


def test_aggregate_excludes_unjudged_queries(monkeypatch):
    def retrieve(db, encoder, filters, mode, *, grouped):
        assert grouped
        return {
            "distinct_before_grouping_at_20": 1,
            "raw_count": 2,
            "candidate_count": 1,
            "results": [
                {
                    "id": uid(1),
                    "title": "IT-Ausbildung",
                    "company_name": "Beispiel",
                    "offer_type": "ausbildung",
                    "canonical_url": "https://example.org/1",
                }
            ],
        }

    monkeypatch.setattr(evaluation, "search", retrieve)
    rows = [(uid(1), "h")]
    suite = EvaluationSuite(
        corpus_fingerprint=corpus_fingerprint(rows),
        queries=[
            case(id="judged", judgments={uid(1): 3}),
            case(id="unjudged"),
        ],
    )
    report = evaluate_cases(MagicMock(), MagicMock(), suite, rows)
    assert report["fully_judged_queries"] == 1
    assert report["total_queries"] == 2
    assert report["relevance_metrics"]["hybrid"]["ndcg@10"] == 1


def test_changed_corpus_is_rejected_before_retrieval():
    suite = EvaluationSuite(corpus_fingerprint="0" * 64, queries=[case()])
    with pytest.raises(ValueError, match="Corpus changed"):
        evaluate_cases(MagicMock(), MagicMock(), suite, [(uid(1), "h")])


def test_starter_suite_is_explicitly_unjudged_and_has_twenty_queries():
    suite = EvaluationSuite.model_validate(
        yaml.safe_load(Path("evaluation/queries.yaml").read_text())
    )
    assert len(suite.queries) == 20
    assert not any(row.judgments for row in suite.queries)
    assert suite.corpus_fingerprint is None
