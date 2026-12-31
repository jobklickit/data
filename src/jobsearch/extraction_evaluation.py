"""Small labelled extraction benchmark; no provider calls unless a caller supplies one."""

import argparse
import hashlib
import json
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal, TypedDict

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jobsearch.attributes import TAXONOMY, AttributeObservation, extract_attributes

ExpectedStatus = Literal["present", "absent", "conflicting", "unknown"]
Extractor = Callable[[str, str], Sequence[AttributeObservation]]


class PairMetrics(TypedDict):
    true_positive_pairs: int
    false_positive_pairs: int
    false_negative_pairs: int
    precision: float | None
    recall: float | None


class WrongObservation(TypedDict):
    code: str
    observed: str
    expected: str


class MissedObservation(TypedDict):
    code: str
    expected: str


class ScoreReport(PairMetrics):
    unknown_label_count: int
    false_positive_unknowns: int
    unknown_false_positive_rate: float | None
    incorrect_observations: list[WrongObservation]
    missed_observations: list[MissedObservation]


class CaseReport(ScoreReport):
    id: str
    elapsed_ms: float
    error_type: str | None


class ExtractionCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    expected: dict[str, ExpectedStatus]
    rationale: str

    @field_validator("expected")
    @classmethod
    def known_codes(cls, values):
        if values.keys() - TAXONOMY.keys():
            raise ValueError("Benchmark labels must use known taxonomy codes")
        return values


class ExtractionSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    default_expected_status: Literal["unknown"]
    cases: list[ExtractionCase] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_ids(self):
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Benchmark case IDs must be unique")
        return self


def _metrics(true_positive: int, false_positive: int, false_negative: int) -> PairMetrics:
    predicted = true_positive + false_positive
    relevant = true_positive + false_negative
    return {
        "true_positive_pairs": true_positive,
        "false_positive_pairs": false_positive,
        "false_negative_pairs": false_negative,
        "precision": true_positive / predicted if predicted else None,
        "recall": true_positive / relevant if relevant else None,
    }


def score_observations(
    expected: Mapping[str, ExpectedStatus], predictions: Sequence[AttributeObservation]
) -> ScoreReport:
    """Compare final code/status pairs; omitted labels and observations both mean unknown."""
    if expected.keys() - TAXONOMY.keys():
        raise ValueError("Unknown benchmark taxonomy code")
    if any(
        status not in {"present", "absent", "conflicting", "unknown"}
        for status in expected.values()
    ):
        raise ValueError("Unknown benchmark status")
    labels = {code: expected.get(code, "unknown") for code in TAXONOMY}
    grouped: dict[str, set[str]] = defaultdict(set)
    for observation in predictions:
        if observation.code not in TAXONOMY or observation.status not in {
            "present",
            "absent",
            "conflicting",
        }:
            raise ValueError("Extractor returned an unsupported code/status")
        grouped[observation.code].add(observation.status)
    observed = {
        code: next(iter(statuses)) if len(statuses) == 1 else "conflicting"
        for code, statuses in grouped.items()
    }
    predicted_pairs = set(observed.items())
    expected_pairs = {(code, status) for code, status in labels.items() if status != "unknown"}
    false_positives = predicted_pairs - expected_pairs
    unknown_false_positives = [
        (code, status) for code, status in false_positives if labels[code] == "unknown"
    ]
    unknown_count = sum(status == "unknown" for status in labels.values())
    return {
        **_metrics(
            len(predicted_pairs & expected_pairs),
            len(false_positives),
            len(expected_pairs - predicted_pairs),
        ),
        "unknown_label_count": unknown_count,
        "false_positive_unknowns": len(unknown_false_positives),
        "unknown_false_positive_rate": (
            len(unknown_false_positives) / unknown_count if unknown_count else None
        ),
        "incorrect_observations": [
            {"code": code, "observed": status, "expected": labels[code]}
            for code, status in sorted(false_positives)
        ],
        "missed_observations": [
            {"code": code, "expected": status}
            for code, status in sorted(expected_pairs - predicted_pairs)
        ],
    }


def evaluate_extraction(
    path: Path, *, extractor: Extractor = extract_attributes, extractor_label: str = "local-rules"
) -> dict:
    suite = ExtractionSuite.model_validate(yaml.safe_load(path.read_text()))
    cases: list[CaseReport] = []
    for case in suite.cases:
        started = time.perf_counter()
        error = None
        try:
            predictions = extractor(case.title, case.description)
            score = score_observations(case.expected, predictions)
        except Exception as exc:
            # Only exception type is returned: provider messages can include sensitive request data.
            error = type(exc).__name__
            score = score_observations(case.expected, [])
        cases.append(
            {
                "id": case.id,
                "elapsed_ms": (time.perf_counter() - started) * 1000,
                "error_type": error,
                **score,
            }
        )
    total = _metrics(
        sum(case["true_positive_pairs"] for case in cases),
        sum(case["false_positive_pairs"] for case in cases),
        sum(case["false_negative_pairs"] for case in cases),
    )
    unknowns = sum(case["unknown_label_count"] for case in cases)
    false_unknowns = sum(case["false_positive_unknowns"] for case in cases)
    return {
        "extractor": extractor_label,
        "fixture_fingerprint": hashlib.sha256(path.read_bytes()).hexdigest(),
        "taxonomy_fingerprint": hashlib.sha256("\n".join(sorted(TAXONOMY)).encode()).hexdigest(),
        "cases": len(cases),
        "failed_cases": sum(case["error_type"] is not None for case in cases),
        "total_elapsed_ms": sum(case["elapsed_ms"] for case in cases),
        "micro_metrics": {
            **total,
            "false_positive_unknowns": false_unknowns,
            "unknown_label_count": unknowns,
            "unknown_false_positive_rate": false_unknowns / unknowns if unknowns else None,
        },
        "scoring_note": (
            "Exact final code/status pairs; unspecified labels are unknown, never absent. "
            "Failures count as missed known facts. Evidence validity does not prove entailment."
        ),
        "scope_note": (
            "Ten synthetic examples diagnose errors; they cannot establish the best model."
        ),
        "results": cases,
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate local extraction on synthetic postings")
    parser.add_argument("file", nargs="?", type=Path, default=Path("evaluation/extraction.yaml"))
    args = parser.parse_args()
    print(json.dumps(evaluate_extraction(args.file), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
