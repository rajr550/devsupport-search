"""Collect licensed evidence and build a deterministic MiniLM fallback."""

import re

from devsupport_retrieval.models import rerank


def excerpts(text):
    """Keep complete paragraphs together with any fenced examples they introduce."""
    pieces = []
    start = 0
    for boundary in re.finditer(r"\n\n+|\Z", text):
        part = text[start : boundary.start()]
        if part.count("```") % 2:
            continue
        if part.strip():
            pieces.append((start, boundary.start()))
        start = boundary.end()
    for i, (a, b) in enumerate(pieces):
        if text[a:b].lstrip().startswith("```") and i:
            continue
        for _, end in pieces[i + 1 :]:
            if end - a > 480:
                break
            b = end
        candidate = text[a:b].strip()
        if len(candidate) > 480 or (b == len(text) and len(text) >= 600):
            stops = list(re.finditer(r"[.!?](?=\s|$)|```(?=\n|$)", candidate[:480]))
            if not stops:
                continue
            candidate = candidate[: stops[-1].end()]
        if (
            28 <= len(candidate) <= 480
            and candidate.count("```") % 2 == 0
            and not candidate.endswith(("?", ":"))
        ):
            yield candidate


def compatible(question, passage):
    """Reject obvious scope mismatches before selecting a quotation."""
    question = question.lower()
    passage = passage.lower()
    shells = r"\b(?:bash|zsh|fish|ksh|powershell)\b"
    requested = set(re.findall(shells, question))
    mentioned = set(re.findall(shells, passage))
    if requested and mentioned and not requested.intersection(mentioned):
        return False
    # A filtered subset cannot by itself answer an unqualified request for all items.
    if re.search(r"\b(?:all|every)\b", question) and "--filter" not in question:
        if re.search(r"(?<!\w)--filter\b", passage) and not re.search(
            r"(?<!\w)(?:--all|-a)\b", passage
        ):
            return False
    return True


def evidence(question, results):
    """Score passages independently from titles and avoid duplicate posts."""
    candidates = []
    for r in results:
        logit = r["sources"].get("rerank_score")
        if logit is None or logit < 0 or not r.get("license_url") or r.get("post_type") != 2:
            continue
        candidates.extend((r, section) for section in list(excerpts(r["snippet"]))[:3])
    if not candidates:
        return []
    # Score the evidence itself, since a matching title may accompany an unrelated answer.
    scores = rerank(question, [section for _, section in candidates])
    chosen = {}
    for score, (source, section) in sorted(
        zip(scores, candidates, strict=True), key=lambda x: -x[0]
    ):
        if score >= 3 and compatible(question, section):
            chosen.setdefault(
                (source.get("site"), source.get("post_id", source["label"])), (source, section)
            )
    return list(chosen.values())[:5]


def answer(passages):
    out = {
        "abstained": True,
        "answer": "I couldn't verify an answer from the retrieved posts.",
        "citations": [],
        "usage": {"input_tokens": 0, "output_tokens": 0},
        "model": None,
        "answer_type": "abstained",
        "answer_cache": "bypass",
    }
    if not passages:
        return out
    source, text = passages[0]
    return {
        **out,
        "abstained": False,
        "model": "MiniLM",
        "answer_type": "excerpt",
        "answer": text + "\n\n[1]",
        "citations": [{**source, "n": 1, "evidence": text}],
    }
