"""Offline comparison of passage inputs. No ingestion, stored vectors or model downloads."""

import argparse
import csv
import hashlib
import json
import sys
import time
from itertools import islice
from pathlib import Path
from statistics import mean

import numpy as np
from sqlalchemy import select, text

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import Job
from jobsearch.description_sections import sections
from jobsearch.embeddings import Encoder, QueryEncoder, focused_passage, passage
from jobsearch.evaluation import ranking_metrics
from jobsearch.ingestion.opportunities import derive_opportunity, parse_title
from jobsearch.search import SPREAD_LIMIT
from jobsearch.similarity import SKILL_WINDOW, adjustment, role, skill_bonus, skill_set
from jobsearch.skills import extract

PAIRS = Path("evaluation/embedding-pairs.psv")
VARIANTS = ("current", "role", "focused", "requirements_first", "skills_first")
FIELDS = ("title", "company_name", "location_text", "offer_type", "description_text")


def inputs(job: Job, extractor=sections) -> dict[str, str]:
    title = parse_title(job.title)
    role = "\n".join(filter(None, (title.core, title.seniority, job.offer_type)))
    tasks, requirements = extractor(job.description_text)
    focused = "\n".join(filter(None, (tasks, requirements))) or job.description_text
    skills = ", ".join(extract(job.title, job.description_text, job.company_name))
    first = "\n".join(filter(None, (requirements, tasks))) or job.description_text
    return {
        "current": passage(job),
        "skills_first": "\n".join(filter(None, (role, skills, focused))),
        "role": role + "\n" + job.description_text,
        "focused": focused_passage(job, lambda _: (tasks, requirements)),
        "requirements_first": role + "\n" + first,
    }


def fixtures():
    with PAIRS.open(encoding="utf-8") as file:
        pairs = list(csv.DictReader(file, delimiter="|"))
    docs = {}
    queries = {}
    targets = {}
    for i, row in enumerate(pairs):
        key = row["id"]
        queries[key] = row["query"]
        targets[key] = [key + "-a", key + "-b"]
        for side in ("a", "b"):
            # Paired jobs differ in employer and place. Other roles share the same boilerplate.
            group = (i + (0 if side == "a" else 3)) % 10
            employer = f"Beispielgruppe {group}"
            place = ["Berlin", "Wien", "Zürich", "Köln", "Ulm"][group % 5]
            title = row["title_" + side]
            offer = {
                "it_training": "ausbildung",
                "electric_training": "ausbildung",
                "marketing": "werkstudent",
            }.get(key, "job")
            body = (
                f"Über uns\n{employer} ist ein internationaler Arbeitgeber mit Sitz in {place}. "
                "Wir arbeiten in interdisziplinären Teams an der Zukunft unserer Branche.\n"
                f"Deine Aufgaben\n{row['task_' + side]}\n"
                f"Dein Profil\n{row['requirement_' + side]}\n"
                f"Wir bieten\nJobticket für {place}, flexible Arbeitszeiten und Weiterbildung.\n"
                f"Bewerbung\nWir freuen uns auf deine Bewerbung bei {employer}."
            )
            docs[key + "-" + side] = dict(
                zip(FIELDS, (title, employer, place, offer, body), strict=True)
            )
    return docs, queries, targets


def sample(size: int) -> dict:
    """One read-only snapshot, released before inference. Exclude repeated vacancy keys."""
    if not 50 <= size <= 10000:
        raise ValueError("Choose 50 to 10000 sample jobs")
    with session() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        # Sort only IDs on the server. Fetch descriptions in bounded batches and
        # derive keys on detached objects, even during a partial grouping backfill.
        columns = [getattr(Job, field) for field in FIELDS]
        details = select(
            Job.id,
            *columns,
            Job.is_staffing_agency,
            Job.employment_type,
            Job.remote_type,
            Job.entry_level,
            Job.salary_min,
            Job.salary_max,
            Job.salary_currency,
            Job.salary_period,
        )
        docs = {}
        groups = set()
        with db.execute(
            text("""
            SELECT id FROM jobs
            WHERE closed_at IS NULL
              AND (countries = '{}' OR countries && ARRAY['DE','AT','CH']::varchar[]
                   OR (remote_type = 'remote' AND 'EU' = ANY(countries)))
            ORDER BY md5(id::text), id
            """),
            execution_options={"stream_results": True},
        ) as rows:
            candidates = iter(rows.scalars())
            while ids := list(islice(candidates, min(500, size - len(docs)))):
                data = db.execute(details.where(Job.id.in_(ids))).mappings()
                batch = {row["id"]: row for row in data}
                for job_id in ids:
                    row = batch[job_id]
                    job = Job(**row)
                    derive_opportunity(job)
                    if key := job.opportunity_key:
                        if key in groups:
                            continue
                        groups.add(key)
                    docs[str(job_id)] = {field: row[field] for field in FIELDS}
                if len(docs) == size:
                    return docs
        raise ValueError(f"Only {len(docs)} eligible jobs, reduce the requested sample size")


def fingerprint(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def unit(vectors):
    matrix = np.asarray(vectors, dtype=np.float32)
    norm = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not np.all(np.isfinite(norm)) or np.any(norm == 0):
        raise ValueError("Invalid embedding")
    return matrix / norm


def benchmark(
    docs,
    queries,
    targets,
    encoder: Encoder,
    query_encoder: Encoder,
    extractor=sections,
    rerank=False,
) -> dict:
    ids = list(docs)
    if len(ids) < 11:
        raise ValueError("At least 11 jobs required for top-ten retrieval")
    prepared = [inputs(Job(**docs[key]), extractor) for key in ids]
    query_vectors = unit([query_encoder.query(q) for q in queries.values()])
    # The first member of each pair is a source job. Real snapshots use their first 50 IDs.
    anchors = [pair[0] for pair in targets.values()] if targets else ids[:50]
    positions = [ids.index(key) for key in anchors]
    cases: list[dict] = []
    for key, query in queries.items():
        cases.append(dict(id="text/" + key, query=query, positives=targets.get(key, []), runs={}))
    for anchor in anchors:
        cases.append(
            dict(
                id="job/" + anchor,
                anchor=anchor,
                positives=targets[anchor[:-2]][1:] if targets else [],
                runs={},
            )
        )
    bonuses = {}
    if rerank:
        roles = [role(docs[key]["title"], docs[key]["offer_type"]) for key in ids]
        skills = [
            skill_set(docs[k]["title"], docs[k]["description_text"], docs[k]["company_name"])
            for k in ids
        ]
        for pos in positions:
            bonuses[ids[pos]] = np.array([adjustment(roles[pos], other) for other in roles])
    metadata = {}
    for variant in VARIANTS:
        texts = [row[variant] for row in prepared]
        print(f"Encoding {len(ids)} jobs, {variant}", file=sys.stderr)
        started = time.monotonic()
        vectors = unit(encoder.encode(texts, settings().embedding_passage_prefix))
        metadata[variant] = dict(
            seconds=round(time.monotonic() - started, 3),
            passage_hash=fingerprint(texts),
            mean_chars=round(mean(map(len, texts))),
        )
        scores = np.vstack((query_vectors, vectors[positions])) @ vectors.T
        for case, values in zip(cases, scores, strict=True):
            if "anchor" in case:
                values[ids.index(case["anchor"])] = -np.inf
            # Stable tie-break by frozen corpus order.
            order = np.argsort(-values, kind="stable")
            case["runs"][variant] = [ids[i] for i in order[:10]]
            if rerank and "anchor" in case:
                shortlist = order[: min(SPREAD_LIMIT, len(ids) - 1)]
                adjusted = values[shortlist] + bonuses[case["anchor"]][shortlist]
                for j, i in enumerate(shortlist[:SKILL_WINDOW]):
                    adjusted[j] += skill_bonus(skills[ids.index(case["anchor"])], skills[i])
                best = shortlist[np.argsort(-adjusted, kind="stable")[:10]]
                case["runs"][variant + "_reranked"] = [ids[i] for i in best]
    config = settings()
    return dict(
        corpus="synthetic" if targets else "sample",
        jobs=len(ids),
        model=config.model_key,
        query_encoder=type(query_encoder).__name__,
        passage_encoder=type(encoder).__name__,
        dimensions=query_vectors.shape[1],
        corpus_hash=fingerprint(list(docs.items())),
        queries_hash=fingerprint(queries),
        section_matches=sum(row["focused"] != row["role"] for row in prepared),
        variants=metadata,
        cases=cases,
    )


def summarize(report, grades=None):
    """Known-pair retrieval and human relevance are deliberately separate measurements."""
    result = {}
    for kind in ("text", "job"):
        cases = [case for case in report["cases"] if case["id"].startswith(kind + "/")]
        by_variant = {variant: [] for case in cases for variant in case["runs"]}
        if not by_variant:
            by_variant = {variant: [] for variant in VARIANTS}
        for case in cases:
            labels = (grades or {}).get(case["id"], {})
            pool = {key for run in case["runs"].values() for key in run}
            if not case["positives"] and not pool <= labels.keys():
                continue
            for variant, run in case["runs"].items():
                if case["positives"]:
                    rank = next((i for i, key in enumerate(run, 1) if key in case["positives"]), 0)
                    metrics = {
                        "hit@1": float(rank == 1),
                        "hit@10": float(rank > 0),
                        "mrr@10": 1 / rank if rank else 0.0,
                    }
                else:
                    metrics = {"precision@10": sum(labels[key] >= 2 for key in run) / 10}
                    if any(labels.values()):
                        metrics.update(ranking_metrics(run, labels))
                by_variant[variant].append(metrics)
        result[kind] = {
            "cases": len(cases),
            "scored": len(by_variant["current"]),
            "positive_pools": sum("ndcg@10" in row for row in by_variant["current"]),
            "metrics": {
                variant: {
                    key: round(mean(row[key] for row in rows if key in row), 4)
                    for key in sorted({k for row in rows for k in row})
                }
                for variant, rows in by_variant.items()
            },
        }
        if report["corpus"] == "synthetic":
            del result[kind]["positive_pools"]
    return result


def write_json(path: Path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def review_pool(case):
    pool = {key for run in case["runs"].values() for key in run}
    return sorted(pool, key=lambda key: fingerprint([case["id"], key]))


def show_job(job):
    # Source text is untrusted. Keep terminal control sequences out of the review.
    for field in FIELDS:
        value = job[field]
        print("".join(c if c.isprintable() or c == "\n" else " " for c in value))


def review(directory: Path, interactive: bool, kind: str | None = None):
    report = json.loads((directory / "report.json").read_text())
    snapshot = json.loads((directory / "snapshot.json").read_text())
    docs = snapshot["docs"]
    if report["corpus"] != "sample":
        raise ValueError("Manual review is for real samples. Use summary.json for synthetic pairs.")
    if report["corpus_hash"] != fingerprint(list(docs.items())) or report[
        "queries_hash"
    ] != fingerprint(snapshot["queries"]):
        raise ValueError("Snapshot changed since ranking")
    path = directory / "grades.json"
    # A model change may add candidates. Keep grades for unchanged query/job pairs.
    identity = fingerprint([report["corpus_hash"], snapshot["queries"]])
    saved: dict = (
        json.loads(path.read_text()) if path.exists() else {"identity": identity, "grades": {}}
    )
    if saved["identity"] != identity:
        raise ValueError("Grades belong to a different snapshot or query set")
    grades = saved["grades"]
    for case_id, labels in grades.items():
        if case_id not in {case["id"] for case in report["cases"]} or any(
            key not in docs or type(value) is not int or value not in range(4)
            for key, value in labels.items()
        ):
            raise ValueError("Invalid case, job ID or grade in grades.json")
    for case in report["cases"]:
        if not interactive:
            break
        if kind and not case["id"].startswith(kind + "/"):
            continue
        labels = grades.setdefault(case["id"], {})
        remaining = [key for key in review_pool(case) if key not in labels]
        if not remaining:
            continue
        print("\n" + "=" * 70)
        if "anchor" in case:
            print("Ähnliche Stelle gesucht zu")
            show_job(docs[case["anchor"]])
        else:
            print("Suche", case["query"])
        for i, key in enumerate(remaining, 1):
            print(f"\n--- {i}/{len(remaining)} ---")
            show_job(docs[key])
            answer = input(
                "0 unpassend · 1 teilweise · 2 relevant · 3 ideal · s weiter · q Ende > "
            )
            while answer not in ("0", "1", "2", "3", "s", "q"):
                answer = input("0 / 1 / 2 / 3 / s / q > ")
            if answer == "q":
                interactive = False
                break
            if answer != "s":
                labels[key] = int(answer)
                write_json(path, saved)
    return summarize(report, grades)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="New private run directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--sample", type=int, metavar="N", help="Sample N open jobs read-only")
    source.add_argument("--snapshot", type=Path, help="Reuse a previous snapshot.json")
    source.add_argument("--review", type=Path, metavar="DIR", help="Resume blind review")
    source.add_argument(
        "--score", type=Path, metavar="DIR", help="Score saved grades without inference"
    )
    parser.add_argument("--onnx-queries", action="store_true", help="Use the API query encoder")
    parser.add_argument("--kind", choices=("job", "text"), help="Limit interactive review")
    parser.add_argument(
        "--section-model", type=Path, help="Use a trained .npz model for focused variants"
    )
    parser.add_argument(
        "--fallback-only",
        action="store_true",
        help="Use model only when rules find neither section",
    )
    parser.add_argument(
        "--rerank",
        action="store_true",
        help="Compare structured job reranking alongside cosine retrieval",
    )
    args = parser.parse_args()
    if args.rerank and (args.review or args.score):
        parser.error("--rerank requires a ranking run")
    if args.fallback_only and not args.section_model:
        parser.error("--fallback-only requires --section-model")
    if args.section_model and (args.review or args.score):
        parser.error("--section-model requires a ranking run")
    if args.kind and not args.review:
        parser.error("--kind requires --review")
    if args.review or args.score:
        directory = args.review or args.score
        summary = review(directory, bool(args.review), args.kind)
    else:
        directory = args.out or Path("evaluation/runs") / time.strftime("%Y%m%d-%H%M%S")
        if directory.exists():
            parser.error(f"{directory} already exists. Choose a new --out directory.")
        if args.snapshot:
            snapshot = json.loads(args.snapshot.read_text())
        else:
            docs, queries, targets = fixtures()
            if args.sample is not None:
                docs, targets = sample(args.sample), {}
            snapshot = dict(docs=docs, queries=queries, targets=targets)
        directory.mkdir(mode=0o700, parents=True)
        write_json(directory / "snapshot.json", snapshot)
        extractor = sections
        if args.section_model:
            from jobsearch.section_model import SectionModel

            model = SectionModel.load(args.section_model)
            extractor = model.fallback if args.fallback_only else model.sections
        encoder = Encoder()
        report = benchmark(
            **snapshot,
            encoder=encoder,
            extractor=extractor,
            rerank=args.rerank,
            query_encoder=QueryEncoder() if args.onnx_queries else encoder,
        )
        if args.section_model:
            report["fallback_only"] = args.fallback_only
            report["section_model_sha256"] = hashlib.sha256(
                args.section_model.read_bytes()
            ).hexdigest()
        if args.rerank:
            report["rerank_weights"] = settings().model_dump(
                include={
                    "similar_skill_weight",
                    "similar_title_weight",
                    "similar_offer_weight",
                    "similar_seniority_weight",
                }
            )
        write_json(directory / "report.json", report)
        summary = summarize(report)
    write_json(directory / "summary.json", summary)
    print(f"Results in {directory}", file=sys.stderr)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
