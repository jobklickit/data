from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from jobsearch.attributes import AttributeObservation
from jobsearch.extraction_evaluation import ExtractionSuite, evaluate_extraction, score_observations


def observation(code="flex.remote", status="present"):
    return AttributeObservation(code=code, status=status, evidence=())


def test_exact_code_status_pair_metrics_and_false_claims_about_unknowns():
    score = score_observations(
        {"flex.remote": "present", "extra.travel": "absent", "education.phd": "unknown"},
        [
            observation(),
            observation("extra.travel", "present"),
            observation("education.phd", "absent"),
        ],
    )
    assert score["precision"] == pytest.approx(1 / 3)
    assert score["recall"] == 0.5
    assert score["false_positive_pairs"] == 2
    assert score["false_negative_pairs"] == 1
    assert score["false_positive_unknowns"] == 1


def test_no_claim_about_unknown_is_not_a_negative_observation():
    score = score_observations({"flex.remote": "unknown"}, [])
    assert score["precision"] is None
    assert score["recall"] is None
    assert score["false_positive_unknowns"] == 0
    score = score_observations({}, [observation()])
    assert score["false_positive_unknowns"] == 1


def test_duplicate_predictions_do_not_inflate_scores_and_conflicts_are_combined():
    assert (
        score_observations({"flex.remote": "present"}, [observation(), observation()])[
            "true_positive_pairs"
        ]
        == 1
    )
    score = score_observations(
        {"flex.remote": "conflicting"},
        [
            observation(),
            observation(status="absent"),
        ],
    )
    assert score["precision"] == 1
    assert score["recall"] == 1


def test_typo_in_benchmark_code_is_not_silently_accepted():
    with pytest.raises(ValueError, match="taxonomy"):
        score_observations({"made.up": "present"}, [])
    with pytest.raises(ValidationError, match="taxonomy"):
        ExtractionSuite.model_validate(
            {
                "version": 1,
                "default_expected_status": "unknown",
                "cases": [
                    {
                        "id": "one",
                        "title": "Test",
                        "description": "Test",
                        "rationale": "Test",
                        "expected": {"made.up": "present"},
                    }
                ],
            }
        )


def test_synthetic_fixture_is_contact_free_and_has_ten_cases():
    path = Path("evaluation/extraction.yaml")
    suite = ExtractionSuite.model_validate(yaml.safe_load(path.read_text()))
    assert len(suite.cases) == 10
    assert all("@" not in case.title + case.description for case in suite.cases)
    assert {"present", "absent", "unknown", "conflicting"} <= {
        status for case in suite.cases for status in case.expected.values()
    }


def test_local_benchmark_is_runnable_without_provider_calls():
    report = evaluate_extraction(Path("evaluation/extraction.yaml"))
    assert report["cases"] == 10
    assert report["failed_cases"] == 0
    assert report["total_elapsed_ms"] >= 0
    assert report["micro_metrics"]["unknown_label_count"] > 0


def test_provider_failure_is_counted_as_misses_without_leaking_messages():
    def fail(title, description):
        raise RuntimeError("DO_NOT_EXPOSE_PROVIDER_KEY")

    report = evaluate_extraction(
        Path("evaluation/extraction.yaml"), extractor=fail, extractor_label="failing-test-provider"
    )
    assert report["failed_cases"] == 10
    assert report["micro_metrics"]["recall"] == 0
    assert report["micro_metrics"]["precision"] is None
    assert "DO_NOT_EXPOSE_PROVIDER_KEY" not in str(report)
    assert all(case["error_type"] == "RuntimeError" for case in report["results"])
