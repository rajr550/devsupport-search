# Free local deployment

Use the existing Docker installation, PowerShell and a Python environment with the workspace packages. No hosted endpoints, billing account or domain are needed. UI, API, Prometheus and Grafana bind to loopback. The vector service uses unauthenticated gRPC inside the Compose network. Keep the development credentials and all these ports private.

## Start the existing demo

From the repository root with Docker running, use these commands. The two Compose files share a project. Keep the other services when Compose warns about orphans.

```powershell
docker compose -f infra/docker-compose.yml up -d
$env:TRACE_LOCAL = '1'
docker compose -f deploy/compose.yml --profile observe up -d vector api prometheus grafana jaeger
Invoke-RestMethod http://127.0.0.1:8080/readyz
```

Wait for the models to load. Open [DevSupport](http://127.0.0.1:8080/), select **Add key**, paste the contents of the private file at `%LOCALAPPDATA%\DevSupport\demo.key` and select **Save**. It stays in this tab's session storage. Try Docker networking. Open Filters to compare retrievers and enable reranking, or Ask for a cited excerpt. Append `?debug=1` to show retrieval details. Avoid secrets in queries. Browser history can include the original query.

The reconciled keyword index covers 1,019,858 visible DevOps and Unix passages. The UI and readiness endpoint show the current vector count independently. View local stage timings in [Jaeger](http://127.0.0.1:16686/) by selecting devsupport-api. Tracing is opt-in and does not send question text, answers or access keys.

**Save chat** keeps eligible replies in this browser for 30 days after the last save. **History** reopens those copies without consuming provider quota. Leave chats temporary on shared devices. See [history and deletion](chat-history-plan.md).

## Set up from source

First populate the underlying database following the ingestion instructions in [infra](../infra/README.md) and the [baseline](baseline.md). Use matching database variables for both Compose files. Install the Python packages with `python -m pip install -e ./services/api -e ./services/workers -e ./services/retrieval -e ./eval httpx cryptography`. Then run these commands once.

```powershell
python scripts/models.py
docker compose -f deploy/compose.yml build vector api
docker compose -f deploy/compose.yml up -d vector
python -c "import os,psycopg; from pathlib import Path; from devsupport_retrieval.bm25 import build_index_from_postgres as build; p=Path('data/all-keywords'); assert not p.exists(); print(build(psycopg.connect(os.environ['DATABASE_URL']),p,num_threads=3,commit_every=100000)[1])"
docker compose -f deploy/compose.yml --profile bulk up -d backfill
docker compose -f deploy/compose.yml --profile observe up -d api prometheus grafana jaeger
python scripts/encode_corpus.py
```

Set DATABASE_URL in your shell before building the keyword index. Use a fresh directory and matching vector volume. The live directory must allow UID 10001 to write Tantivy locks. The first batch makes vector search available. Encoding can take several hours. To resume after a shutdown, start the services, start the bulk profile and repeat the encoder command. Only one encoder and one importer should write a given index. The encoder saves finished batches atomically in data/encoded under the model digest. A file named PAUSE in that folder stops it between batches.

On Windows the alternative command below uses the selected DirectML adapter in a separate environment. The discrete GPU on the development laptop is adapter 1. Check device order on other machines.

```powershell
$env:PYTHONPATH = "services/retrieval/src;services/workers/src"
uv run --no-project --with onnxruntime-directml --with tokenizers --with "psycopg[binary]" --with grpcio-tools python scripts/encode_corpus.py --device 1
```

The bulk worker waits for PostgreSQL and vector recovery on startup. Inspect `docker compose -f deploy/compose.yml logs --tail 5 backfill` for progress. A model mismatch or a vector volume behind its checkpoint requires matching data before resuming.

### Verify the full index

Start this once after the importer has created its checkpoint. It waits for both completion markers and all imported files. Leave the ingestion worker off until the audit finishes. Use a new container name for a new run. After a shutdown, resume the encoder and importer first, then use `docker start devsupport-index-audit` if the audit was interrupted.

```powershell
docker compose -f deploy/compose.yml --profile bulk run --no-deps -d -T --name devsupport-index-audit -e OPENBLAS_NUM_THREADS=2 -e OMP_NUM_THREADS=2 backfill python scripts/check_full_index.py --wait
docker logs --tail 5 devsupport-index-audit
```

Check the timestamp and engine sequence in `data/all-keywords/full-index-audit.json`. The audit compares PostgreSQL label and site pairs against SQLite, checks keyword and live vector counts, then compares 100 queries with exhaustive search over the active embedding files. The sample uses 50 recent question titles per site. They may appear in the corpus. Recall measures neighbor agreement. RPC latency includes the local transport. Use the separate temporal evaluation for retrieval relevance.

When the bulk job and audit finish, optional continuous ingestion runs with `docker compose -f deploy/compose.yml --profile ingest up -d indexer`. It scans both sites, updates new chunks and reconciles tombstones. The API filters deleted rows at query time. Avoid running it alongside bulk import.

For a new token set DATABASE_URL to the local Postgres DSN in the current shell and run `python scripts/issue_key.py PATH_TO_NEW_PRIVATE_FILE`. Keep plaintext outside the repository. Revoke by setting api_keys.revoked_at for its key_id. The script prints only its identifier and path.

## Health and incidents

- [API schema](http://127.0.0.1:8080/openapi.json), [Grafana](http://127.0.0.1:3000/d/devsupport), [Prometheus alerts](http://127.0.0.1:9090/alerts). A 503 from readiness can indicate an empty index, missing PostgreSQL, file permissions or a down vector service. Check `docker compose -f deploy/compose.yml logs --tail 50 api vector`. A 401 requires a valid key. A 429 carries Retry-After.
- X-Degraded reports failed components. Hybrid can continue with either retriever. Redis failure disables generation and the cache and halves the per-process request limit. To return to excerpt mode run `python scripts/configure_groq.py disable`. See [Groq setup and recovery](groq.md) for activation and restart instructions.
- The vector server replays its log at startup. A checksum failure requires investigating the storage and restoring or rebuilding. Keep the original directory untouched. Never use two writers with one volume.
- Before an upgrade tag both current images with a local release identifier. Keep the vector volume and keyword directory as a matched pair. To roll back a compatible release set TAG to the saved identifier and recreate vector and api with `--no-build`. For incompatible data build fresh indexes in separate locations and switch both mounts together. Bump INDEX_VERSION in the API environment and verify counts and known queries before routing traffic. This is a manual procedure.
- Stop the optional app with `docker compose -f deploy/compose.yml --profile observe --profile ingest stop`. This preserves data and leaves the ingestion stack running.

## Backup and privacy

With Docker running, use a new archive path on each run. The backup script targets the local devsupport database and uses the free Python cryptography package. It streams pg_dump into AES-256-GCM and authenticates before a drill. The drill starts its own temporary Postgres container without external networking and never writes to the source database.

```powershell
$dir = "$env:LOCALAPPDATA\DevSupport"
$dump = "$dir\$(Get-Date -Format yyyyMMdd-HHmmss).dump.enc"
python scripts/backup.py backup $dump "$dir\backup.key"
python scripts/backup.py drill $dump "$dir\backup.key"
```

Protect the key separately from copies of the archive. Both currently reside in the same user profile. The local recovery test restored 602,571 posts, 1,619,083 chunks and 67,057 links. The 692,414,474-byte archive took 123 seconds to create and 191 seconds to verify and restore. Derived indexes can be rebuilt from the source tables. Backups are manual. No off-machine or scheduled copy is configured.

Logs mask common personal identifiers, with incomplete coverage. Run `python scripts/retention.py` to preview queries older than 30 days. Adding `--apply` removes those queries and related feedback in a transaction. Existing backups have separate retention. The demo has no automatic deletion job.
