# Evaluation Harness

Offline retrieval and answer-quality evaluation harness for DevSupport Search.

- `datasets/` — Versioned JSONL evaluation sets (post-`T` duplicate-question queries and CQADupStack comparisons).
- Planned metrics (Section 10 of `docs/design.md`): Recall@10, MRR@10, nDCG@10, citation validity, abstention accuracy, and a 500-query PR smoke gate.
