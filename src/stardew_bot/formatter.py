"""Context-aware Markdown reply formatter for Reddit."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from stardew_bot.database import KnowledgeBase, StardewItem


@dataclass(frozen=True)
class FormattedReply:
    """Result of resolving item queries into a Reddit Markdown reply."""

    markdown: str | None
    matched_items: tuple[str, ...]
    wiki_fallback_items: tuple[StardewItem, ...]
    unknown_items: tuple[str, ...]
    truncated_count: int = 0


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

    sections: list[str] = []
    for item in resolved:
        meta = f"{item.category} · {item.season}" if item.season else item.category
        header = f"**{item.name}** *({meta})*"
        lines = [f"{header}: {item.description}"]
        if item.quick_facts:
            lines.append(f"**Quick Facts:** {item.quick_facts}")
        if item.trivia:
            lines.append(f"**DYK?:** >!{item.trivia}!<")
        lines.append(f"Wiki: [{item.name}]({item.wiki_url})")
        sections.append("\n\n".join(lines))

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

    footer = (
        "\n\n---\n"
        f"^(I'm a Stardew Valley lookup bot! Mention items with `[[Item Name]]` · "
        f"[GitHub]({repo_url}) · reply `!optout` to opt out.)"
    )
    return FormattedReply(
        markdown=body + footer,
        matched_items=tuple(item.name for item in resolved),
        wiki_fallback_items=tuple(wiki_fallbacks),
        unknown_items=tuple(unknown),
        truncated_count=truncated_count,
    )
