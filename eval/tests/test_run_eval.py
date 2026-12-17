"""Tests for evaluation runner and query construction."""

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from devsupport_eval.runner import build_query_text, evaluate_index, load_eval_jsonl
from devsupport_retrieval.bm25 import IndexRecord, build_index_from_records


class RunEvalTests(unittest.TestCase):
    """Verify JSONL loading, variant extraction, and end-to-end BM25 scoring."""

    def test_load_eval_jsonl_filters_by_split(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            q_path = Path(tmp) / "queries.jsonl"
            r_path = Path(tmp) / "qrels.jsonl"
            q_path.write_text(
                "\n".join(
                    [
                        json.dumps({"query_id": "1", "split": "dev", "query_a": "q one"}),
                        json.dumps({"query_id": "2", "split": "test", "query_a": "q two"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            r_path.write_text(
                "\n".join(
                    [
                        json.dumps({"query_id": "1", "split": "dev", "relevant_ids": ["10"]}),
                        json.dumps({"query_id": "2", "split": "test", "relevant_ids": ["20"]}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            dev_q, dev_r = load_eval_jsonl(q_path, r_path, split="dev")
            self.assertEqual([q["query_id"] for q in dev_q], ["1"])
            self.assertEqual(dev_r, {"1": {"10"}})

    def test_evaluate_index_computes_metrics_and_per_query_ranks(self) -> None:
        ts = datetime(2020, 1, 1, tzinfo=UTC)
        records = [
            IndexRecord(1, "unix", 100, 1, "Systemd service logs", "Use journalctl -u foo", "", ts),
            IndexRecord(2, "unix", 200, 1, "Cron PATH issue", "Set PATH in crontab", "", ts),
        ]
        index, _ = build_index_from_records(records, None)
        queries = [
            {
                "query_id": "900",
                "title": "journalctl systemd logs",
                "body": "```bash\njournalctl -xe\n```\nHow to read logs?",
                "query_a": "journalctl systemd logs",
                "query_b": "journalctl systemd logs\n\nHow to read logs?",
            }
        ]
        qrels = {"900": {"100"}}
        report = evaluate_index(
            index,
            queries,
            qrels,
            resolve_chunk_labels=lambda _labels: {1: 100, 2: 200},
            variant="c",
            eval_k=10,
            search_k=10,
            n_resamples=50,
            seed=42,
        )
        self.assertAlmostEqual(report["metrics"]["ndcg@10"]["mean"], 1.0)
        self.assertEqual(report["per_query"]["900"]["first_relevant_rank"], 1)
        self.assertNotIn("```", build_query_text(queries[0], variant="c"))


if __name__ == "__main__":
    unittest.main()
