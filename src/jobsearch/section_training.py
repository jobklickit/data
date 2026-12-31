"""Train a linear-chain CRF and independent logistic baseline on a private snapshot."""

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np

from jobsearch.description_sections import _heading
from jobsearch.section_model import LABELS, SectionModel, features, segments


def weak_labels(lines):
    """Use only ads with both explicit sections. Skip ambiguous boundaries."""
    tags = []
    active = "other"
    for line in lines:
        if heading := _heading(line):
            if heading[0] == "ambiguous":
                return None
            active = heading[0]
            tags.append("other")
        else:
            tags.append(active)
    return tags if set(tags) == set(LABELS) else None


def split(docs):
    train, held = {}, {}
    for key, doc in sorted(docs.items()):
        employer = " ".join(doc["company_name"].casefold().split())
        if not employer:
            continue
        bucket = int(hashlib.sha256(employer.encode()).hexdigest(), 16) % 5
        (held if bucket == 0 else train)[key] = segments(doc["description_text"])
    # Remove identical text even when the employer names differ.
    seen = {tuple(lines) for lines in held.values()}
    unique = {}
    for key, lines in train.items():
        if tuple(lines) not in seen:
            unique[key] = lines
            seen.add(tuple(lines))
    return unique, held


def batches(lengths):
    # At each document position, process all remaining sequences together.
    offsets = np.cumsum([0, *lengths[:-1]])
    return [offsets[np.asarray(lengths) > i] + i for i in range(max(lengths))]


def likelihood(scores, transitions, y, steps):
    """Negative log likelihood and gradients via log-space forward/backward."""
    rows = np.arange(len(y))
    alpha = scores.copy()
    loss = -scores[rows, y].sum()
    grad_t = np.zeros_like(transitions)
    for idx in steps[1:]:
        alpha[idx] += np.logaddexp.reduce(alpha[idx - 1, :, None] + transitions, axis=1)
        loss -= transitions[y[idx - 1], y[idx]].sum()
        np.add.at(grad_t, (y[idx - 1], y[idx]), -1)
    ends = np.r_[steps[0][1:] - 1, len(y) - 1]
    normalizers = np.logaddexp.reduce(alpha[ends], axis=1)
    loss += normalizers.sum()
    beta = np.zeros_like(scores)
    beta[ends] = -normalizers[:, None]
    for idx in reversed(steps[1:]):
        edges = transitions + (scores[idx] + beta[idx])[:, None, :]
        grad_t += np.exp(alpha[idx - 1, :, None] + edges).sum(axis=0)
        beta[idx - 1] = np.logaddexp.reduce(edges, axis=2)
    grad = np.exp(alpha + beta)
    grad[rows, y] -= 1
    return loss, grad, grad_t


def fit(examples, chain):
    from scipy.optimize import minimize
    from scipy.sparse import csr_matrix

    rows = [row for lines, _ in examples for row in features(lines)]
    counts = Counter(f for row in rows for f in row)
    vocab = {f: i for i, f in enumerate(sorted(f for f, n in counts.items() if n >= 3))}
    indices = []
    offsets = [0]
    for row in rows:
        indices.extend(sorted(vocab[f] for f in row if f in vocab))
        offsets.append(len(indices))
    x = csr_matrix((np.ones(len(indices)), indices, offsets), shape=(len(rows), len(vocab)))
    y = np.array([LABELS.index(tag) for _, tags in examples for tag in tags])
    steps = batches([len(lines) for lines, _ in examples])
    n = len(LABELS)

    def objective(params):
        weights = params.reshape(-1, n)
        scores = x @ weights[:-n]
        if chain:
            loss, grad, edges = likelihood(scores, weights[-n:], y, steps)
        else:
            z = np.logaddexp.reduce(scores, axis=1)
            loss = (z - scores[np.arange(len(y)), y]).sum()
            grad = np.exp(scores - z[:, None])
            grad[np.arange(len(y)), y] -= 1
            edges = np.zeros((n, n))
        return loss + 0.5 * np.square(params).sum(), np.vstack((x.T @ grad, edges)).ravel() + params

    result = minimize(
        objective,
        np.zeros((len(vocab) + n) * n),
        jac=True,
        method="L-BFGS-B",
        options={"maxiter": 200, "ftol": 1e-7},
    )
    if not result.success:
        raise RuntimeError(result.message)
    w = result.x.reshape(-1, n).astype(np.float32)
    return SectionModel(vocab, w[:-n], w[-n:])


def metrics(model, examples):
    expected = Counter()
    predicted = Counter()
    correct = Counter()
    start = time.perf_counter()
    for lines, tags in examples:
        labels = model.predict(lines)
        expected.update(tags)
        predicted.update(labels)
        correct.update(t for t, p in zip(tags, labels, strict=True) if t == p)
    result = {
        "jobs": len(examples),
        "ms_per_job": round((time.perf_counter() - start) * 1000 / len(examples), 3),
    }
    for t in LABELS:
        result[t] = dict(
            support=expected[t],
            precision=round(correct[t] / predicted[t], 4) if predicted[t] else None,
            recall=round(correct[t] / expected[t], 4) if expected[t] else None,
            f1=round(2 * correct[t] / (expected[t] + predicted[t]), 4)
            if expected[t] + predicted[t]
            else None,
        )
    return result


def without_headings(examples):
    masked = []
    for lines, tags in examples:
        pairs = [(line, tag) for line, tag in zip(lines, tags, strict=True) if not _heading(line)]
        masked.append(([line for line, _ in pairs], [tag for _, tag in pairs]))
    return masked


def annotations(path, held):
    """Only score complete, unmodified held-out documents with independent labels."""
    result = []
    seen = set()
    for record in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(record)
        key = item["id"]
        if key in seen or key not in held or item["lines"] != held[key]:
            raise ValueError(f"Unknown, duplicate or changed held-out listing: {key}")
        seen.add(key)
        tags = item["tags"]
        if len(tags) != len(held[key]) or any(t is not None and t not in LABELS for t in tags):
            raise ValueError(f"Invalid labels for {key}")
        if tags and None not in tags:
            result.append((held[key], tags))
    if not result:
        raise ValueError("No complete held-out annotations")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels", type=Path, help="Optional manually labeled held-out JSONL")
    args = parser.parse_args()
    raw = args.snapshot.read_bytes()
    train, held = split(json.loads(raw)["docs"])
    examples = [(lines, tags) for lines in train.values() if (tags := weak_labels(lines))]
    test = [(lines, tags) for lines in held.values() if (tags := weak_labels(lines))]
    if len(examples) < 2 or not test:
        parser.error("Too few labeled employers. Use a larger snapshot.")
    reviewed = annotations(args.labels, held) if args.labels else []
    masked = without_headings(test)
    training = examples + without_headings(examples)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (args.out / "review.jsonl").open("x", encoding="utf-8") as file:
        for key, lines in held.items():
            item = dict(id=key, lines=lines, tags=[None] * len(lines))
            file.write(json.dumps(item, ensure_ascii=False) + "\n")
    report: dict = dict(
        snapshot_sha256=hashlib.sha256(raw).hexdigest(),
        training_jobs=len(examples),
        held_out=len(held),
        models={},
    )
    for name in ("logistic", "crf"):
        print("Training", name, len(examples), flush=True)
        start = time.perf_counter()
        model = fit(training, name == "crf")
        elapsed = time.perf_counter() - start
        path = args.out / (name + ".npz")
        model.save(path)
        loaded = SectionModel.load(path)
        report["models"][name] = dict(
            bytes=path.stat().st_size,
            seconds=round(elapsed, 2),
            weak=metrics(loaded, test),
            without_headings=metrics(loaded, masked),
        )
        if reviewed:
            report["models"][name]["reviewed"] = metrics(loaded, reviewed)
    output = json.dumps(report, indent=2)
    (args.out / "metrics.json").write_text(output + "\n")
    print(output)


if __name__ == "__main__":
    main()
