"""Unit tests for token-aware, code-preserving chunking."""

import unittest
from pathlib import Path

from devsupport_workers.chunking import MAX_TOKENS, chunk_post, get_tokenizer
from devsupport_workers.cleaning import content_hash, html_to_text, scrub_pii
from devsupport_workers.dump_parser import parse_posts

MESSY_FIXTURE = Path(__file__).parent / "fixtures" / "devops_messy_posts.xml"


class ChunkingTests(unittest.TestCase):
    """Verify token budgets, code block preservation, and determinism."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tokenizer = get_tokenizer()

    def test_question_chunk_zero_includes_title_and_body_while_answer_is_standalone(self) -> None:
        q_chunks = chunk_post(
            site="devops",
            post_id=101,
            version=1,
            post_type=1,
            title="How to cache pip in Docker?",
            body_text="Use BuildKit cache mounts in your Dockerfile.",
            tokenizer=self.tokenizer,
        )
        self.assertEqual(len(q_chunks), 1)
        self.assertEqual(q_chunks[0].chunk_id, "devops:101:1:0")
        self.assertIn("How to cache pip in Docker?", q_chunks[0].text)
        self.assertIn("Use BuildKit cache mounts", q_chunks[0].text)

        a_chunks = chunk_post(
            site="devops",
            post_id=102,
            version=1,
            post_type=2,
            title="Ignored Title",
            body_text="Mount /root/.cache/pip during RUN.",
            tokenizer=self.tokenizer,
        )
        self.assertEqual(len(a_chunks), 1)
        self.assertEqual(a_chunks[0].chunk_id, "devops:102:1:0")
        self.assertNotIn("Ignored Title", a_chunks[0].text)

    def test_code_block_under_max_is_never_split(self) -> None:
        intro = " ".join(["Configure Kubernetes deployment carefully."] * 35)
        code = "```\n" + "\n".join(f"env_var_{i}=value_{i}" for i in range(25)) + "\n```"
        outro = " ".join(["Verify pod readiness probes afterward."] * 30)
        body = f"{intro}\n\n{code}\n\n{outro}"

        chunks = chunk_post(
            site="devops",
            post_id=200,
            version=1,
            post_type=2,
            title=None,
            body_text=body,
            tokenizer=self.tokenizer,
        )
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(any(code in c.text for c in chunks))
        for chunk in chunks:
            self.assertLessEqual(chunk.token_count, MAX_TOKENS)
            self.assertEqual(chunk.text.count("```") % 2, 0)

    def test_oversized_code_block_splits_by_lines_under_hard_max(self) -> None:
        code = "```\n" + "\n".join(f"kubectl set env deploy/app KEY_{i}=VAL_{i}" for i in range(80))
        code += "\n```"
        chunks = chunk_post(
            site="devops",
            post_id=201,
            version=1,
            post_type=2,
            title=None,
            body_text=code,
            tokenizer=self.tokenizer,
        )
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(chunk.token_count, MAX_TOKENS)
            self.assertTrue(chunk.text.startswith("```"))
            self.assertTrue(chunk.text.endswith("```"))

    def test_long_prose_splits_with_overlap_and_is_deterministic(self) -> None:
        paras = [
            f"Paragraph {i}: " + " ".join(["Deploy containers safely with rolling updates."] * 16)
            for i in range(6)
        ]
        body = "\n\n".join(paras)
        first = chunk_post(
            site="devops",
            post_id=202,
            version=2,
            post_type=1,
            title="Rolling update strategy",
            body_text=body,
            tokenizer=self.tokenizer,
        )
        second = chunk_post(
            site="devops",
            post_id=202,
            version=2,
            post_type=1,
            title="Rolling update strategy",
            body_text=body,
            tokenizer=self.tokenizer,
        )
        self.assertEqual(first, second)
        self.assertGreater(len(first), 2)
        for idx, chunk in enumerate(first):
            self.assertEqual(chunk.chunk_idx, idx)
            self.assertEqual(chunk.chunk_id, f"devops:202:2:{idx}")
            self.assertLessEqual(chunk.token_count, MAX_TOKENS)
            self.assertEqual(chunk.content_hash, content_hash(chunk.text))

    def test_empty_text_produces_no_chunks(self) -> None:
        self.assertEqual(
            chunk_post(
                site="devops",
                post_id=203,
                version=1,
                post_type=2,
                title=None,
                body_text="   ",
                tokenizer=self.tokenizer,
            ),
            [],
        )

    def test_chunks_25_real_messy_posts_within_hard_max(self) -> None:
        posts = list(parse_posts(MESSY_FIXTURE, "devops"))
        self.assertEqual(len(posts), 25)
        for post in posts:
            body, _ = scrub_pii(html_to_text(post.body_html))
            title, _ = scrub_pii(post.title) if post.title else (None, 0)
            chunks = chunk_post(
                site="devops",
                post_id=post.post_id,
                version=1,
                post_type=post.post_type,
                title=title,
                body_text=body,
                tokenizer=self.tokenizer,
            )
            self.assertGreaterEqual(len(chunks), 1)
            for idx, chunk in enumerate(chunks):
                self.assertEqual(chunk.chunk_idx, idx)
                self.assertGreater(chunk.token_count, 0)
                self.assertLessEqual(chunk.token_count, MAX_TOKENS)


if __name__ == "__main__":
    unittest.main()
