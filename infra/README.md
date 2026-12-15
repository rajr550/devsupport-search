# Infrastructure

Local development stack and database schema for DevSupport Search.

- `postgres/001_init.sql`, `postgres/002_add_attribution.sql`: Postgres DDL and attribution migration (system of record for `posts`, `post_links`, `chunks`, `api_keys`, `query_log`, and `feedback`).
- `docker-compose.yml`: Postgres 16, Redis 7 and Redpanda (Kafka API). A one-shot `redpanda-init` job creates the pipeline topics.
- `check_infra.py`: smoke test that confirms all three services are reachable and set up.

## Quick start

Requires Docker with the Compose plugin.

```bash
cd infra
docker compose up -d
docker compose ps            # redpanda-init shows "Exited (0)" when it is done

pip install -r requirements.txt
python check_infra.py        # expect three [ ok ] lines
```

Ports are bound to `127.0.0.1` only:

| Service  | Address from your machine | Address from other containers |
|----------|---------------------------|-------------------------------|
| Postgres | `localhost:5432`          | `postgres:5432`               |
| Redis    | `localhost:6379`          | `redis:6379`                  |
| Redpanda | `localhost:19092`         | `redpanda:9092`               |

Default Postgres credentials are `devsupport` / `devsupport` (database `devsupport`). They are for local development only.
To change a port or credential, create `infra/.env` (git-ignored) with the variable names used in `docker-compose.yml`, for example `POSTGRES_PORT=5433`.

## Common tasks

```bash
docker compose logs -f redpanda        # follow broker logs
docker compose exec redpanda rpk topic list
docker compose down                    # stop, keep data
docker compose down -v                 # stop and DELETE all data (001_init.sql runs again on next up)
```

`001_init.sql` runs only when the Postgres volume is empty. After editing it, run `docker compose down -v` and `docker compose up -d`.
