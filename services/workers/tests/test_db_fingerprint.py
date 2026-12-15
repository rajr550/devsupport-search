"""Tests for deterministic database fingerprinting."""

import os
import sys
import unittest
import uuid
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql

REPO_ROOT = Path(__file__).parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from db_fingerprint import compute_all_fingerprints  # noqa: E402

from devsupport_workers.chunking import get_tokenizer  # noqa: E402
from devsupport_workers.cleaner_worker import apply_event  # noqa: E402
from devsupport_workers.events import EventEnvelope  # noqa: E402

MIGRATIONS = sorted((REPO_ROOT / "infra" / "postgres").glob("*.sql"))
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"
)


class DbFingerprintTests(unittest.TestCase):
    """Verify fingerprints exclude serial sequences and match across independent runs."""

    conn: psycopg.Connection
    schemas: list[str]

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.conn = psycopg.connect(DATABASE_URL, connect_timeout=2, autocommit=True)
        except psycopg.OperationalError as exc:
            raise unittest.SkipTest(f"Postgres not reachable: {exc}") from exc
        cls.tokenizer = get_tokenizer()
        cls.schemas = []

    @classmethod
    def tearDownClass(cls) -> None:
        for schema in cls.schemas:
            cls.conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
            )
        cls.conn.close()

    def _new_schema(self) -> str:
        name = f"test_fp_{uuid.uuid4().hex[:10]}"
        self.schemas.append(name)
        self.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        self.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(name)))
        for migration in MIGRATIONS:
            self.conn.execute(migration.read_text())
        return name

    def test_same_events_with_different_serial_sequences_give_equal_fingerprints(self) -> None:
        e1 = EventEnvelope(
            event_id=uuid.uuid4(),
            type="post.created",
            site="devops",
            post_id=1,
            version=1,
            event_time=datetime(2024, 1, 1, tzinfo=UTC),
            payload={
                "post_type": 1,
                "parent_id": None,
                "accepted_answer_id": None,
                "title": "Test question",
                "body_html": "<p>Hello world</p>",
                "tags": ["docker"],
                "score": 1,
                "created_at": "2024-01-01T00:00:00+00:00",
                "edited_at": None,
                "content_license": "CC BY-SA 4.0",
                "owner_user_id": 1,
                "owner_display_name": "Alice",
            },
        )
        e2 = EventEnvelope(
            event_id=uuid.uuid4(),
            type="post.created",
            site="devops",
            post_id=2,
            version=1,
            event_time=datetime(2024, 1, 2, tzinfo=UTC),
            payload={
                "post_type": 2,
                "parent_id": 1,
                "accepted_answer_id": None,
                "title": None,
                "body_html": "<p>Answer body</p>",
                "tags": [],
                "score": 2,
                "created_at": "2024-01-02T00:00:00+00:00",
                "edited_at": None,
                "content_license": "CC BY-SA 4.0",
                "owner_user_id": 2,
                "owner_display_name": "Bob",
            },
        )

        self._new_schema()
        apply_event(self.conn, e1, tokenizer=self.tokenizer)
        apply_event(self.conn, e2, tokenizer=self.tokenizer)
        fp1 = compute_all_fingerprints(self.conn)

        self._new_schema()
        # Bump sequence in second schema before inserting so chunks.label differs.
        self.conn.execute("SELECT setval(pg_get_serial_sequence('chunks', 'label'), 500)")
        apply_event(self.conn, e2, tokenizer=self.tokenizer)
        apply_event(self.conn, e1, tokenizer=self.tokenizer)
        fp2 = compute_all_fingerprints(self.conn)

        self.assertEqual(fp1, fp2)


if __name__ == "__main__":
    unittest.main()
