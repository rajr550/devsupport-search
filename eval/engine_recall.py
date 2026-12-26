"""Measure approximate vs exhaustive top-10 on a small running DevOps index."""

import os
import statistics
import time

import psycopg

from devsupport_retrieval.models import embed
from devsupport_retrieval.vector import VectorClient


def main():
    client = VectorClient()
    before = client.stats()
    n = before.nodes - before.deleted
    if not 10 <= n <= 4096:
        raise ValueError("This smoke check requires 10 to 4096 live vectors")
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        rows = db.execute("""SELECT title FROM posts WHERE site='devops' AND post_type=1
                        AND title IS NOT NULL AND deleted_at IS NULL
                        ORDER BY post_id DESC LIMIT 100""").fetchall()
    hits = 0
    times = []
    for offset in range(0, len(rows), 16):
        for q in embed([r[0] for r in rows[offset : offset + 16]]):
            gold = client.search(q, n, n)
            assert len(set(i for i, _ in gold)) == n
            t = time.perf_counter()
            labels = {i for i, _ in client.search(q, 10, 64)}
            times.append((time.perf_counter() - t) * 1000)
            hits += len(labels.intersection(i for i, _ in gold[:10]))
    assert before.last_applied_seqno == client.stats().last_applied_seqno
    print(
        "vectors",
        n,
        "queries",
        len(times),
        "recall",
        hits / (len(times) * 10),
        "median RPC ms",
        statistics.median(times),
    )


if __name__ == "__main__":
    main()
