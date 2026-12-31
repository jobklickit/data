"""Small line tagger. Inference uses only NumPy and non-executable model data."""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from jobsearch.description_sections import _heading
from jobsearch.description_sections import sections as rule_sections

LABELS = ("other", "tasks", "requirements")


def segments(text: str) -> list[str]:
    result = []
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        heading = _heading(line)
        if heading and heading[1]:
            result.extend((line.partition(":")[0] + ":", heading[1]))
        else:
            result.append(line)
    return result


def features(lines: list[str]) -> list[set[str]]:
    words = [re.findall(r"[^\W\d_]+", line.casefold()) for line in lines]
    result = []
    for i, (line, tokens) in enumerate(zip(lines, words, strict=True)):
        row = {"bias", f"length={min(len(tokens) // 4, 6)}", f"position={5 * i // len(lines)}"}
        if i == 0:
            row.add("start")
        if i == len(lines) - 1:
            row.add("end")
        if line.endswith((":", "?", "!")):
            row.add("punct=" + line[-1])
        if line.startswith(("-", "•", "▪", "*")):
            row.add("bullet")
        if line.isupper():
            row.add("caps")
        if any(c.isdigit() for c in line):
            row.add("number")
        for token in tokens:
            row.add("word=" + token)
            if len(token) >= 6:
                row.update(("prefix=" + token[:4], "suffix=" + token[-4:]))
        for offset in (-1, 0, 1):
            if 0 <= i + offset < len(lines):
                context = words[i + offset]
                if context:
                    row.add(f"{offset}:first=" + context[0])
                    row.add(f"{offset}:last=" + context[-1])
                if heading := _heading(lines[i + offset]):
                    row.add(f"{offset}:heading=" + heading[0])
        result.append(row)
    return result


def viterbi(scores, transitions):
    if not len(scores):
        return []
    best = scores[0]
    back = []
    for emission in scores[1:]:
        paths = best[:, None] + transitions
        back.append(paths.argmax(axis=0))
        best = paths.max(axis=0) + emission
    tags = [int(best.argmax())]
    for pointers in reversed(back):
        tags.append(int(pointers[tags[-1]]))
    return tags[::-1]


@dataclass
class SectionModel:
    vocabulary: dict[str, int]
    weights: np.ndarray
    transitions: np.ndarray

    def predict(self, lines: list[str]) -> list[str]:
        scores = np.zeros((len(lines), len(LABELS)))
        for i, row in enumerate(features(lines)):
            indices = sorted(self.vocabulary[f] for f in row if f in self.vocabulary)
            scores[i] = self.weights[indices].sum(axis=0)
        return [LABELS[k] for k in viterbi(scores, self.transitions)]

    def sections(self, text: str) -> tuple[str, str]:
        lines = segments(text)
        parts = {"tasks": [], "requirements": []}
        for line, tag in zip(lines, self.predict(lines), strict=True):
            if tag in parts and not _heading(line):
                parts[tag].append(line)
        return "\n".join(parts["tasks"]), "\n".join(parts["requirements"])

    def fallback(self, text: str) -> tuple[str, str]:
        result = rule_sections(text)
        return result if any(result) else self.sections(text)

    def save(self, path: Path):
        np.savez_compressed(
            path,
            version=1,
            labels=LABELS,
            vocabulary=sorted(self.vocabulary, key=self.vocabulary.__getitem__),
            weights=self.weights,
            transitions=self.transitions,
        )

    @classmethod
    def load(cls, path: Path):
        with np.load(path, allow_pickle=False) as data:
            if data["version"] != 1 or tuple(data["labels"]) != LABELS:
                raise ValueError("Unsupported section model")
            vocabulary = {str(name): i for i, name in enumerate(data["vocabulary"])}
            weights, transitions = data["weights"], data["transitions"]
            n = len(LABELS)
            if weights.shape != (len(vocabulary), n) or transitions.shape != (n, n):
                raise ValueError("Invalid section model dimensions")
            return cls(vocabulary, weights, transitions)
