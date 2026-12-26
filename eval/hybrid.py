"""Compare retrieval strategies on the same frozen, small development corpus."""

import gzip
import json
import os
from datetime import datetime
from pathlib import Path

from devsupport_eval.metrics import evaluate_rankings
from devsupport_eval.paired import compare
from devsupport_eval.runner import build_query_text, load_eval_jsonl
from devsupport_retrieval.bm25 import IndexRecord, build_index_from_records, search_chunks
from devsupport_retrieval.models import embed, rerank
from devsupport_retrieval.ranking import fuse
from devsupport_retrieval.vector import VectorClient


def main():
    client = VectorClient(os.environ["EVAL_VECTOR_HOST"])
    if client.stats().nodes:
        raise RuntimeError("Use an empty dedicated evaluation server")
    root = Path(__file__).parent / "tests" / "fixtures" / "smoke_eval"
    with gzip.open(root / "corpus.jsonl.gz", "rt", encoding="utf8") as f:
        docs = {int(x["label"]): x for x in map(json.loads, f)}
    qs, truth = load_eval_jsonl(root / "queries.jsonl", root / "qrels.jsonl", split="dev")
    records = [
        IndexRecord(
            i,
            "unix",
            d["post_id"],
            d["post_type"],
            d["title"] or "",
            d["body"] or "",
            d["tags"] or "",
            datetime.fromisoformat(d["created_at"]),
        )
        for i, d in docs.items()
    ]
    idx, _ = build_index_from_records(records)
    text = {r.label: r.title + " " + r.body for r in records}
    ids = sorted(text, key=lambda i: len(text[i]))
    for i in range(0, len(ids), 32):
        batch = ids[i : i + 32]
        client.insert(list(zip(batch, embed([text[j] for j in batch]), strict=True)))
    print("indexed", len(ids), flush=True)
    runs = {m: {} for m in ("bm25", "vector", "hybrid", "rerank")}
    for q in qs:
        query = build_query_text(q, variant="c", max_body_words=120)
        a = search_chunks(
            idx, query, limit=100, field_boosts={"title": 2.0, "body": 1.0, "tags": 0.5}
        )
        b = client.search(embed([query])[0])
        for name, ranked in [("bm25", a), ("vector", b), ("hybrid", fuse(a, b))]:
            matched = {}
            for label, *_ in ranked:
                matched.setdefault(str(docs[label]["question_id"]), label)
            runs[name][q["query_id"]] = list(matched)[:10]
        keys = list(matched)[:15]
        scores = rerank(query, [text[matched[k]] for k in keys])
        runs["rerank"][q["query_id"]] = [
            k for _, k in sorted(zip(scores, keys, strict=True), reverse=True)
        ][:10]
    for name, ranking in runs.items():
        summary, observations = evaluate_rankings(ranking, truth)
        if name == "bm25":
            reference = observations
        else:
            print("paired vs BM25", compare(reference, observations))
        print(name, {m: round(v.mean, 4) for m, v in summary.items()}, flush=True)


if __name__ == "__main__":
    main()
