"""Core retrieval evaluation metrics."""

from collections.abc import Sequence


def recall_at_k(ranked_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Return fraction of relevant items found in the top-k ranked IDs."""
    if k <= 0 or not relevant_ids:
        return 0.0
    hits = len(set(ranked_ids[:k]) & relevant_ids)
    return hits / len(relevant_ids)


def reciprocal_rank_at_k(ranked_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Return reciprocal rank of the first relevant item within the top-k results."""
    if k <= 0 or not relevant_ids:
        return 0.0
    for idx, item_id in enumerate(ranked_ids[:k], start=1):
        if item_id in relevant_ids:
            return 1.0 / idx
    return 0.0
