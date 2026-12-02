"""Structured parsing for Reddit comments and submissions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

ITEM_TAG_RE = re.compile(r"\[\[([^\[\]\n]{1,64})\]\]")
FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
BLOCKQUOTE_LINE_RE = re.compile(r"^\s*>.*$", re.MULTILINE)
OPTOUT_RE = re.compile(r"(?:^|\s)!opt[-_]?out\b", re.IGNORECASE)
OPTIN_RE = re.compile(r"(?:^|\s)!opt[-_]?in\b", re.IGNORECASE)

QUESTION_FLAIRS = {"question", "help", "modded", "advice", "discussion"}


@dataclass(frozen=True)
class EventRecord:
    """Normalized representation of a parsed Reddit comment or submission."""

    thing_id: str          # Fullname e.g. "t1_abc123" or "t3_xyz789"
    short_id: str          # Raw Reddit id e.g. "abc123"
    kind: str              # "comment" | "submission"
    subreddit: str
    author: str | None     # None if deleted/removed
    thread_id: str         # Submission id for thread-level cooldowns
    flair: str | None
    title: str
    body: str
    created_utc: float
    requested_items: tuple[str, ...]
    intent: str            # "optout" | "optin" | "lookup" | "question" | "none"


def strip_ignored_markdown(text: str) -> str:
    """Remove fenced code blocks, inline code spans, and Reddit blockquote lines."""
    cleaned = FENCED_CODE_RE.sub(" ", text)
    cleaned = INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = BLOCKQUOTE_LINE_RE.sub(" ", cleaned)
    # Reddit's Rich Text Editor escapes literal brackets as \[ and \]
    cleaned = cleaned.replace(r"\[", "[").replace(r"\]", "]")
    return cleaned


def extract_item_queries(text: str) -> tuple[str, ...]:
    """Extract deduplicated [[item]] tags in order of appearance (ignoring quotes/code)."""
    sanitized = strip_ignored_markdown(text)
    seen: set[str] = set()
    ordered: list[str] = []
    for raw_match in ITEM_TAG_RE.findall(sanitized):
        cleaned = " ".join(raw_match.strip().split())
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(cleaned)
    return tuple(ordered)


def detect_intent(text: str, items: tuple[str, ...], flair: str | None) -> str:
    """Classify the primary bot-relevant intent of an event."""
    if OPTOUT_RE.search(text):
        return "optout"
    if OPTIN_RE.search(text):
        return "optin"
    if items:
        return "lookup"
    if flair and flair.strip().lower() in QUESTION_FLAIRS:
        return "question"
    if "?" in text:
        return "question"
    return "none"


def _safe_author_name(reddit_obj: Any) -> str | None:
    author = getattr(reddit_obj, "author", None)
    if author is None:
        return None
    name = getattr(author, "name", None)
    return str(name) if name else None


def parse_comment(comment: Any) -> EventRecord:
    """Parse a PRAW Comment object into a clean EventRecord."""
    short_id = str(getattr(comment, "id", ""))
    thing_id = str(getattr(comment, "fullname", f"t1_{short_id}"))
    subreddit_obj = getattr(comment, "subreddit", None)
    subreddit = str(getattr(subreddit_obj, "display_name", subreddit_obj or ""))
    body = str(getattr(comment, "body", "") or "")
    link_id = str(getattr(comment, "link_id", "") or "")
    thread_id = link_id.removeprefix("t3_") if link_id else short_id
    flair = getattr(comment, "author_flair_text", None)
    created_utc = float(getattr(comment, "created_utc", 0.0) or 0.0)

    items = extract_item_queries(body)
    intent = detect_intent(body, items, flair)

    return EventRecord(
        thing_id=thing_id,
        short_id=short_id,
        kind="comment",
        subreddit=subreddit,
        author=_safe_author_name(comment),
        thread_id=thread_id,
        flair=str(flair) if flair else None,
        title="",
        body=body,
        created_utc=created_utc,
        requested_items=items,
        intent=intent,
    )


def parse_submission(submission: Any) -> EventRecord:
    """Parse a PRAW Submission object into a clean EventRecord."""
    short_id = str(getattr(submission, "id", ""))
    thing_id = str(getattr(submission, "fullname", f"t3_{short_id}"))
    subreddit_obj = getattr(submission, "subreddit", None)
    subreddit = str(getattr(subreddit_obj, "display_name", subreddit_obj or ""))
    title = str(getattr(submission, "title", "") or "")
    body = str(getattr(submission, "selftext", "") or "")
    combined = f"{title}\n{body}".strip()
    flair = getattr(submission, "link_flair_text", None)
    created_utc = float(getattr(submission, "created_utc", 0.0) or 0.0)

    items = extract_item_queries(combined)
    intent = detect_intent(combined, items, flair)

    return EventRecord(
        thing_id=thing_id,
        short_id=short_id,
        kind="submission",
        subreddit=subreddit,
        author=_safe_author_name(submission),
        thread_id=short_id,
        flair=str(flair) if flair else None,
        title=title,
        body=body,
        created_utc=created_utc,
        requested_items=items,
        intent=intent,
    )
