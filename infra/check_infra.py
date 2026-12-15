"""Smoke-test the local DevSupport infrastructure (Postgres, Redis, Redpanda).

Run after `docker compose up -d` from the infra/ directory:

    pip install -r requirements.txt
    python check_infra.py

Connection settings can be overridden with DATABASE_URL, REDIS_URL and KAFKA_BOOTSTRAP.
Exits with status 1 if any check fails.
"""

import os
import sys
from collections.abc import Callable

import psycopg
import redis
from confluent_kafka.admin import AdminClient

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://devsupport:devsupport@localhost:5432/devsupport"
)
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
KAFKA_BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "localhost:19092")

EXPECTED_TABLES = {"posts", "post_links", "chunks", "api_keys", "query_log", "feedback"}
EXPECTED_TOPICS = {
    "posts.raw",
    "chunks.to_embed",
    "chunks.embedded",
    "dlq.cleaner",
    "dlq.embedder",
    "dlq.indexer",
}
TIMEOUT_SECONDS = 5


def check_postgres() -> str:
    """Connect, then confirm the tables from infra/postgres/001_init.sql exist."""
    with psycopg.connect(DATABASE_URL, connect_timeout=TIMEOUT_SECONDS) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()
    missing = EXPECTED_TABLES - {row[0] for row in rows}
    if missing:
        raise RuntimeError(
            f"missing tables {sorted(missing)}. 001_init.sql only runs on an empty volume; "
            "run 'docker compose down -v' and 'docker compose up -d' to re-initialize"
        )
    return f"connected, all {len(EXPECTED_TABLES)} tables present"


def check_redis() -> str:
    """Connect and send PING."""
    client = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=TIMEOUT_SECONDS)
    if not client.ping():
        raise RuntimeError("PING did not return PONG")
    return "connected, PING ok"


def check_redpanda() -> str:
    """Connect to the broker and confirm the pipeline topics exist."""
    admin = AdminClient(
        {
            "bootstrap.servers": KAFKA_BOOTSTRAP,
            "socket.timeout.ms": TIMEOUT_SECONDS * 1000,
            "log_level": 0,  # silence repeated librdkafka reconnect logs; errors are raised below
        }
    )
    metadata = admin.list_topics(timeout=TIMEOUT_SECONDS)
    missing = EXPECTED_TOPICS - set(metadata.topics)
    if missing:
        raise RuntimeError(
            f"missing topics {sorted(missing)}. Check 'docker compose logs redpanda-init'"
        )
    return f"connected, all {len(EXPECTED_TOPICS)} topics present"


def main() -> int:
    """Run every check, print one line per service, and return a process exit code."""
    checks: list[tuple[str, Callable[[], str]]] = [
        ("postgres", check_postgres),
        ("redis", check_redis),
        ("redpanda", check_redpanda),
    ]
    failures = 0
    for name, check in checks:
        try:
            print(f"[ ok ] {name}: {check()}")
        except Exception as exc:
            failures += 1
            print(f"[FAIL] {name}: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
