"""Run BM25 retrieval evaluation over JSONL queries and qrels."""

import argparse
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg
import tantivy

from devsupport_eval.metrics import evaluate_rankings
from devsupport_retrieval.bm25 import (
    DEFAULT_DATABASE_URL,
    DEFAULT_FIELDS,
    collapse_to_questions,
    fetch_label_question_map,
    open_index,
    search_chunks,
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_+.-]{2,}")


def directory_size_bytes(path: str | Path | None) -> int:
    """Return total byte size of all files in ``path`` (0 if in-memory)."""
    if path is None:
        return 0
    root = Path(path)
    if not root.exists():
        return 0
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def current_git_commit() -> str:
    """Return current short git commit SHA or ``unknown``."""
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def load_eval_jsonl(
    queries_path: str | Path, qrels_path: str | Path, *, split: str = "all"
) -> tuple[list[dict[str, Any]], dict[str, set[str]]]:
    """Load queries and qrels JSONL files, optionally filtering by split."""
    if split not in {"all", "dev", "test"}:
        raise ValueError(f"unsupported split: {split!r}")

    queries: list[dict[str, Any]] = []
    allowed_ids: set[str] = set()
    for line in Path(queries_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if split != "all" and item.get("split") != split:
            continue
        queries.append(item)
        allowed_ids.add(str(item["query_id"]))

    qrels: dict[str, set[str]] = {}
    for line in Path(qrels_path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        qid = str(item["query_id"])
        if qid in allowed_ids:
            qrels[qid] = {str(doc_id) for doc_id in item["relevant_ids"]}

    return queries, qrels


def build_query_text(
    query_record: Mapping[str, Any], *, variant: str = "a", max_body_words: int = 80
) -> str:
    """Select or construct query text for variant ``a`` (title), ``b`` (full), or ``c``."""
    if variant == "a":
        return str(query_record.get("query_a") or query_record.get("title") or "")
    if variant == "b":
        return str(query_record.get("query_b") or "")
    if variant == "c":
        title = str(query_record.get("title") or "").strip()
        body = str(query_record.get("body") or "").strip()
        # Drop code blocks from long bodies and keep leading informative terms.
        prose = re.sub(r"```[\s\S]*?```", " ", body)
        words = _TOKEN_RE.findall(prose)[:max_body_words]
        body_part = " ".join(words)
        return f"{title} {body_part}".strip() if title else body_part
    raise ValueError(f"unknown query variant: {variant!r}")


def evaluate_index(
    index: tantivy.Index,
    queries: Sequence[Mapping[str, Any]],
    qrels: Mapping[str, set[str]],
    *,
    resolve_chunk_labels: Callable[[Sequence[int]], Mapping[int, int]],
    variant: str = "a",
    eval_k: int = 10,
    search_k: int = 100,
    chunk_limit: int = 400,
    fields: Sequence[str] = DEFAULT_FIELDS,
    field_boosts: Mapping[str, float] | None = None,
    site: str | None = None,
    tokenizer_name: str = "default",
    max_body_words: int = 80,
    n_resamples: int = 1000,
    seed: int = 0,
    index_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run BM25 evaluation across ``queries`` and return metrics, config, and per-query ranks."""
    t0 = time.perf_counter()
    rankings: dict[str, list[str]] = {}
    all_chunk_hits: list[tuple[str, list[tuple[int, float]]]] = []
    unique_labels: set[int] = set()

    for query_record in queries:
        qid = str(query_record["query_id"])
        qtext = build_query_text(query_record, variant=variant, max_body_words=max_body_words)
        hits = search_chunks(
            index,
            qtext,
            limit=max(chunk_limit, search_k * 4),
            fields=fields,
            field_boosts=field_boosts,
            site=site,
        )
        all_chunk_hits.append((qid, hits))
        for label, _ in hits:
            unique_labels.add(label)

    label_map = resolve_chunk_labels(sorted(unique_labels))
    for qid, hits in all_chunk_hits:
        collapsed = collapse_to_questions(hits, label_map, limit=search_k)
        rankings[qid] = [str(doc_id) for doc_id, _ in collapsed]

    summary, per_query = evaluate_rankings(
        rankings,
        qrels,
        k=eval_k,
        n_resamples=n_resamples,
        seed=seed,
    )
    elapsed = time.perf_counter() - t0
    num_docs = int(index.searcher().num_docs)

    return {
        "config": {
            "variant": variant,
            "eval_k": eval_k,
            "search_k": search_k,
            "chunk_limit": chunk_limit,
            "fields": list(fields),
            "field_boosts": dict(field_boosts or {"title": 2.0}),
            "site": site,
            "tokenizer": tokenizer_name,
            "max_body_words": max_body_words,
            "n_resamples": n_resamples,
            "seed": seed,
        },
        "environment": {
            "git_commit": current_git_commit(),
            "corpus_chunks": num_docs,
            "index_size_bytes": directory_size_bytes(index_dir),
            "queries_evaluated": len(queries),
            "runtime_seconds": round(elapsed, 4),
        },
        "metrics": {name: val.to_dict() for name, val in summary.items()},
        "per_query": per_query,
        "rankings": {qid: docs[:eval_k] for qid, docs in rankings.items()},
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint to run BM25 evaluation and save JSON report."""
    parser = argparse.ArgumentParser(description="Run BM25 evaluation against Tantivy index.")
    parser.add_argument("--index-dir", required=True)
    parser.add_argument("--queries", required=True)
    parser.add_argument("--qrels", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--split", default="dev", choices=["all", "dev", "test"])
    parser.add_argument("--variant", default="a", choices=["a", "b", "c"])
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--search-k", type=int, default=100)
    parser.add_argument("--chunk-limit", type=int, default=400)
    parser.add_argument("--tokenizer", default="default")
    parser.add_argument("--fields", nargs="+", default=list(DEFAULT_FIELDS))
    parser.add_argument("--title-boost", type=float, default=2.0)
    parser.add_argument("--body-boost", type=float, default=1.0)
    parser.add_argument("--tags-boost", type=float, default=1.0)
    parser.add_argument("--max-body-words", type=int, default=80)
    parser.add_argument("--site", default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--resamples", type=int, default=1000)
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))
    args = parser.parse_args(argv)

    queries, qrels = load_eval_jsonl(args.queries, args.qrels, split=args.split)
    index = open_index(args.index_dir, tokenizer_name=args.tokenizer)
    boosts = {
        "title": args.title_boost,
        "body": args.body_boost,
        "tags": args.tags_boost,
    }
    with psycopg.connect(args.dsn, connect_timeout=5) as conn:
        report = evaluate_index(
            index,
            queries,
            qrels,
            resolve_chunk_labels=lambda labels: fetch_label_question_map(conn, labels),
            variant=args.variant,
            eval_k=args.k,
            search_k=args.search_k,
            chunk_limit=args.chunk_limit,
            fields=args.fields,
            field_boosts=boosts,
            site=args.site,
            tokenizer_name=args.tokenizer,
            max_body_words=args.max_body_words,
            n_resamples=args.resamples,
            seed=args.seed,
            index_dir=args.index_dir,
        )
    report["config"]["split"] = args.split
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"metrics": report["metrics"], "env": report["environment"]}, indent=2))
    return 0
