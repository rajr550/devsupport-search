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

---

## Week 2 Exit Criterion: BM25 Baseline & Evaluation Harness

- **Date:** 2026-12-18
- **Commit tested:** `669cc5f` (CQADupStack sanity check at `c7fe09d`)
- **Dataset:** `unix.stackexchange.com` (`589,574` posts, `66,683` links; `891,326` pre-cutoff active chunks indexed in `237.6 MiB`)
- **Time cutoff (`T`):** `2022-06-14T23:55:14.253000+00:00` (`601` queries: `321` `dev`, `280` `test`; `0` leaked queries, `0` missing targets)
- **Full write-up & error analysis:** [docs/baseline.md](baseline.md)

| Dataset / Split | Configuration | Recall@10 [95% CI] | MRR@10 [95% CI] | nDCG@10 [95% CI] |
| --- | --- | --- | --- | --- |
| `unix` (`dev`, `n=321`) | Variant A (`title`, `default`, `2.0/1.0/1.0`) | `0.1417` `[0.1059, 0.1807]` | `0.0789` `[0.0543, 0.1051]` | `0.0905` `[0.0649, 0.1175]` |
| `unix` (`dev`, `n=321`) | Variant B (`title+body`, `default`, `2.0/1.0/1.0`) | `0.1791` `[0.1386, 0.2212]` | `0.0861` `[0.0620, 0.1108]` | `0.1068` `[0.0812, 0.1340]` |
| `unix` (`dev`, `n=321`) | Tuned (`vc`, `120` words, `default`, `2.0/1.0/0.5`) | `0.1848` `[0.1448, 0.2279]` | `0.0961` `[0.0698, 0.1241]` | `0.1157` `[0.0882, 0.1448]` |
| `unix` (`test`, `n=280`) | Variant A (`title`, `default`, `2.0/1.0/1.0`) | `0.1152` `[0.0804, 0.1545]` | `0.0699` `[0.0452, 0.0991]` | `0.0787` `[0.0529, 0.1088]` |
| `unix` (`test`, `n=280`) | Variant B (`title+body`, `default`, `2.0/1.0/1.0`) | `0.1411` `[0.1017, 0.1804]` | `0.0799` `[0.0531, 0.1092]` | `0.0916` `[0.0641, 0.1215]` |
| `unix` (`test`, `n=280`) | **Frozen Tuned (`vc`, `120` words, `default`, `2.0/1.0/0.5`)** | **`0.1536`** `[0.1125, 0.1982]` | **`0.0824`** `[0.0556, 0.1130]` | **`0.0969`** `[0.0696, 0.1297]` |
| `CQADupStack unix` (`n=1,072`) | Tantivy `default` (`title=1.0, body=1.0`) | `0.3466` `[0.3200, 0.3722]` | `0.2706` `[0.2455, 0.2949]` | `0.2760` `[0.2530, 0.2996]` |
| `CQADupStack unix` (`n=1,072`) | Tantivy `en_stem` (`title=1.0, body=1.0`) | `0.3672` `[0.3391, 0.3936]` | `0.2820` `[0.2582, 0.3052]` | `0.2894` `[0.2660, 0.3124]` |
| CI Smoke (`dev` fixture, `n=100`, `2,000` chunks) | Frozen Tuned (`vc`, `120` words, `default`, `2.0/1.0/0.5`) | `0.5650` | `0.2218` | `0.2988` |
