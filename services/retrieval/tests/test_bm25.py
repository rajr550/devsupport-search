"""Unit and Postgres integration tests for Tantivy BM25 indexing and search."""

import gc
import os
import tempfile
import unittest
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql

from devsupport_retrieval.bm25 import (
    IndexRecord,
    build_index_from_postgres,
    build_index_from_records,
    collapse_to_questions,
    escape_query,
    open_index,
    search_chunks,
    search_questions,
)

REPO_ROOT = Path(__file__).parents[3]
MIGRATIONS = sorted((REPO_ROOT / "infra" / "postgres").glob("*.sql"))
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"
)


def _ts(year: int) -> datetime:
    return datetime(year, 1, 1, tzinfo=UTC)


class Bm25Tests(unittest.TestCase):
    """Verify Tantivy BM25 schema, ranking, special chars, and collapsing."""

    def test_ranking_title_boost_and_disk_reload(self) -> None:
        records = [
            IndexRecord(
                label=1,
                site="unix",
                post_id=10,
                post_type=1,
                title="Permissions for systemd unit",
                body="How to configure systemd service permissions safely.",
                tags="systemd permissions",
                created_at=_ts(2020),
            ),
            IndexRecord(
                label=2,
                site="unix",
                post_id=20,
                post_type=1,
                title="Mount cache volume in Docker",
                body="Note: systemd does not manage Docker bind mounts automatically.",
                tags="docker mount",
                created_at=_ts(2020),
            ),
            IndexRecord(
                label=3,
                site="unix",
                post_id=21,
                post_type=2,
                title="",
                body="Use systemd journalctl --follow to inspect logs.",
                tags="",
                created_at=_ts(2021),
            ),
        ]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            idx_dir = Path(tmp) / "unix"
            index, count = build_index_from_records(records, idx_dir)
            self.assertEqual(count, 3)

            reopened = open_index(idx_dir)
            hits = search_chunks(reopened, "systemd permissions", limit=10)
            self.assertGreaterEqual(len(hits), 2)
            self.assertEqual(hits[0][0], 1)

            before_2021 = search_chunks(reopened, "systemd", created_before=_ts(2021))
            self.assertNotIn(3, [label for label, _ in before_2021])
            del index, reopened
            gc.collect()

    def test_special_characters_never_raise_and_preserve_tokens(self) -> None:
        records = [
            IndexRecord(
                label=100,
                site="unix",
                post_id=50,
                post_type=1,
                title="Compile c++ with --mount=type=cache",
                body="Saw [error] when curling http://localhost:8080 or foo:bar",
                tags="c++ docker",
                created_at=_ts(2022),
            )
        ]
        index, _ = build_index_from_records(records, None)
        for query in [
            "c++",
            "--mount=type=cache",
            "[error]",
            "http://localhost:8080",
            "foo:bar",
            'compile "c++ (cache',
            "NOT cache OR error",
        ]:
            hits = search_chunks(index, query, limit=5)
            self.assertEqual(hits[0][0], 100, f"failed on query: {query!r}")
        self.assertEqual(search_chunks(index, "   +-:[]   ", limit=5), [])
        self.assertEqual(escape_query(""), "")

    def test_collapses_answer_chunks_to_best_question_score(self) -> None:
        records = [
            IndexRecord(
                label=10,
                site="unix",
                post_id=100,
                post_type=1,
                title="Find large files on Linux",
                body="How do I inspect disk usage?",
                tags="find",
                created_at=_ts(2020),
            ),
            IndexRecord(
                label=11,
                site="unix",
                post_id=101,
                post_type=2,
                title="",
                body="Run ncdu and du -sh * to inspect large directories quickly.",
                tags="",
                created_at=_ts(2020),
            ),
            IndexRecord(
                label=12,
                site="unix",
                post_id=102,
                post_type=2,
                title="",
                body="Check df -h too.",
                tags="",
                created_at=_ts(2020),
            ),
            IndexRecord(
                label=20,
                site="unix",
                post_id=200,
                post_type=1,
                title="Inspect permissions",
                body="Use ls -l to inspect permissions.",
                tags="ls",
                created_at=_ts(2020),
            ),
        ]
        index, _ = build_index_from_records(records, None)
        chunk_hits = search_chunks(index, "ncdu du directories", limit=10)
        label_to_q = {10: 100, 11: 100, 12: 100, 20: 200}
        q_hits = collapse_to_questions(chunk_hits, label_to_q, limit=10)

        self.assertEqual(q_hits[0][0], 100)
        self.assertEqual([qid for qid, _ in q_hits], [100])
        best_q100 = max(score for label, score in chunk_hits if label in {10, 11, 12})
        self.assertAlmostEqual(q_hits[0][1], best_q100)


class Bm25PostgresTests(unittest.TestCase):
    """Verify server-side cursor index building, cutoff filtering, and question lookup."""

    conn: psycopg.Connection
    schema: str

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.conn = psycopg.connect(DATABASE_URL, connect_timeout=2, autocommit=True)
        except psycopg.OperationalError as exc:
            raise unittest.SkipTest(f"Postgres not reachable: {exc}") from exc
        cls.schema = f"test_bm25_{uuid.uuid4().hex[:10]}"
        cls.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(cls.schema)))
        for migration in MIGRATIONS:
            cls.conn.execute(migration.read_text())

        cls.conn.execute(
            """
            INSERT INTO posts (
                site, post_id, post_type, parent_id, title, body_html, tags, created_at
            ) VALUES
            ('unix', 1, 1, NULL, 'Find files with grep', '<p>Use grep</p>',
             ARRAY['grep'], '2020-01-01T00:00:00Z'),
            ('unix', 2, 2, 1, NULL, '<p>Try ripgrep rg</p>',
             ARRAY[]::text[], '2020-01-02T00:00:00Z'),
            ('unix', 3, 1, NULL, 'Post after cutoff', '<p>ripgrep newer</p>',
             ARRAY['grep'], '2023-06-01T00:00:00Z'),
            ('unix', 4, 1, NULL, 'Deleted post', '<p>ripgrep deleted</p>',
             ARRAY['grep'], '2020-01-03T00:00:00Z'),
            ('unix', 5, 2, 4, NULL, '<p>ripgrep hidden answer</p>',
             ARRAY['grep'], '2020-01-03T00:00:00Z')
            """
        )
        cls.conn.execute(
            "UPDATE posts SET deleted_at = '2020-02-01T00:00:00Z' "
            "WHERE site = 'unix' AND post_id = 4"
        )
        cls.conn.execute(
            """
            INSERT INTO chunks (
                chunk_id, site, post_id, version, chunk_idx, text, content_hash,
                token_count, embed_model, index_version, status
            ) VALUES
            ('unix:1:1:0', 'unix', 1, 1, 0, 'Find files with grep Use grep',
             E'\\\\x01', 6, 'bge', 1, 'pending'),
            ('unix:2:1:0', 'unix', 2, 1, 0, 'Try ripgrep rg for speed',
             E'\\\\x02', 5, 'bge', 1, 'pending'),
            ('unix:2:0:0', 'unix', 2, 0, 0, 'Old tombstoned ripgrep text',
             E'\\\\x03', 5, 'bge', 1, 'tombstoned'),
            ('unix:3:1:0', 'unix', 3, 1, 0, 'Post after cutoff ripgrep newer',
             E'\\\\x04', 6, 'bge', 1, 'pending'),
            ('unix:4:1:0', 'unix', 4, 1, 0, 'Deleted post ripgrep deleted',
             E'\\\\x05', 5, 'bge', 1, 'pending'),
            ('unix:5:1:0', 'unix', 5, 1, 0, 'Answer to hidden question',
             E'\\\\x06', 5, 'bge', 1, 'pending')
            """
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))
        cls.conn.close()

    def test_builds_cutoff_index_and_collapses_answer_to_question(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            idx_dir = Path(tmp) / "unix"
            index, count = build_index_from_postgres(
                self.conn, idx_dir, site="unix", cutoff=_ts(2023)
            )
            self.assertEqual(count, 2)
            hits = search_questions(index, self.conn, "ripgrep", limit=5)
            self.assertEqual([qid for qid, _ in hits], [1])
            del index
            gc.collect()


if __name__ == "__main__":
    unittest.main()
