"""Token-aware, code-block-preserving chunking for Stack Exchange posts."""

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

from tokenizers import Tokenizer

from devsupport_workers.cleaning import content_hash

DEFAULT_EMBED_MODEL = "BAAI/bge-small-en-v1.5"
TARGET_TOKENS = 256
MAX_TOKENS = 384
OVERLAP_TOKENS = 48

_FENCE_OPEN_RE = re.compile(r"^(`{3,})[^\n]*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


class TokenizerLike(Protocol):
    """Minimal tokenizer interface used for token counting."""

    def encode(self, sequence: str) -> Any:
        """Encode text into an object exposing ``.ids``."""


@lru_cache(maxsize=4)
def get_tokenizer(model_name: str = DEFAULT_EMBED_MODEL) -> Tokenizer:
    """Load and cache the HuggingFace tokenizer (preferring the local cache)."""
    try:
        from huggingface_hub import hf_hub_download

        local_path = hf_hub_download(model_name, "tokenizer.json", local_files_only=True)
        return Tokenizer.from_file(local_path)
    except Exception:
        return Tokenizer.from_pretrained(model_name)


@dataclass(frozen=True, slots=True)
class Chunk:
    """One chunk derived from a cleaned post."""

    chunk_id: str
    chunk_idx: int
    text: str
    token_count: int
    content_hash: bytes


@dataclass(frozen=True, slots=True)
class _Block:
    text: str
    is_code: bool


def _count_tokens(text: str, tokenizer: TokenizerLike) -> int:
    return len(tokenizer.encode(text).ids)


def _split_blocks(text: str) -> list[_Block]:
    """Split cleaned text into prose paragraphs and atomic fenced code blocks."""
    blocks: list[_Block] = []
    lines = text.splitlines()
    prose_buf: list[str] = []
    i = 0

    def flush_prose() -> None:
        if not prose_buf:
            return
        chunk = "\n".join(prose_buf).strip()
        prose_buf.clear()
        for para in re.split(r"\n{2,}", chunk):
            cleaned = para.strip()
            if cleaned:
                blocks.append(_Block(cleaned, is_code=False))

    while i < len(lines):
        match = _FENCE_OPEN_RE.match(lines[i])
        if match:
            fence = match.group(1)
            j = i + 1
            while j < len(lines) and lines[j].strip() != fence:
                j += 1
            if j < len(lines):
                flush_prose()
                code_text = "\n".join(lines[i : j + 1])
                blocks.append(_Block(code_text, is_code=True))
                i = j + 1
                continue
        prose_buf.append(lines[i])
        i += 1
    flush_prose()
    return blocks


def _split_by_token_limit(text: str, tokenizer: TokenizerLike, max_tokens: int) -> list[str]:
    """Fallback split for a single oversized line/word so max_tokens is strictly honored."""
    words = text.split(" ")
    if len(words) > 1:
        pieces: list[str] = []
        current: list[str] = []
        for word in words:
            candidate = " ".join([*current, word]) if current else word
            if current and _count_tokens(candidate, tokenizer) > max_tokens:
                pieces.append(" ".join(current))
                current = [word]
            else:
                current.append(word)
        if current:
            pieces.append(" ".join(current))
        if all(_count_tokens(p, tokenizer) <= max_tokens for p in pieces):
            return pieces

    pieces = []
    start = 0
    while start < len(text):
        lo, hi = start + 1, len(text)
        best = start + 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if _count_tokens(text[start:mid], tokenizer) <= max_tokens:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        pieces.append(text[start:best])
        start = best
    return pieces


def _split_oversized_code(
    block_text: str, tokenizer: TokenizerLike, max_tokens: int
) -> list[_Block]:
    """Split a fenced code block that alone exceeds max_tokens by lines."""
    lines = block_text.splitlines()
    open_fence = lines[0]
    close_fence = lines[-1]
    body_lines = lines[1:-1] if len(lines) >= 2 else [block_text]

    def wrap(group: list[str]) -> str:
        return "\n".join([open_fence, *group, close_fence])

    out: list[_Block] = []
    current: list[str] = []
    for line in body_lines:
        candidate = wrap([*current, line])
        if current and _count_tokens(candidate, tokenizer) > max_tokens:
            out.append(_Block(wrap(current), is_code=True))
            current = []

        if _count_tokens(wrap([line]), tokenizer) > max_tokens:
            overhead = _count_tokens(wrap([]), tokenizer)
            budget = max(8, max_tokens - overhead - 2)
            for piece in _split_by_token_limit(line, tokenizer, budget):
                out.append(_Block(wrap([piece]), is_code=True))
        else:
            current.append(line)

    if current:
        out.append(_Block(wrap(current), is_code=True))
    return out


def _split_oversized_prose(
    block_text: str, tokenizer: TokenizerLike, max_tokens: int
) -> list[_Block]:
    """Split an oversized prose paragraph along line/sentence/word boundaries."""
    units: list[str] = []
    for line in block_text.splitlines():
        line = line.strip()
        if not line:
            continue
        units.extend(part.strip() for part in _SENTENCE_SPLIT_RE.split(line) if part.strip())

    out: list[_Block] = []
    current: list[str] = []
    for unit in units:
        candidate = " ".join([*current, unit]) if current else unit
        if current and _count_tokens(candidate, tokenizer) > max_tokens:
            out.append(_Block(" ".join(current), is_code=False))
            current = []
        if _count_tokens(unit, tokenizer) > max_tokens:
            for piece in _split_by_token_limit(unit, tokenizer, max_tokens):
                out.append(_Block(piece, is_code=False))
        else:
            current.append(unit)
    if current:
        out.append(_Block(" ".join(current), is_code=False))
    return out


def _expand_oversized_blocks(
    blocks: list[_Block], tokenizer: TokenizerLike, max_tokens: int
) -> list[_Block]:
    expanded: list[_Block] = []
    for block in blocks:
        if _count_tokens(block.text, tokenizer) <= max_tokens:
            expanded.append(block)
        elif block.is_code:
            expanded.extend(_split_oversized_code(block.text, tokenizer, max_tokens))
        else:
            expanded.extend(_split_oversized_prose(block.text, tokenizer, max_tokens))
    return expanded


def _prose_overlap(
    previous_blocks: list[_Block],
    next_block: _Block,
    tokenizer: TokenizerLike,
    overlap_tokens: int,
    max_tokens: int,
) -> list[_Block]:
    """Carry trailing prose context up to overlap_tokens without ever splitting a code block."""
    if overlap_tokens <= 0 or not previous_blocks:
        return []

    last = previous_blocks[-1]
    if last.is_code:
        if _count_tokens(last.text, tokenizer) <= overlap_tokens:
            combined = f"{last.text}\n\n{next_block.text}"
            if _count_tokens(combined, tokenizer) <= max_tokens:
                return [last]
        return []

    if _count_tokens(last.text, tokenizer) <= overlap_tokens:
        combined = f"{last.text}\n\n{next_block.text}"
        if _count_tokens(combined, tokenizer) <= max_tokens:
            return [last]

    words = last.text.split()
    kept: list[str] = []
    for word in reversed(words):
        trial = " ".join([word, *kept])
        if _count_tokens(trial, tokenizer) > overlap_tokens:
            break
        if _count_tokens(f"{trial}\n\n{next_block.text}", tokenizer) > max_tokens:
            break
        kept.insert(0, word)
    if not kept:
        return []
    return [_Block(" ".join(kept), is_code=False)]


def chunk_post(
    *,
    site: str,
    post_id: int,
    version: int,
    post_type: int,
    title: str | None,
    body_text: str,
    tokenizer: TokenizerLike | None = None,
    target_tokens: int = TARGET_TOKENS,
    max_tokens: int = MAX_TOKENS,
    overlap_tokens: int = OVERLAP_TOKENS,
) -> list[Chunk]:
    """Split a cleaned post into deterministic, token-bounded chunks."""
    if target_tokens < 1 or max_tokens < target_tokens or overlap_tokens < 0:
        raise ValueError("invalid chunk token budget")

    tok = tokenizer if tokenizer is not None else get_tokenizer()
    body = body_text.strip()
    if post_type == 1 and title and title.strip():
        combined = f"{title.strip()}\n\n{body}" if body else title.strip()
    else:
        combined = body
    if not combined:
        return []

    blocks = _expand_oversized_blocks(_split_blocks(combined), tok, max_tokens)
    if not blocks:
        return []

    grouped: list[list[_Block]] = []
    current: list[_Block] = []
    for block in blocks:
        if not current:
            current = [block]
            continue
        current_text = "\n\n".join(b.text for b in current)
        candidate_text = f"{current_text}\n\n{block.text}"
        cand_tokens = _count_tokens(candidate_text, tok)
        curr_tokens = _count_tokens(current_text, tok)
        if cand_tokens <= target_tokens or (
            curr_tokens < target_tokens // 2 and cand_tokens <= max_tokens
        ):
            current.append(block)
        else:
            grouped.append(current)
            overlap = _prose_overlap(current, block, tok, overlap_tokens, max_tokens)
            current = [*overlap, block]
    if current:
        grouped.append(current)

    chunks: list[Chunk] = []
    for idx, block_group in enumerate(grouped):
        text = "\n\n".join(b.text for b in block_group)
        chunks.append(
            Chunk(
                chunk_id=f"{site}:{post_id}:{version}:{idx}",
                chunk_idx=idx,
                text=text,
                token_count=_count_tokens(text, tok),
                content_hash=content_hash(text),
            )
        )
    return chunks
