"""Unit tests for HTML cleaning, PII scrubbing, and content hashing."""

import hashlib
import unittest
from pathlib import Path

from devsupport_workers.cleaning import content_hash, html_to_text, scrub_pii
from devsupport_workers.dump_parser import parse_posts

MESSY_FIXTURE = Path(__file__).parent / "fixtures" / "devops_messy_posts.xml"


class HtmlToTextTests(unittest.TestCase):
    """Verify HTML normalization and structure preservation."""

    def test_drops_script_and_style_and_keeps_code_blocks_intact(self) -> None:
        html = (
            "<style>body { color: red; }</style>"
            "<p>Use   <code>docker   build</code>  to test:</p>"
            "<pre><code>FROM python:3.11\n"
            "  RUN   pip install -r reqs.txt\n"
            "</code></pre>"
            "<script>alert('xss')</script>"
        )
        cleaned = html_to_text(html)
        self.assertNotIn("color: red", cleaned)
        self.assertNotIn("alert", cleaned)
        self.assertIn("Use `docker build` to test:", cleaned)
        self.assertIn("```\nFROM python:3.11\n  RUN   pip install -r reqs.txt\n```", cleaned)

    def test_preserves_links_images_lists_tables_and_entities(self) -> None:
        html = (
            "<p>See the <a href='https://example.com'>official docs</a> &amp; "
            "<img src='x.png' alt='architecture diagram'>.</p>"
            "<ul><li><p>First   item</p></li><li>Second item</li></ul>"
            "<table><thead><tr><th>Port</th><th>Service</th></tr></thead>"
            "<tbody><tr><td>5432</td><td>Postgres</td></tr></tbody></table>"
        )
        cleaned = html_to_text(html)
        self.assertIn("See the official docs & architecture diagram.", cleaned)
        self.assertIn("- First item\n- Second item", cleaned)
        self.assertIn("Port | Service\n5432 | Postgres", cleaned)

    def test_nfkc_normalization_outside_code_blocks(self) -> None:
        html = "<p>ﬁle   ｎａｍｅ</p><pre><code>  keep  spaces  </code></pre>"
        cleaned = html_to_text(html)
        self.assertIn("file name", cleaned)
        self.assertIn("```\n  keep  spaces  \n```", cleaned)


class ScrubPiiTests(unittest.TestCase):
    """Verify PII and secret masking without breaking IPs or hostnames."""

    def test_masks_emails_phones_and_secrets_while_keeping_ips_and_hosts(self) -> None:
        text = (
            "Connect from 192.168.10.25 or db-1.prod.internal:5432. "
            "Contact admin@example.com or +1 (555) 234-5678. "
            "Do not leak AKIAIOSFODNN7EXAMPLE or ghp_1234567890abcdef1234567890abcdef1234 "
            "or token X9kL2mP8qR4vW7zA1cB5nM3jH6gF0dS9."
        )
        scrubbed, count = scrub_pii(text)
        self.assertEqual(count, 5)
        self.assertIn("192.168.10.25", scrubbed)
        self.assertIn("db-1.prod.internal:5432", scrubbed)
        self.assertNotIn("admin@example.com", scrubbed)
        self.assertNotIn("234-5678", scrubbed)
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", scrubbed)
        self.assertNotIn("ghp_1234567890abcdef1234567890abcdef1234", scrubbed)
        self.assertNotIn("X9kL2mP8qR4vW7zA1cB5nM3jH6gF0dS9", scrubbed)

    def test_keeps_dates_ports_and_service_names(self) -> None:
        text = "On 2024-03-31 frappe_docker_erpnext-worker-default_1 hit 10.0.0.5:6379."
        scrubbed, count = scrub_pii(text)
        self.assertEqual(count, 0)
        self.assertEqual(scrubbed, text)


class ContentHashAndRealPostsTests(unittest.TestCase):
    """Verify content hashing and run cleaning across 25 real messy DevOps posts."""

    def test_content_hash_is_sha256_digest(self) -> None:
        digest = content_hash("hello devsupport")
        self.assertEqual(len(digest), 32)
        self.assertEqual(digest, hashlib.sha256(b"hello devsupport").digest())

    def test_cleans_25_real_messy_posts(self) -> None:
        posts = list(parse_posts(MESSY_FIXTURE, "devops"))
        self.assertEqual(len(posts), 25)
        for post in posts:
            cleaned = html_to_text(post.body_html)
            self.assertTrue(cleaned, f"post {post.post_id} cleaned to empty text")
            if "<pre>" in post.body_html:
                self.assertIn("```", cleaned, f"post {post.post_id} lost code fence")
            scrubbed, _ = scrub_pii(cleaned)
            self.assertTrue(scrubbed)


if __name__ == "__main__":
    unittest.main()
