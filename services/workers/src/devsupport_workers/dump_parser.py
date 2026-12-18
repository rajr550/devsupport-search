"""Streaming parser for Stack Exchange data dump files (Posts.xml and PostLinks.xml).

Rows are read one at a time with ``iterparse`` and finished rows are discarded, so memory
stays flat even for multi-gigabyte files. Malformed rows are counted and skipped instead
of crashing a long run.

Summarize a dump from the command line (compare the counts with the files you downloaded)::

    python -m devsupport_workers.dump_parser data/dumps/devops.stackexchange.com/Posts.xml \
        --links data/dumps/devops.stackexchange.com/PostLinks.xml --site devops
"""

import argparse
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from os import PathLike
from typing import BinaryIO
from xml.etree import ElementTree

QUESTION = 1
ANSWER = 2
DEFAULT_POST_TYPES = frozenset({QUESTION, ANSWER})

LINK_LINKED = 1
LINK_DUPLICATE = 3

_TAG_PATTERN = re.compile(r"<([^<>]+)>")
_MAX_MALFORMED_SAMPLES = 10

Source = str | PathLike[str] | BinaryIO


@dataclass(frozen=True, slots=True)
class ParsedPost:
    """One question or answer, shaped like a row of the ``posts`` table."""

    site: str
    post_id: int
    post_type: int
    parent_id: int | None
    accepted_answer_id: int | None
    title: str | None
    body_html: str
    tags: list[str]
    score: int
    created_at: datetime
    edited_at: datetime | None
    content_license: str | None
    owner_user_id: int | None
    owner_display_name: str | None


@dataclass(frozen=True, slots=True)
class ParsedLink:
    """One row of PostLinks.xml, shaped like a row of the ``post_links`` table."""

    site: str
    post_id: int
    related_post_id: int
    link_type: int


@dataclass
class ParseStats:
    """Counters filled in while a parse generator is consumed."""

    rows_seen: int = 0
    parsed: int = 0
    skipped_by_type: Counter[int] = field(default_factory=Counter)
    link_types: Counter[int] = field(default_factory=Counter)
    malformed: int = 0
    malformed_ids: list[str] = field(default_factory=list)

    def record_malformed(self, row_id: str | None) -> None:
        """Count a row that could not be parsed and keep a few ids for debugging."""
        self.malformed += 1
        if len(self.malformed_ids) < _MAX_MALFORMED_SAMPLES:
            self.malformed_ids.append(row_id or "?")


def parse_tags(raw: str | None) -> list[str]:
    """Turn ``<docker><ci-cd>`` or ``|docker|ci-cd|`` into ``['docker', 'ci-cd']``."""
    if not raw:
        return []
    stripped = raw.strip()
    if "|" in stripped and "<" not in stripped:
        return [tag for tag in stripped.split("|") if tag]
    return _TAG_PATTERN.findall(stripped)


def parse_timestamp(value: str) -> datetime:
    """Parse a dump timestamp (timezone-less, UTC) into an aware datetime."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _optional_int(value: str | None) -> int | None:
    return int(value) if value else None


def _optional_timestamp(value: str | None) -> datetime | None:
    return parse_timestamp(value) if value else None


def _iter_rows(source: Source) -> Iterator[dict[str, str]]:
    """Yield the attributes of each ``<row>`` element while keeping memory flat."""
    root: ElementTree.Element | None = None
    for event, element in ElementTree.iterparse(source, events=("start", "end")):
        if root is None:
            root = element  # the first start event is the document root
            continue
        if event == "end" and element.tag == "row":
            yield dict(element.attrib)
            root.clear()  # drop finished rows so the tree never grows


def _build_post(site: str, post_type: int, attrs: dict[str, str]) -> ParsedPost:
    return ParsedPost(
        site=site,
        post_id=int(attrs["Id"]),
        post_type=post_type,
        parent_id=_optional_int_attr(attrs, "ParentId"),
        accepted_answer_id=_optional_int_attr(attrs, "AcceptedAnswerId"),
        title=attrs.get("Title"),
        body_html=attrs["Body"],
        tags=parse_tags(attrs.get("Tags")),
        score=int(attrs.get("Score", "0")),
        created_at=parse_timestamp(attrs["CreationDate"]),
        edited_at=_optional_timestamp(attrs.get("LastEditDate")),
        content_license=attrs.get("ContentLicense"),
        owner_user_id=_optional_int_attr(attrs, "OwnerUserId"),
        owner_display_name=attrs.get("OwnerDisplayName"),
    )


def _optional_int_attr(attrs: dict[str, str], name: str) -> int | None:
    return _optional_int(attrs.get(name))


def parse_posts(
    source: Source,
    site: str,
    *,
    post_types: frozenset[int] = DEFAULT_POST_TYPES,
    stats: ParseStats | None = None,
) -> Iterator[ParsedPost]:
    """Yield posts of the wanted types from a Posts.xml file.

    Tag wikis, excerpts and moderator nominations (post types 4 to 7) are skipped by default.
    Pass a ``ParseStats`` to read the counters after the generator has been consumed.
    """
    stats = stats if stats is not None else ParseStats()
    for attrs in _iter_rows(source):
        stats.rows_seen += 1
        try:
            post_type = int(attrs["PostTypeId"])
            if post_type not in post_types:
                stats.skipped_by_type[post_type] += 1
                continue
            post = _build_post(site, post_type, attrs)
        except (KeyError, ValueError):
            stats.record_malformed(attrs.get("Id"))
            continue
        stats.parsed += 1
        yield post


def parse_post_links(
    source: Source,
    site: str,
    *,
    stats: ParseStats | None = None,
) -> Iterator[ParsedLink]:
    """Yield links from a PostLinks.xml file (1 = linked, 3 = duplicate)."""
    stats = stats if stats is not None else ParseStats()
    for attrs in _iter_rows(source):
        stats.rows_seen += 1
        try:
            link = ParsedLink(
                site=site,
                post_id=int(attrs["PostId"]),
                related_post_id=int(attrs["RelatedPostId"]),
                link_type=int(attrs["LinkTypeId"]),
            )
        except (KeyError, ValueError):
            stats.record_malformed(attrs.get("Id"))
            continue
        stats.parsed += 1
        stats.link_types[link.link_type] += 1
        yield link


def summarize(posts_source: Source, site: str, links_source: Source | None = None) -> dict:
    """Parse whole files and return counts that can be checked against the raw dump."""
    post_stats = ParseStats()
    by_type: Counter[int] = Counter()
    licenses: Counter[str] = Counter()
    first: datetime | None = None
    last: datetime | None = None
    for post in parse_posts(posts_source, site, stats=post_stats):
        by_type[post.post_type] += 1
        licenses[post.content_license or "unknown"] += 1
        first = post.created_at if first is None else min(first, post.created_at)
        last = post.created_at if last is None else max(last, post.created_at)
    summary: dict = {
        "rows_seen": post_stats.rows_seen,
        "parsed": post_stats.parsed,
        "questions": by_type[QUESTION],
        "answers": by_type[ANSWER],
        "skipped_by_type": dict(sorted(post_stats.skipped_by_type.items())),
        "malformed": post_stats.malformed,
        "malformed_ids": post_stats.malformed_ids,
        "first_created": first,
        "last_created": last,
        "licenses": dict(licenses),
    }
    if links_source is not None:
        link_stats = ParseStats()
        for _ in parse_post_links(links_source, site, stats=link_stats):
            pass
        summary["links"] = {
            "rows_seen": link_stats.rows_seen,
            "linked": link_stats.link_types[LINK_LINKED],
            "duplicate": link_stats.link_types[LINK_DUPLICATE],
            "malformed": link_stats.malformed,
        }
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    """Print a summary of a dump so its counts can be compared with the raw files."""
    parser = argparse.ArgumentParser(description="Summarize Stack Exchange dump files.")
    parser.add_argument("posts", help="path to Posts.xml")
    parser.add_argument("--links", help="path to PostLinks.xml")
    parser.add_argument("--site", default="site", help="site key stored with each post")
    args = parser.parse_args(argv)

    result = summarize(args.posts, args.site, args.links)
    print(f"posts rows seen:   {result['rows_seen']}")
    print(f"posts parsed:      {result['parsed']}")
    print(f"  questions:       {result['questions']}")
    print(f"  answers:         {result['answers']}")
    print(f"skipped by type:   {result['skipped_by_type']}")
    print(f"malformed rows:    {result['malformed']} (sample ids: {result['malformed_ids']})")
    print(f"created range:     {result['first_created']} .. {result['last_created']}")
    print(f"licenses (parsed): {result['licenses']}")
    if "links" in result:
        links = result["links"]
        print(
            f"links rows seen:   {links['rows_seen']} "
            f"(linked={links['linked']}, duplicate={links['duplicate']}, "
            f"malformed={links['malformed']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
