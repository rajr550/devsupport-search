# Dense and hybrid retrieval

## Sample comparison

The 2,000-chunk Unix fixture has 100 development queries. It is small enough to repeat on CPU. It includes known positives and a limited set of competing results. The Week 2 full-corpus scores and this table answer different questions.

| Method | Recall@10 | MRR@10 | nDCG@10 | Paired Δ nDCG@10 vs BM25 [95% CI] |
| --- | ---: | ---: | ---: | ---: |
| BM25 | .5650 | .2218 | .2988 | reference |
| BGE vector | .8533 | .5618 | .6236 | +.3248 [.2590, .3869] |
| Reciprocal rank fusion | .8250 | .4660 | .5475 | +.2487 [.2044, .2935] |
| Fusion + MiniLM | .7717 | .3845 | .4694 | +.1706 [.1111, .2290] |

For each query, compute the candidate score minus the BM25 score, then resample these differences 1,000 times with seed 0. The 2.5th and 97.5th percentiles give the bounds. Test-set scores from the two existing Week 2 runs give a tuned minus variant B difference of +.0053 [−.0152, .0275] over 280 queries. That interval includes zero. No new dense run used the test split.

Use vector search to demonstrate semantic matches. Keep hybrid available for exact terms such as flags and error codes. The UI defaults to hybrid with optional reranking. The API defaults to reranking the first 15 candidates. Ask uses the reranker as an evidence filter. The fixture provides no evidence of a ranking gain from MiniLM over fusion alone.

## Reproduce

For the larger temporal comparison use `python eval/temporal.py` after the Unix encoding job finishes, with the frozen Week 2 database, keyword index and evaluation files in place. This runner restricts candidates to 891,326 pre-cutoff chunks before scoring, compares exact dense retrieval, BM25, fusion and reranking, and writes paired results under eval/results. It rejects incomplete coverage and query overlap. These are separate measurements from the fixture scores above.

Run from the repo root with the workspace Python packages installed in editable mode. Fetch assets with `python scripts/models.py`. Use a disposable index and an unused loopback port.

```powershell
docker run --rm -d --name devsupport-ablations -p 127.0.0.1:50054:50051 devsupport-engine:local
$env:EVAL_VECTOR_HOST = '127.0.0.1:50054'
try { python eval/hybrid.py } finally { docker stop devsupport-ablations }
```

The evaluation uses title plus up to 120 query body words, 100 candidates per retriever, and collapse to the parent question before scoring. The service requests 150 candidates per list and also applies live filters. An external comparison must use the same corpus, cutoff, qrels, candidate settings and model revisions. Full temporal dense evaluation and independent answer relevance labels remain open.
