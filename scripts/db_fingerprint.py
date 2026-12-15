"""Compute deterministic per-table MD5 fingerprints of Postgres state.

Serial primary keys (``chunks.label``, ``feedback.id``) and ``now()``-defaulted timestamp
columns (``api_keys.created_at``, ``query_log.ts``, ``feedback.ts``) are excluded so
independent runs that process the same events in different orders or at different times
produce identical fingerprints.

    python scripts/db_fingerprint.py --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport
"""

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import psycopg

DEFAULT_DATABASE_URL = "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"


@dataclass(frozen=True)
class TableSpec:
    """Deterministic query specification for one table."""

    name: str
    columns: tuple[str, ...]
    order_by: tuple[str, ...]


TABLE_SPECS: tuple[TableSpec, ...] = (
    TableSpec(
        name="posts",
        columns=(
            "site",
            "post_id",
            "post_type",
            "parent_id",
            "accepted_answer_id",
            "title",
            "body_html",
            "tags",
            "score",
            "created_at",
            "edited_at",
            "version",
            "deleted_at",
            "content_license",
            "owner_user_id",
            "owner_display_name",
        ),
        order_by=("site", "post_id"),
    ),
    TableSpec(
        name="post_links",
        columns=("site", "post_id", "related_post_id", "link_type"),
        order_by=("site", "post_id", "related_post_id", "link_type"),
    ),
    TableSpec(
        name="chunks",
        columns=(
            "chunk_id",
            "site",
            "post_id",
            "version",
            "chunk_idx",
            "text",
            "content_hash",
            "dup_cluster_id",
            "token_count",
            "embed_model",
            "index_version",
            "status",
        ),
        order_by=("chunk_id",),
    ),
    TableSpec(
        name="api_keys",
        columns=("key_id", "key_hash", "name", "rate_limit_per_min", "revoked_at"),
        order_by=("key_id",),
    ),
    TableSpec(
        name="query_log",
        columns=(
            "query_id",
            "api_key_id",
            "endpoint",
            "query_text",
            "latency_ms",
            "stage_timings",
            "result_labels",
            "cache_hit",
            "degraded",
            "index_version",
        ),
        order_by=("query_id",),
    ),
    TableSpec(
        name="feedback",
        columns=("query_id", "rating", "site", "post_id", "comment"),
        order_by=("query_id", "rating", "site", "post_id", "comment"),
    ),
)


def _normalize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, list):
        return [_normalize_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _normalize_value(v) for k, v in sorted(value.items())}
    return value


def compute_table_fingerprint(conn: psycopg.Connection, spec: TableSpec) -> tuple[int, str]:
    """Return ``(row_count, md5_hex)`` for one table in canonical sort order."""
    cols = ", ".join(spec.columns)
    order = ", ".join(spec.order_by)
    query = f"SELECT {cols} FROM {spec.name} ORDER BY {order}"

    hasher = hashlib.md5()
    count = 0
    with conn.cursor() as cur:
        cur.execute(query)
        while batch := cur.fetchmany(2000):
            for row in batch:
                count += 1
                normalized = [_normalize_value(val) for val in row]
                line = json.dumps(normalized, separators=(",", ":"), ensure_ascii=True) + "\n"
                hasher.update(line.encode())
    return count, hasher.hexdigest()


def compute_all_fingerprints(conn: psycopg.Connection) -> dict[str, tuple[int, str]]:
    """Compute per-table fingerprints across all tracked tables."""
    results: dict[str, tuple[int, str]] = {}
    overall = hashlib.md5()
    for spec in TABLE_SPECS:
        count, digest = compute_table_fingerprint(conn, spec)
        results[spec.name] = (count, digest)
        overall.update(f"{spec.name}:{count}:{digest}\n".encode())
    results["overall"] = (sum(c for c, _ in results.values()), overall.hexdigest())
    return results


def main(argv: list[str] | None = None) -> int:
    """Print deterministic table fingerprints and overall database fingerprint."""
    parser = argparse.ArgumentParser(description="Compute MD5 fingerprints for Postgres tables.")
    parser.add_argument(
        "--dsn",
        default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
        help="Postgres connection string",
    )
    args = parser.parse_args(argv)

    with psycopg.connect(args.dsn, connect_timeout=5) as conn:
        fingerprints = compute_all_fingerprints(conn)

    for name, (count, digest) in fingerprints.items():
        print(f"{name:<12} rows={count:<7} md5={digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
