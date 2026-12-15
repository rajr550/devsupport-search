"""Replay a Stack Exchange dump as a stream of events on Redpanda (Kafka API).

Posts become ``post.created`` events at their creation time, optional ``post.edited`` events at
their last edit time (the dump keeps only the final revision, so an edit carries the final text),
and optional synthetic ``post.deleted`` events to exercise the delete path. Events are staged in
a temporary SQLite file and read back in time order, so dumps larger than memory work. Event
ids are deterministic, so replaying twice produces identical events.

    python -m devsupport_workers.replay data/dumps/devops.stackexchange.com/Posts.xml \
        --site devops --speed 0

Use ``--dry-run`` to count events without a broker, ``--speed 1000`` to replay a thousand times
faster than real time, and ``--start`` / ``--end`` to replay only part of the timeline.
"""

import argparse
import json
import random
import sqlite3
import tempfile
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from confluent_kafka import Producer

from devsupport_workers.dump_parser import ParsedPost, ParseStats, parse_posts
from devsupport_workers.events import EventEnvelope

DEFAULT_TOPIC = "posts.raw"
DEFAULT_BOOTSTRAP = "127.0.0.1:19092"

# Fixed namespace so the same (site, post, version, type) always gets the same event id.
EVENT_ID_NAMESPACE = uuid.UUID("7b0b3a0e-5d0e-4f43-9a3a-3f8c4f2f6d11")

CREATED, EDITED, DELETED = 0, 1, 2
EVENT_TYPES = {CREATED: "post.created", EDITED: "post.edited", DELETED: "post.deleted"}

_STAGE_BATCH_POSTS = 10_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS payloads (post_id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
    event_time TEXT NOT NULL, kind INTEGER NOT NULL, post_id INTEGER NOT NULL,
    version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_order ON events (event_time, kind, post_id);
"""


class DeliveryError(RuntimeError):
    """Raised when the broker did not confirm delivery of one or more messages."""


@dataclass(frozen=True)
class ReplayOptions:
    """What to replay and how events are derived from posts."""

    site: str
    include_edits: bool = True
    synthetic_delete_rate: float = 0.0
    delete_delay: timedelta = timedelta(days=7)
    seed: int = 0
    start: datetime | None = None
    end: datetime | None = None
    limit: int | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.synthetic_delete_rate <= 1.0:
            raise ValueError("synthetic_delete_rate must be between 0 and 1")
        for name in ("start", "end"):
            value = getattr(self, name)
            if value is not None and value.tzinfo is None:
                raise ValueError(f"{name} must be timezone-aware")
        if self.limit is not None and self.limit < 0:
            raise ValueError("limit must not be negative")


def _iso(value: datetime) -> str:
    """Fixed-width UTC timestamp, so string order equals time order."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _payload(post: ParsedPost) -> dict[str, Any]:
    return {
        "post_type": post.post_type,
        "parent_id": post.parent_id,
        "accepted_answer_id": post.accepted_answer_id,
        "title": post.title,
        "body_html": post.body_html,
        "tags": post.tags,
        "score": post.score,
        "created_at": _iso(post.created_at),
        "edited_at": _iso(post.edited_at) if post.edited_at else None,
        "content_license": post.content_license,
        "owner_user_id": post.owner_user_id,
        "owner_display_name": post.owner_display_name,
    }


def stage_events(
    posts_source: str | Path | Any, options: ReplayOptions, conn: sqlite3.Connection
) -> ParseStats:
    """Parse a Posts.xml file and write its events into a SQLite staging database."""
    conn.executescript(_SCHEMA)
    rng = random.Random(options.seed)
    stats = ParseStats()
    payload_rows: list[tuple[int, str]] = []
    event_rows: list[tuple[str, int, int, int]] = []

    def flush() -> None:
        conn.executemany("INSERT OR REPLACE INTO payloads VALUES (?, ?)", payload_rows)
        conn.executemany("INSERT INTO events VALUES (?, ?, ?, ?)", event_rows)
        payload_rows.clear()
        event_rows.clear()

    for post in parse_posts(posts_source, options.site, stats=stats):
        payload_rows.append((post.post_id, json.dumps(_payload(post), separators=(",", ":"))))
        event_rows.append((_iso(post.created_at), CREATED, post.post_id, 1))
        last_time, last_version = post.created_at, 1
        if options.include_edits and post.edited_at is not None:
            event_rows.append((_iso(post.edited_at), EDITED, post.post_id, 2))
            last_time, last_version = post.edited_at, 2
        if options.synthetic_delete_rate > 0 and rng.random() < options.synthetic_delete_rate:
            deleted_at = last_time + options.delete_delay
            event_rows.append((_iso(deleted_at), DELETED, post.post_id, last_version + 1))
        if len(payload_rows) >= _STAGE_BATCH_POSTS:
            flush()
    flush()
    conn.commit()
    return stats


def iter_events(conn: sqlite3.Connection, options: ReplayOptions) -> Iterator[EventEnvelope]:
    """Yield staged events ordered by (time, created < edited < deleted, post id)."""
    clauses: list[str] = []
    params: list[Any] = []
    if options.start is not None:
        clauses.append("e.event_time >= ?")
        params.append(_iso(options.start))
    if options.end is not None:
        clauses.append("e.event_time < ?")
        params.append(_iso(options.end))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = (
        "SELECT e.event_time, e.kind, e.post_id, e.version, p.payload "
        f"FROM events e JOIN payloads p ON p.post_id = e.post_id {where} "
        "ORDER BY e.event_time, e.kind, e.post_id"
    )
    if options.limit is not None:
        query += " LIMIT ?"
        params.append(options.limit)

    for event_time, kind, post_id, version, payload in conn.execute(query, params):
        type_name = EVENT_TYPES[kind]
        yield EventEnvelope(
            event_id=uuid.uuid5(
                EVENT_ID_NAMESPACE, f"{options.site}:{post_id}:{version}:{type_name}"
            ),
            type=type_name,  # type: ignore[arg-type]
            site=options.site,
            post_id=post_id,
            version=version,
            event_time=datetime.fromisoformat(event_time),
            synthetic=kind == DELETED,
            payload=None if kind == DELETED else json.loads(payload),
        )


class EventSink(Protocol):
    """Where replayed messages go."""

    def send(self, key: bytes, value: bytes) -> None:
        """Queue one message."""

    def flush(self) -> None:
        """Block until every queued message is delivered, or raise DeliveryError."""


class NullSink:
    """Discards messages; used for --dry-run."""

    def send(self, key: bytes, value: bytes) -> None:
        """Ignore the message."""

    def flush(self) -> None:
        """Nothing to flush."""


class ListSink:
    """Keeps messages in memory; used in tests."""

    def __init__(self) -> None:
        self.messages: list[tuple[bytes, bytes]] = []
        self.flushed = False

    def send(self, key: bytes, value: bytes) -> None:
        """Store the message."""
        self.messages.append((key, value))

    def flush(self) -> None:
        """Record that flush was called."""
        self.flushed = True


class KafkaSink:
    """Publishes to a Kafka-compatible topic with an idempotent, acknowledged producer."""

    def __init__(
        self,
        topic: str,
        bootstrap_servers: str | None = None,
        *,
        producer: Any | None = None,
        config: dict[str, Any] | None = None,
        flush_timeout: float = 60.0,
    ) -> None:
        if producer is None:
            settings: dict[str, Any] = {
                "enable.idempotence": True,
                "acks": "all",
                "compression.type": "lz4",
                "linger.ms": 20,
                "message.timeout.ms": 30_000,  # fail within 30 s if the broker is unreachable
            }
            if bootstrap_servers:
                settings["bootstrap.servers"] = bootstrap_servers
            settings.update(config or {})
            producer = Producer(settings)
        self._producer = producer
        self._topic = topic
        self._flush_timeout = flush_timeout
        self.delivered = 0
        self.errors: list[str] = []

    def _on_delivery(self, err: Any, _msg: Any) -> None:
        if err is not None:
            self.errors.append(str(err))
        else:
            self.delivered += 1

    def _raise_if_failed(self) -> None:
        if self.errors:
            extra = len(self.errors) - 1
            raise DeliveryError(f"delivery failed: {self.errors[0]} (+{extra} more)")

    def send(self, key: bytes, value: bytes) -> None:
        """Queue a message, waiting for queue space if the local buffer is full."""
        while True:
            try:
                self._producer.produce(
                    self._topic, key=key, value=value, on_delivery=self._on_delivery
                )
                break
            except BufferError:
                self._producer.poll(0.5)
                self._raise_if_failed()
        self._producer.poll(0)
        self._raise_if_failed()

    def flush(self) -> None:
        """Wait for every delivery report and raise if any message failed."""
        remaining = self._producer.flush(self._flush_timeout)
        self._raise_if_failed()
        if remaining:
            raise DeliveryError(f"{remaining} messages were not delivered before the timeout")


class Pacer:
    """Turns gaps in event time into (shorter) real waiting time."""

    def __init__(
        self,
        speed: float,
        max_gap: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if speed < 0 or max_gap < 0:
            raise ValueError("speed and max_gap must not be negative")
        self._speed = speed
        self._max_gap = max_gap
        self._sleep = sleep
        self._previous: datetime | None = None

    def wait_for(self, event_time: datetime) -> float:
        """Sleep for the scaled gap since the previous event and return the seconds slept."""
        previous, self._previous = self._previous, event_time
        if self._speed == 0 or previous is None:
            return 0.0
        gap = (event_time - previous).total_seconds() / self._speed
        delay = min(max(gap, 0.0), self._max_gap)
        if delay > 0:
            self._sleep(delay)
        return delay


@dataclass
class ReplayStats:
    """What a replay sent."""

    sent: Counter[str] = field(default_factory=Counter)
    first_event_time: datetime | None = None
    last_event_time: datetime | None = None

    @property
    def total(self) -> int:
        """Total number of events sent."""
        return sum(self.sent.values())


def replay(
    events: Iterable[EventEnvelope], sink: EventSink, pacer: Pacer | None = None
) -> ReplayStats:
    """Send events to the sink in order, pacing them if a pacer is given, then flush."""
    stats = ReplayStats()
    for event in events:
        if pacer is not None:
            pacer.wait_for(event.event_time)
        sink.send(event.partition_key.encode(), event.model_dump_json().encode())
        stats.sent[event.type] += 1
        if stats.first_event_time is None:
            stats.first_event_time = event.event_time
        stats.last_event_time = event.event_time
    sink.flush()
    return stats


def _parse_cli_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def main(argv: Sequence[str] | None = None) -> int:
    """Replay a Posts.xml dump onto a topic (or count events with --dry-run)."""
    parser = argparse.ArgumentParser(description="Replay a Stack Exchange dump as events.")
    parser.add_argument("posts", help="path to Posts.xml")
    parser.add_argument("--site", required=True, help="site key, e.g. devops or unix")
    parser.add_argument("--topic", default=DEFAULT_TOPIC)
    parser.add_argument("--bootstrap", default=DEFAULT_BOOTSTRAP, help="broker address")
    parser.add_argument("--speed", type=float, default=0.0, help="time multiplier; 0 = no waiting")
    parser.add_argument("--max-gap", type=float, default=1.0, help="max seconds to wait per gap")
    parser.add_argument("--start", type=_parse_cli_datetime, help="first event time (inclusive)")
    parser.add_argument("--end", type=_parse_cli_datetime, help="last event time (exclusive)")
    parser.add_argument("--limit", type=int, help="stop after this many events")
    parser.add_argument("--no-edits", action="store_true", help="do not emit post.edited events")
    parser.add_argument("--synthetic-delete-rate", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true", help="count events without a broker")
    args = parser.parse_args(argv)

    options = ReplayOptions(
        site=args.site,
        include_edits=not args.no_edits,
        synthetic_delete_rate=args.synthetic_delete_rate,
        seed=args.seed,
        start=args.start,
        end=args.end,
        limit=args.limit,
    )
    sink: EventSink = NullSink() if args.dry_run else KafkaSink(args.topic, args.bootstrap)
    pacer = Pacer(args.speed, args.max_gap) if args.speed > 0 else None

    with tempfile.TemporaryDirectory(prefix="devsupport-replay-") as tmp:
        conn = sqlite3.connect(Path(tmp) / "events.db")
        try:
            parse_stats = stage_events(args.posts, options, conn)
            try:
                stats = replay(iter_events(conn, options), sink, pacer)
            except DeliveryError as exc:
                print(f"ERROR: {exc}")
                return 1
        finally:
            conn.close()

    target = "nowhere (dry run)" if args.dry_run else f"{args.topic} on {args.bootstrap}"
    print(f"posts parsed:   {parse_stats.parsed} (malformed: {parse_stats.malformed})")
    print(f"events sent:    {stats.total} to {target}")
    for type_name in EVENT_TYPES.values():
        print(f"  {type_name:<13} {stats.sent[type_name]}")
    print(f"event time:     {stats.first_event_time} .. {stats.last_event_time}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
