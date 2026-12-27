# DevSupport Search

Search and cited Q&A over developer forums, built on a custom C++20 HNSW vector index.

Keyword search covers 1,019,858 visible passages from the 2024 Unix & Linux and DevOps Stack Exchange dumps on the development machine. The UI reports how many passages are also searchable through the C++20 HNSW index as the resumable vector import progresses. The [BM25 baseline](docs/baseline.md) uses a separate time-limited corpus.

**Search** returns ranked posts with excerpts, tags, attribution and links. **Ask** shows a cited excerpt by default. With [Groq Free configured](docs/groq.md), Ask can explain the solution using the retrieved evidence. Both modes display formatted commands and source links. When no passage meets the evidence checks, Ask abstains. Try Bash redirection, Linux file permissions, Docker networks, Ansible or Jenkins. The app searches a snapshot and does not crawl the live web.

**[Open the demo](http://127.0.0.1:8080/) · [Setup and recovery](docs/runbook.md) · [Engine benchmarks](docs/ann.md) · [Retrieval comparison](docs/week5-results.md) · [Verification and limits](docs/local-release.md)**

Ask supports follow-up conversations. Try “How can I find files owned by a particular user in Linux?” followed by “What if I only want files larger than 100 MB?” Switch off **AI answers** for local excerpts with zero provider requests. Chats are temporary by default. Choose **Save chat** to keep eligible turns in this browser, then use **History** to reopen, search, rename, export or delete them. See [saved chats and privacy](docs/chat-history-plan.md).

Postgres holds posts, links, attribution and chunks. Redpanda carries replay events to the cleaner. A resumable worker reads visible chunks from Postgres and updates the two indexes. Redis holds short-lived search candidates and request limits. FastAPI checks current source visibility before returning results to the React interface.

## Repository Layout

```text
.
├── docs/           # Design document, baseline report, and milestone results
├── engine/         # Custom C++20 HNSW vector index, WAL/snapshots, gRPC proto
├── eval/           # Offline retrieval evaluation harness, time-split datasets, CI smoke fixture
├── infra/          # Database schema, deployment, and observability configuration
├── deploy/         # Loopback-only Docker deployment, Grafana, Prometheus and alerts
├── scripts/        # Model downloads, access keys, backup and recovery checks
├── web/            # React search and cited answer interface
└── services/
    ├── api/        # FastAPI query service (/v1/search, /v1/ask, /v1/feedback)
    ├── retrieval/  # Tantivy BM25 index builder and question-collapsed search
    └── workers/    # Replay producer, cleaner/chunker, embedder, and indexer workers
```

## Quick Start

- **Design spec:** [docs/design.md](docs/design.md)
- **BM25 baseline & error analysis:** [docs/baseline.md](docs/baseline.md)
- **Database schema:** [infra/postgres/001_init.sql](infra/postgres/001_init.sql)
- **CI checks:** `.github/workflows/ci.yml` runs Python (`ruff`, `pytest`) and C++ (`clang-format`, `cmake`, `ctest`) checks.

## BM25 Baseline Results (Week 2, `669cc5f`)

Measured with `k=10` and 1,000-resample 95% bootstrap confidence intervals over pre-cutoff (`< 2022-06-14`) `unix.stackexchange.com` (`891,326` active chunks) and BEIR `cqadupstack-unix` (`47,382` documents; Anserini published multifield reference `nDCG@10 = 0.2788`):

| Dataset / Split | Configuration | Recall@10 [95% CI] | MRR@10 [95% CI] | nDCG@10 [95% CI] |
| --- | --- | --- | --- | --- |
| `unix` `dev` (`n=321`) | Variant A (`title`, `default`, `2.0/1.0/1.0`) | `0.1417` `[0.1059, 0.1807]` | `0.0789` `[0.0543, 0.1051]` | `0.0905` `[0.0649, 0.1175]` |
| `unix` `dev` (`n=321`) | Variant B (`title+body`, `default`, `2.0/1.0/1.0`) | `0.1791` `[0.1386, 0.2212]` | `0.0861` `[0.0620, 0.1108]` | `0.1068` `[0.0812, 0.1340]` |
| `unix` `dev` (`n=321`) | Tuned (`vc120`, `default`, `2.0/1.0/0.5`) | `0.1848` `[0.1448, 0.2279]` | `0.0961` `[0.0698, 0.1241]` | `0.1157` `[0.0882, 0.1448]` |
| `unix` `test` (`n=280`) | Variant A (`title`, `default`, `2.0/1.0/1.0`) | `0.1152` `[0.0804, 0.1545]` | `0.0699` `[0.0452, 0.0991]` | `0.0787` `[0.0529, 0.1088]` |
| `unix` `test` (`n=280`) | Variant B (`title+body`, `default`, `2.0/1.0/1.0`) | `0.1411` `[0.1017, 0.1804]` | `0.0799` `[0.0531, 0.1092]` | `0.0916` `[0.0641, 0.1215]` |
| `unix` `test` (`n=280`) | **Frozen Tuned (`vc120`, `default`, `2.0/1.0/0.5`)** | **`0.1536`** `[0.1125, 0.1982]` | **`0.0824`** `[0.0556, 0.1130]` | **`0.0969`** `[0.0696, 0.1297]` |
| `CQADupStack unix` (`n=1,072`) | Tantivy `default` (`title=1.0, body=1.0`) | `0.3466` `[0.3200, 0.3722]` | `0.2706` `[0.2455, 0.2949]` | `0.2760` `[0.2530, 0.2996]` |
| `CQADupStack unix` (`n=1,072`) | Tantivy `en_stem` (`title=1.0, body=1.0`) | `0.3672` `[0.3391, 0.3936]` | `0.2820` `[0.2582, 0.3052]` | `0.2894` `[0.2660, 0.3124]` |

## Data Attribution & License Notice

### Current Dump Source & Intended Use

- **Active sites:**
  - DevOps Stack Exchange (`devops.stackexchange.com`) from the [Internet Archive Stack Exchange Data Dump](https://archive.org/download/stackexchange/devops.stackexchange.com.7z) (archive timestamp April 7, 2024; `12,997` questions and answers from `2017-02-28` through `2024-03-31`; `374` links).
  - Unix & Linux Stack Exchange (`unix.stackexchange.com`) from the [Internet Archive Stack Exchange Data Dump](https://archive.org/download/stackexchange/unix.stackexchange.com.7z) (through March 2024; `589,574` questions and answers; `66,683` links). Newer official dumps (mid-2024 onward) require signing in to a Stack Exchange account under **Profile → Settings → Access → Data dump access**. Server Fault can be added via the same ingestion pipeline.
- **Intended use:** Data from these dumps is used strictly for **search retrieval and cited Q&A only** — **no model training or LLM fine-tuning** is performed on the dump content.

### Stack Exchange Attribution & CC BY-SA Terms

- All Stack Exchange user-contributed content is licensed under **Creative Commons Attribution-ShareAlike (CC BY-SA)** (CC BY-SA 2.5, 3.0, or 4.0 depending on post creation/edit date, per the [Stack Exchange Terms of Service](https://stackexchange.com/legal/terms-of-service)).
- In accordance with Stack Exchange attribution requirements, every displayed search result and citation must:
  1. Visually indicate that the content originates from Stack Exchange (including the site name).
  2. Provide a direct, standard hyperlink to the original Stack Exchange question/post (no URL shorteners or redirects, and no `rel="nofollow"` if publicly indexed).
  3. Display the author's name (`owner_display_name`) and link directly to their Stack Exchange user profile when an author ID (`owner_user_id`) is present (no `rel="nofollow"`).
  4. Identify the applicable **CC BY-SA** license version (`content_license`) with a link to the Creative Commons license terms.
- Content removal requests are honored via the post deletion pipeline (`post.deleted`).

