# Free deployment decision for DevSupport Search

**Target** — one Oracle Cloud Infrastructure Always Free ARM VM in the home region, serving the complete Unix & Linux and DevOps corpus. This is a design decision. No public host, account, DNS name or certificate has been provisioned.

## Where everything runs

| Location | Components | Responsibility |
| --- | --- | --- |
| Public entry point | [Duck DNS](https://www.duckdns.org/about.jsp) subdomain and [Caddy](https://caddyserver.com/docs/automatic-https) on the VM | HTTPS and routing to the API. Use a free available name. |
| VM, Ubuntu 24.04 ARM64 and Docker Compose | FastAPI serving the compiled React UI, Tantivy, BGE, MiniLM | Search, local follow-up handling, reranking, citations and excerpt fallback |
| VM, private Docker network | C++20 HNSW service over gRPC, PostgreSQL 16 and Redis 7 | Persistent graph, source content and attribution, access keys, short-lived conversations, caching and limits |
| [Groq Free](https://console.groq.com/docs/rate-limits) | GPT-OSS 120B | Optional cited generation with no paid fallback |
| Browser | Temporary chats in memory and opt-in IndexedDB | [Saved chats](chat-history-plan.md). Introduce cross-device sync only with user accounts. |
| Offline build environment | XML dumps, Redpanda, replay and ingestion, corpus encoding, benchmarks | Produce versioned releases. No laptop connection is needed for public queries. |
| Private operations | Limited metrics and logs, optional monitoring profile | Keep Grafana, Prometheus and Jaeger private. Enable the heavier tools as needed after load testing. |
| [OCI Object Storage](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) | Encrypted database backups | Target three rolling copies within a 10 GB project budget, with a separate offline copy and restore key. |

One server is enough for the initial portfolio traffic target if the tests below pass. It is a single point of failure. The first public release serves a versioned snapshot. It does not continuously ingest posts. Run ingestion as a separate build job when refreshing the corpus.

## Resource budget

Choose one `VM.Standard.A1.Flex` with 2 OCPUs and 12 GB RAM. Use the default 50 GB boot disk and a separate 50 GB persistent data volume. Mount the data volume before starting containers. Explicitly place the database, keyword files and vector volume there. Avoid a second active copy of the stack.

The [Always Free resource limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) currently give 1,500 OCPU-hours and 9,000 GB-hours monthly, 200 GB of combined boot and block storage, and 20 GB of object storage. A 31-day month on this VM uses 1,488 OCPU-hours and 8,928 GB-hours. These allowances are shared across the account. Confirm the console still shows the resources as free and there is no other usage consuming the allowance. Do not depend on trial credits or upgrade to paid services.

Prefer [Mumbai](https://docs.oracle.com/en-us/iaas/Content/General/Concepts/regions.htm) for an India-based audience if it is available at signup. Hyderabad is an alternative when initially choosing a region. The [home region is permanent](https://docs.oracle.com/en-us/iaas/Content/Identity/regions/managingregions.htm). Oracle can have insufficient A1 capacity or reclaim idle instances. If capacity is unavailable, wait or retry in the home region. Keep a reproducible offline copy. There is no guarantee of continuous uptime. Oracle [usually requires card verification](https://www.oracle.com/cloud/free/faq/) and can place temporary authorization holds.

## What fits

The local development snapshot contains 1,019,858 visible chunks after excluding 103 answers under deleted questions. This scope includes the current source database, keyword index and all target embeddings. Other Stack Exchange sites and historical development artifacts are outside the serving dataset.

| Component | Measurement or estimate |
| --- | --- |
| PostgreSQL | 2,381 MiB reported by pg_database_size, about 3.3 GiB on disk including cluster files |
| Tantivy | 279 MiB for the complete keyword index |
| ONNX and tokenizers | 34 MiB encoder plus 23 MiB reranker |
| Vector data | 1.46 GiB of raw float32 coordinates for the full corpus, before edges, labels and allocator overhead |
| Current HNSW service | At 310,006 vectors, about 667 MiB RAM and 501 MiB in the index directory |
| Full HNSW service | Roughly 2.14 GiB RAM by linear extrapolation. Reserve 3–4 GiB for steady operation and measure actual peaks. |
| API, PostgreSQL and Redis | Approximately 599 MiB, 966 MiB and 8 MiB RAM in one local sample. This does not measure production peaks. |

Allow space for snapshots, the write-ahead log, database growth, images and rollback. Avoid compaction and bulk builds during traffic because they can temporarily duplicate the graph. The disk budget has ample room. CPU and memory under concurrent queries need validation. Start with one API process, one ONNX thread per inference and bounded concurrency. Lower or disable reranking under load before considering any corpus reduction.

## Release gates

1. Finish indexing. Verify every active label is searchable, check missing and deleted labels and measure the complete graph. Use a clean database export without demo keys, local query text, feedback or development credentials.
2. Build the API and C++ images for Linux ARM64. A Python 3.12 ARM64 wheel-resolution dry run succeeded for all 54 packages. Native startup, model inference, gRPC and snapshot compatibility still need an ARM test. Keep the offline embeddings so the graph can be rebuilt without rerunning inference.
3. Restore a consistent database and matching index release, verify counts and compare fixed queries. Rebuild any incompatible index. Create fresh private access keys. Do not give visitors a shared unrestricted demo key. Use individual, revocable access for initial reviewers.
4. Start only PostgreSQL, Redis, the vector server, API and Caddy. Restrict SSH to administration and expose HTTP and HTTPS for web traffic. Keep database, cache, gRPC, metrics and management ports private. Configure [Groq](groq.md) with a server-only secret, free-account confirmation and the existing limits. The application must continue to serve excerpts when Groq is unavailable.
5. Verify HTTPS, request limits, per-user isolation, anonymous access rejection, restart recovery and backup restore. Load-test realistic queries with generation disabled. Measure peak RAM, CPU, error rate and response times. Use a small separate live generation check within the free quota.
6. Schedule encrypted backups with automatic rotation, monitor storage, test rollback and confirm zero projected paid usage before publishing a link.
