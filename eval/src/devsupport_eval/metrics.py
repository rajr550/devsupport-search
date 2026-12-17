"""Core retrieval evaluation metrics and bootstrap confidence intervals."""

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

RelevanceSet = set[str] | Mapping[str, float]


def _relevance_lookup(relevant: RelevanceSet) -> Mapping[str, float]:
    if isinstance(relevant, Mapping):
        return {doc_id: float(score) for doc_id, score in relevant.items() if score > 0}
    return {doc_id: 1.0 for doc_id in relevant}


def _dedupe_top_k(ranked_ids: Sequence[str], k: int) -> list[str]:
    """Return unique IDs in the top-k positions, preserving first occurrence order."""
    seen: set[str] = set()
    out: list[str] = []
    for doc_id in ranked_ids[:k]:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        out.append(doc_id)
    return out


def recall_at_k(ranked_ids: Sequence[str], relevant_ids: RelevanceSet, k: int) -> float:
    """Return fraction of relevant items found in the top-k ranked IDs."""
    rel = _relevance_lookup(relevant_ids)
    if k <= 0 or not rel:
        return 0.0
    top_k = _dedupe_top_k(ranked_ids, k)
    hits = sum(1 for doc_id in top_k if doc_id in rel)
    return hits / len(rel)


def reciprocal_rank_at_k(ranked_ids: Sequence[str], relevant_ids: RelevanceSet, k: int) -> float:
    """Return reciprocal rank of the first relevant item within the top-k results."""
    rel = _relevance_lookup(relevant_ids)
    if k <= 0 or not rel:
        return 0.0
    for idx, doc_id in enumerate(_dedupe_top_k(ranked_ids, k), start=1):
        if doc_id in rel:
            return 1.0 / idx
    return 0.0


def ndcg_at_k(ranked_ids: Sequence[str], relevant_ids: RelevanceSet, k: int) -> float:
    """Return Normalized Discounted Cumulative Gain at k (binary or graded relevance)."""
    rel = _relevance_lookup(relevant_ids)
    if k <= 0 or not rel:
        return 0.0

    top_k = _dedupe_top_k(ranked_ids, k)
    dcg = 0.0
    for idx, doc_id in enumerate(top_k, start=1):
        gain = rel.get(doc_id, 0.0)
        if gain > 0.0:
            dcg += gain / math.log2(idx + 1)

    ideal_gains = sorted(rel.values(), reverse=True)[:k]
    idcg = sum(gain / math.log2(idx + 1) for idx, gain in enumerate(ideal_gains, start=1))
    if idcg <= 0.0:
        return 0.0
    return dcg / idcg


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_values[lo]
    frac = pos - lo
    return sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac


def bootstrap_ci(
    values: Sequence[float], *, n_resamples: int = 1000, seed: int = 0
) -> tuple[float, float]:
    """Return deterministic 95% bootstrap confidence interval ``(2.5%, 97.5%)``."""
    if not values:
        return (0.0, 0.0)
    if n_resamples <= 0 or len(values) == 1:
        mean = sum(values) / len(values)
        return (mean, mean)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(n_resamples))
    return (_percentile(means, 0.025), _percentile(means, 0.975))


@dataclass(frozen=True, slots=True)
class MetricSummary:
    """Point estimate and 95% bootstrap confidence interval for one metric."""

    mean: float
    ci_low: float
    ci_high: float

    def to_dict(self) -> dict[str, float]:
        """Serialize as JSON-friendly rounded dict."""
        return {"mean": self.mean, "ci_low": self.ci_low, "ci_high": self.ci_high}


def evaluate_rankings(
    rankings: Mapping[str, Sequence[str]],
    qrels: Mapping[str, RelevanceSet],
    *,
    k: int = 10,
    n_resamples: int = 1000,
    seed: int = 0,
) -> tuple[dict[str, MetricSummary], dict[str, dict[str, float | int | None]]]:
    """Compute Recall@k, MRR@k, nDCG@k with bootstrap CIs and per-query ranks."""
    query_ids = sorted(qrels.keys())
    recalls: list[float] = []
    mrrs: list[float] = []
    ndcgs: list[float] = []
    per_query: dict[str, dict[str, float | int | None]] = {}

    for qid in query_ids:
        rel = _relevance_lookup(qrels[qid])
        ranked = list(rankings.get(qid, ()))
        r = recall_at_k(ranked, rel, k)
        m = reciprocal_rank_at_k(ranked, rel, k)
        n = ndcg_at_k(ranked, rel, k)
        recalls.append(r)
        mrrs.append(m)
        ndcgs.append(n)

        first_rank: int | None = None
        for idx, doc_id in enumerate(ranked, start=1):
            if doc_id in rel:
                first_rank = idx
                break
        per_query[qid] = {
            f"recall@{k}": r,
            f"mrr@{k}": m,
            f"ndcg@{k}": n,
            "first_relevant_rank": first_rank,
        }

    summary = {
        f"recall@{k}": MetricSummary(
            mean=sum(recalls) / len(recalls) if recalls else 0.0,
            ci_low=bootstrap_ci(recalls, n_resamples=n_resamples, seed=seed)[0],
            ci_high=bootstrap_ci(recalls, n_resamples=n_resamples, seed=seed)[1],
        ),
        f"mrr@{k}": MetricSummary(
            mean=sum(mrrs) / len(mrrs) if mrrs else 0.0,
            ci_low=bootstrap_ci(mrrs, n_resamples=n_resamples, seed=seed)[0],
            ci_high=bootstrap_ci(mrrs, n_resamples=n_resamples, seed=seed)[1],
        ),
        f"ndcg@{k}": MetricSummary(
            mean=sum(ndcgs) / len(ndcgs) if ndcgs else 0.0,
            ci_low=bootstrap_ci(ndcgs, n_resamples=n_resamples, seed=seed)[0],
            ci_high=bootstrap_ci(ndcgs, n_resamples=n_resamples, seed=seed)[1],
        ),
    }
    return summary, per_query
