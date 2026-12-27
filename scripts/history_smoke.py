"""Exercise local-only history in a fresh, disposable Chrome profile."""

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def verify(browser, key, width):
    page = browser.new_page(viewport={"width": width, "height": 840})
    page.set_default_timeout(12000)
    calls = []
    errors = []
    page.on("pageerror", lambda e: errors.append(type(e).__name__))
    page.on(
        "request",
        lambda r: (
            calls.append(r.post_data_json)
            if r.url.endswith("/v1/ask") and r.method == "POST"
            else None
        ),
    )

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def local_ask(q):
        assert not page.get_by_label("AI answers").is_checked()
        page.get_by_label("Query").fill(q)
        with page.expect_response("**/v1/ask", timeout=45000) as result:
            button("Submit").click()
        data = result.value.json()
        assert result.value.ok and data["usage"]["input_tokens"] == 0
        return data

    page.goto("http://127.0.0.1:8080/?mode=ask")
    page.evaluate("sessionStorage.setItem('ask-ai','off')")
    page.reload()
    button("Add key").click()
    page.locator("input[type=password]").fill(key)
    button("Save").click()
    root = "How can I find files owned by a particular user in Linux?"
    first = local_ask(root)
    assert first["history_allowed"], first["context_status"]
    # A rejected write must leave the temporary transcript available for retry.
    page.evaluate("""() => {
        window.realOpen = indexedDB.open;
        indexedDB.open = () => { throw new DOMException("blocked", "SecurityError"); };
    }""")
    page.once("dialog", lambda d: d.accept())
    button("Save chat").click()
    page.get_by_text("Not saved.", exact=False).wait_for()
    assert page.locator(".turn").count() == 1
    page.evaluate("() => { indexedDB.open = window.realOpen; }")
    page.once("dialog", lambda d: d.accept())
    button("Save chat").click()
    page.locator(".saved-title").wait_for()
    assert await_store_counts(page) == [1, 1]
    page.evaluate("sessionStorage.setItem('key','separate-test-scope')")
    page.reload()
    button("History").click()
    page.get_by_text("Use Save chat", exact=False).wait_for()
    page.evaluate("k => sessionStorage.setItem('key', k)", key)
    page.reload()
    assert page.locator(".turn").count() == 0
    button("History").click()
    page.locator(".history-open").wait_for()
    page.once("dialog", lambda d: d.accept("Linux ownership"))
    button("Rename chat").click()
    page.get_by_text("Linux ownership", exact=True).wait_for()
    page.get_by_label("Search saved chats").fill("absent")
    assert page.locator(".history-open").count() == 0
    page.get_by_label("Search saved chats").fill("ownership")
    with page.expect_download() as download:
        button("Export chat").click()
    raw = download.value.path().read_text(encoding="utf-8")
    assert key not in raw and "Authorization" not in raw and "gsk_" not in raw
    saved = json.loads(raw)["turns"][0]["data"]
    assert saved["results"] == [] and saved["citations"][0]["url"] == first["citations"][0]["url"]
    assert page.evaluate("document.querySelector('dialog').scrollWidth <= innerWidth")
    page.locator(".history-open").click()
    page.locator(".turn").wait_for()
    assert len(calls) == 1
    nxt = local_ask("What if I only want files larger than 100 MB?")
    assert nxt["context_status"] == "follow_up" and "-size" in nxt["answer"]
    assert calls[1]["resume_questions"] == [root] and "previous_turn" not in calls[1]
    assert calls[1]["conversation_id"] != calls[0]["conversation_id"]
    page.locator(".turn").nth(1).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.reload()
    button("History").click()
    page.get_by_text("2 turns").wait_for()
    page.once("dialog", lambda d: d.accept())
    button("Delete chat").click()
    page.locator(".history-open").wait_for(state="detached")
    page.reload()
    button("History").click()
    page.get_by_text("Use Save chat", exact=False).wait_for()
    assert len(calls) == 2 and not any(q["use_ai"] for q in calls) and not errors
    # Confirm that both stores were cleared, including the saved answer text.
    assert await_store_counts(page) == [0, 0, 0, 0]
    print("History checks passed", width, flush=True)
    page.close()


def await_store_counts(page):
    return page.evaluate("""async () => {
      const counts = [];
      const read = req => new Promise((resolve, reject) => {
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
      for (const { name } of await indexedDB.databases()) {
        if (!name.startsWith("devsupport-chats-")) continue;
        const db = await read(indexedDB.open(name));
        for (const store of ["threads", "turns"]) {
          counts.push(await read(db.transaction(store).objectStore(store).count()));
        }
        db.close();
      }
      return counts;
    }""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("key", type=Path)
    args = parser.parse_args()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        for width in (1366, 390):
            verify(browser, args.key.read_text().strip(), width)
        browser.close()
