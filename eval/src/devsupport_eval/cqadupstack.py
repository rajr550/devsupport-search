"""Load and evaluate BEIR CQADupStack (unix subforum) using the BM25 retrieval code."""

import argparse
import gc
import json
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from devsupport_eval.runner import evaluate_index
from devsupport_retrieval.bm25 import DEFAULT_FIELD_BOOSTS, IndexRecord, build_index_from_records

DEFAULT_DATA_DIR = Path("data/beir/cqadupstack-unix")


def load_cqadupstack_files(
    data_dir: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, float]]]:
    """Load BEIR ``corpus.jsonl``, ``queries.jsonl``, and ``qrels/test.tsv``."""
    root = Path(data_dir)
    corpus: list[dict[str, Any]] = []
    for line in (root / "corpus.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            corpus.append(json.loads(line))

    queries: list[dict[str, Any]] = []
    for line in (root / "queries.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            qid = str(item["_id"])
            qtext = str(item.get("text") or "")
            queries.append(
                {
                    "query_id": qid,
                    "title": qtext,
                    "body": "",
                    "query_a": qtext,
                    "query_b": qtext,
                }
            )

    qrels: dict[str, dict[str, float]] = {}
    tsv_lines = (root / "qrels" / "test.tsv").read_text(encoding="utf-8").splitlines()
    for line in tsv_lines[1:]:
        if not line.strip():
            continue
        qid, doc_id, score_str = line.split("\t")
        score = float(score_str)
        if score > 0:
            qrels.setdefault(str(qid), {})[str(doc_id)] = score

    filtered_queries = [q for q in queries if q["query_id"] in qrels]
    return corpus, filtered_queries, qrels


def evaluate_cqadupstack(
    data_dir: str | Path,
    *,
    tokenizer_name: str = "default",
    title_boost: float = 2.0,
    body_boost: float = 1.0,
    eval_k: int = 10,
    search_k: int = 100,
    n_resamples: int = 1000,
    seed: int = 0,
    in_memory: bool = False,
) -> dict[str, Any]:
    """Index CQADupStack corpus with ``bm25.py`` and return evaluation report."""
    corpus, queries, qrels = load_cqadupstack_files(data_dir)
    created = datetime(2020, 1, 1, tzinfo=UTC)

    label_to_doc_id: dict[int, str] = {}
    records: list[IndexRecord] = []
    for idx, doc in enumerate(corpus, start=1):
        doc_id = str(doc["_id"])
        label_to_doc_id[idx] = doc_id
        records.append(
            IndexRecord(
                label=idx,
                site="cqadupstack-unix",
                post_id=idx,
                post_type=1,
                title=str(doc.get("title") or ""),
                body=str(doc.get("text") or ""),
                tags="",
                created_at=created,
            )
        )

    boosts = (
        dict(DEFAULT_FIELD_BOOSTS)
        if title_boost == 2.0 and body_boost == 1.0
        else {"title": title_boost, "body": body_boost}
    )

    if in_memory:
        index, count = build_index_from_records(records, None, tokenizer_name=tokenizer_name)
        report = evaluate_index(
            index,
            queries,
            qrels,  # type: ignore[arg-type]
            resolve_chunk_labels=lambda labels: {
                lbl: int(label_to_doc_id[lbl]) if label_to_doc_id[lbl].isdigit() else lbl
                for lbl in labels
                if lbl in label_to_doc_id
            },
            variant="a",
            eval_k=eval_k,
            search_k=search_k,
            chunk_limit=search_k,
            fields=("title", "body"),
            field_boosts=boosts,
            tokenizer_name=tokenizer_name,
            n_resamples=n_resamples,
            seed=seed,
        )
        # Ensure non-numeric IDs also map back identically if any.
        report["environment"]["corpus_documents"] = count
        return report

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        idx_dir = Path(tmp) / "cqadupstack"
        index, count = build_index_from_records(records, idx_dir, tokenizer_name=tokenizer_name)
        # Map numeric label -> original string doc_id via custom label lookup wrapper:
        # evaluate_index maps through collapse_to_questions(int -> int), so map to 1-based idx
        # only when non-digit, or string doc_ids directly when all digits.
        all_digits = all(doc_id.isdigit() for doc_id in label_to_doc_id.values())
        if all_digits:
            id_map = {lbl: int(doc_id) for lbl, doc_id in label_to_doc_id.items()}
            eval_qrels = qrels
        else:
            id_map = {lbl: lbl for lbl in label_to_doc_id}
            reverse = {doc_id: str(lbl) for lbl, doc_id in label_to_doc_id.items()}
            eval_qrels = {
                qid: {reverse[d]: s for d, s in rels.items() if d in reverse}
                for qid, rels in qrels.items()
            }

        report = evaluate_index(
            index,
            queries,
            eval_qrels,  # type: ignore[arg-type]
            resolve_chunk_labels=lambda labels: {
                lbl: id_map[lbl] for lbl in labels if lbl in id_map
            },
            variant="a",
            eval_k=eval_k,
            search_k=search_k,
            chunk_limit=search_k,
            fields=("title", "body"),
            field_boosts=boosts,
            tokenizer_name=tokenizer_name,
            n_resamples=n_resamples,
            seed=seed,
            index_dir=idx_dir,
        )
        report["environment"]["corpus_documents"] = count
        del index
        gc.collect()
        return report


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for CQADupStack (unix) sanity evaluation."""
    parser = argparse.ArgumentParser(description="Evaluate BM25 on BEIR CQADupStack unix.")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--out", default="eval/results/cqadupstack_unix.json")
    parser.add_argument("--tokenizer", default="default")
    parser.add_argument("--title-boost", type=float, default=2.0)
    parser.add_argument("--body-boost", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--resamples", type=int, default=1000)
    args = parser.parse_args(argv)

    report = evaluate_cqadupstack(
        args.data_dir,
        tokenizer_name=args.tokenizer,
        title_boost=args.title_boost,
        body_boost=args.body_boost,
        n_resamples=args.resamples,
        seed=args.seed,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"metrics": report["metrics"], "env": report["environment"]}, indent=2))
    return 0
