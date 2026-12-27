"""Check temporary threads without a provider credential."""

import json
import uuid

import pytest
import redis
from fastapi import HTTPException

from devsupport_api.conversations import TTL, prepare, session_key
from devsupport_api.main import Ask


class Store(dict):
    def set(self, k, v, nx, ex):
        assert nx and ex == 1800
        self.setdefault(k, v)

    def eval(self, script, n, name, before, state, ttl):
        assert n == 1 and ttl == TTL
        if self.get(name) != before:
            return 0
        self[name] = state
        return 1


@pytest.fixture
def chat():
    store = Store()
    thread = uuid.uuid4()

    def turn(q, user="alice", cid=thread, **kwargs):
        body = Ask(question=q, conversation_id=cid, **kwargs)
        ctx = prepare(body, user, lambda: store)
        ctx.save(body, {"query_id": str(uuid.uuid4()), "citations": [{"label": 10}]})
        return ctx

    return store, thread, turn


def test_bounded_followups(chat):
    store, cid, turn = chat
    root = "How do I find files owned by a user in Linux?"
    turn(root)
    q = "What if I only want files above 100 MB?"
    ctx = turn(q)
    assert ctx.query == root + " " + q
    assert ctx.status == "follow_up" and ctx.labels == [10]
    assert ctx.prompt.endswith(q)
    assert turn(q).query == ctx.query
    for i in range(12):
        ctx = turn(f"And under /tmp/{i}?")
        assert ctx.questions[0] == root and len(ctx.questions) <= 3
        assert len(ctx.query) <= 961
    state = json.loads(store[session_key("alice", cid)])
    assert "answer" not in state and len(state["questions"]) == 3
    assert turn("How do I stop Docker containers?").status == "new_topic"


def test_separate_session_site_user_and_privacy_mode(chat):
    _, _, turn = chat
    q = "And larger than 100 MB?"
    turn("How do I find files owned by someone?")
    assert turn(q, user="bob").query == q
    assert turn(q, cid=uuid.uuid4()).query == q
    assert turn(q, site="unix").query == q
    turn("How do I find a file?", use_ai=False)
    assert turn(q, use_ai=True).query == q


def test_private_and_long_input_never_reused(chat):
    store, cid, turn = chat
    for q in ("email me@example.org", "password=abc", "a " * 300):
        assert turn(q).status == "isolated"
        assert q not in store[session_key("alice", cid)]
        assert turn("Can you explain that?").status == "new_topic"


def test_expiry_and_delayed_response(chat):
    store, cid, turn = chat
    ctx = turn("How do I redirect stderr?")
    turn_id = json.loads(store[ctx.name])["turn"]
    with pytest.raises(HTTPException) as exc:
        turn("and stdout?", previous_turn=uuid.uuid4())
    assert exc.value.status_code == 409
    req = Ask(question="and stdout?", conversation_id=cid, previous_turn=turn_id)
    ctx = prepare(req, "alice", lambda: store)
    del store[ctx.name]
    ctx.save(req, {"query_id": str(uuid.uuid4()), "citations": []})
    assert ctx.status == "changed" and ctx.name not in store
    with pytest.raises(HTTPException) as exc:
        turn("And stdout?", previous_turn=turn_id)
    assert exc.value.status_code == 410


def test_without_redis():
    def offline():
        raise redis.ConnectionError

    body = Ask(question="How do I find files?", conversation_id=uuid.uuid4())
    assert prepare(body, "alice", offline).status == "unavailable"
    assert prepare(Ask(question=body.question), "alice", offline).status == "standalone"


def test_saved_followup_needs_fresh_sources(chat):
    _, _, turn = chat
    ctx = turn("And what about large files?", resume_questions=["Find files by owner"])
    assert ctx.status == "follow_up" and ctx.query.startswith("Find files by owner")
    assert not ctx.labels
    with pytest.raises(HTTPException) as error:
        turn("And now?", resume_questions=["unrelated context"])
    assert error.value.status_code == 409


def test_saved_context_limits():
    from pydantic import ValidationError

    for items in (["one"] * 4, ["a" * 481], [""]):
        with pytest.raises(ValidationError):
            Ask(question="and now?", resume_questions=items)
