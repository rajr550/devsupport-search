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

This project indexes content from the public **Stack Exchange Data Dump** (starting with Unix & Linux, Server Fault, and Super User).

- All Stack Exchange user-contributed content is licensed under **Creative Commons Attribution-ShareAlike (CC BY-SA)** (CC BY-SA 2.5, 3.0, or 4.0 depending on post creation date, per the [Stack Exchange Terms of Service](https://stackexchange.com/legal/terms-of-service)).
- In accordance with Stack Exchange attribution requirements, search results and generated citations must display source attribution and a direct hyperlink back to the original Stack Exchange post, and content removal requests are honored via the post deletion pipeline.
- Confirm the current Stack Exchange data dump download location and license terms before ingesting data.
