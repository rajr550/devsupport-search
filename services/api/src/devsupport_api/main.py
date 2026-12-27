"""Authenticated search, local cited answers, and owner-scoped feedback."""

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, nullcontext
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import psycopg
import redis
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from devsupport_api import conversations
from devsupport_api.generation import SIZE, example_notice, secret, sensitive
from devsupport_api.generation import respond as answer
from devsupport_retrieval import search
from devsupport_workers.cleaning import scrub_pii

ROOT = Path(__file__).parent / "static"
log = logging.getLogger(__name__)
tracer = None


def span(name):
    if tracer is None:
        return nullcontext()
    return tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False)


latency = Histogram("search_latency_seconds", "Request duration", ["endpoint"])
degraded = Counter("degraded_total", "Unavailable features", ["component"])
cache_hits = Counter("cache_hits_total", "Cache hits")
ratings = Counter("feedback_total", "Submitted feedback", ["rating"])
abstentions = Counter("abstentions_total", "Abstentions")
local_lock = threading.Lock()
buckets = {}
generation_lock = threading.BoundedSemaphore(4)
answer_pool = ThreadPoolExecutor(max_workers=2)


class Body(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Filters(Body):
    tags: list[str] = Field(default_factory=list, max_length=12)
    created_after: date | None = None


class Search(Body):
    query: str = Field(min_length=1, max_length=1000)
    site: str | None = Field(None, pattern="^[a-z0-9-]{1,48}$")
    k: int = Field(default=10, ge=1, le=50)
    mode: Literal["hybrid", "bm25", "vector"] = "hybrid"
    rerank: bool = True
    filters: Filters = Field(default_factory=Filters)


class Chat(Body):
    conversation_id: uuid.UUID


class Ask(Body):
    question: str = Field(min_length=1, max_length=1000)
    conversation_id: uuid.UUID | None = None
    previous_turn: uuid.UUID | None = None
    resume_questions: list[Annotated[str, Field(min_length=1, max_length=480)]] = Field(
        default_factory=list, max_length=3
    )
    use_ai: bool = True
    site: str | None = Field(None, pattern="^[a-z0-9-]{1,48}$")
    max_sources: int = Field(default=5, ge=1, le=10)
    stream: bool = False


class Feedback(Body):
    query_id: uuid.UUID
    rating: Literal[-1, 1]
    site: str | None = Field(None, max_length=48)
    post_id: int | None = Field(None, gt=0, le=2**63 - 1)
    comment: str | None = Field(None, max_length=1000)


def connect():
    return psycopg.connect(
        os.environ["DATABASE_URL"],
        connect_timeout=3,
        autocommit=True,
        options="-c statement_timeout=5000",
    )


@lru_cache
def cache():
    return redis.Redis.from_url(
        os.getenv("REDIS_URL", "redis://localhost:6379"),
        socket_connect_timeout=0.3,
        socket_timeout=0.5,
        decode_responses=True,
    )


LIMIT = """
local now=redis.call('TIME')
local t=tonumber(now[1])+tonumber(now[2])/1000000
local cap=tonumber(ARGV[1])
local state=redis.call('HMGET',KEYS[1],'t','left')
local dt=math.max(0,t-(tonumber(state[1]) or t))
local available=math.min(cap,(tonumber(state[2]) or cap)+dt*cap/60)
if available<1 then return -1 end
redis.call('HSET',KEYS[1],'left',available-1,'t',t)
redis.call('EXPIRE',KEYS[1],120)
return math.floor(available-1)
"""


def authorize(request):
    token = request.headers.get("authorization", "")
    if not token.startswith("Bearer ") or len(token) <= 7:
        raise HTTPException(401, "API key required")
    digest = hashlib.sha256(token[7:].encode()).digest()
    with connect() as conn:
        row = conn.execute(
            "SELECT key_id,rate_limit_per_min FROM api_keys "
            "WHERE key_hash=%s AND revoked_at IS NULL",
            (digest,),
        ).fetchone()
    if not row:
        raise HTTPException(401, "Invalid API key")
    key, limit = row
    try:
        left = cache().eval(LIMIT, 1, "devsupport:rate:" + key, limit)
    except redis.RedisError:
        request.state.failed.add("redis")
        limit = max(1, limit // 2)
        with local_lock:
            now = time.monotonic()
            last, available = buckets.get(key, (now, limit))
            available = min(limit, available + (now - last) * limit / 60)
            left = int(available) - 1
            buckets[key] = (now, max(0, available - 1) if left >= 0 else available)
    request.state.remaining = max(0, left)
    if left < 0:
        raise HTTPException(
            429, "Rate limit reached", headers={"Retry-After": str(max(1, (59 + limit) // limit))}
        )
    return key


def run(request, key, body, *, prior_labels=(), original=None):
    started = time.perf_counter()
    version = os.getenv("INDEX_VERSION", "1")
    rank_key = (
        "devsupport:rank:"
        + version
        + ":"
        + hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    )
    failed = request.state.failed
    ranked = None
    try:
        if "redis" not in failed:
            cached = cache().get(rank_key)
            if cached is not None:
                ranked = json.loads(cached)
    except redis.RedisError:
        failed.add("redis")
    hit = ranked is not None
    if hit:
        cache_hits.inc()
    else:
        with span("retrieve"):
            ranked, errors = search.retrieve(body.query, body.site, body.mode)
        failed.update(errors)
        if not failed:
            try:
                cache().setex(rank_key, 60, json.dumps(ranked))
            except redis.RedisError:
                failed.add("redis")
    timings = {"retrieve": search.elapsed(started)}
    if prior_labels:
        # Recheck earlier citations against current visibility, site and reranking.
        # Never put conversation-specific candidates into the shared ranking cache.
        ranked = [(label, 0.0, {"previous": 1}) for label in prior_labels] + [
            item for item in ranked if item[0] not in prior_labels
        ]
    t = time.perf_counter()
    with span("hydrate"), connect() as conn:
        results = search.hydrate(
            conn,
            ranked,
            body.site,
            body.filters.tags,
            body.filters.created_after,
            request.url.path == "/v1/ask",
        )
    timings["metadata"] = search.elapsed(t)
    if body.rerank and results:
        t = time.perf_counter()
        try:
            with span("rerank"):
                results = search.reorder(body.query, results)
        except Exception:
            log.warning("reranker unavailable")
            failed.add("reranker")
        timings["rerank"] = search.elapsed(t)
    results = results[: body.k]
    terms = re.findall(r"\w{3,}", body.query)[:24]
    if terms:
        pattern = re.compile("|".join(map(re.escape, terms)), re.IGNORECASE)
        for result in results:
            result["highlights"] = [m.span() for m in pattern.finditer(result["snippet"])]
    qid = uuid.uuid4()
    timings["total"] = search.elapsed(started)
    with connect() as conn:
        conn.execute(
            """INSERT INTO query_log
        (query_id,api_key_id,endpoint,query_text,latency_ms,stage_timings,result_labels,
        cache_hit,degraded,index_version) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                qid,
                key,
                request.url.path,
                (
                    "[private question]"
                    if original and sensitive(original)
                    else scrub_pii(original or body.query)[0]
                ),
                int(timings["total"]),
                Jsonb(timings),
                [x["label"] for x in results],
                hit,
                ",".join(sorted(failed)) or None,
                int(version),
            ),
        )
    return dict(
        query_id=str(qid),
        results=results,
        timings_ms=timings,
        index_version=version,
        cache="hit" if hit else "miss",
    )


@asynccontextmanager
async def lifespan(app):
    global tracer
    provider = None
    if os.getenv("TRACE_LOCAL") == "1":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": "devsupport-api"}))
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint="http://jaeger:4318/v1/traces", timeout=2))
        )
        tracer = provider.get_tracer("devsupport")
    if os.getenv("PRELOAD_SEARCH") == "1":
        from devsupport_retrieval.models import model

        names = ["encoder", "reranker"]
        for name in names:
            try:
                model(name)
            except Exception as exc:
                log.warning("%s cold start failed (%s)", name, type(exc).__name__)
    try:
        yield
    finally:
        tracer = None
        if provider:
            provider.shutdown()


def create_app():
    app = FastAPI(title="DevSupport Search", version="0.4.0", lifespan=lifespan)

    def error(req, status, message, headers=None):
        return JSONResponse(
            {"error": {"code": status, "message": message, "request_id": req.state.id}},
            status_code=status,
            headers=headers,
        )

    @app.middleware("http")
    async def meta(req, call_next):
        req.state.id = str(uuid.uuid4())
        req.state.failed = set()
        t = time.perf_counter()
        try:
            route = (
                req.url.path if req.url.path in ("/v1/search", "/v1/ask", "/v1/feedback") else None
            )
            with span(route) if route else nullcontext():
                resp = await call_next(req)
        except (ConnectionError, psycopg.Error, KeyError):
            resp = error(req, 503, "Service unavailable")
        except Exception as exc:
            log.error("request %s failed (%s)", req.state.id, type(exc).__name__)
            resp = error(req, 500, "Request failed")
        resp.headers["X-Request-Id"] = req.state.id
        if req.url.path == "/v1/ask":
            resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'"
        )
        if hasattr(req.state, "remaining"):
            resp.headers["X-RateLimit-Remaining"] = str(req.state.remaining)
        if req.state.failed:
            resp.headers["X-Degraded"] = ",".join(sorted(req.state.failed))
            for name in req.state.failed:
                degraded.labels(name).inc()
        if req.url.path in ("/v1/search", "/v1/ask", "/v1/feedback"):
            latency.labels(req.url.path).observe(time.perf_counter() - t)
        return resp

    @app.exception_handler(HTTPException)
    async def bad(req, exc):
        return error(req, exc.status_code, exc.detail, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return error(req, 422, "Invalid request fields")

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/readyz")
    def ready():
        with connect() as conn:
            conn.execute("SELECT 1")
        try:
            stats = search.vector().stats()
            docs = search.lexical().searcher().num_docs
            if not docs or stats.nodes <= stats.deleted or stats.dim != 384:
                raise ValueError
        except Exception as exc:
            raise HTTPException(503, "Index unavailable") from exc
        return {
            "status": "ready",
            "lexical": docs,
            "vectors": stats.nodes - stats.deleted,
            "generation_configured": bool(secret()),
        }

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/search")
    def find(request: Request, body: Search):
        return run(request, authorize(request), body)

    @app.delete("/v1/ask", status_code=204)
    def clear_chat(request: Request, body: Chat):
        key = authorize(request)
        try:
            cache().delete(conversations.session_key(key, body.conversation_id))
        except redis.RedisError as exc:
            raise HTTPException(503, "Could not clear chat. Try again.") from exc
        return Response(status_code=204)

    @app.post("/v1/ask")
    def ask(request: Request, body: Ask):
        key = authorize(request)
        if body.previous_turn and not body.conversation_id:
            raise HTTPException(422, "A follow-up needs a conversation ID.")
        if body.resume_questions and (
            not body.conversation_id
            or body.previous_turn
            or any(sensitive(q) for q in body.resume_questions)
        ):
            raise HTTPException(
                422, "A saved context needs a new chat and non-sensitive questions."
            )
        if not generation_lock.acquire(blocking=False):
            raise HTTPException(503, "Answer queue busy")
        try:
            ctx = conversations.prepare(body, key, cache)
            payload = run(
                request,
                key,
                Search(query=ctx.query, site=body.site, k=body.max_sources),
                prior_labels=ctx.labels,
                original=body.question,
            )
            try:
                task = answer_pool.submit(
                    answer,
                    ctx.query,
                    payload["results"],
                    key,
                    payload["index_version"],
                    cache,
                    connect,
                    body.use_ai and ctx.status != "unavailable",
                    ctx.prompt,
                )
                try:
                    with span("select_citation"):
                        payload.update(task.result(timeout=25))
                finally:
                    task.cancel()
            except Exception:
                request.state.failed.add("llm")
                payload.update(
                    answer="Answer unavailable. See the matching posts.",
                    abstained=True,
                    citations=[],
                    usage={},
                    model=None,
                    answer_type="abstained",
                    generation_status="unavailable",
                )
            if payload["abstained"]:
                abstentions.inc()
            # Carry a size constraint through short follow-ups until it is replaced.
            constraint = next((q for q in reversed(ctx.questions) if SIZE.search(q)), body.question)
            payload["example_notice"] = example_notice(constraint, payload["citations"])
            ctx.save(body, payload)
            payload["history_allowed"] = (
                bool(body.conversation_id)
                and ctx.status in {"first", "new_topic", "follow_up"}
                and not sensitive(body.question)
                and not sensitive(payload["answer"])
                and all(not sensitive(c["evidence"]) for c in payload["citations"])
            )
            payload["context_status"] = ctx.status
            if body.conversation_id:
                payload["conversation_id"] = str(body.conversation_id)
        finally:
            generation_lock.release()
        if not body.stream:
            return payload

        def events():
            for word in payload["answer"].split(" "):
                yield "event: token\ndata: " + json.dumps(word + " ") + "\n\n"
            yield "event: final\ndata: " + json.dumps(payload) + "\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/v1/feedback", status_code=204)
    def feedback(request: Request, body: Feedback):
        key = authorize(request)
        with connect() as conn:
            result = conn.execute(
                """INSERT INTO feedback(query_id,rating,site,post_id,comment)
            SELECT query_id,%s,%s,%s,%s FROM query_log WHERE query_id=%s AND api_key_id=%s""",
                (
                    body.rating,
                    body.site,
                    body.post_id,
                    scrub_pii(body.comment or "")[0],
                    body.query_id,
                    key,
                ),
            )
            if not result.rowcount:
                raise HTTPException(404, "Unknown query")
        ratings.labels(str(body.rating)).inc()
        return Response(status_code=204)

    @app.get("/about")
    @app.get("/")
    def home():
        return FileResponse(ROOT / "index.html")

    app.mount("/static", StaticFiles(directory=ROOT, check_dir=False))
    return app


app = create_app()
