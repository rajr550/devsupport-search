# DevSupport Search: Measured Results

Recorded results across milestones with date and git commit hash.

## Week 1 Exit Criterion: End-to-End Idempotency Proof

- **Date:** 2026-12-15
- **Commit tested:** `b2b05d9`
- **Dataset:** `devops.stackexchange.com` (`Posts.xml`: 12,997 questions and answers; `PostLinks.xml`: 374 links)
- **Replay configuration:** `posts.raw` with `--site devops --speed 0 --synthetic-delete-rate 0.01 --seed 42` (`17,567` events: `12,997` `post.created`, `4,445` `post.edited`, `125` synthetic `post.deleted`)

### Exact Commands Executed

From `infra/` (local ports `POSTGRES_PORT=5433`, `REDIS_PORT=6380`, `KAFKA_BOOTSTRAP=127.0.0.1:19092`):

```powershell
# Run A: fresh start
cd infra
docker compose down -v
docker compose up -d
cd ..
python -m devsupport_workers.load_links data/dumps/devops.stackexchange.com/PostLinks.xml --site devops --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport
python -m devsupport_workers.replay data/dumps/devops.stackexchange.com/Posts.xml --site devops --speed 0 --synthetic-delete-rate 0.01 --seed 42
python -m devsupport_workers.cleaner_worker --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport --idle-timeout 5
cd infra && docker compose exec -T redpanda rpk group describe devsupport-cleaner && cd ..
python scripts/db_fingerprint.py --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport

# Run B: duplicate replay into the same topic and Postgres database
python -m devsupport_workers.replay data/dumps/devops.stackexchange.com/Posts.xml --site devops --speed 0 --synthetic-delete-rate 0.01 --seed 42
python -m devsupport_workers.cleaner_worker --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport --idle-timeout 5
cd infra && docker compose exec -T redpanda rpk group describe devsupport-cleaner && cd ..
python scripts/db_fingerprint.py --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport

# Run C: fresh start, force-kill worker mid-ingestion, restart, drain to lag 0
cd infra && docker compose down -v && docker compose up -d && cd ..
python -m devsupport_workers.load_links data/dumps/devops.stackexchange.com/PostLinks.xml --site devops --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport
python -m devsupport_workers.replay data/dumps/devops.stackexchange.com/Posts.xml --site devops --speed 0 --synthetic-delete-rate 0.01 --seed 42
# Started cleaner_worker, force-killed halfway at 4,796 posts / 10,348 chunks (11,033 lag remaining), then restarted:
python -m devsupport_workers.cleaner_worker --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport --idle-timeout 5
cd infra && docker compose exec -T redpanda rpk group describe devsupport-cleaner && cd ..
python scripts/db_fingerprint.py --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport
```

### Fingerprint Comparison

All three runs converged with `TOTAL-LAG = 0`, `dlq = 0`, `21,341` `pending` chunks, and `8,898` `tombstoned` chunks (`125` deleted posts, `4,406` edited non-deleted posts):

| Table | Rows | Fingerprint A (Fresh) | Fingerprint B (Duplicate Replay) | Fingerprint C (`kill -9` + Restart) |
| --- | ---: | --- | --- | --- |
| `posts` | 12,997 | `320b0f6f7ed58de2283fe17f902d660e` | `320b0f6f7ed58de2283fe17f902d660e` | `320b0f6f7ed58de2283fe17f902d660e` |
| `post_links` | 374 | `39a756f345eae25440446e1b373c87d3` | `39a756f345eae25440446e1b373c87d3` | `39a756f345eae25440446e1b373c87d3` |
| `chunks` | 30,239 | `caf2603055bd3eab81a5bdb33c21f87d` | `caf2603055bd3eab81a5bdb33c21f87d` | `caf2603055bd3eab81a5bdb33c21f87d` |
| `api_keys` | 0 | `d41d8cd98f00b204e9800998ecf8427e` | `d41d8cd98f00b204e9800998ecf8427e` | `d41d8cd98f00b204e9800998ecf8427e` |
| `query_log` | 0 | `d41d8cd98f00b204e9800998ecf8427e` | `d41d8cd98f00b204e9800998ecf8427e` | `d41d8cd98f00b204e9800998ecf8427e` |
| `feedback` | 0 | `d41d8cd98f00b204e9800998ecf8427e` | `d41d8cd98f00b204e9800998ecf8427e` | `d41d8cd98f00b204e9800998ecf8427e` |
| **overall** | **43,610** | **`765f21a00b5baa378d859287678a74b2`** | **`765f21a00b5baa378d859287678a74b2`** | **`765f21a00b5baa378d859287678a74b2`** |

**Result:** Fingerprint A == Fingerprint B == Fingerprint C (`765f21a00b5baa378d859287678a74b2`).
