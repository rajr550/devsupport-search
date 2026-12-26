# Local release verification

This is a single-computer demonstration. No remote deployment, messages, paid API calls, or public release were needed. The [runbook](runbook.md) covers access, startup, recovery and local privacy. The earlier BM25 evaluation and current hybrid preview use different data.

## Engine

The Linux service uses gRPC over the private Docker network, immutable labels, a shared reader lock and serialized writes. Each acknowledged mutation batch is synced. Exclusive checkpointing publishes a snapshot and shortens the active log. A second process cannot open the same index for writes. The [ANN report](ann.md) gives small-scale comparisons with FAISS and hnswlib. The 50 seeded forced restarts exercise the native index. They do not simulate a host power loss.

On the live 2,048-vector DevOps preview, 100 questions ordered by descending post ID gave recall@10 of .999 against exhaustive rankings and median search RPC time of 1.88 ms. Each exhaustive response was checked for 2,048 distinct labels. Search used k=10 and ef=64. These query titles may overlap with indexed content. This test measures approximation error only. To reproduce in PowerShell run `Get-Content eval/engine_recall.py | docker compose -f deploy/compose.yml exec -T api python -`.

## Retrieval and answers

See [model selection](embedding-selection.md) and [paired evaluation](week5-results.md). The worker reads Postgres and records progress in SQLite. To exercise its write path with temporary tables and a disposable server, run `python scripts/integration_demo.py` with DATABASE_URL configured. The drill passed after dropping the first acknowledgment, resending identical bytes, checking one vector and one keyword document, snapshotting, hydrating and deleting the post. A query against the original cached label was suppressed immediately. The final checks found one tombstoned vector and zero keyword documents.

The earlier [latency sample](load-test.md) includes three search modes and the streamed Ask route. Run `python eval/answer_eval.py PATH_TO_KEY` to verify the four default questions. In the latest excerpt-mode check the three technical questions and an additional Linux file ownership question returned exact excerpts with matching licenses and URLs. The question about a moon of Neptune produced an abstention. This checks attribution and format only. Independent relevance and factual judgments are still needed.

The [Groq integration](groq.md) was tested against simulated responses and a temporary secret mount. A live provider key is required to measure generated answer quality and latency. Chromium checks at 1366 and 390 pixels covered real local search and excerpt responses, plus a simulated generated answer with a copyable code block and expandable evidence. The Caddy configuration passed validation without a public listener.

## Operations

The local suite passed 126 Python tests, including the OpenAPI request snapshot, generation limits, provider failures, citation checks and regression tests for unsigned-label deletion, staged retries and mismatched answer scope. All 20 native tests passed on the previous build. The concurrent reader and writer test also passed ThreadSanitizer on the earlier build.

Headless Chrome passed the Search, filter, attribution, Ask and About flows at widths of 1366 and 390 pixels. The test checks horizontal overflow and browser errors. Reproduce with `uv run --no-project --with playwright python scripts/browser_smoke.py PATH_TO_KEY` on a computer with Chrome installed.

Both container images built locally. The local deployment exposes a web UI with tab-scoped keys, three retrieval modes, filters, Ask, attribution and feedback. Prometheus reported a healthy scrape and Grafana returned the provisioned DevSupport dashboard. Encrypted backup and restore matched all three source table counts. The local logs include smoke requests, so usage numbers cannot be reported as real adoption.

## Expanded deployment

The expanded Tantivy build indexed 1,019,961 visible chunks in 149 seconds. Dense indexing runs independently. The earlier UI and latency samples describe the initial small index. Track current coverage with /readyz.

The storage layer now rotates its WAL at 64 MiB by default. Immutable segments are replayed in sequence and discarded after checkpoint publication. Compaction rebuilds live rows under a shared lock before an exclusive swap. Searches can continue during the rebuild while writers wait. Retired labels survive compaction. Compaction needs enough memory for a second graph.

The separate gRPC drill used seed 931, 512-byte rotation and 50 forced server terminations during snapshot or insert requests. The final recovery contained all 1,168 acknowledged labels. The rollback drill restored the previous engine image at a clean checkpoint, then upgraded again. Each boot returned the same top three labels and scores at sequence 18,432. Older images cannot consume the new segmented log or retired-label metadata. Keep a compatible checkpoint for rollback.

## Open work before claiming a production launch

- Measure full-size ANN and temporal dense retrieval, durability overhead, answer relevance and end-to-end latency under sustained load. The sample results do not establish million-vector performance.
- A long-running ingestion crash campaign, physical device tests, release scans, independent remote CI results and off-host backup automation remain open.
- Public hosting, TLS, outside alert delivery, inviting users and recording a week of genuine traffic need a separately authorized deployment. Do not publish development services or access keys.
