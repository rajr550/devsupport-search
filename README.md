# DevSupport Search

Search and cited Q&A over developer forums, built on a custom C++20 HNSW vector index.

> **Status:** Early monorepo scaffold. See the [Design Document](docs/design.md) for the full architecture, data schema, retrieval pipeline, evaluation plan, and milestones.

## Repository Layout

```text
.
├── docs/           # Design document and architecture notes
├── engine/         # Custom C++20 HNSW vector index, WAL/snapshots, gRPC proto
├── eval/           # Offline retrieval & answer-quality evaluation harness and datasets
├── infra/          # Database schema, deployment, and observability configuration
└── services/
    ├── api/        # FastAPI query service (/v1/search, /v1/ask, /v1/feedback)
    └── workers/    # Replay producer, cleaner/chunker, embedder, and indexer workers
```

## Quick Start (Planned)

- **Design spec:** [docs/design.md](docs/design.md)
- **Database schema:** [infra/postgres/001_init.sql](infra/postgres/001_init.sql)
- **CI checks:** `.github/workflows/ci.yml` runs Python (`ruff`, `pytest`) and C++ (`clang-format`, `cmake`, `ctest`) checks.

## Data Attribution & License Notice

### Current Dump Source & Intended Use

- **Active test site:** DevOps Stack Exchange (`devops.stackexchange.com`) from the [Internet Archive Stack Exchange Data Dump](https://archive.org/download/stackexchange/devops.stackexchange.com.7z) (archive timestamp April 7, 2024; posts from `2017-02-28` through `2024-03-31`). Newer official dumps (mid-2024 onward) require signing in to a Stack Exchange account under **Profile → Settings → Access → Data dump access**. Unix & Linux and Server Fault will be added after the pipeline is validated end-to-end.
- **Intended use:** Data from these dumps is used strictly for **search retrieval and cited Q&A only** — **no model training or LLM fine-tuning** is performed on the dump content.

### Stack Exchange Attribution & CC BY-SA Terms

- All Stack Exchange user-contributed content is licensed under **Creative Commons Attribution-ShareAlike (CC BY-SA)** (CC BY-SA 2.5, 3.0, or 4.0 depending on post creation/edit date, per the [Stack Exchange Terms of Service](https://stackexchange.com/legal/terms-of-service)).
- In accordance with Stack Exchange attribution requirements, every displayed search result and citation must:
  1. Visually indicate that the content originates from Stack Exchange (including the site name).
  2. Provide a direct, standard hyperlink to the original Stack Exchange question/post (no URL shorteners or redirects, and no `rel="nofollow"` if publicly indexed).
  3. Display the author's name (`owner_display_name`) and link directly to their Stack Exchange user profile when an author ID (`owner_user_id`) is present (no `rel="nofollow"`).
  4. Identify the applicable **CC BY-SA** license version (`content_license`) with a link to the Creative Commons license terms.
- Content removal requests are honored via the post deletion pipeline (`post.deleted`).

