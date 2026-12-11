# Infrastructure

Infrastructure definitions for DevSupport Search:

- `postgres/schema.sql` — Postgres DDL (system of record for `posts`, `post_links`, `chunks`, `api_keys`, `query_log`, and `feedback`).
- Planned additions (Week 1+): Docker Compose stack for Redpanda, Postgres, Redis, Prometheus, Grafana, and Caddy.
