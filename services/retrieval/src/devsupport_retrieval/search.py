"""Parallel candidate retrieval with fresh attribution and deletion checks."""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from time import perf_counter

from devsupport_retrieval.bm25 import open_index, search_chunks
from devsupport_retrieval.models import embed, rerank
from devsupport_retrieval.ranking import fuse
from devsupport_retrieval.vector import VectorClient
from devsupport_workers.cleaning import scrub_pii

pool = ThreadPoolExecutor(max_workers=4)
log = logging.getLogger(__name__)


@lru_cache
def vector():
    return VectorClient()


@lru_cache
def lexical():
    root = Path(os.getenv("INDEX_DIR", "data/live"))
    if not (root / "meta.json").exists():
        raise FileNotFoundError("no keyword index")
    return open_index(root)


def bm25(q, site):
    idx = lexical()
    idx.reload()
    return search_chunks(
        idx, q, site=site, limit=150, field_boosts={"title": 2.0, "body": 1.0, "tags": 0.5}
    )


def semantic(q):
    return vector().search(embed([q])[0], 150)


def retrieve(q, site, mode):
    tasks = {}
    if mode != "vector":
        tasks["bm25"] = pool.submit(bm25, q, site)
    if mode != "bm25":
        tasks["vector"] = pool.submit(semantic, q)
    ranks = {}
    failed = []
    for name, future in tasks.items():
        try:
            ranks[name] = future.result(timeout=5)
        except Exception as exc:
            log.warning("%s unavailable (%s)", name, type(exc).__name__)
            failed.append(name)
    if not ranks:
        raise ConnectionError("retrieval unavailable")
    return fuse(ranks.get("bm25", []), ranks.get("vector", [])), failed


SQL = """
SELECT c.label,c.site,c.post_id,c.text,p.post_type,coalesce(p.title,q.title,''),
p.owner_display_name,p.owner_user_id,p.content_license,
coalesce(p.tags,q.tags,'{}'),coalesce(p.parent_id,p.post_id),c.dup_cluster_id
FROM chunks c JOIN posts p USING(site,post_id)
LEFT JOIN posts q ON q.site=p.site AND q.post_id=p.parent_id
WHERE c.label=ANY(%s) AND p.deleted_at IS NULL AND q.deleted_at IS NULL
AND c.status<>'tombstoned' AND (%s::text IS NULL OR c.site=%s)
AND (%s::date IS NULL OR p.created_at>=%s)
AND coalesce(p.tags,q.tags,'{}') @> %s::text[]
"""


def hydrate(conn, ranked, site, tags, after, for_answer=False):
    if not ranked:
        return []
    rows = {
        row[0]: row
        for row in conn.execute(SQL, ([i for i, _, _ in ranked], site, site, after, after, tags))
    }
    if for_answer:
        # A strong question-title match is useful even if the answer uses other terms.
        questions = list(dict.fromkeys((r[1], r[10]) for i, _, _ in ranked if (r := rows.get(i))))[
            :15
        ]
        if questions:
            chosen = dict(
                conn.execute(
                    """
                SELECT (x.site || '/' || x.question_id), candidate.label
                FROM unnest(%s::text[],%s::bigint[]) x(site,question_id)
                JOIN LATERAL (
                    SELECT c.label FROM posts p JOIN chunks c USING(site,post_id)
                    JOIN posts q ON q.site=p.site AND q.post_id=p.parent_id
                    WHERE p.site=x.site AND p.parent_id=x.question_id AND p.post_type=2
                      AND p.deleted_at IS NULL AND q.deleted_at IS NULL
                      AND c.status <> 'tombstoned' AND p.content_license IS NOT NULL
                    ORDER BY (p.post_id=q.accepted_answer_id) DESC NULLS LAST,
                             p.score DESC,p.post_id,c.chunk_idx LIMIT 1
                ) candidate ON true
            """,
                    ([s for s, _ in questions], [i for _, i in questions]),
                )
            )
            expanded = []
            for i, score, features in ranked:
                r = rows.get(i)
                if not r:
                    continue
                answer = chosen.get(f"{r[1]}/{r[10]}")
                if answer and r[4] == 1:
                    expanded.append((answer, score, {**features, "via_question": i}))
                expanded.append((i, score, features))
            ranked = expanded
            rows.update(
                {
                    r[0]: r
                    for r in conn.execute(
                        SQL, (list(chosen.values()), site, site, after, after, tags)
                    )
                }
            )
    seen = set()
    results = []
    for label, score, sources in ranked:
        if label not in rows:
            continue
        _, s, post, text, kind, title, owner, uid, license, t, question, cluster = rows[label]
        group = (s, "cluster", cluster) if cluster is not None else (s, "question", question)
        if group in seen or not re.fullmatch("[a-z0-9-]+", s):
            continue
        seen.add(group)
        base = f"https://{s}.stackexchange.com"
        version = re.fullmatch(r"CC BY-SA (2\.5|3\.0|4\.0)", license or "")
        results.append(
            dict(
                label=label,
                site=s,
                post_id=post,
                post_type=kind,
                question_id=question,
                title=scrub_pii(title)[0],
                snippet=text[:600],
                tags=t,
                score=score,
                sources=sources,
                url=f"{base}/{'a' if kind == 2 else 'questions'}/{post}",
                owner_display_name=owner or (f"user {uid}" if uid else "Anonymous"),
                owner_url=f"{base}/users/{uid}" if uid else None,
                content_license=license,
                license_url=f"https://creativecommons.org/licenses/by-sa/{version[1]}/"
                if version
                else None,
            )
        )
    return results


def reorder(q, results):
    head = results[:15]
    if not head:
        return results
    scores = rerank(q, [r["title"] + " " + r["snippet"] for r in head])
    for r, score in zip(head, scores, strict=True):
        r["sources"]["rerank_score"] = score
        r["score"] = score
    return sorted(head, key=lambda r: -r["score"]) + results[len(head) :]


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)
