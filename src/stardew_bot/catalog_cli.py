"""Interactive CLI form to add items or curate flagged missing items into local JSON."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from stardew_bot.database import KnowledgeBase, StardewItem
from stardew_bot.storage import StateStore
from stardew_bot.wiki_client import StardewWikiClient

COMMON_CATEGORIES = ("Crops", "Animals", "Villagers", "Fish", "Minerals", "Weapons", "Items")


def _prompt(
    label: str,
    *,
    default: str = "",
    required: bool = False,
    input_fn: Callable[[str], str] = input,
) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        raw = input_fn(f"{label}{suffix}: ").strip()
        value = raw if raw else default
        if value or not required:
            return value
        print("  (This field is required — please enter a value.)")


def interactive_add_item(
    *,
    items_json_path: str | Path,
    prefill_name: str = "",
    prefill_description: str = "",
    wiki_client: StardewWikiClient | None = None,
    store: StateStore | None = None,
    input_fn: Callable[[str], str] = input,
) -> StardewItem | None:
    """Prompt the operator for item metadata, auto-sort, and save to stardew_database.json."""
    kb = KnowledgeBase.from_json(items_json_path)

    print("\n=== Add / Update Stardew Valley Item ===")
    name = _prompt("Item name", default=prefill_name, required=True, input_fn=input_fn)

    wiki_desc = prefill_description
    if not wiki_desc and wiki_client is not None:
        fetched = wiki_client.fetch_item(name)
        if fetched is not None:
            wiki_desc = fetched.description
            if fetched.name:
                name = fetched.name
            print(f"  (Auto-fetched summary from Stardew Wiki for '{name}')")

    print(f"  Suggested categories: {', '.join(COMMON_CATEGORIES)}")
    category = _prompt("Category", default="Items", required=True, input_fn=input_fn)
    season = _prompt("Season / Birthday (e.g. Spring, Fall 13, All)", default="All", input_fn=input_fn)
    description = _prompt("Description", default=wiki_desc, required=True, input_fn=input_fn)
    quick_facts = _prompt(
        "Quick Facts (optional, e.g. Loved Gifts / Growth & Profit tip)",
        default="",
        input_fn=input_fn,
    )
    trivia = _prompt("DYK? Trivia (optional)", default="", input_fn=input_fn)
    aliases_raw = _prompt("Aliases (comma-separated, optional)", default="", input_fn=input_fn)
    aliases = tuple(a.strip() for a in aliases_raw.split(",") if a.strip())

    item = StardewItem(
        name=name,
        category=category,
        season=season,
        description=description,
        trivia=trivia,
        quick_facts=quick_facts,
        aliases=aliases,
    )

    kb.upsert_item(item)
    kb.save_to_json(items_json_path)
    if store is not None:
        store.mark_missing_item_resolved(item.name)

    print(f"✅ Saved '{item.name}' ({item.category}) and auto-sorted {items_json_path}!")
    return item


def review_flagged_missing_items(
    *,
    items_json_path: str | Path,
    store: StateStore,
    wiki_client: StardewWikiClient | None = None,
    input_fn: Callable[[str], str] = input,
) -> int:
    """Walk through flagged missing items from SQLite and add chosen ones to local JSON."""
    flagged = store.get_flagged_missing_items(limit=25)
    if not flagged:
        print("No flagged missing items waiting for review!")
        return 0

    print(f"\nFound {len(flagged)} flagged missing item(s) requested on Reddit:")
    added = 0
    for idx, entry in enumerate(flagged, start=1):
        name = entry["display_name"]
        count = entry["request_count"]
        url = entry.get("wiki_url") or ""
        print(f"\n[{idx}/{len(flagged)}] {name} — requested {count}x  {url}")
        choice = input_fn("Action ([a]dd / [s]kip / [d]ismiss / [q]uit) [s]: ").strip().lower() or "s"
        if choice == "q":
            break
        if choice == "d":
            store.mark_missing_item_resolved(name)
            print(f"  Dismissed '{name}'.")
            continue
        if choice == "a":
            interactive_add_item(
                items_json_path=items_json_path,
                prefill_name=name,
                prefill_description=entry.get("wiki_summary") or "",
                wiki_client=wiki_client,
                store=store,
                input_fn=input_fn,
            )
            added += 1
    return added
