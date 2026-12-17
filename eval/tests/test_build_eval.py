"""Tests for time-split and dev/test eval set builder (no leakage verification)."""

import gc
import json
import os
import tempfile
import unittest
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql

from devsupport_eval.dataset import assign_split, build_eval_dataset
from devsupport_retrieval.bm25 import build_index_from_postgres, search_questions

REPO_ROOT = Path(__file__).parents[2]
MIGRATIONS = sorted((REPO_ROOT / "infra" / "postgres").glob("*.sql"))
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"
)


class BuildEvalTests(unittest.TestCase):
    """Verify time cutoff, target inclusion, and zero-leakage guarantees."""

    conn: psycopg.Connection
    schema: str

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.conn = psycopg.connect(DATABASE_URL, connect_timeout=2, autocommit=True)
        except psycopg.OperationalError as exc:
            raise unittest.SkipTest(f"Postgres not reachable: {exc}") from exc
        cls.schema = f"test_eval_{uuid.uuid4().hex[:10]}"
        cls.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(cls.schema)))
        for migration in MIGRATIONS:
            cls.conn.execute(migration.read_text())

        # 9 pre-cutoff questions (1..9), 2 post-cutoff questions (10, 11).
        for qid in range(1, 12):
            year = 2020 + (qid - 1) // 3
            month = ((qid - 1) % 3) + 1
            created = datetime(year, month, 1, tzinfo=UTC)
            cls.conn.execute(
                """
                INSERT INTO posts (
                    site, post_id, post_type, parent_id, title, body_html, tags, created_at
                ) VALUES (%s, %s, 1, NULL, %s, %s, ARRAY['bash'], %s)
                """,
                ("unix", qid, f"Question {qid} bash", f"<p>Body {qid}</p>", created),
            )
            cls.conn.execute(
                """
                INSERT INTO chunks (
                    chunk_id, site, post_id, version, chunk_idx, text, content_hash,
                    token_count, embed_model, index_version, status
                ) VALUES (%s, 'unix', %s, 1, 0, %s, %s, 5, 'bge', 1, 'pending')
                """,
                (f"unix:{qid}:1:0", qid, f"Question {qid} bash Body {qid}", bytes([qid])),
            )

        # Post 10 (post-T) duplicates post 1 (pre-T, valid).
        # Post 11 (post-T) duplicates post 10 (post-T, excluded because target >= T).
        # Post 2 (pre-T) duplicates post 1 (excluded because query < T).
        cls.conn.execute(
            """
            INSERT INTO post_links (site, post_id, related_post_id, link_type) VALUES
            ('unix', 10, 1, 3),
            ('unix', 11, 10, 3),
            ('unix', 2, 1, 3)
            """
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))
        cls.conn.close()

    def test_split_is_deterministic(self) -> None:
        self.assertEqual(assign_split(12345), assign_split(12345))
        self.assertIn(assign_split(12345), {"dev", "test"})

    def test_no_query_in_index_and_every_target_in_index(self) -> None:
        cutoff = datetime(2023, 1, 1, tzinfo=UTC)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            eval_dir = tmp_path / "eval"
            meta = build_eval_dataset(self.conn, "unix", eval_dir, cutoff=cutoff)
            self.assertEqual(meta["queries_total"], 1)

            queries = [
                json.loads(line)
                for line in (eval_dir / "queries.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            qrels = [
                json.loads(line)
                for line in (eval_dir / "qrels.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual([q["post_id"] for q in queries], [10])
            self.assertEqual(qrels[0]["relevant_ids"], ["1"])

            idx_dir = tmp_path / "tantivy"
            index, count = build_index_from_postgres(self.conn, idx_dir, site="unix", cutoff=cutoff)
            self.assertEqual(count, 9)

            # Query post 10 must NOT be present in index; target post 1 MUST be retrievable.
            hits = search_questions(index, self.conn, "Question 10 bash", limit=20)
            returned_ids = {qid for qid, _ in hits}
            self.assertNotIn(10, returned_ids)
            self.assertIn(1, returned_ids)
            del index
            gc.collect()


if __name__ == "__main__":
    unittest.main()
