"""Kafka consumer worker that cleans, scrubs, chunks, and stores posts in Postgres.

Consumes ``EventEnvelope`` JSON messages from ``posts.raw`` with manual offset commits
(at-least-once delivery) and idempotent Postgres writes keyed by ``(site, post_id)``
and version checks. Failed messages are retried 3 times with exponential backoff and
jitter before being routed to ``dlq.cleaner``.

    python -m devsupport_workers.cleaner_worker --dsn postgresql://devsupport:devsupport@127.0.0.1:5433/devsupport
"""

import argparse
import json
import logging
import os
import random
import signal
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

import psycopg
from confluent_kafka import Consumer, KafkaError, Producer, TopicPartition

from devsupport_workers.chunking import (
    DEFAULT_EMBED_MODEL,
    TokenizerLike,
    chunk_post,
    get_tokenizer,
)
from devsupport_workers.cleaning import html_to_text, scrub_pii
from devsupport_workers.events import EventEnvelope

logger = logging.getLogger(__name__)

DEFAULT_TOPIC = "posts.raw"
DEFAULT_DLQ_TOPIC = "dlq.cleaner"
DEFAULT_GROUP_ID = "devsupport-cleaner"
DEFAULT_BOOTSTRAP = "127.0.0.1:19092"
DEFAULT_DATABASE_URL = "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"
DEFAULT_INDEX_VERSION = 1

_UPSERT_POST_SQL = """
INSERT INTO posts (
    site, post_id, post_type, parent_id, accepted_answer_id,
    title, body_html, tags, score, created_at, edited_at,
    version, deleted_at, content_license, owner_user_id, owner_display_name
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s)
ON CONFLICT (site, post_id) DO UPDATE SET
    post_type = EXCLUDED.post_type,
    parent_id = EXCLUDED.parent_id,
    accepted_answer_id = EXCLUDED.accepted_answer_id,
    title = EXCLUDED.title,
    body_html = EXCLUDED.body_html,
    tags = EXCLUDED.tags,
    score = EXCLUDED.score,
    created_at = EXCLUDED.created_at,
    edited_at = EXCLUDED.edited_at,
    version = EXCLUDED.version,
    deleted_at = NULL,
    content_license = EXCLUDED.content_license,
    owner_user_id = EXCLUDED.owner_user_id,
    owner_display_name = EXCLUDED.owner_display_name
WHERE posts.version < EXCLUDED.version
RETURNING post_id
"""

_TOMBSTONE_OLDER_CHUNKS_SQL = """
UPDATE chunks
SET status = 'tombstoned'
WHERE site = %s AND post_id = %s AND version < %s AND status != 'tombstoned'
"""

_INSERT_CHUNK_SQL = """
INSERT INTO chunks (
    chunk_id, site, post_id, version, chunk_idx, text,
    content_hash, token_count, embed_model, index_version, status
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending')
ON CONFLICT (chunk_id) DO NOTHING
"""

_DELETE_POST_SQL = """
UPDATE posts
SET deleted_at = %s, version = %s
WHERE site = %s AND post_id = %s AND version < %s
RETURNING post_id
"""

_TOMBSTONE_ALL_CHUNKS_SQL = """
UPDATE chunks
SET status = 'tombstoned'
WHERE site = %s AND post_id = %s AND status != 'tombstoned'
"""


def _parse_iso_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def process_message_batch(
    conn: psycopg.Connection,
    messages: Sequence[Any],
    *,
    dlq_producer: Any | None = None,
    dlq_topic: str = DEFAULT_DLQ_TOPIC,
    tokenizer: TokenizerLike | None = None,
) -> tuple[int, int]:
    """Apply a batch of Kafka messages in one Postgres transaction, falling back per message.

    Returns ``(processed_ok, dlq_count)``.
    """
    if not messages:
        return 0, 0
    if len(messages) == 1:
        msg = messages[0]
        ok = process_raw_message(
            conn,
            msg.value(),
            raw_key=msg.key(),
            topic=msg.topic(),
            partition=msg.partition(),
            offset=msg.offset(),
            dlq_producer=dlq_producer,
            dlq_topic=dlq_topic,
            tokenizer=tokenizer,
        )
        return (1, 0) if ok else (0, 1)

    try:
        with conn.transaction():
            for msg in messages:
                raw_value = msg.value()
                if raw_value is None:
                    raise ValueError("empty Kafka message value")
                event = EventEnvelope.model_validate_json(raw_value)
                apply_event(conn, event, tokenizer=tokenizer, manage_tx=False)
        return len(messages), 0
    except Exception:
        processed_ok = 0
        dlq_count = 0
        for msg in messages:
            ok = process_raw_message(
                conn,
                msg.value(),
                raw_key=msg.key(),
                topic=msg.topic(),
                partition=msg.partition(),
                offset=msg.offset(),
                dlq_producer=dlq_producer,
                dlq_topic=dlq_topic,
                tokenizer=tokenizer,
            )
            if ok:
                processed_ok += 1
            else:
                dlq_count += 1
        return processed_ok, dlq_count


def apply_event(
    conn: psycopg.Connection,
    event: EventEnvelope,
    *,
    tokenizer: TokenizerLike | None = None,
    embed_model: str = DEFAULT_EMBED_MODEL,
    index_version: int = DEFAULT_INDEX_VERSION,
    manage_tx: bool = True,
) -> bool:
    """Apply one validated EventEnvelope to Postgres in a single idempotent transaction.

    Returns True if the post row was inserted or updated (version advanced), False if skipped
    as a duplicate/stale event.
    """
    if manage_tx:
        with conn.transaction():
            return apply_event(
                conn,
                event,
                tokenizer=tokenizer,
                embed_model=embed_model,
                index_version=index_version,
                manage_tx=False,
            )

    if event.type == "post.deleted":
        with conn.cursor() as cur:
            cur.execute(
                _DELETE_POST_SQL,
                (event.event_time, event.version, event.site, event.post_id, event.version),
            )
            changed = cur.fetchone() is not None
            if changed:
                cur.execute(_TOMBSTONE_ALL_CHUNKS_SQL, (event.site, event.post_id))
            return changed

    payload = event.payload
    if payload is None:
        raise ValueError(f"{event.type} missing payload for {event.partition_key}")

    body_html = str(payload["body_html"])
    title = payload.get("title")
    post_type = int(payload["post_type"])

    cleaned_body = html_to_text(body_html)
    scrubbed_body, body_masked = scrub_pii(cleaned_body)
    if title is not None:
        scrubbed_title, title_masked = scrub_pii(str(title))
    else:
        scrubbed_title, title_masked = None, 0

    masked_total = body_masked + title_masked
    if masked_total > 0:
        logger.info("Scrubbed %d PII item(s) from %s", masked_total, event.partition_key)

    chunks = chunk_post(
        site=event.site,
        post_id=event.post_id,
        version=event.version,
        post_type=post_type,
        title=scrubbed_title,
        body_text=scrubbed_body,
        tokenizer=tokenizer,
    )

    created_at = _parse_iso_datetime(payload["created_at"])
    edited_at = _parse_iso_datetime(payload.get("edited_at"))
    if created_at is None:
        raise ValueError(f"missing created_at for {event.partition_key}")

    with conn.cursor() as cur:
        cur.execute(
            _UPSERT_POST_SQL,
            (
                event.site,
                event.post_id,
                post_type,
                payload.get("parent_id"),
                payload.get("accepted_answer_id"),
                title,
                body_html,
                list(payload.get("tags") or []),
                int(payload.get("score", 0)),
                created_at,
                edited_at,
                event.version,
                payload.get("content_license"),
                payload.get("owner_user_id"),
                payload.get("owner_display_name"),
            ),
        )
        changed = cur.fetchone() is not None
        if changed:
            cur.execute(_TOMBSTONE_OLDER_CHUNKS_SQL, (event.site, event.post_id, event.version))
            if chunks:
                cur.executemany(
                    _INSERT_CHUNK_SQL,
                    [
                        (
                            chunk.chunk_id,
                            event.site,
                            event.post_id,
                            event.version,
                            chunk.chunk_idx,
                            chunk.text,
                            chunk.content_hash,
                            chunk.token_count,
                            embed_model,
                            index_version,
                        )
                        for chunk in chunks
                    ],
                )
        return changed


def _decode_bytes(raw: bytes | str | None) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw
    return raw.decode("utf-8", errors="replace")


def _send_to_dlq(
    dlq_producer: Any,
    dlq_topic: str,
    *,
    key: bytes | str | None,
    value: bytes | str | None,
    error: Exception,
    topic: str | None = None,
    partition: int | None = None,
    offset: int | None = None,
) -> None:
    payload = {
        "error": str(error),
        "error_type": type(error).__name__,
        "topic": topic,
        "partition": partition,
        "offset": offset,
        "key": _decode_bytes(key),
        "original_value": _decode_bytes(value),
    }
    encoded_key = key if isinstance(key, bytes) else (key.encode("utf-8") if key else None)
    dlq_producer.produce(
        dlq_topic,
        key=encoded_key,
        value=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
    )
    remaining = dlq_producer.flush(15.0)
    if remaining:
        raise RuntimeError(f"failed to flush {remaining} DLQ message(s) to {dlq_topic}")


def process_raw_message(
    conn: psycopg.Connection,
    raw_value: bytes | str | None,
    *,
    raw_key: bytes | str | None = None,
    topic: str | None = None,
    partition: int | None = None,
    offset: int | None = None,
    dlq_producer: Any | None = None,
    dlq_topic: str = DEFAULT_DLQ_TOPIC,
    tokenizer: TokenizerLike | None = None,
    max_attempts: int = 3,
    base_delay: float = 0.25,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> bool:
    """Validate, apply, and retry one raw Kafka message, routing failures to the DLQ.

    Returns True if applied/skipped cleanly, False if routed to the DLQ.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    last_error: Exception | None = None
    for attempt in range(max_attempts):
        try:
            if raw_value is None:
                raise ValueError("empty Kafka message value")
            event = EventEnvelope.model_validate_json(raw_value)
            apply_event(conn, event, tokenizer=tokenizer)
            return True
        except Exception as exc:
            last_error = exc
            if attempt + 1 < max_attempts:
                delay = base_delay * (2**attempt)
                delay += jitter(0.0, delay * 0.5)
                if delay > 0:
                    sleep(delay)

    assert last_error is not None
    logger.warning(
        "Sending message (key=%s, topic=%s, partition=%s, offset=%s) to %s after %d attempts: %s",
        _decode_bytes(raw_key),
        topic,
        partition,
        offset,
        dlq_topic,
        max_attempts,
        last_error,
    )
    if dlq_producer is None:
        raise last_error
    _send_to_dlq(
        dlq_producer,
        dlq_topic,
        key=raw_key,
        value=raw_value,
        error=last_error,
        topic=topic,
        partition=partition,
        offset=offset,
    )
    return False


def run_worker(
    *,
    bootstrap_servers: str = DEFAULT_BOOTSTRAP,
    topic: str = DEFAULT_TOPIC,
    dlq_topic: str = DEFAULT_DLQ_TOPIC,
    group_id: str = DEFAULT_GROUP_ID,
    dsn: str = DEFAULT_DATABASE_URL,
    max_messages: int | None = None,
    idle_timeout: float | None = None,
    poll_timeout: float = 1.0,
    commit_every: int = 1,
    batch_size: int = 1,
    session_timeout_ms: int = 45_000,
) -> tuple[int, int]:
    """Consume events from Redpanda and write posts/chunks to Postgres until stopped.

    Returns ``(processed_ok, dlq_count)``.
    """
    if commit_every < 1:
        raise ValueError("commit_every must be at least 1")
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    tokenizer = get_tokenizer()
    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap_servers,
            "group.id": group_id,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "session.timeout.ms": session_timeout_ms,
        }
    )
    dlq_producer = Producer(
        {
            "bootstrap.servers": bootstrap_servers,
            "acks": "all",
            "message.timeout.ms": 30_000,
        }
    )

    stop_requested = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    previous_sigint = signal.signal(signal.SIGINT, _handle_signal)
    previous_sigterm = signal.signal(signal.SIGTERM, _handle_signal)

    processed_ok = 0
    dlq_count = 0
    uncommitted = 0
    pending_commits: dict[tuple[str, int], int] = {}
    last_message_at = time.monotonic()

    def _commit_pending() -> None:
        nonlocal uncommitted
        if not pending_commits:
            return
        offsets = [
            TopicPartition(t, p, offset) for (t, p), offset in sorted(pending_commits.items())
        ]
        consumer.commit(offsets=offsets, asynchronous=False)
        pending_commits.clear()
        uncommitted = 0

    consumer.subscribe([topic])
    try:
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            while not stop_requested:
                if max_messages is not None and processed_ok + dlq_count >= max_messages:
                    break
                limit = (
                    batch_size
                    if max_messages is None
                    else min(batch_size, max_messages - (processed_ok + dlq_count))
                )
                raw_msgs = consumer.consume(num_messages=limit, timeout=poll_timeout)
                if not raw_msgs:
                    _commit_pending()
                    if (
                        idle_timeout is not None
                        and time.monotonic() - last_message_at >= idle_timeout
                    ):
                        break
                    continue

                valid_msgs: list[Any] = []
                for msg in raw_msgs:
                    err = msg.error()
                    if err:
                        if err.code() == KafkaError._PARTITION_EOF:
                            continue
                        raise RuntimeError(f"Kafka consumer error: {err}")
                    valid_msgs.append(msg)

                if not valid_msgs:
                    continue

                last_message_at = time.monotonic()
                ok_batch, dlq_batch = process_message_batch(
                    conn,
                    valid_msgs,
                    dlq_producer=dlq_producer,
                    dlq_topic=dlq_topic,
                    tokenizer=tokenizer,
                )
                processed_ok += ok_batch
                dlq_count += dlq_batch
                for msg in valid_msgs:
                    pending_commits[(msg.topic(), msg.partition())] = msg.offset() + 1
                uncommitted += len(valid_msgs)
                if uncommitted >= commit_every:
                    _commit_pending()
            _commit_pending()
    finally:
        signal.signal(signal.SIGINT, previous_sigint)
        signal.signal(signal.SIGTERM, previous_sigterm)
        consumer.close()
        dlq_producer.flush(10.0)

    return processed_ok, dlq_count


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for the cleaner and chunker worker."""
    parser = argparse.ArgumentParser(description="Consume posts.raw, clean, chunk, and store.")
    parser.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", DEFAULT_BOOTSTRAP))
    parser.add_argument("--topic", default=DEFAULT_TOPIC)
    parser.add_argument("--dlq-topic", default=DEFAULT_DLQ_TOPIC)
    parser.add_argument("--group-id", default=DEFAULT_GROUP_ID)
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))
    parser.add_argument("--max-messages", type=int, default=None)
    parser.add_argument("--idle-timeout", type=float, default=None)
    parser.add_argument("--commit-every", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--session-timeout-ms", type=int, default=45_000)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    ok, dlq = run_worker(
        bootstrap_servers=args.bootstrap,
        topic=args.topic,
        dlq_topic=args.dlq_topic,
        group_id=args.group_id,
        dsn=args.dsn,
        max_messages=args.max_messages,
        idle_timeout=args.idle_timeout,
        commit_every=args.commit_every,
        batch_size=args.batch_size,
        session_timeout_ms=args.session_timeout_ms,
    )
    print(f"cleaner_worker finished: processed={ok}, dlq={dlq}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
