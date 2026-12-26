"""Evaluate frozen Unix queries over completed pre-cutoff embeddings with bounded memory."""

import json
import os
import time
from pathlib import Path

import numpy as np
import psycopg

from devsupport_eval.metrics import evaluate_rankings
from devsupport_eval.paired import compare
from devsupport_eval.runner import build_query_text, load_eval_jsonl
from devsupport_retrieval.bm25 import open_index, search_chunks
from devsupport_retrieval.models import ROOT, embed, rerank
from devsupport_retrieval.ranking import fuse


def merge(scores, labels, k=100):
    # Batch order depends on text length. Resolve score ties by ascending label.
    result = []
    for row, ids in zip(scores, labels, strict=True):
        limit = min(k, len(row))
        if limit == 0:
            result.append([])
            continue
        threshold = np.partition(row, -limit)[-limit]
        candidates = np.flatnonzero(row >= threshold)
        ordered = candidates[np.lexsort((ids[candidates], -row[candidates]))][:limit]
        result.append([(int(ids[i]), float(row[i])) for i in ordered])
    return result


def dense(folder, queries, ground):
    best = [[] for _ in queries]
    seen = set()
    for file in sorted(folder.glob("unix-*.npz")):
        with np.load(file, allow_pickle=False) as data:
            mask = np.array([label in ground for label in data["labels"]])
            ids = data["labels"][mask]
            if not len(ids):
                continue
            if len(set(ids)) != len(ids) or any(i in seen for i in ids):
                raise ValueError("Overlapping embedding batches")
            seen.update(ids)
            scores = queries @ data["vectors"][mask].T
            for i, hits in enumerate(merge(scores, np.broadcast_to(ids, scores.shape))):
                best[i] = sorted(best[i] + hits, key=lambda p: (-p[1], p[0]))[:100]
    if len(seen) != len(ground):
        raise ValueError(f"Incomplete index: {len(seen)} of {len(ground)}")
    return best


def evaluate(folder, db):
    root = Path("eval/data/unix")
    meta = json.loads((root / "meta.json").read_text())
    lookup = dict(
        db.execute(
            """SELECT c.label,coalesce(p.parent_id,c.post_id)
       FROM chunks c JOIN posts p USING(site,post_id)
       WHERE p.deleted_at IS NULL AND c.status<>'tombstoned' AND c.site='unix'
       AND p.created_at<%s""",
            (meta["cutoff"],),
        )
    )
    idx = open_index("data/tantivy/unix_default")
    if len(lookup) != idx.searcher().num_docs or len(lookup) != 891326:
        raise ValueError("Unexpected frozen corpus size")
    for split in ("dev", "test"):
        file = Path("eval/results") / f"unix_{split}_exact_hybrid.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        if file.exists():
            continue
        qs, truth = load_eval_jsonl(root / "queries.jsonl", root / "qrels.jsonl", split=split)
        if {int(q["query_id"]) for q in qs}.intersection(lookup.values()):
            raise ValueError("Query in corpus")
        texts = [build_query_text(q, variant="c", max_body_words=120) for q in qs]
        vectors = np.vstack([embed([text]) for text in texts])
        semantic = dense(folder, vectors, lookup)
        runs = {method: {} for method in ("bm25", "dense", "hybrid", "rerank")}
        for i, (q, text, b) in enumerate(zip(qs, texts, semantic, strict=True)):
            a = search_chunks(
                idx, text, limit=100, field_boosts={"title": 2.0, "body": 1.0, "tags": 0.5}
            )
            for name, hits in (("bm25", a), ("dense", b), ("hybrid", fuse(a, b))):
                questions = {}
                for label, *_ in hits:
                    questions.setdefault(str(lookup[label]), label)
                runs[name][q["query_id"]] = list(questions)[:10]
            head = list(questions)[:15]
            docs = dict(
                db.execute(
                    """SELECT c.label,coalesce(p.title,q.title,'')||' '||c.text
                FROM chunks c JOIN posts p USING(site,post_id)
                LEFT JOIN posts q ON q.site=p.site AND q.post_id=p.parent_id
                WHERE c.label=ANY(%s)""",
                    ([questions[k] for k in head],),
                )
            )
            scores = rerank(text, [docs[questions[k]] for k in head])
            runs["rerank"][q["query_id"]] = [
                k for _, k in sorted(zip(scores, head, strict=True), key=lambda pair: -pair[0])
            ][:10]
            if i % 25 == 0:
                print(split, i, len(qs), flush=True)
        summary = {}
        for name, results in runs.items():
            metrics, values = evaluate_rankings(results, truth)
            if name == "bm25":
                baseline = values
            summary[name] = {
                "metrics": {k: v.to_dict() for k, v in metrics.items()},
                "paired": compare(baseline, values),
            }
        tmp = file.with_suffix(".tmp")
        tmp.write_text(json.dumps(summary, indent=2))
        tmp.replace(file)
        print(file, summary, flush=True)


if __name__ == "__main__":
    digest = json.loads((ROOT / "encoder" / "manifest.json").read_text())["sha256"]["model.onnx"]
    folder = Path("data/encoded") / digest
    while not (folder / "unix.complete").exists():
        if (folder / "PAUSE").exists():
            raise SystemExit("Encoding paused")
        if not os.getenv("WAIT_FOR_ENCODER"):
            raise SystemExit("Waiting for complete Unix batches")
        time.sleep(60)
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
        evaluate(folder, db)
