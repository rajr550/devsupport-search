"""Run a local Chromium smoke check with an isolated, ephemeral browser profile."""

import argparse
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
    page.get_by_label("Query").fill("What is DevOps?")
    page.get_by_role("button", name="Submit").click()
    page.get_by_role("button", name="Yes", exact=True).wait_for()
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
