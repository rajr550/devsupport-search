"""Unit tests for the Stack Exchange dump parser."""

import inspect
import io
import unittest
from datetime import UTC, datetime
from pathlib import Path

from devsupport_workers.dump_parser import (
    ANSWER,
    QUESTION,
    ParsedPost,
    ParseStats,
    main,
    parse_post_links,
    parse_posts,
    parse_tags,
    parse_timestamp,
    summarize,
)

FIXTURES = Path(__file__).parent / "fixtures"
POSTS = FIXTURES / "devops_posts_sample.xml"
LINKS = FIXTURES / "devops_postlinks_sample.xml"


def _posts_by_id(**kwargs) -> dict[int, ParsedPost]:
    return {post.post_id: post for post in parse_posts(POSTS, "devops", **kwargs)}


class HelperTests(unittest.TestCase):
    """Tags and timestamps."""

    def test_parse_tags_handles_hyphens_dots_and_plus(self) -> None:
        self.assertEqual(parse_tags("<docker><ci-cd>"), ["docker", "ci-cd"])
        self.assertEqual(parse_tags("<c++><.net>"), ["c++", ".net"])
        self.assertEqual(parse_tags("|linux|ci-cd|c++|.net|"), ["linux", "ci-cd", "c++", ".net"])

    def test_parse_tags_empty_inputs(self) -> None:
        self.assertEqual(parse_tags(None), [])
        self.assertEqual(parse_tags(""), [])

    def test_parse_timestamp_is_utc_aware(self) -> None:
        parsed = parse_timestamp("2017-02-28T16:47:57.887")
        self.assertEqual(parsed, datetime(2017, 2, 28, 16, 47, 57, 887000, tzinfo=UTC))
        self.assertIsNotNone(parsed.tzinfo)


class ParsePostsTests(unittest.TestCase):
    """Posts.xml parsing, filtering and error handling."""

    def test_keeps_only_questions_and_answers(self) -> None:
        posts = _posts_by_id()
        self.assertEqual(sorted(posts), [1, 2, 3, 7, 8])
        self.assertEqual(
            sorted(p.post_id for p in posts.values() if p.post_type == QUESTION), [1, 3, 8]
        )
        self.assertEqual(sorted(p.post_id for p in posts.values() if p.post_type == ANSWER), [2, 7])

    def test_question_fields(self) -> None:
        question = _posts_by_id()[1]
        self.assertEqual(question.site, "devops")
        self.assertEqual(question.title, "How to cache Docker layers in CI?")
        self.assertEqual(question.tags, ["docker", "ci-cd"])
        self.assertEqual(question.accepted_answer_id, 2)
        self.assertIsNone(question.parent_id)
        self.assertEqual(question.score, 12)
        self.assertEqual(question.owner_user_id, 10)
        self.assertEqual(question.content_license, "CC BY-SA 3.0")
        self.assertEqual(question.created_at, datetime(2017, 3, 1, 10, 15, 30, 123000, tzinfo=UTC))
        self.assertEqual(question.edited_at, datetime(2017, 3, 2, 8, 0, 0, 500000, tzinfo=UTC))

    def test_body_keeps_html_code_blocks_and_newlines(self) -> None:
        body = _posts_by_id()[1].body_html
        self.assertIn("<code>docker build</code>", body)
        self.assertIn("<pre><code>FROM python:3.11\nRUN pip install", body)

    def test_answer_fields(self) -> None:
        answer = _posts_by_id()[2]
        self.assertEqual(answer.parent_id, 1)
        self.assertIsNone(answer.title)
        self.assertEqual(answer.tags, [])
        self.assertIsNone(answer.edited_at)
        self.assertIsNone(answer.accepted_answer_id)

    def test_deleted_user_has_display_name_but_no_user_id(self) -> None:
        posts = _posts_by_id()
        self.assertIsNone(posts[3].owner_user_id)
        self.assertEqual(posts[3].owner_display_name, "former member")
        self.assertIsNone(posts[3].accepted_answer_id)
        self.assertEqual(posts[7].owner_display_name, "Some Person")

    def test_negative_score_and_entities_and_unicode(self) -> None:
        posts = _posts_by_id()
        self.assertEqual(posts[7].score, -1)
        self.assertEqual(posts[8].title, "Café build servers & make -j hang")
        self.assertIn("Café &amp; build servers", posts[8].body_html)
        self.assertEqual(posts[8].tags, ["c++", ".net", "make"])

    def test_stats_count_skipped_and_malformed_rows(self) -> None:
        stats = ParseStats()
        list(parse_posts(POSTS, "devops", stats=stats))
        self.assertEqual(stats.rows_seen, 10)
        self.assertEqual(stats.parsed, 5)
        self.assertEqual(dict(stats.skipped_by_type), {4: 1, 5: 1, 6: 1})
        self.assertEqual(stats.malformed, 2)
        self.assertEqual(stats.malformed_ids, ["9", "10"])

    def test_custom_post_types_filter(self) -> None:
        questions_only = _posts_by_id(post_types=frozenset({QUESTION}))
        self.assertEqual(sorted(questions_only), [1, 3, 8])

    def test_is_lazy_and_accepts_file_objects(self) -> None:
        stream = io.BytesIO(POSTS.read_bytes())
        generator = parse_posts(stream, "devops")
        self.assertTrue(inspect.isgenerator(generator))
        self.assertEqual(next(generator).post_id, 1)


class ParsePostLinksTests(unittest.TestCase):
    """PostLinks.xml parsing."""

    def test_counts_link_types_and_skips_malformed_rows(self) -> None:
        stats = ParseStats()
        links = list(parse_post_links(LINKS, "devops", stats=stats))
        self.assertEqual(len(links), 3)
        self.assertEqual(stats.rows_seen, 4)
        self.assertEqual(stats.malformed, 1)
        self.assertEqual(stats.link_types[1], 1)
        self.assertEqual(stats.link_types[3], 2)

    def test_link_fields(self) -> None:
        first = next(parse_post_links(LINKS, "devops"))
        self.assertEqual((first.post_id, first.related_post_id, first.link_type), (3, 1, 3))
        self.assertEqual(first.site, "devops")


class SummaryTests(unittest.TestCase):
    """The summary used to check counts against a real dump."""

    def test_summarize_fixture(self) -> None:
        result = summarize(POSTS, "devops", LINKS)
        self.assertEqual(result["rows_seen"], 10)
        self.assertEqual(result["parsed"], 5)
        self.assertEqual(result["questions"], 3)
        self.assertEqual(result["answers"], 2)
        self.assertEqual(result["malformed"], 2)
        self.assertEqual(
            result["first_created"], datetime(2017, 3, 1, 10, 15, 30, 123000, tzinfo=UTC)
        )
        self.assertEqual(
            result["last_created"], datetime(2019, 1, 15, 23, 59, 59, 999000, tzinfo=UTC)
        )
        self.assertEqual(result["licenses"], {"CC BY-SA 3.0": 2, "CC BY-SA 4.0": 3})
        self.assertEqual(result["links"]["duplicate"], 2)
        self.assertEqual(result["links"]["linked"], 1)

    def test_main_returns_zero(self) -> None:
        self.assertEqual(main([str(POSTS), "--links", str(LINKS), "--site", "devops"]), 0)


if __name__ == "__main__":
    unittest.main()
