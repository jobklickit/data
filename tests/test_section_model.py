import json
from itertools import product

import numpy as np
import pytest

from jobsearch.section_model import SectionModel, segments, viterbi
from jobsearch.section_training import (
    annotations,
    batches,
    fit,
    likelihood,
    split,
    weak_labels,
    without_headings,
)


def test_likelihood_and_decoding_against_enumeration():
    scores = np.array([[0.4, 0.1], [0.3, 0.5], [-0.2, 0.3], [0.2, -0.4]])
    edges = np.array([[0.3, -0.6], [0.7, 0.1]])
    y = np.array([1, 0, 1, 1])
    steps = batches([1, 3])
    loss, ds, de = likelihood(scores, edges, y, steps)
    expected = 0
    for start, end in ((0, 1), (1, 4)):

        def score(path, start=start):
            return sum(scores[start + i, t] for i, t in enumerate(path)) + sum(
                edges[a, b] for a, b in zip(path[:-1], path[1:], strict=True)
            )

        paths = list(product(range(2), repeat=end - start))
        expected += np.logaddexp.reduce([score(path) for path in paths]) - score(y[start:end])
        assert viterbi(scores[start:end], edges) == list(max(paths, key=score))
    assert loss == pytest.approx(expected)
    for values, grad in ((scores, ds), (edges, de)):
        for idx in np.ndindex(values.shape):
            values[idx] += 1e-6
            delta = likelihood(scores, edges, y, steps)[0] - loss
            values[idx] -= 1e-6
            assert delta / 1e-6 == pytest.approx(grad[idx], abs=1e-6)


def test_weak_labels():
    lines = segments("Aufgaben: Testen\nProfil\nLinux\nUnser Angebot\nBonus")
    tags = weak_labels(lines)
    assert tags == ["other", "tasks", "other", "requirements", "other", "other"]
    assert without_headings([(lines, tags)]) == [
        (["Testen", "Linux", "Bonus"], ["tasks", "requirements", "other"])
    ]
    assert weak_labels(["Profil", "Linux"]) is None
    assert weak_labels(["Das erwartet Sie", *lines]) is None


def test_employer_split_and_duplicate_text():
    docs = {str(i): dict(company_name=f"Company {i}", description_text=str(i)) for i in range(50)}
    docs["another"] = dict(company_name=" COMPANY  1 ", description_text="another")
    train, held = split(docs)
    assert train and held
    assert ("another" in held) == ("1" in held)
    key = next(iter(train))
    docs[key]["description_text"] = next(iter(held.values()))[0]
    assert key not in split(docs)[0]


def test_annotations_are_bound_to_held_out_text(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text(json.dumps(dict(id="a", lines=["Linux"], tags=["requirements"])))
    assert annotations(path, {"a": ["Linux"]}) == [(["Linux"], ["requirements"])]
    with pytest.raises(ValueError):
        annotations(path, {"a": ["Changed"]})


def test_fallback_preserves_partial_rules():
    model = SectionModel({"bias": 0}, np.array([[0, 0, 2]]), np.zeros((3, 3)))
    assert model.fallback("Aufgaben: Testen") == ("Testen", "")
    assert model.fallback("Linux") == ("", "Linux")
    assert model.sections("") == ("", "")


@pytest.mark.parametrize("chain", [True, False])
def test_fit_and_reload(tmp_path, chain):
    pytest.importorskip("scipy")
    lines = ["Firma", "Code testen", "Linux"]
    tags = ["other", "tasks", "requirements"]
    model = fit([(lines, tags)] * 5, chain)
    path = tmp_path / "model.npz"
    model.save(path)
    assert SectionModel.load(path).predict(lines) == tags
