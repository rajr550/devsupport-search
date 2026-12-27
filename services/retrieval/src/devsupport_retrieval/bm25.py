"""Tantivy BM25 index builder and query helpers for DevSupport Search."""

import argparse
import os
import re
import shutil
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import tantivy

DEFAULT_DATABASE_URL = "postgresql://devsupport:devsupport@127.0.0.1:5432/devsupport"
DEFAULT_FIELDS: tuple[str, ...] = ("title", "body", "tags")
DEFAULT_FIELD_BOOSTS: dict[str, float] = {"title": 2.0}
DEFAULT_COMMIT_BATCH = 50_000
DEFAULT_HEAP_SIZE = 128_000_000

_TANTIVY_SYNTAX_RE = re.compile(r'([+\-!(){}\[\]^"~*?:\\/])')
_BOOLEAN_KW_RE = re.compile(r"\b(AND|OR|NOT)\b")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class IndexRecord:
    """One chunk document to index into Tantivy."""

    label: int
    site: str
    post_id: int
    post_type: int
    title: str
    body: str
    tags: str
    created_at: datetime


def build_schema(tokenizer_name: str = "default") -> tantivy.Schema:
    """Build the Tantivy schema matching DevSupport Search fields."""
    builder = tantivy.SchemaBuilder()
    builder.add_unsigned_field("label", stored=True, indexed=True, fast=True)
    builder.add_text_field("site", stored=True, fast=True, tokenizer_name="raw")
    builder.add_unsigned_field("post_id", stored=True, indexed=True, fast=True)
    builder.add_unsigned_field("post_type", stored=True, indexed=True, fast=True)
    builder.add_text_field("title", stored=False, tokenizer_name=tokenizer_name)
    builder.add_text_field("body", stored=False, tokenizer_name=tokenizer_name)
    builder.add_text_field("tags", stored=False, tokenizer_name=tokenizer_name)
    builder.add_date_field("created_at", stored=False, indexed=True, fast=True)
    return builder.build()


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _record_to_document(record: IndexRecord) -> tantivy.Document:
    doc = tantivy.Document()
    doc.add_unsigned("label", record.label)
    doc.add_text("site", record.site)
    doc.add_unsigned("post_id", record.post_id)
    doc.add_unsigned("post_type", record.post_type)
    doc.add_text("title", record.title)
    doc.add_text("body", record.body)
    doc.add_text("tags", record.tags)
    doc.add_date("created_at", _to_utc(record.created_at))
    return doc


def escape_query(query: str) -> str:
    """Escape Tantivy query-syntax characters so arbitrary user text parses safely."""
    if not query:
        return ""
    escaped = _TANTIVY_SYNTAX_RE.sub(r"\\\1", query)
    escaped = _BOOLEAN_KW_RE.sub(lambda m: m.group(0).lower(), escaped)
    return _WS_RE.sub(" ", escaped).strip()


def _commit_with_retry(writer: tantivy.IndexWriter, *, attempts: int = 5) -> None:
    """Retry transient Windows file-locking errors (Access denied / os error 5) on commit."""
    for attempt in range(attempts):
        try:
            writer.commit()
            return
        except ValueError as exc:
            msg = str(exc)
            is_lock_err = "Access is denied" in msg or "os error 5" in msg
            if not is_lock_err or attempt + 1 >= attempts:
                raise
            time.sleep(0.25 * (2**attempt))


def build_index_from_records(
    records: Iterable[IndexRecord],
    index_dir: str | Path | None = None,
    *,
    tokenizer_name: str = "default",
    commit_every: int = DEFAULT_COMMIT_BATCH,
    heap_size: int = DEFAULT_HEAP_SIZE,
    num_threads: int = 0,
    overwrite: bool = True,
) -> tuple[tantivy.Index, int]:
    """Build a Tantivy index from an iterable of IndexRecord objects.

    When ``index_dir`` is provided and ``overwrite=True``, any existing index directory
    is deleted before rebuilding so stale segments never linger.
    """
    if commit_every < 1:
        raise ValueError("commit_every must be at least 1")
    if num_threads < 0:
        raise ValueError("num_threads must be non-negative")

    schema = build_schema(tokenizer_name=tokenizer_name)
    path_str: str | None = None
    if index_dir is not None:
        target = Path(index_dir)
        if overwrite and target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        path_str = str(target)

    index = tantivy.Index(schema, path=path_str, reuse=not overwrite)
    writer = index.writer(heap_size=heap_size, num_threads=num_threads)
    indexed = 0
    since_commit = 0
    try:
        for record in records:
            writer.add_document(_record_to_document(record))
            indexed += 1
            since_commit += 1
            if since_commit >= commit_every:
                _commit_with_retry(writer)
                since_commit = 0
        if since_commit > 0 or indexed == 0:
            _commit_with_retry(writer)
        writer.wait_merging_threads()
    except Exception:
        writer.rollback()
        raise
    finally:
        close_records = getattr(records, "close", None)
        if callable(close_records):
            close_records()
        del writer

    index.reload()
    return index, indexed


def open_index(index_dir: str | Path, *, tokenizer_name: str = "default") -> tantivy.Index:
    """Open an existing on-disk Tantivy index."""
    target = Path(index_dir)
    if not target.exists():
        raise FileNotFoundError(f"Tantivy index directory does not exist: {target}")
    return tantivy.Index(build_schema(tokenizer_name=tokenizer_name), path=str(target), reuse=True)


def _iter_postgres_records(
    conn: psycopg.Connection,
    *,
    site: str | None = None,
    cutoff: datetime | None = None,
    fetch_size: int = 5_000,
) -> Iterable[IndexRecord]:
    query = """
    SELECT
        c.label,
        c.site,
        c.post_id,
        p.post_type,
        COALESCE(p.title, ''),
        c.text,
        COALESCE(array_to_string(p.tags, ' '), ''),
        p.created_at
    FROM chunks c
    JOIN posts p ON p.site = c.site AND p.post_id = c.post_id
    LEFT JOIN posts q ON q.site = p.site AND q.post_id = p.parent_id
    WHERE c.status != 'tombstoned'
      AND p.deleted_at IS NULL
      AND q.deleted_at IS NULL
      AND (%s::text IS NULL OR c.site = %s)
      AND (%s::timestamptz IS NULL OR p.created_at < %s)
    ORDER BY c.label
    """
    utc_cutoff = _to_utc(cutoff) if cutoff is not None else None
    with conn.transaction():
        with conn.cursor(name="bm25_index_stream") as cur:
            cur.itersize = fetch_size
            cur.execute(query, (site, site, utc_cutoff, utc_cutoff))
            while rows := cur.fetchmany(fetch_size):
                for label, row_site, post_id, post_type, title, body, tags, created_at in rows:
                    yield IndexRecord(
                        label=int(label),
                        site=str(row_site),
                        post_id=int(post_id),
                        post_type=int(post_type),
                        title=str(title),
                        body=str(body),
                        tags=str(tags),
                        created_at=created_at,
                    )


def build_index_from_postgres(
    conn: psycopg.Connection,
    index_dir: str | Path,
    *,
    site: str | None = None,
    cutoff: datetime | None = None,
    tokenizer_name: str = "default",
    commit_every: int = DEFAULT_COMMIT_BATCH,
    num_threads: int = 0,
) -> tuple[tantivy.Index, int]:
    """Stream active chunks from Postgres via a server-side cursor into Tantivy."""
    records = _iter_postgres_records(conn, site=site, cutoff=cutoff)
    return build_index_from_records(
        records,
        index_dir=index_dir,
        tokenizer_name=tokenizer_name,
        commit_every=commit_every,
        num_threads=num_threads,
        overwrite=True,
    )


def search_chunks(
    index: tantivy.Index,
    query: str,
    *,
    limit: int = 100,
    fields: Sequence[str] = DEFAULT_FIELDS,
    field_boosts: Mapping[str, float] | None = None,
    site: str | None = None,
    created_before: datetime | None = None,
    conjunction_by_default: bool = False,
) -> list[tuple[int, float]]:
    """Run a lenient BM25 search over indexed chunks and return ``(label, score)`` pairs."""
    if limit <= 0:
        return []
    safe_query = escape_query(query)
    if not safe_query:
        return []

    boosts = dict(DEFAULT_FIELD_BOOSTS if field_boosts is None else field_boosts)
    parsed_query, _errors = index.parse_query_lenient(
        safe_query,
        list(fields),
        boosts,
        conjunction_by_default=conjunction_by_default,
    )

    clauses: list[tuple[tantivy.Occur, tantivy.Query]] = [(tantivy.Occur.Must, parsed_query)]
    schema = index.schema
    if site is not None:
        clauses.append((tantivy.Occur.Must, tantivy.Query.term_query(schema, "site", site)))
    if created_before is not None:
        clauses.append(
            (
                tantivy.Occur.Must,
                tantivy.Query.range_query(
                    schema,
                    "created_at",
                    tantivy.FieldType.Date,
                    None,
                    _to_utc(created_before),
                    include_lower=True,
                    include_upper=False,
                ),
            )
        )
    final_query = parsed_query if len(clauses) == 1 else tantivy.Query.boolean_query(clauses)

    searcher = index.searcher()
    result = searcher.search(final_query, limit=limit, count=False)
    hits: list[tuple[int, float]] = []
    for score, doc_addr in result.hits:
        doc = searcher.doc(doc_addr)
        label = doc.get_first("label")
        if label is not None:
            hits.append((int(label), float(score)))
    return hits


def collapse_to_questions(
    chunk_hits: Sequence[tuple[int, float]],
    label_to_question: Mapping[int, int],
    *,
    limit: int | None = None,
) -> list[tuple[int, float]]:
    """Collapse chunk scores to question scores, taking each question's best chunk."""
    best: dict[int, float] = {}
    for label, score in chunk_hits:
        question_id = label_to_question.get(label)
        if question_id is None:
            continue
        prev = best.get(question_id)
        if prev is None or score > prev:
            best[question_id] = score
    ranked = sorted(best.items(), key=lambda item: (-item[1], item[0]))
    if limit is not None:
        return ranked[:limit]
    return ranked


def fetch_label_question_map(conn: psycopg.Connection, labels: Sequence[int]) -> dict[int, int]:
    """Map chunk labels to their parent question id (question -> self, answer -> parent_id)."""
    if not labels:
        return {}
    query = """
    SELECT
        c.label,
        CASE WHEN p.post_type = 1 THEN p.post_id ELSE p.parent_id END AS question_id
    FROM chunks c
    JOIN posts p ON p.site = c.site AND p.post_id = c.post_id
    LEFT JOIN posts q ON q.site = p.site AND q.post_id = p.parent_id
    WHERE c.label = ANY(%s)
      AND p.deleted_at IS NULL
      AND q.deleted_at IS NULL
      AND c.status != 'tombstoned'
      AND (p.post_type = 1 OR p.parent_id IS NOT NULL)
    """
    rows = conn.execute(query, (list(labels),)).fetchall()
    return {int(label): int(question_id) for label, question_id in rows}


def search_questions(
    index: tantivy.Index,
    conn: psycopg.Connection,
    query: str,
    *,
    limit: int = 10,
    chunk_limit: int = 200,
    fields: Sequence[str] = DEFAULT_FIELDS,
    field_boosts: Mapping[str, float] | None = None,
    site: str | None = None,
    created_before: datetime | None = None,
) -> list[tuple[int, float]]:
    """Search chunks and collapse hits to top ``limit`` question IDs via Postgres."""
    if limit <= 0:
        return []
    fetch_k = max(chunk_limit, limit * 5)
    chunk_hits = search_chunks(
        index,
        query,
        limit=fetch_k,
        fields=fields,
        field_boosts=field_boosts,
        site=site,
        created_before=created_before,
    )
    if not chunk_hits:
        return []
    label_map = fetch_label_question_map(conn, [label for label, _ in chunk_hits])
    return collapse_to_questions(chunk_hits, label_map, limit=limit)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    return _to_utc(parsed)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint to build or query a Tantivy BM25 index."""
    parser = argparse.ArgumentParser(description="Build or query Tantivy BM25 index.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_cmd = subparsers.add_parser("build", help="Build index from Postgres chunks")
    build_cmd.add_argument("--site", required=True)
    build_cmd.add_argument("--index-dir", required=True)
    build_cmd.add_argument("--cutoff", type=_parse_iso_datetime, default=None)
    build_cmd.add_argument("--tokenizer", default="default")
    build_cmd.add_argument("--commit-every", type=int, default=DEFAULT_COMMIT_BATCH)
    build_cmd.add_argument("--num-threads", type=int, default=0)
    build_cmd.add_argument("--dsn", default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))

    search_cmd = subparsers.add_parser("search", help="Query an existing index")
    search_cmd.add_argument("--index-dir", required=True)
    search_cmd.add_argument("--query", required=True)
    search_cmd.add_argument("--k", type=int, default=10)
    search_cmd.add_argument("--tokenizer", default="default")
    search_cmd.add_argument("--dsn", default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))

    args = parser.parse_args(argv)
    if args.command == "build":
        with psycopg.connect(args.dsn, connect_timeout=5) as conn:
            _, count = build_index_from_postgres(
                conn,
                args.index_dir,
                site=args.site,
                cutoff=args.cutoff,
                tokenizer_name=args.tokenizer,
                commit_every=args.commit_every,
                num_threads=args.num_threads,
            )
        print(f"Indexed {count} chunks for site={args.site} into {args.index_dir}")
        return 0

    index = open_index(args.index_dir, tokenizer_name=args.tokenizer)
    with psycopg.connect(args.dsn, connect_timeout=5) as conn:
        results = search_questions(index, conn, args.query, limit=args.k)
    for rank, (qid, score) in enumerate(results, start=1):
        print(f"{rank:>2}. question_id={qid} score={score:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
