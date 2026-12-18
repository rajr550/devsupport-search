"""CI smoke evaluation test: prevents BM25 nDCG@10 regressions >2% relative."""

import gzip
import json
import unittest
from datetime import datetime
from pathlib import Path

from devsupport_eval.runner import evaluate_index, load_eval_jsonl
from devsupport_retrieval.bm25 import IndexRecord, build_index_from_records

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "smoke_eval"
BASELINE_SMOKE_NDCG10 = 0.298772


class SmokeEvalRegressionTests(unittest.TestCase):
    """Run the frozen BM25 config over 2,000 chunks / 100 dev queries."""

    def test_bm25_smoke_ndcg_does_not_regress(self) -> None:
        records: list[IndexRecord] = []
        label_to_question: dict[int, int] = {}
        with gzip.open(FIXTURE_DIR / "corpus.jsonl.gz", "rt", encoding="utf-8") as gf:
            for line in gf:
                if not line.strip():
                    continue
                row = json.loads(line)
                label = int(row["label"])
                label_to_question[label] = int(row["question_id"])
                records.append(
                    IndexRecord(
                        label=label,
                        site="unix",
                        post_id=int(row["post_id"]),
                        post_type=int(row["post_type"]),
                        title=str(row["title"]),
                        body=str(row["body"]),
                        tags=str(row["tags"]),
                        created_at=datetime.fromisoformat(row["created_at"]),
                    )
                )

        queries, qrels = load_eval_jsonl(
            FIXTURE_DIR / "queries.jsonl",
            FIXTURE_DIR / "qrels.jsonl",
            split="dev",
        )
        self.assertEqual(len(records), 2000)
        self.assertEqual(len(queries), 100)

        index, indexed_count = build_index_from_records(records, None, tokenizer_name="default")
        self.assertEqual(indexed_count, 2000)

        report = evaluate_index(
            index,
            queries,
            qrels,
            resolve_chunk_labels=lambda labels: {
                lbl: label_to_question[lbl] for lbl in labels if lbl in label_to_question
            },
            variant="c",
            max_body_words=120,
            fields=("title", "body", "tags"),
            field_boosts={"title": 2.0, "body": 1.0, "tags": 0.5},
            site="unix",
            n_resamples=100,
            seed=0,
        )
        ndcg10 = float(report["metrics"]["ndcg@10"]["mean"])
        min_allowed = BASELINE_SMOKE_NDCG10 * 0.98
        self.assertGreaterEqual(
            ndcg10,
            min_allowed,
            f"BM25 smoke nDCG@10 dropped >2% relative: {ndcg10:.6f} < {min_allowed:.6f}",
        )


if __name__ == "__main__":
    unittest.main()
