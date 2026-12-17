"""Unit tests for BEIR CQADupStack loader and evaluation."""

import json
import tempfile
import unittest
from pathlib import Path

from devsupport_eval.cqadupstack import evaluate_cqadupstack


class CqaDupStackTests(unittest.TestCase):
    """Verify BEIR JSONL/TSV parsing and BM25 evaluation."""

    def test_evaluates_tiny_beir_format_dataset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "qrels").mkdir()
            (root / "corpus.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "_id": "10",
                                "title": "Systemd service fails on boot",
                                "text": "Enable network-online.target for systemd.",
                            }
                        ),
                        json.dumps(
                            {
                                "_id": "20",
                                "title": "Bash array syntax",
                                "text": "Use parenthesis in bash arrays.",
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (root / "queries.jsonl").write_text(
                json.dumps({"_id": "99", "text": "systemd fails at boot"}) + "\n",
                encoding="utf-8",
            )
            (root / "qrels" / "test.tsv").write_text(
                "query-id\tcorpus-id\tscore\n99\t10\t1\n",
                encoding="utf-8",
            )
            report = evaluate_cqadupstack(root, in_memory=True, n_resamples=50, seed=0)
            self.assertAlmostEqual(report["metrics"]["ndcg@10"]["mean"], 1.0)
            self.assertEqual(report["environment"]["corpus_documents"], 2)


if __name__ == "__main__":
    unittest.main()
