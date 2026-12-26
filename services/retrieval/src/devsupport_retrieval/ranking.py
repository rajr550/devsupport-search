"""RRF uses ranks so lexical and semantic scores need no common scale."""

from collections import defaultdict


def fuse(lexical, semantic):
    ranks = defaultdict(dict)
    for name, hits in (("bm25_rank", lexical), ("vector_rank", semantic)):
        for rank, (label, _) in enumerate(hits, 1):
            ranks[label].setdefault(name, rank)
    results = [
        (label, sum(1 / (60 + r) for r in sources.values()), sources)
        for label, sources in ranks.items()
    ]
    return sorted(results, key=lambda item: (-item[1], item[0]))
