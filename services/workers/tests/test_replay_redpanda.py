"""Round trip through a real broker. Skipped unless Redpanda is reachable.

Start the local stack with `docker compose up -d` in infra/, or set KAFKA_BOOTSTRAP.
"""

import os
import sqlite3
import time
import unittest
import uuid
from collections import defaultdict
from pathlib import Path

from confluent_kafka import Consumer, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from devsupport_workers.events import EventEnvelope
from devsupport_workers.replay import (
    DEFAULT_BOOTSTRAP,
    KafkaSink,
    ReplayOptions,
    iter_events,
    replay,
    stage_events,
)

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", DEFAULT_BOOTSTRAP)
POSTS = Path(__file__).parent / "fixtures" / "devops_posts_sample.xml"
CONSUME_TIMEOUT_SECONDS = 30


class RedpandaRoundTripTests(unittest.TestCase):
    """Produce the fixture dump to a temporary topic and read it back."""

    admin: AdminClient
    topic: str

    @classmethod
    def setUpClass(cls) -> None:
        probe = AdminClient(
            {"bootstrap.servers": BOOTSTRAP, "socket.timeout.ms": 3000, "log_level": 0}
        )
        try:
            probe.list_topics(timeout=3)
        except KafkaException as exc:
            raise unittest.SkipTest(f"Redpanda not reachable at {BOOTSTRAP}: {exc}") from exc
        cls.admin = AdminClient({"bootstrap.servers": BOOTSTRAP, "log_level": 0})
        cls.topic = f"test.posts.raw.{uuid.uuid4().hex[:8]}"
        futures = cls.admin.create_topics(
            [NewTopic(cls.topic, num_partitions=3, replication_factor=1)]
        )
        for future in futures.values():
            future.result(timeout=15)

    @classmethod
    def tearDownClass(cls) -> None:
        for future in cls.admin.delete_topics([cls.topic]).values():
            future.result(timeout=15)

    def _consume(self, expected: int) -> list[tuple[str, EventEnvelope]]:
        consumer = Consumer(
            {
                "bootstrap.servers": BOOTSTRAP,
                "group.id": f"test-{uuid.uuid4().hex[:8]}",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        consumer.subscribe([self.topic])
        received: list[tuple[str, EventEnvelope]] = []
        deadline = time.monotonic() + CONSUME_TIMEOUT_SECONDS
        try:
            while len(received) < expected and time.monotonic() < deadline:
                message = consumer.poll(1.0)
                if message is None:
                    continue
                self.assertIsNone(message.error())
                received.append(
                    (
                        message.key().decode(),
                        EventEnvelope.model_validate_json(message.value()),
                    )
                )
        finally:
            consumer.close()
        return received

    def test_events_round_trip_with_per_post_ordering(self) -> None:
        options = ReplayOptions(site="devops", synthetic_delete_rate=1.0)
        conn = sqlite3.connect(":memory:")
        stage_events(POSTS, options, conn)
        sent = list(iter_events(conn, options))
        conn.close()

        sink = KafkaSink(self.topic, BOOTSTRAP)
        replay(sent, sink)
        self.assertEqual(sink.delivered, len(sent))

        received = self._consume(len(sent))
        self.assertEqual(len(received), len(sent))
        self.assertEqual({event.event_id for _, event in received}, {e.event_id for e in sent})
        for key, event in received:
            self.assertEqual(key, event.partition_key)

        versions: dict[str, list[int]] = defaultdict(list)
        for key, event in received:
            versions[key].append(event.version)
        for key, seen in versions.items():
            self.assertEqual(seen, sorted(seen), f"events for {key} arrived out of order")
        self.assertEqual(versions["devops:1"], [1, 2, 3])  # created, edited, deleted


if __name__ == "__main__":
    unittest.main()
