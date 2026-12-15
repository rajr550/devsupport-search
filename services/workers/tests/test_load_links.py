"""Tests for the post_links loader.

Database tests run in a throwaway schema and are skipped when Postgres is unreachable.
Set DATABASE_URL, or start the local stack with `docker compose up -d` in infra/.
"""

import os
import unittest
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
from psycopg import sql

from devsupport_workers.dump_parser import ParsedLink, parse_post_links
from devsupport_workers.load_links import DEFAULT_DATABASE_URL, _batched, load_post_links

REPO_ROOT = Path(__file__).parents[3]
MIGRATIONS = sorted((REPO_ROOT / "infra" / "postgres").glob("*.sql"))
LINKS = Path(__file__).parent / "fixtures" / "devops_postlinks_sample.xml"
DATABASE_URL = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


class BatchingTests(unittest.TestCase):
    """Batching needs no database."""

    def test_batches_have_the_requested_size(self) -> None:
        links = [ParsedLink("devops", i, 1, 1) for i in range(5)]
        self.assertEqual([len(batch) for batch in _batched(links, 2)], [2, 2, 1])

    def test_empty_input_yields_no_batches(self) -> None:
        self.assertEqual(list(_batched([], 3)), [])


class LoadPostLinksTests(unittest.TestCase):
    """Loader behavior against a real Postgres, using the project's migrations."""

    conn: psycopg.Connection
    schema: str

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.conn = psycopg.connect(DATABASE_URL, connect_timeout=2, autocommit=True)
        except psycopg.OperationalError as exc:
            raise unittest.SkipTest(f"Postgres not reachable: {exc}") from exc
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
        self.conn.execute("TRUNCATE post_links")

    def _count(self) -> int:
        row = self.conn.execute("SELECT count(*) FROM post_links").fetchone()
        assert row is not None
        return row[0]

    def test_loads_valid_rows(self) -> None:
        inserted = load_post_links(self.conn, parse_post_links(LINKS, "devops"))
        self.assertEqual(inserted, 3)
        rows = self.conn.execute(
            "SELECT post_id, related_post_id, link_type FROM post_links "
            "WHERE site = 'devops' ORDER BY post_id, related_post_id"
        ).fetchall()
        self.assertEqual(rows, [(3, 1, 3), (8, 1, 1), (8, 3, 3)])

    def test_second_load_is_a_no_op(self) -> None:
        load_post_links(self.conn, parse_post_links(LINKS, "devops"))
        again = load_post_links(self.conn, parse_post_links(LINKS, "devops"))
        self.assertEqual(again, 0)
        self.assertEqual(self._count(), 3)

    def test_tiny_batches_give_the_same_result(self) -> None:
        inserted = load_post_links(self.conn, parse_post_links(LINKS, "devops"), batch_size=1)
        self.assertEqual(inserted, 3)
        self.assertEqual(self._count(), 3)

    def test_repeated_row_in_one_batch_is_inserted_once(self) -> None:
        link = ParsedLink("devops", 1, 2, 3)
        self.assertEqual(load_post_links(self.conn, [link, link]), 1)
        self.assertEqual(self._count(), 1)

    def test_same_ids_on_different_sites_are_separate_rows(self) -> None:
        links = [ParsedLink("devops", 1, 2, 3), ParsedLink("unix", 1, 2, 3)]
        self.assertEqual(load_post_links(self.conn, links), 2)

    def test_failure_rolls_back_the_whole_load(self) -> None:
        def failing_links() -> Iterator[ParsedLink]:
            yield ParsedLink("devops", 1, 2, 3)
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            load_post_links(self.conn, failing_links(), batch_size=1)
        self.assertEqual(self._count(), 0)

    def test_rejects_invalid_batch_size(self) -> None:
        with self.assertRaises(ValueError):
            load_post_links(self.conn, [], batch_size=0)

    def test_attribution_migration_added_columns(self) -> None:
        rows = self.conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'posts' "
            "AND column_name IN ('content_license', 'owner_user_id', 'owner_display_name')"
        ).fetchall()
        self.assertEqual(
            {row[0] for row in rows}, {"content_license", "owner_user_id", "owner_display_name"}
        )


if __name__ == "__main__":
    unittest.main()
