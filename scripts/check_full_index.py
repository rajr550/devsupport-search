"""Read-only reconciliation and exact top-10 check for a completed bulk import."""

import argparse
import json
import os
import sqlite3
import statistics
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import psycopg

from devsupport_retrieval.bm25 import open_index
from devsupport_retrieval.models import ROOT, embed
from devsupport_retrieval.vector import VectorClient

ACTIVE = """
SELECT c.label,c.site FROM chunks c
JOIN posts p USING(site,post_id)
LEFT JOIN posts q ON q.site=p.site AND q.post_id=p.parent_id
WHERE c.site IN ('devops','unix') AND c.status <> 'tombstoned'
AND p.deleted_at IS NULL AND q.deleted_at IS NULL
ORDER BY c.label
"""


def reconcile(pg, db):
    """Compare the entire ordered label/site stream, including extra or missing tails."""
    with pg.cursor(name="audit_labels") as cursor:
        cursor.execute(ACTIVE)
        done = iter(db.execute("SELECT label,site FROM done ORDER BY label"))
        counts = {}
        for label, site in cursor:
            if next(done, None) != (label, site):
                raise ValueError(f"Checkpoint differs at active label {label}")
            counts[site] = counts.get(site, 0) + 1
        if next(done, None) is not None:
            raise ValueError("Checkpoint contains additional labels")
    return counts


def nearest(scores, labels, k=10):
    """Resolve ties at the boundary by smaller label, including across batches."""
    k = min(k, len(labels))
    if not k:
        return []
    cutoff = np.partition(scores, -k)[-k]
    candidates = np.flatnonzero(scores >= cutoff)
    order = np.lexsort((labels[candidates], -scores[candidates]))
    return [(float(scores[i]), int(labels[i])) for i in candidates[order[:k]]]


def exact(folder, db, queries, total):
    # A bitmap avoids keeping a Python set of a million integers in RAM.
    maximum = db.execute("SELECT max(label) FROM done").fetchone()[0]
    if not maximum or maximum > max(10000000, total * 20):
        raise ValueError("Unexpected label range for this corpus")
    seen = np.zeros(maximum + 1, dtype=bool)
    best = [[] for _ in queries]
    for path in sorted(folder.glob("*.npz")):
        site = path.name.split("-")[0]
        with np.load(path, allow_pickle=False) as batch:
            labels = batch["labels"]
            vectors = batch["vectors"]
            if labels.ndim != 1 or not labels.size or labels.dtype.kind != "i" or labels.min() <= 0:
                raise ValueError("Invalid labels")
            if vectors.shape != (len(labels), queries.shape[1]) or not np.isfinite(vectors).all():
                raise ValueError("Invalid vector batch")
            valid = {
                r[0]
                for r in db.execute(
                    "SELECT label FROM done WHERE site=? AND label BETWEEN ? AND ?",
                    (site, int(labels.min()), int(labels.max())),
                )
            }
            keep = np.array([int(label) in valid for label in labels])
            ids = labels[keep]
            if len(np.unique(ids)) != len(ids) or seen[ids].any():
                raise ValueError("Duplicate active embedding")
            seen[ids] = True
            if len(ids):
                matrix = vectors[keep].astype(np.float64)
                norms = np.linalg.norm(matrix, axis=1)
                if not np.allclose(norms, 1, atol=0.001):
                    raise ValueError("Non-unit embedding")
                matrix /= norms[:, None]
                for i, row in enumerate(queries @ matrix.T):
                    best[i] = sorted(best[i] + nearest(row, ids), key=lambda x: (-x[0], x[1]))[:10]
    if int(seen.sum()) != total:
        raise ValueError(f"Found {seen.sum()} of {total} active embeddings")
    return [{label for _, label in row} for row in best]


def run_audit(folder, digest, db, client, pg):
    before = client.stats()
    if before.dim != 384 or db.execute("SELECT digest FROM config").fetchone() != (digest,):
        raise ValueError("Wrong index dimension or checkpoint model")
    counts = reconcile(pg, db)
    total = sum(counts.values())
    keywords = open_index("data/live").searcher().num_docs
    if keywords != total:
        raise ValueError(f"Keyword count {keywords} differs from PostgreSQL {total}")
    if total != before.nodes - before.deleted or total < 10:
        raise ValueError("Live count differs from PostgreSQL")
    # Deterministic sample. Titles can occur in the index, so this measures ANN only.
    titles = []
    for site in ("unix", "devops"):
        rows = pg.execute(
            """SELECT title FROM posts WHERE post_type=1 AND site=%s
                 AND deleted_at IS NULL AND title IS NOT NULL ORDER BY post_id DESC LIMIT 50""",
            (site,),
        ).fetchall()
        titles.extend(row[0] for row in rows)
    if len(titles) != 100:
        raise ValueError("Missing sample titles")
    queries = np.vstack([embed(titles[i : i + 8]) for i in range(0, len(titles), 8)])
    gold = exact(folder, db, queries.astype(np.float64), total)
    results = {}
    for width in (32, 64, 128):
        times = []
        hits = 0
        for query, truth in zip(queries, gold, strict=True):
            start = time.perf_counter()
            found = {i for i, _ in client.search(query, 10, width)}
            times.append((time.perf_counter() - start) * 1000)
            if len(found) != 10:
                raise ValueError("Unexpected search result count")
            hits += len(found & truth)
        results[width] = {
            "recall_at_10": hits / (len(queries) * 10),
            "median_rpc_ms": round(statistics.median(times), 3),
            "p95_rpc_ms": round(float(np.percentile(times, 95)), 3),
        }
    if client.stats().last_applied_seqno != before.last_applied_seqno:
        raise ValueError("Index changed during the audit")
    return {
        "completed_utc": datetime.now(UTC).isoformat(),
        "active": counts,
        "keyword_documents": keywords,
        "index_sequence": before.last_applied_seqno,
        "encoder": digest,
        "queries": 100,
        "sample": "Newest 50 question IDs per site by post_id, with visible titles",
        "ann": results,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait", action="store_true")
    args = parser.parse_args()
    digest = json.loads((ROOT / "encoder" / "manifest.json").read_text())["sha256"]["model.onnx"]
    folder = Path("data/encoded") / digest
    root = Path("data/live")
    client = VectorClient()
    with (
        closing(client.channel),
        closing(
            sqlite3.connect(
                (root / "progress.sqlite").resolve().as_uri() + "?mode=ro", uri=True, timeout=15
            )
        ) as db,
    ):
        while True:
            complete = all((folder / f"{s}.complete").exists() for s in ("unix", "devops"))
            if complete:
                files = {p.name for p in folder.glob("*.npz")}
                imported = {row[0] for row in db.execute("SELECT name FROM imported")}
                if files and files <= imported:
                    break
            if not args.wait:
                raise SystemExit("Encoding or import incomplete")
            print("Waiting for both completed sites and all imported files", flush=True)
            time.sleep(60)
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as pg:
            pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            result = run_audit(folder, digest, db, client, pg)
        out = root / "full-index-audit.json"
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
        tmp.replace(out)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
