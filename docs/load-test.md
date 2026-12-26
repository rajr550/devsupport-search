# Local request measurements

Run `python scripts/check_demo.py PATH_TO_KEY` from the repository root with httpx installed and the local services warm. The script verifies the home page, About, health, readiness, metrics and missing-key handling. It exercises each retriever, issues 50 hybrid searches across three threads with reranking disabled, then tests two streamed answers. Use a fresh token with a limit of at least 60 requests per minute. All requests are synthetic and contribute to query logs.

| Trial | Hits / 50 | p50 ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: | ---: |
| Before model preload, while database and evaluation jobs ran | 45 | 218.85 | 1792.31 | 2691.70 |
| First deployment with preload | 44 | 60.37 | 1172.71 | 1291.31 |
| Final image after index cleanup fix | 45 | 86.72 | 136.37 | 142.40 |

Each sample repeatedly searches for Docker, Jenkins, Kubernetes, Ansible and continuous integration on 2,048 DevOps chunks. Cache entries skip candidate retrieval only. The timings include HTTP, authorization, database reads and query logging. Percentiles use inclusive interpolation. A small high-hit-rate run on shared hardware cannot predict performance for a full corpus or unique queries. Background jobs varied between trials, so the table cannot isolate a speedup from the code change.

The initial cold vector request hit a five-second timeout. Preloading the encoder, reranker and optional answer selector during startup moved model loading outside the request path. Subsequent deployment checks exercised all three retrievers and both streamed answers without degradation.

On the final image one request per mode for “docker” gave these API stage timings in ms with reranking enabled.

| Mode | Retrieval | Metadata | Rerank | Total before log write |
| --- | ---: | ---: | ---: | ---: |
| BM25 | 31.71 | 34.49 | 486.21 | 554.01 |
| Vector | 18.67 | 39.37 | 382.80 | 441.08 |
| Hybrid | 24.54 | 22.82 | 441.75 | 489.40 |

Reranking dominated these requests. It is opt-in for Search in the browser and enabled for Ask. The 300 ms search alert can trigger on reranked traffic. No public latency or availability target has been established.

## Constant arrival test

The k6 smoke test ran inside the Docker network at two hybrid searches per second for 15 seconds, with five repeated queries and reranking off. All 31 checks passed with no failed HTTP requests or dropped iterations. Median latency was 61.95 ms, p95 was 95.87 ms and the maximum was 263.6 ms. This measures warm, low-rate search. It excludes browser rendering and the answer path.

From PowerShell, use a private local key with enough remaining quota.

```powershell
docker run --rm --network devsupport_default --mount "type=bind,source=$PWD\eval\load.js,target=/test.js,readonly" --mount "type=bind,source=$env:LOCALAPPDATA\DevSupport\demo.key,target=/run/secrets/demo.key,readonly" grafana/k6:1.3.0 run --quiet --no-usage-report /test.js
```
