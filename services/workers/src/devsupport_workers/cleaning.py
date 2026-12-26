"""Pure text-cleaning, PII-scrubbing, and hashing functions for Stack Exchange posts."""

import hashlib
import math
import re
import unicodedata

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "main",
        "nav",
        "p",
        "section",
        "summary",
    }
)

_CODE_SENTINEL_RE = re.compile(r"\x00CODE(\d+)\x00")
_INLINE_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")

_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_KNOWN_SECRET_RE = re.compile(
    r"\b(?:"
    r"AKIA[0-9A-Z]{16}"
    r"|ASIA[0-9A-Z]{16}"
    r"|gh[pousr]_[A-Za-z0-9_]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|gsk_[A-Za-z0-9_-]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r")\b"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9._%+-])"
)
_PHONE_RE = re.compile(
    r"(?:"
    r"(?<!\d\.)(?<![\w.])\+\d{1,3}[-.\s]?(?:\(\d{1,4}\)|\d{2,4})[-.\s]\d{3,4}[-.\s]\d{3,4}(?![\w-])(?!\.\d)"
    r"|(?<![\w./:-])(?:\(\d{3}\)\s*|\d{3}[-.\s])\d{3}[-.\s]\d{4}(?![\w./:-])(?!\.\d)"
    r")"
)
_HIGH_ENTROPY_CANDIDATE_RE = re.compile(
    r"(?<![\w/.-])[A-Za-z0-9+/=_-]{24,}(?![\w/-])(?!\.[A-Za-z0-9])"
)


def _fence_for(code_text: str) -> str:
    fence = "```"
    while fence in code_text:
        fence += "`"
    return fence


def _format_inline_code(code_text: str) -> str:
    cleaned = _INLINE_WS_RE.sub(" ", code_text.replace("\n", " ")).strip()
    if not cleaned:
        return ""
    if "`" in cleaned:
        return f"`` {cleaned} ``"
    return f"`{cleaned}`"


def _render_list(tag: Tag, code_blocks: list[str], *, ordered: bool) -> str:
    items: list[str] = []
    idx = 1
    for child in tag.children:
        if not isinstance(child, Tag) or child.name != "li":
            continue
        rendered = _render_node(child, code_blocks).strip()
        rendered = re.sub(r"\n{2,}", "\n", rendered)
        if not rendered:
            continue
        prefix = f"{idx}. " if ordered else "- "
        lines = rendered.splitlines()
        indented = "\n".join(
            f"{prefix}{line}" if i == 0 else f"  {line}" for i, line in enumerate(lines)
        )
        items.append(indented)
        idx += 1
    if not items:
        return ""
    return "\n\n" + "\n".join(items) + "\n\n"


def _render_table(tag: Tag, code_blocks: list[str]) -> str:
    rows: list[str] = []
    for tr in tag.find_all("tr"):
        cells: list[str] = []
        for cell in tr.find_all(["th", "td"], recursive=False):
            text = _render_node(cell, code_blocks)
            text = _INLINE_WS_RE.sub(" ", text.replace("\n", " ")).strip()
            cells.append(text)
        if any(cells):
            rows.append(" | ".join(cells))
    if not rows:
        return ""
    return "\n\n" + "\n".join(rows) + "\n\n"


def _render_node(node: Tag | NavigableString, code_blocks: list[str]) -> str:
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        return str(node)

    name = node.name.lower() if node.name else ""
    if name in {"script", "style"}:
        return ""
    if name == "br":
        return "\n"
    if name == "hr":
        return "\n\n---\n\n"
    if name == "img":
        return (node.get("alt") or "").strip()
    if name == "pre":
        raw = node.get_text().replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not raw.strip():
            return ""
        fence = _fence_for(raw)
        idx = len(code_blocks)
        code_blocks.append(f"{fence}\n{raw}\n{fence}")
        return f"\n\n\x00CODE{idx}\x00\n\n"
    if name == "code":
        return _format_inline_code(node.get_text())
    if name == "ul":
        return _render_list(node, code_blocks, ordered=False)
    if name == "ol":
        return _render_list(node, code_blocks, ordered=True)
    if name == "table":
        return _render_table(node, code_blocks)

    inner = "".join(_render_node(child, code_blocks) for child in node.children)
    if name in _BLOCK_TAGS:
        return f"\n\n{inner}\n\n"
    return inner


def _normalize_prose(segment: str) -> str:
    normalized = unicodedata.normalize("NFKC", segment)
    lines = [_INLINE_WS_RE.sub(" ", line).strip() for line in normalized.splitlines()]
    collapsed = "\n".join(lines)
    return _MULTI_NL_RE.sub("\n\n", collapsed)


def html_to_text(body_html: str) -> str:
    """Convert Stack Exchange post HTML into clean text while keeping code blocks intact."""
    if not body_html or not body_html.strip():
        return ""
    soup = BeautifulSoup(body_html, "lxml")
    for junk in soup.find_all(["script", "style"]):
        junk.decompose()

    root = soup.body if soup.body is not None else soup
    code_blocks: list[str] = []
    raw = _render_node(root, code_blocks)

    parts: list[str] = []
    last = 0
    for match in _CODE_SENTINEL_RE.finditer(raw):
        parts.append(_normalize_prose(raw[last : match.start()]))
        parts.append(code_blocks[int(match.group(1))])
        last = match.end()
    parts.append(_normalize_prose(raw[last:]))

    joined = "".join(parts)
    joined = _MULTI_NL_RE.sub("\n\n", joined)
    return joined.strip()


def _shannon_entropy(token: str) -> float:
    counts: dict[str, int] = {}
    for ch in token:
        counts[ch] = counts.get(ch, 0) + 1
    length = len(token)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def _is_high_entropy_secret(token: str) -> bool:
    if "-" in token and all(part.isalpha() and part.islower() for part in token.split("-") if part):
        return False
    if "_" in token and all(part.isalpha() and part.islower() for part in token.split("_") if part):
        return False
    has_upper = any(c.isupper() for c in token)
    has_lower = any(c.islower() for c in token)
    has_digit = any(c.isdigit() for c in token)
    if not (has_upper and has_lower and has_digit):
        return False
    return _shannon_entropy(token) >= 3.6


def scrub_pii(text: str) -> tuple[str, int]:
    """Mask emails, phone-like numbers, and secret-like strings; keep IPs and hostnames."""
    if not text:
        return text, 0

    count = 0

    def _replace(pattern: re.Pattern[str], replacement: str, source: str) -> str:
        nonlocal count
        result, n = pattern.subn(replacement, source)
        count += n
        return result

    scrubbed = _replace(_PRIVATE_KEY_RE, "[REDACTED_SECRET]", text)
    scrubbed = _replace(_KNOWN_SECRET_RE, "[REDACTED_SECRET]", scrubbed)
    scrubbed = _replace(_EMAIL_RE, "[REDACTED_EMAIL]", scrubbed)
    scrubbed = _replace(_PHONE_RE, "[REDACTED_PHONE]", scrubbed)

    def _mask_entropy(match: re.Match[str]) -> str:
        nonlocal count
        token = match.group(0)
        if _is_high_entropy_secret(token):
            count += 1
            return "[REDACTED_SECRET]"
        return token

    scrubbed = _HIGH_ENTROPY_CANDIDATE_RE.sub(_mask_entropy, scrubbed)
    return scrubbed, count


def content_hash(text: str) -> bytes:
    """Return the SHA-256 digest (32 bytes) of normalized chunk text."""
    return hashlib.sha256(text.encode("utf-8")).digest()
