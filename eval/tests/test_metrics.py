"""Unit tests for retrieval evaluation metrics and bootstrap CIs."""

import math
import unittest

from devsupport_eval.metrics import (
    bootstrap_ci,
    evaluate_rankings,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank_at_k,
)


class RetrievalMetricsTests(unittest.TestCase):
    """Verify Recall@k, MRR@k, nDCG@k, bootstrap CIs, and edge cases."""

    def test_recall_at_k_and_edge_cases(self) -> None:
        ranked = ["a", "b", "c", "d"]
        self.assertAlmostEqual(recall_at_k(ranked, {"b", "d"}, k=2), 0.5)
        self.assertAlmostEqual(recall_at_k(ranked, {"b", "d"}, k=4), 1.0)
        self.assertAlmostEqual(recall_at_k(ranked, {"b", "d"}, k=20), 1.0)
        self.assertEqual(recall_at_k(ranked, set(), k=4), 0.0)
        self.assertEqual(recall_at_k([], {"a"}, k=10), 0.0)
        self.assertEqual(recall_at_k(ranked, {"a"}, k=0), 0.0)
        # Duplicate ids in ranked list do not double-count recall.
        self.assertAlmostEqual(recall_at_k(["a", "a", "b"], {"a", "b"}, k=2), 0.5)

    def test_reciprocal_rank_at_k_and_edge_cases(self) -> None:
        ranked = ["a", "b", "c"]
        self.assertAlmostEqual(reciprocal_rank_at_k(ranked, {"b", "c"}, k=3), 0.5)
        self.assertAlmostEqual(reciprocal_rank_at_k(ranked, {"b"}, k=10), 0.5)
        self.assertEqual(reciprocal_rank_at_k(ranked, {"z"}, k=3), 0.0)
        self.assertEqual(reciprocal_rank_at_k(ranked, set(), k=3), 0.0)
        self.assertEqual(reciprocal_rank_at_k([], {"a"}, k=5), 0.0)

    def test_ndcg_at_k_binary_and_edge_cases(self) -> None:
        self.assertAlmostEqual(ndcg_at_k(["a", "b"], {"a"}, k=10), 1.0)
        expected = (1.0 / math.log2(3)) / (1.0 / math.log2(2))
        self.assertAlmostEqual(ndcg_at_k(["x", "a"], {"a"}, k=10), expected)
        # Two relevant docs, one at rank 1 and one at rank 3.
        dcg = 1.0 / math.log2(2) + 1.0 / math.log2(4)
        idcg = 1.0 / math.log2(2) + 1.0 / math.log2(3)
        self.assertAlmostEqual(ndcg_at_k(["a", "x", "b"], {"a", "b"}, k=10), dcg / idcg)
        self.assertEqual(ndcg_at_k(["x", "y"], {"a"}, k=10), 0.0)
        self.assertEqual(ndcg_at_k(["a"], set(), k=10), 0.0)
        self.assertEqual(ndcg_at_k(["a"], {"a"}, k=0), 0.0)
        # Graded relevance dict.
        self.assertAlmostEqual(
            ndcg_at_k(["b", "a"], {"a": 2.0, "b": 1.0}, k=2),
            (1 + 2 / math.log2(3)) / (2 + 1 / math.log2(3)),
        )

    def test_bootstrap_ci_is_deterministic_and_ordered(self) -> None:
        vals = [0.0, 1.0, 0.5, 0.0, 1.0, 0.25, 0.75, 0.5]
        c1 = bootstrap_ci(vals, n_resamples=1000, seed=42)
        c2 = bootstrap_ci(vals, n_resamples=1000, seed=42)
        self.assertEqual(c1, c2)
        self.assertLessEqual(c1[0], sum(vals) / len(vals))
        self.assertGreaterEqual(c1[1], sum(vals) / len(vals))
        self.assertEqual(bootstrap_ci([], n_resamples=1000, seed=42), (0.0, 0.0))
        self.assertEqual(bootstrap_ci([0.5], n_resamples=1000, seed=42), (0.5, 0.5))

    def test_evaluate_rankings_reports_first_relevant_rank_past_k(self) -> None:
        rankings = {
            "q1": ["d1", "d2", "d3"],
            "q2": ["x1", "x2", "x3", "x4"],
            "q3": ["y1"],
        }
        qrels = {"q1": {"d2"}, "q2": {"x4"}, "q3": {"z"}}
        summary, per_query = evaluate_rankings(rankings, qrels, k=2, n_resamples=200, seed=7)
        self.assertAlmostEqual(summary["recall@2"].mean, 1.0 / 3.0)
        self.assertEqual(per_query["q1"]["first_relevant_rank"], 2)
        self.assertEqual(per_query["q2"]["first_relevant_rank"], 4)
        self.assertIsNone(per_query["q3"]["first_relevant_rank"])


if __name__ == "__main__":
    unittest.main()
