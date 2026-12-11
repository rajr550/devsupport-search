"""Unit tests for retrieval evaluation metrics."""

import unittest

from devsupport_eval.metrics import recall_at_k, reciprocal_rank_at_k


class RetrievalMetricsTests(unittest.TestCase):
    """Verify baseline Recall@k and MRR@k calculations."""

    def test_recall_at_k(self) -> None:
        ranked = ["a", "b", "c", "d"]
        self.assertAlmostEqual(recall_at_k(ranked, {"b", "d"}, k=2), 0.5)
        self.assertAlmostEqual(recall_at_k(ranked, {"b", "d"}, k=4), 1.0)
        self.assertEqual(recall_at_k(ranked, set(), k=4), 0.0)
        self.assertEqual(recall_at_k(ranked, {"a"}, k=0), 0.0)

    def test_reciprocal_rank_at_k(self) -> None:
        ranked = ["a", "b", "c"]
        self.assertAlmostEqual(reciprocal_rank_at_k(ranked, {"b", "c"}, k=3), 0.5)
        self.assertEqual(reciprocal_rank_at_k(ranked, {"z"}, k=3), 0.0)


if __name__ == "__main__":
    unittest.main()
