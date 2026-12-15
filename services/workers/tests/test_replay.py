"""Tests for the replay producer (no broker needed)."""

import sqlite3
import unittest
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from devsupport_workers.events import EventEnvelope
from devsupport_workers.replay import (
    DeliveryError,
    KafkaSink,
    ListSink,
    NullSink,
    Pacer,
    ReplayOptions,
    iter_events,
    replay,
    stage_events,
)

POSTS = Path(__file__).parent / "fixtures" / "devops_posts_sample.xml"


def _events(**overrides: Any) -> list[EventEnvelope]:
    options = ReplayOptions(site="devops", **overrides)
    conn = sqlite3.connect(":memory:")
    try:
        stage_events(POSTS, options, conn)
        return list(iter_events(conn, options))
    finally:
        conn.close()


def _summary(events: list[EventEnvelope]) -> list[tuple[int, str]]:
    return [(event.post_id, event.type) for event in events]


class EventDerivationTests(unittest.TestCase):
    """How posts turn into events."""

    def test_events_are_ordered_by_time(self) -> None:
        self.assertEqual(
            _summary(_events()),
            [
                (1, "post.created"),
                (2, "post.created"),
                (1, "post.edited"),
                (3, "post.created"),
                (7, "post.created"),
                (8, "post.created"),
            ],
        )

    def test_versions_and_keys(self) -> None:
        events = _events()
        self.assertEqual([(e.post_id, e.version) for e in events][:3], [(1, 1), (2, 1), (1, 2)])
        self.assertEqual(events[0].partition_key, "devops:1")
        self.assertTrue(all(not event.synthetic for event in events))

    def test_no_edits_option(self) -> None:
        events = _events(include_edits=False)
        self.assertEqual(len(events), 5)
        self.assertTrue(all(event.type == "post.created" for event in events))

    def test_payload_carries_post_fields(self) -> None:
        created = _events()[0]
        assert created.payload is not None
        self.assertEqual(created.payload["title"], "How to cache Docker layers in CI?")
        self.assertEqual(created.payload["tags"], ["docker", "ci-cd"])
        self.assertEqual(created.payload["created_at"], "2017-03-01T10:15:30.123000+00:00")
        self.assertEqual(created.payload["content_license"], "CC BY-SA 3.0")
        self.assertIn("<pre><code>FROM python:3.11\n", created.payload["body_html"])

    def test_edit_event_carries_the_final_text(self) -> None:
        events = _events()
        self.assertEqual(events[2].type, "post.edited")
        self.assertEqual(events[2].payload, events[0].payload)
        self.assertEqual(events[2].event_time, datetime(2017, 3, 2, 8, 0, 0, 500000, tzinfo=UTC))

    def test_malformed_rows_are_counted_not_replayed(self) -> None:
        conn = sqlite3.connect(":memory:")
        stats = stage_events(POSTS, ReplayOptions(site="devops"), conn)
        conn.close()
        self.assertEqual((stats.parsed, stats.malformed), (5, 2))


class WindowTests(unittest.TestCase):
    """Time window and limit."""

    def test_start_is_inclusive(self) -> None:
        events = _events(start=datetime(2018, 5, 10, tzinfo=UTC))
        self.assertEqual([e.post_id for e in events], [3, 7, 8])

    def test_end_is_exclusive(self) -> None:
        events = _events(end=datetime(2018, 5, 10, tzinfo=UTC))
        self.assertEqual(
            _summary(events), [(1, "post.created"), (2, "post.created"), (1, "post.edited")]
        )

    def test_limit(self) -> None:
        self.assertEqual(len(_events(limit=2)), 2)


class DeterminismTests(unittest.TestCase):
    """Event ids and synthetic deletes."""

    def test_event_ids_are_stable_unique_uuid5(self) -> None:
        first, second = _events(), _events()
        self.assertEqual([e.event_id for e in first], [e.event_id for e in second])
        self.assertEqual(len({e.event_id for e in first}), len(first))
        self.assertEqual(first[0].event_id.version, 5)
        self.assertIsInstance(first[0].event_id, uuid.UUID)

    def test_site_changes_the_ids(self) -> None:
        conn = sqlite3.connect(":memory:")
        options = ReplayOptions(site="unix")
        stage_events(POSTS, options, conn)
        other = list(iter_events(conn, options))
        conn.close()
        self.assertNotEqual(other[0].event_id, _events()[0].event_id)

    def test_all_posts_deleted_at_rate_one(self) -> None:
        events = _events(synthetic_delete_rate=1.0)
        deletes = [e for e in events if e.type == "post.deleted"]
        self.assertEqual(sorted(e.post_id for e in deletes), [1, 2, 3, 7, 8])
        self.assertTrue(all(e.synthetic and e.payload is None for e in deletes))
        versions = {e.post_id: e.version for e in deletes}
        self.assertEqual(versions[1], 3)  # created, edited, deleted
        self.assertEqual(versions[2], 2)  # created, deleted
        post_1_times = {e.type: e.event_time for e in events if e.post_id == 1}
        self.assertEqual(
            post_1_times["post.deleted"] - post_1_times["post.edited"], timedelta(days=7)
        )

    def test_deletes_never_precede_their_post(self) -> None:
        events = _events(synthetic_delete_rate=1.0)
        seen: set[int] = set()
        for event in events:
            if event.type == "post.deleted":
                self.assertIn(event.post_id, seen)
            seen.add(event.post_id)

    def test_no_deletes_at_rate_zero(self) -> None:
        self.assertFalse(any(e.type == "post.deleted" for e in _events()))

    def test_same_seed_picks_the_same_deletes(self) -> None:
        first = _summary(_events(synthetic_delete_rate=0.5, seed=7))
        second = _summary(_events(synthetic_delete_rate=0.5, seed=7))
        self.assertEqual(first, second)

    def test_option_validation(self) -> None:
        with self.assertRaises(ValueError):
            ReplayOptions(site="devops", synthetic_delete_rate=1.5)
        with self.assertRaises(ValueError):
            ReplayOptions(site="devops", start=datetime(2018, 1, 1))
        with self.assertRaises(ValueError):
            ReplayOptions(site="devops", limit=-1)


class ReplayTests(unittest.TestCase):
    """Sending events to a sink."""

    def test_messages_are_keyed_ordered_and_valid(self) -> None:
        events = _events()
        sink = ListSink()
        stats = replay(events, sink)
        self.assertTrue(sink.flushed)
        self.assertEqual(len(sink.messages), 6)
        self.assertEqual(sink.messages[0][0], b"devops:1")
        decoded = [EventEnvelope.model_validate_json(value) for _, value in sink.messages]
        self.assertEqual(decoded, events)
        self.assertEqual(stats.total, 6)
        self.assertEqual(stats.sent["post.created"], 5)
        self.assertEqual(stats.sent["post.edited"], 1)
        self.assertEqual(stats.first_event_time, events[0].event_time)
        self.assertEqual(stats.last_event_time, events[-1].event_time)

    def test_null_sink_accepts_everything(self) -> None:
        self.assertEqual(replay(_events(), NullSink()).total, 6)

    def test_pacer_is_used_between_events(self) -> None:
        sleeps: list[float] = []
        pacer = Pacer(speed=3600, max_gap=5.0, sleep=sleeps.append)
        replay(_events(), ListSink(), pacer)
        self.assertEqual(len(sleeps), 5)
        self.assertAlmostEqual(sleeps[0], 1.0 * (1 * 3600 + 44 * 60 + 29.877) / 3600, places=3)
        self.assertTrue(all(0 < delay <= 5.0 for delay in sleeps))


class PacerTests(unittest.TestCase):
    """Scaling event-time gaps to waiting time."""

    def setUp(self) -> None:
        self.sleeps: list[float] = []
        self.t0 = datetime(2020, 1, 1, tzinfo=UTC)

    def test_speed_zero_never_sleeps(self) -> None:
        pacer = Pacer(0, sleep=self.sleeps.append)
        pacer.wait_for(self.t0)
        pacer.wait_for(self.t0 + timedelta(days=1))
        self.assertEqual(self.sleeps, [])

    def test_first_event_does_not_wait_and_gaps_are_scaled(self) -> None:
        pacer = Pacer(1000, max_gap=100, sleep=self.sleeps.append)
        self.assertEqual(pacer.wait_for(self.t0), 0.0)
        self.assertAlmostEqual(pacer.wait_for(self.t0 + timedelta(seconds=2000)), 2.0)
        self.assertAlmostEqual(pacer.wait_for(self.t0 + timedelta(seconds=5000)), 3.0)
        self.assertEqual(len(self.sleeps), 2)

    def test_long_gaps_are_capped(self) -> None:
        pacer = Pacer(1, max_gap=2.0, sleep=self.sleeps.append)
        pacer.wait_for(self.t0)
        self.assertEqual(pacer.wait_for(self.t0 + timedelta(days=30)), 2.0)

    def test_time_going_backwards_does_not_sleep(self) -> None:
        pacer = Pacer(1, sleep=self.sleeps.append)
        pacer.wait_for(self.t0)
        self.assertEqual(pacer.wait_for(self.t0 - timedelta(hours=1)), 0.0)
        self.assertEqual(self.sleeps, [])

    def test_rejects_negative_settings(self) -> None:
        with self.assertRaises(ValueError):
            Pacer(-1)
        with self.assertRaises(ValueError):
            Pacer(1, max_gap=-1)


class FakeProducer:
    """Stands in for confluent_kafka.Producer."""

    def __init__(self, buffer_errors: int = 0, fail_with: str | None = None, left: int = 0) -> None:
        self.buffer_errors = buffer_errors
        self.fail_with = fail_with
        self.left = left
        self.produce_calls = 0
        self.poll_calls = 0
        self.pending: list[Any] = []

    def produce(self, topic: str, key: bytes, value: bytes, on_delivery: Any) -> None:
        self.produce_calls += 1
        if self.buffer_errors > 0:
            self.buffer_errors -= 1
            raise BufferError("queue full")
        self.pending.append(on_delivery)

    def _deliver_pending(self) -> None:
        error = RuntimeError(self.fail_with) if self.fail_with else None
        for callback in self.pending:
            callback(error, None)
        self.pending.clear()

    def poll(self, timeout: float) -> int:
        self.poll_calls += 1
        self._deliver_pending()
        return 0

    def flush(self, timeout: float) -> int:
        self._deliver_pending()
        return self.left


class KafkaSinkUnitTests(unittest.TestCase):
    """Retry, failure and counting behavior with a stub producer."""

    def test_counts_deliveries(self) -> None:
        sink = KafkaSink("posts.raw", producer=FakeProducer())
        sink.send(b"k", b"v")
        sink.send(b"k", b"v")
        sink.flush()
        self.assertEqual(sink.delivered, 2)

    def test_retries_when_the_local_queue_is_full(self) -> None:
        producer = FakeProducer(buffer_errors=2)
        sink = KafkaSink("posts.raw", producer=producer)
        sink.send(b"k", b"v")
        sink.flush()
        self.assertEqual(producer.produce_calls, 3)
        self.assertGreaterEqual(producer.poll_calls, 2)
        self.assertEqual(sink.delivered, 1)

    def test_delivery_error_fails_fast(self) -> None:
        sink = KafkaSink("posts.raw", producer=FakeProducer(fail_with="broker down"))
        with self.assertRaises(DeliveryError) as context:
            sink.send(b"k", b"v")
        self.assertIn("broker down", str(context.exception))

    def test_flush_raises_when_messages_are_left(self) -> None:
        sink = KafkaSink("posts.raw", producer=FakeProducer(left=3))
        sink.send(b"k", b"v")
        with self.assertRaises(DeliveryError) as context:
            sink.flush()
        self.assertIn("3 messages", str(context.exception))


class KafkaSinkMockClusterTests(unittest.TestCase):
    """The real confluent-kafka producer against librdkafka's built-in mock cluster."""

    def test_replay_is_delivered_and_acknowledged(self) -> None:
        sink = KafkaSink("posts.raw", config={"test.mock.num.brokers": 3})
        stats = replay(_events(synthetic_delete_rate=0.4, seed=3), sink)
        self.assertEqual(sink.errors, [])
        self.assertEqual(sink.delivered, stats.total)
        self.assertGreaterEqual(stats.total, 6)


if __name__ == "__main__":
    unittest.main()
