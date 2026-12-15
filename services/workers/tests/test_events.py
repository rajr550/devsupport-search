"""Unit tests for worker event stream envelope contracts."""

import unittest
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import ValidationError

from devsupport_workers.events import EventEnvelope


class EventEnvelopeTests(unittest.TestCase):
    """Verify partition keys and payload constraints."""

    def test_partition_key_uses_site_and_post_id(self) -> None:
        event = EventEnvelope(
            event_id=uuid4(),
            type="post.created",
            site="unix",
            post_id=42,
            version=1,
            event_time=datetime.now(UTC),
            payload={"title": "How do I check disk usage?"},
        )
        self.assertEqual(event.partition_key, "unix:42")

    def test_delete_event_rejects_payload(self) -> None:
        with self.assertRaises(ValidationError):
            EventEnvelope(
                event_id=uuid4(),
                type="post.deleted",
                site="unix",
                post_id=42,
                version=2,
                event_time=datetime.now(UTC),
                synthetic=True,
                payload={"title": "Should not exist"},
            )

    def test_naive_event_time_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            EventEnvelope(
                event_id=uuid4(),
                type="post.created",
                site="unix",
                post_id=42,
                version=1,
                event_time=datetime(2026, 12, 11, 12, 0, 0),
                payload={"title": "Timezone-less timestamp"},
            )


if __name__ == "__main__":
    unittest.main()
