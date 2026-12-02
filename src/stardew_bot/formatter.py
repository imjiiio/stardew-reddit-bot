"""Context-aware Markdown reply formatter for Reddit."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from stardew_bot.database import KnowledgeBase, StardewItem

MAX_ITEMS_FOR_TRIVIA = 2


@dataclass(frozen=True)
class FormattedReply:
    """Result of resolving item queries into a Reddit Markdown reply."""

    markdown: str | None
    matched_items: tuple[str, ...]
    wiki_fallback_items: tuple[StardewItem, ...]
    unknown_items: tuple[str, ...]
    truncated_count: int = 0


def _format_quick_facts_line(raw: str) -> str:
    if ":" in raw:
        label, rest = raw.split(":", 1)
        if 0 < len(label.strip()) <= 24:
            return f"• **{label.strip()}:** {rest.strip()}"
    return f"• **Quick Facts:** {raw}"


def build_item_reply(
    queries: tuple[str, ...],
    kb: KnowledgeBase,
    *,
    max_items: int = 5,
    reply_on_unknown: bool = False,
    wiki_lookup_fn: Callable[[str], StardewItem | None] | None = None,
    repo_url: str = "https://github.com/imjiiio/stardew-reddit-bot",
) -> FormattedReply:
    """Resolve [[item]] queries via Tier 1 local JSON -> Tier 2 Wiki API -> Tier 3 silent ignore."""
    resolved: list[StardewItem] = []
    wiki_fallbacks: list[StardewItem] = []
    seen_canonical: set[str] = set()
    unknown: list[str] = []

    for query in queries:
        item = kb.lookup(query)
        if item is None and wiki_lookup_fn is not None:
            item = wiki_lookup_fn(query)
            if item is not None:
                wiki_fallbacks.append(item)

        if item is not None:
            if item.name not in seen_canonical:
                seen_canonical.add(item.name)
                resolved.append(item)
        else:
            unknown.append(query)

    truncated_count = 0
    if len(resolved) > max_items:
        truncated_count = len(resolved) - max_items
        resolved = resolved[:max_items]

    include_trivia = len(resolved) <= MAX_ITEMS_FOR_TRIVIA
    sections: list[str] = []
    for item in resolved:
        meta = f"{item.category} · {item.season}" if item.season else item.category
        lines = [f"**[{item.name}]({item.wiki_url})** *({meta})* — {item.description}"]
        if item.quick_facts:
            lines.append(_format_quick_facts_line(item.quick_facts))
        if include_trivia and item.trivia:
            lines.append(f"• **DYK?** >!{item.trivia}!<")
        sections.append("  \n".join(lines))

    if reply_on_unknown and unknown:
        remaining_slots = max(0, max_items - len(resolved))
        for raw_query in unknown[:remaining_slots]:
            sections.append(
                f"**{raw_query}**: Sorry, I couldn't find that item in my Stardew Valley database yet."
            )

    if not sections:
        return FormattedReply(
            markdown=None,
            matched_items=tuple(item.name for item in resolved),
            wiki_fallback_items=tuple(wiki_fallbacks),
            unknown_items=tuple(unknown),
            truncated_count=truncated_count,
        )

    body = "\n\n---\n\n".join(sections)
    if truncated_count > 0:
        body += f"\n\n*(+{truncated_count} more item(s) omitted to keep replies concise.)*"

    feedback_url = "https://github.com/imjiiio/stardewvalley-devvit-bot/issues/new/choose"
    footer = (
        "\n\n---\n"
        f"^(Stardew Bot · Summon me in any comment with [[Item Name]], e.g. [[Starfruit]] · [GitHub]({repo_url}) · [Suggest / Feedback]({feedback_url}))"
    )
    return FormattedReply(
        markdown=body + footer,
        matched_items=tuple(item.name for item in resolved),
        wiki_fallback_items=tuple(wiki_fallbacks),
        unknown_items=tuple(unknown),
        truncated_count=truncated_count,
    )
