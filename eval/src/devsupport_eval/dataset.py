"""Build deterministic time-split duplicate-question evaluation sets from Postgres.

Produces ``queries.jsonl``, ``qrels.jsonl``, and ``meta.json`` under ``eval/data/<site>/``.
Cutoff T is chosen so ~10% of questions fall at or after T. Only post-T questions whose
duplicate targets were created before T and have active indexable chunks are kept.
"""

import argparse
import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from devsupport_workers.cleaning import html_to_text, scrub_pii

DEFAULT_DATABASE_URL = "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"


def assign_split(post_id: int) -> str:
    """Deterministically assign a query post_id 50/50 to ``dev`` or ``test``."""
    digest = hashlib.sha256(str(post_id).encode()).digest()
    return "dev" if digest[0] % 2 == 0 else "test"


def compute_time_cutoff(
    conn: psycopg.Connection, site: str, *, holdout_fraction: float = 0.10
) -> datetime:
    """Return timestamp T after which roughly ``holdout_fraction`` of questions were created."""
    if not 0.0 < holdout_fraction < 1.0:
        raise ValueError("holdout_fraction must be between 0 and 1")
    row = conn.execute(
        "SELECT count(*) FROM posts WHERE site = %s AND post_type = 1 AND deleted_at IS NULL",
        (site,),
    ).fetchone()
    total = int(row[0]) if row is not None else 0
    if total == 0:
        raise ValueError(f"no active questions found for site={site!r}")

    offset = min(total - 1, max(0, int(total * (1.0 - holdout_fraction))))
    cutoff_row = conn.execute(
        """
        SELECT created_at
        FROM posts
        WHERE site = %s AND post_type = 1 AND deleted_at IS NULL
        ORDER BY created_at ASC, post_id ASC
        OFFSET %s LIMIT 1
        """,
        (site, offset),
    ).fetchone()
    assert cutoff_row is not None
    cutoff: datetime = cutoff_row[0]
    return cutoff.astimezone(UTC) if cutoff.tzinfo else cutoff.replace(tzinfo=UTC)


def build_eval_dataset(
    conn: psycopg.Connection,
    site: str,
    out_dir: str | Path,
    *,
    cutoff: datetime | None = None,
    holdout_fraction: float = 0.10,
) -> dict[str, Any]:
    """Generate ``queries.jsonl``, ``qrels.jsonl``, and ``meta.json`` for ``site``."""
    resolved_cutoff = (
        cutoff
        if cutoff is not None
        else compute_time_cutoff(conn, site, holdout_fraction=holdout_fraction)
    )
    resolved_cutoff = (
        resolved_cutoff.astimezone(UTC)
        if resolved_cutoff.tzinfo
        else resolved_cutoff.replace(tzinfo=UTC)
    )

    counts_row = conn.execute(
        """
        SELECT
            count(*) FILTER (WHERE post_type = 1 AND deleted_at IS NULL) AS total_q,
            count(*) FILTER (
                WHERE post_type = 1 AND deleted_at IS NULL AND created_at < %s
            ) AS pre_q,
            count(*) FILTER (
                WHERE post_type = 1 AND deleted_at IS NULL AND created_at >= %s
            ) AS post_q
        FROM posts
        WHERE site = %s
        """,
        (resolved_cutoff, resolved_cutoff, site),
    ).fetchone()
    assert counts_row is not None
    total_q, pre_q, post_q = (int(counts_row[0]), int(counts_row[1]), int(counts_row[2]))

    dir_row = conn.execute(
        """
        SELECT
            count(*) AS total_dup_links,
            count(*) FILTER (WHERE t.created_at < q.created_at) AS targets_older,
            count(*) FILTER (WHERE t.created_at >= q.created_at) AS targets_newer_or_equal
        FROM post_links pl
        JOIN posts q ON q.site = pl.site AND q.post_id = pl.post_id
        JOIN posts t ON t.site = pl.site AND t.post_id = pl.related_post_id
        WHERE pl.site = %s
          AND pl.link_type = 3
          AND q.post_type = 1 AND q.deleted_at IS NULL
          AND t.post_type = 1 AND t.deleted_at IS NULL
        """,
        (site,),
    ).fetchone()
    assert dir_row is not None
    total_dup, targets_older, targets_newer = (int(dir_row[0]), int(dir_row[1]), int(dir_row[2]))

    rows = conn.execute(
        """
        SELECT
            q.post_id,
            q.created_at,
            q.title,
            q.body_html,
            q.tags,
            t.post_id AS target_post_id
        FROM post_links pl
        JOIN posts q ON q.site = pl.site AND q.post_id = pl.post_id
        JOIN posts t ON t.site = pl.site AND t.post_id = pl.related_post_id
        WHERE pl.site = %s
          AND pl.link_type = 3
          AND q.post_type = 1
          AND q.deleted_at IS NULL
          AND q.created_at >= %s
          AND t.post_type = 1
          AND t.deleted_at IS NULL
          AND t.created_at < %s
          AND (
              EXISTS (
                  SELECT 1
                  FROM chunks c
                  WHERE c.site = t.site
                    AND c.post_id = t.post_id
                    AND c.status != 'tombstoned'
              )
              OR EXISTS (
                  SELECT 1
                  FROM posts a
                  JOIN chunks c ON c.site = a.site AND c.post_id = a.post_id
                  WHERE a.site = t.site
                    AND a.parent_id = t.post_id
                    AND a.deleted_at IS NULL
                    AND c.status != 'tombstoned'
              )
          )
        ORDER BY q.created_at ASC, q.post_id ASC, t.post_id ASC
        """,
        (site, resolved_cutoff, resolved_cutoff),
    ).fetchall()

    queries_by_id: dict[int, dict[str, Any]] = {}
    targets_by_id: dict[int, list[str]] = defaultdict(list)

    for post_id, created_at, title, body_html, tags, target_id in rows:
        pid = int(post_id)
        target_str = str(int(target_id))
        if target_str not in targets_by_id[pid]:
            targets_by_id[pid].append(target_str)
        if pid in queries_by_id:
            continue

        clean_title, _ = scrub_pii(str(title or "").strip())
        clean_body, _ = scrub_pii(html_to_text(str(body_html or "")))
        query_b = f"{clean_title}\n\n{clean_body}".strip() if clean_title else clean_body
        split = assign_split(pid)
        utc_created = (
            created_at.astimezone(UTC) if created_at.tzinfo else created_at.replace(tzinfo=UTC)
        )
        queries_by_id[pid] = {
            "query_id": str(pid),
            "site": site,
            "post_id": pid,
            "split": split,
            "created_at": utc_created.isoformat(),
            "title": clean_title,
            "body": clean_body,
            "tags": list(tags or []),
            "query_a": clean_title,
            "query_b": query_b,
        }

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    queries_path = target_dir / "queries.jsonl"
    qrels_path = target_dir / "qrels.jsonl"
    meta_path = target_dir / "meta.json"

    dev_count = 0
    test_count = 0
    with (
        queries_path.open("w", encoding="utf-8", newline="\n") as qf,
        qrels_path.open("w", encoding="utf-8", newline="\n") as rf,
    ):
        for pid, qobj in queries_by_id.items():
            if qobj["split"] == "dev":
                dev_count += 1
            else:
                test_count += 1
            qf.write(json.dumps(qobj, ensure_ascii=False) + "\n")
            qrel_obj = {
                "query_id": qobj["query_id"],
                "split": qobj["split"],
                "relevant_ids": targets_by_id[pid],
            }
            rf.write(json.dumps(qrel_obj, ensure_ascii=False) + "\n")

    meta = {
        "site": site,
        "cutoff": resolved_cutoff.isoformat(),
        "total_questions": total_q,
        "pre_cutoff_questions": pre_q,
        "post_cutoff_questions": post_q,
        "duplicate_links_total": total_dup,
        "targets_older_than_source": targets_older,
        "targets_newer_or_equal": targets_newer,
        "queries_total": len(queries_by_id),
        "dev_queries": dev_count,
        "test_queries": test_count,
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint to generate time-split evaluation files from Postgres."""
    parser = argparse.ArgumentParser(description="Build duplicate-question eval set from Postgres.")
    parser.add_argument("--site", required=True)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--holdout-fraction", type=float, default=0.10)
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))
    args = parser.parse_args(argv)

    out_dir = args.out_dir or str(Path(__file__).resolve().parents[2] / "data" / args.site)
    with psycopg.connect(args.dsn, connect_timeout=5) as conn:
        meta = build_eval_dataset(conn, args.site, out_dir, holdout_fraction=args.holdout_fraction)
    print(json.dumps(meta, indent=2))
    return 0
