"""Provider responses are simulated. Tests never read an operator key or spend quota."""

import json
import os
from contextlib import nullcontext
from types import SimpleNamespace

import httpx
import psycopg
import pytest
import redis

from devsupport_api import generation as g
from devsupport_api.conversations import prepare
from devsupport_api.main import Ask

QUOTE = "Use find to list the files owned by a user."
CODE = "find /tmp -user sam"
PASSAGES = [
    ({"label": 45, "url": "https://example.net/a/1"}, QUOTE + "\n" + CODE),
    ({"label": 55}, "The -size option filters files based on their size."),
]
SECTION = {
    "source": 1,
    "quote": QUOTE,
    "explanation": "Use \x60find\x60 in the target directory.",
    "code": CODE,
}
TOKEN = "gsk_" + "x" * 36


@pytest.fixture
def app(monkeypatch):
    for name in ("GROQ_API_KEY_FILE", "GROQ_API_KEY", "GROQ_FREE_CONFIRMED"):
        monkeypatch.delenv(name, raising=False)
    state = SimpleNamespace(
        calls=[], ledger=[], cache={}, status=200, sections=[SECTION], passages=PASSAGES
    )
    monkeypatch.setattr(g, "evidence", lambda *_: state.passages)
    monkeypatch.setattr(g, "reserve", lambda *_: "reservation")
    monkeypatch.setenv("GROQ_FREE_CONFIRMED", "1")
    monkeypatch.setenv("GROQ_API_KEY", TOKEN)

    def handle(request):
        state.calls.append(request)
        if state.status == 0:
            raise httpx.ReadTimeout("offline")
        content = json.dumps({"sections": state.sections})
        return httpx.Response(
            state.status,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"prompt_tokens": 300, "completion_tokens": 100},
            },
        )

    real = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle), **kw)
    )

    def lock(k, v, nx, ex):
        assert nx and ex == 30
        if k in state.cache:
            return False
        state.cache[k] = v
        return True

    state.store = SimpleNamespace(
        get=state.cache.get, set=lock, setex=lambda k, ttl, v: state.cache.update({k: v})
    )
    db = SimpleNamespace(execute=lambda sql, args: state.ledger.append(args))
    state.ask = lambda question="List files by owner", user="demo", version=1: g.respond(
        question, [], user, version, lambda: state.store, lambda: nullcontext(db)
    )
    return state


def test_size_notice():
    q = "Can I limit it to files larger than 100 MB?"
    assert "100 MB" in g.example_notice(q, [{"evidence": "find . -size +10000k"}])
    assert not g.example_notice(q, [{"evidence": "Files over 100MB."}])
    assert not g.example_notice("How do I list files?", [{"evidence": "find ."}])
    assert not g.example_notice(q, [])


def test_local_chat_skips_provider_and_budget(app, monkeypatch):
    def fail(*_):
        pytest.fail("local-only request reserved Groq budget")

    monkeypatch.setattr(g, "reserve", fail)
    data = g.respond("find files", [], "alice", 1, lambda: app.store, None, False)
    assert data["generation_status"] == "local_only" and not app.calls


def test_followup_uses_one_call_and_reuses_verified_result(app):
    import uuid

    cid, last = uuid.uuid4(), uuid.uuid4()
    app.store.get = lambda _: json.dumps(
        {
            "turn": str(last),
            "questions": ["List files by owner"],
            "labels": [45],
            "use_ai": True,
        }
    )
    body = Ask(conversation_id=cid, previous_turn=last, question="And how about in /tmp?")
    ctx = prepare(body, "demo", lambda: app.store)
    assert not app.calls
    app.store.get = app.cache.get
    for expected in ("generated", "hit"):
        result = g.respond(
            ctx.query,
            [],
            "demo",
            1,
            lambda: app.store,
            lambda: nullcontext(SimpleNamespace(execute=lambda *_: None)),
            True,
            ctx.prompt,
        )
        assert result["generation_status"] == expected
    (request,) = app.calls
    msg = json.loads(json.loads(request.content)["messages"][1]["content"])
    assert "List files by owner" in msg["question"] and body.question in msg["question"]
    assert str(cid) not in msg["question"] and len(msg["sources"]) <= 3


def test_opt_in(app, monkeypatch, tmp_path):
    monkeypatch.delenv("GROQ_FREE_CONFIRMED")
    assert app.ask()["generation_status"] == "extractive"
    monkeypatch.setenv("GROQ_FREE_CONFIRMED", "1")
    path = tmp_path / "test.key"
    monkeypatch.setenv("GROQ_API_KEY_FILE", str(path))
    assert app.ask()["answer_type"] == "excerpt"
    path.write_text("invalid")
    assert not g.secret() and not app.calls
    path.write_text(TOKEN + "\n")
    assert g.secret() == TOKEN


def test_generated_and_reused(app):
    app.sections.append(
        dict(
            SECTION,
            source=2,
            quote=PASSAGES[1][1],
            code="",
            explanation="Filter the results by size.",
        )
    )
    app.sections.append(SECTION)
    result = app.ask()
    assert result["answer_type"] == "generated"
    assert [s["n"] for s in result["citations"]] == [1, 2]
    assert result["answer"].count("[1]") == 2 and "[2]" in result["answer"]
    assert CODE in result["answer"] and TOKEN not in json.dumps(result)
    assert app.ledger == [(400, "reservation")]
    (request,) = app.calls
    assert request.url == g.ENDPOINT and request.headers["Authorization"] == "Bearer " + TOKEN
    body = json.loads(request.content)
    assert (
        body["model"] == "openai/gpt-oss-120b" and body["response_format"]["json_schema"]["strict"]
    )
    assert b"example.net" not in request.content and b"demo" not in request.content
    assert app.ask()["answer_cache"] == "hit" and len(app.calls) == 1
    assert app.ask(user="other")["answer_cache"] == "miss"
    assert app.ask(version=2)["answer_cache"] == "miss"
    assert len(app.calls) == 3
    for key in list(app.cache):
        if not key.endswith("pending"):
            app.cache[key] = '[{"source":100}]'
    assert app.ask()["answer_type"] == "excerpt"


@pytest.mark.parametrize(
    "change",
    [
        {"source": 0},
        {"source": 3},
        {"source": True},
        {"quote": "Fabricated text in the source."},
        {"code": "find /tmp"},
        {"code": "find /tmp -delete"},
        {"explanation": "Use \x60sudo\x60."},
        {"explanation": "Fake [3]"},
        {"explanation": "Click https://example.net"},
        {"explanation": "<script>bad</script>"},
    ],
)
def test_reject_unsupported(app, change):
    app.sections = [{**SECTION, **change}]
    result = app.ask()
    assert result["generation_status"] == "unsupported"
    assert result["answer"] == PASSAGES[0][1] + "\n\n[1]"


@pytest.mark.parametrize("status", [0, 401, 429, 503])
def test_outage(app, status):
    app.status = status
    assert app.ask()["answer_type"] == "excerpt"
    if status:
        assert app.ask("different")["generation_status"] == "cooldown"
    assert len(app.calls) == 1


def test_closed_when_accounting_unavailable(app, monkeypatch):
    monkeypatch.setattr(g, "reserve", lambda *_: None)
    assert app.ask()["generation_status"] == "budget"
    assert app.ask()["generation_status"] == "pending"

    def broken(*_):
        raise redis.ConnectionError

    app.store.get = broken
    assert app.ask()["generation_status"] == "unavailable"
    assert not app.calls


def test_privacy_and_abstention(app):
    for question in ("user@example.org", "password=abc", TOKEN, "192.168.1.2", "host.local"):
        assert app.ask(question)["generation_status"] == "private_input"
    app.passages = [({"label": 20}, "Contact a@private.test")]
    assert app.ask()["generation_status"] == "private_input"
    app.passages = []
    assert app.ask()["abstained"] and not app.calls


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="Needs Postgres")
def test_rolling_budget():
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
        # Use only this connection's temporary schema, even if a live app has a ledger.
        db.execute("SET search_path TO pg_temp")
        db.execute("""CREATE TEMP TABLE groq_budget(id uuid PRIMARY KEY,
            ts timestamptz DEFAULT clock_timestamp(),user_id text,tokens int)""")

        def hold(user="one", tokens=100):
            return g.reserve(lambda: nullcontext(db), user, tokens)

        assert all(hold() for _ in range(4))
        assert not hold() and not hold("two", 6601)
        assert all(hold("two") for _ in range(4)) and not hold("three")
        db.execute("UPDATE groq_budget SET ts=now()-interval '25 hours'")
        assert hold() and db.execute("SELECT count(*) FROM groq_budget").fetchone() == (1,)
        db.execute("UPDATE groq_budget SET tokens=160000,ts=now()-interval '2 hours'")
        assert not hold()
        db.execute("TRUNCATE groq_budget")
        db.execute("""INSERT INTO groq_budget SELECT gen_random_uuid(),now()-interval '1 hour',
                   'one',1 FROM generate_series(1,20)""")
        assert not hold() and hold("two")
        db.execute("""INSERT INTO groq_budget SELECT gen_random_uuid(),now()-interval '1 hour',
                   'other',1 FROM generate_series(1,59)""")
        assert not hold("three")
