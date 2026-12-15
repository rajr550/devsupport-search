"""Load PostLinks.xml into the ``post_links`` table.

The load is idempotent: rows that already exist are skipped, so running it twice is safe.
It runs in a single transaction, so a failure leaves the table unchanged.

    python -m devsupport_workers.load_links data/dumps/devops.stackexchange.com/PostLinks.xml \
        --site devops

The database comes from ``--dsn`` or the DATABASE_URL environment variable, and defaults to
the local Docker Compose stack.
"""

import argparse
import os
from collections.abc import Iterable, Iterator, Sequence
from itertools import islice

import psycopg

from devsupport_workers.dump_parser import (
    LINK_DUPLICATE,
    LINK_LINKED,
    ParsedLink,
    ParseStats,
    parse_post_links,
)

DEFAULT_DATABASE_URL = "postgresql://devsupport:devsupport@localhost:5432/devsupport"
DEFAULT_BATCH_SIZE = 5000

_INSERT_SQL = """
INSERT INTO post_links (site, post_id, related_post_id, link_type)
VALUES (%s, %s, %s, %s)
ON CONFLICT DO NOTHING
"""


def _batched(items: Iterable[ParsedLink], size: int) -> Iterator[list[ParsedLink]]:
    iterator = iter(items)
    while batch := list(islice(iterator, size)):
        yield batch


def load_post_links(
    conn: psycopg.Connection,
    links: Iterable[ParsedLink],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> int:
    """Insert links in batches inside one transaction and return how many rows were new."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    inserted = 0
    with conn.transaction(), conn.cursor() as cur:
        for batch in _batched(links, batch_size):
            cur.executemany(
                _INSERT_SQL,
                [(link.site, link.post_id, link.related_post_id, link.link_type) for link in batch],
            )
            inserted += cur.rowcount
    return inserted


def main(argv: Sequence[str] | None = None) -> int:
    """Parse a PostLinks.xml file and load it into Postgres."""
    parser = argparse.ArgumentParser(description="Load PostLinks.xml into post_links.")
    parser.add_argument("links", help="path to PostLinks.xml")
    parser.add_argument("--site", required=True, help="site key, e.g. devops or unix")
    parser.add_argument(
        "--dsn",
        default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
        help="Postgres connection string (default: DATABASE_URL or the local compose stack)",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    args = parser.parse_args(argv)

    stats = ParseStats()
    links = parse_post_links(args.links, args.site, stats=stats)
    with psycopg.connect(args.dsn, connect_timeout=5) as conn:
        inserted = load_post_links(conn, links, batch_size=args.batch_size)

    print(f"rows read:       {stats.rows_seen}")
    print(f"parsed:          {stats.parsed}")
    print(f"  linked:        {stats.link_types[LINK_LINKED]}")
    print(f"  duplicate:     {stats.link_types[LINK_DUPLICATE]}")
    print(f"malformed:       {stats.malformed} (sample ids: {stats.malformed_ids})")
    print(f"inserted (new):  {inserted}")
    print(f"already present: {stats.parsed - inserted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
