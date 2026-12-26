"""Exercise HTTP wiring and failures without service credentials or model downloads."""

import uuid
from types import SimpleNamespace

import pytest
import redis
from fastapi.testclient import TestClient

from devsupport_api import main
from devsupport_retrieval import answers, search
from devsupport_retrieval.ranking import fuse


class StubDB:
    owner = "owner"
    rowcount = 1
    limit = 2

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params):
        if "INSERT INTO query_log" in sql:
            self.logged = params
        if "INSERT INTO feedback" in sql:
            self.rowcount = int(params[-1] == self.owner)
        return self

    def fetchone(self):
        return (self.owner, self.limit) if self.owner else None


@pytest.fixture()
def local(monkeypatch):
    db = StubDB()
    entries = {}
    cache = SimpleNamespace(
        eval=lambda *_: 1, get=entries.get, setex=lambda key, ttl, v: entries.update({key: v})
    )
    main.buckets.clear()
    monkeypatch.setattr(main, "cache", lambda: cache)
    monkeypatch.setattr(main, "connect", lambda: db)
    monkeypatch.setattr(search, "retrieve", lambda *_: ([(3, 1, {})], []))
    monkeypatch.setattr(
        search, "hydrate", lambda *_: [{"label": 3, "snippet": "hello", "sources": {}}]
    )
    with TestClient(main.app, headers={"Authorization": "Bearer test"}) as client:
        yield client, db, cache


def test_invalid_and_revoked(local):
    c, db, _ = local
    assert c.post("/v1/search", json={"query": "   "}).status_code == 422
    db.owner = None
    r = c.post("/v1/search", json={"query": "hello"})
    assert r.status_code == 401 and r.headers["X-Request-Id"] == r.json()["error"]["request_id"]


def test_rehydrate_cache_and_mask(local, monkeypatch):
    c, db, _ = local
    payload = {"query": "hello me@example.com", "rerank": False}
    hit = c.post("/v1/search", json=payload).json()
    assert hit["results"][0]["highlights"] == [[0, 5]]
    assert "me@example.com" not in db.logged[3]
    monkeypatch.setattr(search, "hydrate", lambda *_: [])
    again = c.post("/v1/search", json=payload).json()
    assert again["cache"] == "hit" and again["results"] == []
    assert hit["query_id"] != again["query_id"]


def test_local_limit(local, monkeypatch):
    c, _, cache = local

    def offline(*args):
        raise redis.ConnectionError

    monkeypatch.setattr(cache, "eval", offline)
    body = {"query": "docker", "rerank": False}
    r = c.post("/v1/search", json=body)
    assert r.status_code == 200 and r.headers["X-Degraded"] == "redis"
    r = c.post("/v1/search", json=body)
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_feedback_scoped(local, monkeypatch):
    c, db, _ = local
    body = {"rating": 1, "query_id": str(uuid.uuid4())}
    assert c.post("/v1/feedback", json=body).status_code == 204
    monkeypatch.setattr(main, "authorize", lambda _: "other")
    assert c.post("/v1/feedback", json=body).status_code == 404


def test_ask_fallback(local, monkeypatch):
    c, _, _ = local

    def unavailable(*args):
        raise TimeoutError

    monkeypatch.setattr(search, "reorder", unavailable)
    monkeypatch.setattr(main, "answer", unavailable)
    r = c.post("/v1/ask", json={"question": "docker", "stream": True})
    assert "event: final" in r.text and '"abstained": true' in r.text
    assert r.headers["X-Degraded"] == "llm,reranker"


def test_retrieval_failover(monkeypatch):
    def unavailable(*args):
        raise ConnectionError

    monkeypatch.setattr(search, "semantic", unavailable)
    monkeypatch.setattr(search, "bm25", lambda *_: [(1, 4)])
    results, failed = search.retrieve("test", None, "hybrid")
    assert failed == ["vector"] and results[0][0] == 1
    with pytest.raises(ConnectionError):
        search.retrieve("test", None, "vector")


def test_fusion():
    assert [i for i, *_ in fuse([(2, 10), (3, 8)], [(1, 0.9), (3, 0.7)])] == [3, 1, 2]


@pytest.mark.parametrize("choice", ["[1]", "[0]", "[8]", "untrusted text [1]"])
def test_answer_trust_boundary(monkeypatch, choice):
    monkeypatch.setenv("DS_LLM_ENABLED", "1")
    monkeypatch.setattr(answers, "generate", lambda prompt: (choice, {}))
    monkeypatch.setattr(answers, "rerank", lambda q, parts: [5] * len(parts))
    snippet = "Use the official container image."
    item = dict(
        snippet=snippet,
        label=1,
        sources={"rerank_score": 2},
        content_license="CC BY-SA 4.0",
        post_type=2,
        license_url="https://creativecommons.org/licenses/by-sa/4.0/",
    )
    out = answers.answer("How?", [item, {**item, "label": 2}])
    if choice == "[1]":
        assert out["answer"] == snippet + " [1]" and out["citations"][0]["n"] == 1
    else:
        assert out["abstained"] and not out["citations"]
    item["post_type"] = 1
    assert answers.answer("How?", [item])["abstained"]
    item["post_type"] = 2
    item["sources"]["rerank_score"] = -1
    assert answers.answer("How?", [item])["abstained"]


def test_excerpts_hold_command():
    text = "To list files in this directory use\n\n```\nls -la\n```\n\nThis includes hidden files."
    assert next(answers.excerpts(text)) == text
    assert not list(answers.excerpts("Try this:\n\n```\nunfinished"))


def test_reject_wrong_scope(monkeypatch):
    q = "How do I list all Docker containers?"
    snippet = "To show only running web containers, use docker ps --filter name=web."
    monkeypatch.setenv("DS_LLM_ENABLED", "1")
    monkeypatch.setattr(answers, "rerank", lambda q, parts: [9] * len(parts))
    item = dict(
        label=22,
        post_type=2,
        license_url="https://creativecommons.org/licenses/by-sa/4.0/",
        sources={"rerank_score": 8},
        snippet=snippet,
    )
    assert answers.answer(q, [item])["abstained"]
    item["snippet"] = "Use docker ps --all to include stopped containers."
    response = answers.answer(q, [item])
    assert response["answer"] == item["snippet"] + " [1]"
    assert not answers.compatible("Redirect stderr in bash", "With zsh only, use multios.")
