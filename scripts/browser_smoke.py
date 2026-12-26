"""Run a local Chromium smoke check with an isolated, ephemeral browser profile."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def verify(browser, key, width):
    page = browser.new_page(viewport={"width": width, "height": 850})
    page.set_default_timeout(45000)
    errors = []
    page.on("pageerror", lambda err: errors.append(type(err).__name__))
    page.goto("http://127.0.0.1:8080/")
    page.get_by_role("button", name="Add key").click()
    page.locator("input[type=password]").fill(key)
    page.get_by_role("button", name="Save").click()
    page.get_by_role("button", name="Filters").click()
    page.get_by_label("Retriever").select_option("vector")
    page.get_by_label("Query").fill("Docker networking")
    page.get_by_role("button", name="Submit").click()
    page.locator("article h2 a").first.wait_for()
    assert key not in page.url
    assert page.locator("article footer a").last.get_attribute("href")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("button", name="Ask", exact=True).click()
    # Force local answers even when running against a Groq-enabled installation.
    page.evaluate("sessionStorage.setItem('ask-ai','off')")
    page.reload()
    assert not page.get_by_label("AI answers").is_checked()
    page.get_by_label("Query").fill("How can I find files owned by a particular user in Linux?")
    page.get_by_role("button", name="Submit").click()
    page.get_by_role("button", name="Yes", exact=True).wait_for()
    assert "q=" not in page.url
    page.locator(".answer-body p").first.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_label("Query").fill("What if I only want files larger than 100 MB?")
    with page.expect_response("**/v1/ask") as response:
        page.get_by_role("button", name="Submit").click()
    result = response.value.json()
    assert result["context_status"] == "follow_up" and result["usage"]["input_tokens"] == 0
    assert result["answer_type"] == "excerpt" and "-size" in result["answer"]
    if result["example_notice"]:
        page.locator(".example-notice").filter(has_text="100 MB").wait_for()
    page.locator("article.answer").nth(1).wait_for()
    page.locator(".turn").nth(1).locator(".answer-body").wait_for()
    page.wait_for_function(
        """() => {
        const latest = document.querySelectorAll('article.answer')[1].getBoundingClientRect();
        return latest.top < document.querySelector('.composer').getBoundingClientRect().top;
    }""",
        timeout=4000,
    )
    page.get_by_role("button", name="New chat").click()
    assert page.locator("article.answer").count() == 0
    page.get_by_label("Chats in this tab").select_option(index=1)
    page.locator("article.answer").nth(1).wait_for()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Clear chat").click()
    page.locator("article.answer").first.wait_for(state="detached")
    # Exercise the generated view without sending another question to the provider.
    sample = {
        "answer_type": "generated",
        "answer": "Use `find` for this search. [1]\n\n```\nfind /tmp -user sam\n```",
        "citations": [
            {
                "label": 1,
                "n": 1,
                "title": "Finding files",
                "url": "/about",
                "evidence": "To locate files use `find`.",
            }
        ],
        "timings_ms": {"total": 1},
        "results": [],
    }
    page.route(
        "**/v1/ask",
        lambda route: route.fulfill(
            content_type="application/json",
            body=json.dumps({**sample, "query_id": "sample"}),
        ),
    )
    page.evaluate("""Object.defineProperty(navigator, 'clipboard', {
        value: {writeText: async s => {window.copied = s;}}
    })""")
    page.get_by_label("Query").fill("How to find files?")
    page.get_by_role("button", name="Submit").click()
    page.get_by_role("button", name="Copy", exact=True).click()
    assert page.evaluate("window.copied") == "find /tmp -user sam"
    assert "```" not in page.locator("article.answer").inner_text()
    page.get_by_text("View supporting passage").click()
    page.get_by_text("To locate files", exact=False).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("link", name="About").click()
    page.get_by_role("heading", name="About this index").wait_for()
    assert not errors, errors
    page.close()
    print("Passed search, attribution, answer, about and width", width, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("key", type=Path)
    p.add_argument("--browser", default="chrome")
    args = p.parse_args()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel=args.browser, headless=True)
        for width in (1366, 390):
            verify(browser, args.key.read_text().strip(), width)
        browser.close()
