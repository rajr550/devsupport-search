"""Unit and Postgres integration tests for the cleaner and chunker worker."""

import json
import os
import unittest
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from devsupport_workers.chunking import get_tokenizer
from devsupport_workers.cleaner_worker import (
    apply_event,
    process_message_batch,
    process_raw_message,
)
from devsupport_workers.events import EventEnvelope

REPO_ROOT = Path(__file__).parents[3]
MIGRATIONS = sorted((REPO_ROOT / "infra" / "postgres").glob("*.sql"))
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"
)


class FakeDlqProducer:
    """In-memory stub for confluent_kafka.Producer."""

    def __init__(self) -> None:
        self.messages: list[tuple[str, bytes | None, bytes]] = []
        self.flushed = False

    def produce(self, topic: str, key: bytes | None, value: bytes) -> None:
        self.messages.append((topic, key, value))

    def flush(self, timeout: float) -> int:
        self.flushed = True
        return 0


class RetryAndDlqTests(unittest.TestCase):
    """Verify retries with backoff/jitter and DLQ publishing without Postgres."""

    def test_invalid_message_retries_three_times_then_goes_to_dlq(self) -> None:
        dlq = FakeDlqProducer()
        sleeps: list[float] = []
        conn: Any = object()

        ok = process_raw_message(
            conn,
            b"{not valid json",
            raw_key=b"devops:999",
            topic="posts.raw",
            partition=0,
            offset=42,
            dlq_producer=dlq,
            max_attempts=3,
            base_delay=0.1,
            sleep=sleeps.append,
            jitter=lambda _a, _b: 0.01,
        )
        self.assertFalse(ok)
        self.assertEqual(len(sleeps), 2)
        self.assertAlmostEqual(sleeps[0], 0.11)
        self.assertAlmostEqual(sleeps[1], 0.21)
        self.assertTrue(dlq.flushed)
        self.assertEqual(len(dlq.messages), 1)
        topic, key, payload_bytes = dlq.messages[0]
        self.assertEqual(topic, "dlq.cleaner")
        self.assertEqual(key, b"devops:999")
        record = json.loads(payload_bytes)
        self.assertEqual(record["original_value"], "{not valid json")
        self.assertEqual(record["offset"], 42)
        self.assertIn("error", record)


def _make_event(
    *,
    event_type: str,
    post_id: int = 10,
    version: int = 1,
    body_html: str = "<p>Use <code>docker compose up</code>.</p>",
    title: str | None = "How to start compose?",
) -> EventEnvelope:
    now = datetime(2024, 1, 1, 12, 0, version, tzinfo=UTC)
    payload = None
    if event_type != "post.deleted":
        payload = {
            "post_type": 1,
            "parent_id": None,
            "accepted_answer_id": None,
            "title": title,
            "body_html": body_html,
            "tags": ["docker"],
            "score": 5,
            "created_at": "2024-01-01T12:00:00+00:00",
            "edited_at": now.isoformat() if event_type == "post.edited" else None,
            "content_license": "CC BY-SA 4.0",
            "owner_user_id": 7,
            "owner_display_name": "Dev User",
        }
    return EventEnvelope(
        event_id=uuid.uuid4(),
        type=event_type,  # type: ignore[arg-type]
        site="devops",
        post_id=post_id,
        version=version,
        event_time=now,
        synthetic=event_type == "post.deleted",
        payload=payload,
    )


class _FakeKafkaMessage:
    def __init__(self, payload: bytes | None, *, key: bytes, offset: int) -> None:
        self._payload = payload
        self._key = key
        self._offset = offset

    def value(self) -> bytes | None:
        return self._payload

    def key(self) -> bytes:
        return self._key

    def topic(self) -> str:
        return "posts.raw"

    def partition(self) -> int:
        return 0

    def offset(self) -> int:
        return self._offset


class CleanerWorkerPostgresTests(unittest.TestCase):
    """Verify idempotent created/edited/deleted transitions against Postgres."""

    conn: psycopg.Connection
    schema: str

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.conn = psycopg.connect(DATABASE_URL, connect_timeout=2, autocommit=True)
        except psycopg.OperationalError as exc:
            raise unittest.SkipTest(f"Postgres not reachable: {exc}") from exc
        cls.tokenizer = get_tokenizer()
        cls.schema = f"test_{uuid.uuid4().hex[:12]}"
        cls.conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(cls.schema)))
        for migration in MIGRATIONS:
            cls.conn.execute(migration.read_text())

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))
        cls.conn.close()

    def setUp(self) -> None:
        self.conn.execute("TRUNCATE chunks, posts RESTART IDENTITY CASCADE")

    def test_created_edited_deleted_lifecycle_and_idempotency(self) -> None:
        created = _make_event(
            event_type="post.created",
            version=1,
            body_html="<p>Mail me at secret@example.com or check 10.0.0.1.</p>",
        )
        edited = _make_event(
            event_type="post.edited",
            version=2,
            body_html="<p>Updated: check 10.0.0.1 only.</p>",
        )
        deleted = _make_event(event_type="post.deleted", version=3)

        self.assertTrue(apply_event(self.conn, created, tokenizer=self.tokenizer))
        v1_chunks = self.conn.execute(
            "SELECT chunk_id, text, status FROM chunks ORDER BY chunk_idx"
        ).fetchall()
        self.assertEqual(len(v1_chunks), 1)
        self.assertEqual(v1_chunks[0][0], "devops:10:1:0")
        self.assertNotIn("secret@example.com", v1_chunks[0][1])
        self.assertIn("10.0.0.1", v1_chunks[0][1])
        self.assertEqual(v1_chunks[0][2], "pending")

        # Duplicate v1 event does nothing.
        self.assertFalse(apply_event(self.conn, created, tokenizer=self.tokenizer))

        # Edit v2 tombstones v1 chunks and creates v2 chunks.
        self.assertTrue(apply_event(self.conn, edited, tokenizer=self.tokenizer))
        statuses = dict(
            self.conn.execute("SELECT chunk_id, status FROM chunks ORDER BY chunk_id").fetchall()
        )
        self.assertEqual(statuses, {"devops:10:1:0": "tombstoned", "devops:10:2:0": "pending"})

        # Older version after newer does nothing.
        self.assertFalse(apply_event(self.conn, created, tokenizer=self.tokenizer))

        # Delete v3 sets deleted_at and tombstones all chunks.
        self.assertTrue(apply_event(self.conn, deleted, tokenizer=self.tokenizer))
        row = self.conn.execute(
            "SELECT version, deleted_at FROM posts WHERE site = 'devops' AND post_id = 10"
        ).fetchone()
        assert row is not None
        self.assertEqual(row[0], 3)
        self.assertIsNotNone(row[1])
        all_statuses = {r[0] for r in self.conn.execute("SELECT status FROM chunks").fetchall()}
        self.assertEqual(all_statuses, {"tombstoned"})

        # Replaying deleted or older created/edited does nothing.
        self.assertFalse(apply_event(self.conn, deleted, tokenizer=self.tokenizer))
        self.assertFalse(apply_event(self.conn, edited, tokenizer=self.tokenizer))
        self.assertFalse(apply_event(self.conn, created, tokenizer=self.tokenizer))

    def test_process_message_batch_happy_path_and_partial_failure_fallback(self) -> None:
        ev1 = _make_event(event_type="post.created", post_id=101, version=1)
        ev2 = _make_event(event_type="post.created", post_id=102, version=1)
        dlq = FakeDlqProducer()

        ok_count, dlq_count = process_message_batch(
            self.conn,
            [
                _FakeKafkaMessage(
                    ev1.model_dump_json().encode("utf-8"), key=b"devops:101", offset=1
                ),
                _FakeKafkaMessage(
                    ev2.model_dump_json().encode("utf-8"), key=b"devops:102", offset=2
                ),
            ],
            dlq_producer=dlq,
            tokenizer=self.tokenizer,
        )
        self.assertEqual((ok_count, dlq_count), (2, 0))
        self.assertEqual(dlq.messages, [])
        ids = [
            r[0] for r in self.conn.execute("SELECT post_id FROM posts ORDER BY post_id").fetchall()
        ]
        self.assertEqual(ids, [101, 102])

        # Mixed batch: valid post before bad JSON rolls back batch and retries each item.
        ev3 = _make_event(event_type="post.created", post_id=103, version=1)
        ok_count, dlq_count = process_message_batch(
            self.conn,
            [
                _FakeKafkaMessage(
                    ev3.model_dump_json().encode("utf-8"), key=b"devops:103", offset=3
                ),
                _FakeKafkaMessage(b"{bad json", key=b"devops:999", offset=4),
            ],
            dlq_producer=dlq,
            tokenizer=self.tokenizer,
        )
        self.assertEqual((ok_count, dlq_count), (1, 1))
        self.assertEqual(len(dlq.messages), 1)
        self.assertEqual(dlq.messages[0][1], b"devops:999")
        ids_after = [
            r[0] for r in self.conn.execute("SELECT post_id FROM posts ORDER BY post_id").fetchall()
        ]
        self.assertEqual(ids_after, [101, 102, 103])


if __name__ == "__main__":
    unittest.main()
