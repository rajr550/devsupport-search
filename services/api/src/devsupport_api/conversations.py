"""Short-lived Ask context, independent of the browser's opt-in saved transcripts."""

import json
import re
from dataclasses import dataclass, field

import redis
from fastapi import HTTPException

from devsupport_api.generation import sensitive

TTL = 1800
# Do not let an overlapping turn or a delayed request overwrite a newer context.
SAVE = """
if redis.call('GET',KEYS[1]) == ARGV[1] then
    redis.call('SET',KEYS[1],ARGV[2],'EX',ARGV[3])
    return 1
end
return 0
"""
FOLLOW = re.compile(
    r"(?i)^(?:and|also|but|then|why|instead|only|with|without|except|now|same|more|"
    r"what (?:if|about)|how about|can you (?:explain|show|give|simplify|expand|elaborate)|"
    r"explain|show me|give me|does (?:this|that)|in (?:bash|linux|zsh|python))\b"
    r"|\b(?:it|its|this|that|those|them|these|above|previous|earlier|there|instead|"
    r"same|another|such|they|too)\b"
)


def session_key(owner, conversation_id):
    return f"devsupport:ask:v1:{owner}:{conversation_id}"


@dataclass
class Context:
    query: str
    prompt: str
    status: str = "standalone"
    labels: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    name: str = ""
    before: str = ""
    store: object = None

    def save(self, body, payload):
        if self.store is None:
            return
        state = {
            "site": body.site,
            "use_ai": body.use_ai,
            "turn": payload["query_id"],
            "questions": self.questions,
            "labels": [r["label"] for r in payload["citations"]][:3] if self.questions else [],
        }
        try:
            if not self.store.eval(SAVE, 1, self.name, self.before, json.dumps(state), TTL):
                self.status = "changed"
        except redis.RedisError:
            self.status = "unavailable"


def prepare(body, owner, cache):
    q = body.question
    ctx = Context(q, q)
    if not body.conversation_id:
        return ctx
    ctx.name = session_key(owner, body.conversation_id)
    try:
        store = cache()
        # Seed a new thread so deletion also invalidates an in-flight first write.
        if not body.previous_turn:
            store.set(ctx.name, "{}", nx=True, ex=TTL)
        raw = store.get(ctx.name)
    except redis.RedisError:
        ctx.status = "unavailable"
        return ctx
    if raw is None:
        raise HTTPException(410, "Chat expired. Start a new chat and restate the question.")
    old = json.loads(raw)
    if body.resume_questions:
        if old:
            raise HTTPException(409, "Resume into a new chat.")
        # Restored text is user input. Never reuse answers or source IDs from disk.
        old = {"questions": body.resume_questions, "site": body.site, "use_ai": body.use_ai}
    if body.previous_turn and old.get("turn") != str(body.previous_turn):
        raise HTTPException(409, "Chat has changed. Start a new chat to continue.")
    ctx.store, ctx.before = store, raw
    if sensitive(q) or len(q) > 480:
        ctx.status = "isolated"
        return ctx
    prior = old.get("questions", [])
    if old.get("site") != body.site or old.get("use_ai") != body.use_ai:
        prior = []
    if (
        not prior
        or q.casefold() == prior[0].casefold()
        or not (
            FOLLOW.search(q)
            or (
                len(q.split()) <= 4
                and not re.match(r"(?i)^(what|how|where|which|who|when|is|can|do)\b", q)
            )
        )
    ):
        ctx.status = "new_topic" if old else "first"
        ctx.questions = [q]
        return ctx
    # Keep the topic and up to two recent refinements. Never resend a transcript.
    if len(prior) > 1 and q.casefold() == prior[-1].casefold():
        prior = prior[:-1]
    context = " ".join(prior)[:480]
    ctx.query = f"{context} {q}"
    ctx.prompt = f"Earlier question context: {context}\nCurrent follow-up: {q}"
    ctx.questions = [prior[0], *prior[1:][-1:], q]
    ctx.status = "follow_up"
    ctx.labels = old.get("labels", [])
    return ctx
