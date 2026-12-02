"""Stardew Valley item knowledge base with exact, alias, and fuzzy lookup."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

WIKI_BASE_URL = "https://stardewvalleywiki.com/"
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_key(text: str) -> str:
    """Normalize an item query for case- and whitespace-insensitive matching."""
    return _WHITESPACE_RE.sub(" ", text.strip()).lower()


def generate_wiki_url(item_name: str) -> str:
    """Generate a safely encoded Stardew Valley Wiki URL for an item."""
    slug = quote(item_name.strip().replace(" ", "_"), safe="_()-'")
    return f"{WIKI_BASE_URL}{slug}"


@dataclass(frozen=True)
class StardewItem:
    """A single structured Stardew Valley knowledge-base entry."""

    name: str
    category: str
    season: str
    description: str
    trivia: str
    quick_facts: str = ""
    aliases: tuple[str, ...] = ()
    source: str = "local"  # "local" | "wiki"
    custom_wiki_url: str | None = None

    @property
    def wiki_url(self) -> str:
        return self.custom_wiki_url or generate_wiki_url(self.name)

    def to_json_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "item": self.name,
            "category": self.category,
            "season": self.season,
            "description": self.description,
            "trivia": self.trivia,
        }
        if self.quick_facts:
            payload["quick_facts"] = self.quick_facts
        payload["aliases"] = list(self.aliases)
        return payload


class KnowledgeBase:
    """In-memory index of Stardew Valley items loaded from JSON."""

    def __init__(self, items: list[StardewItem]) -> None:
        self._items: list[StardewItem] = items
        self._index: dict[str, StardewItem] = {}
        for item in items:
            self._index[normalize_key(item.name)] = item
            for alias in item.aliases:
                norm_alias = normalize_key(alias)
                if norm_alias and norm_alias not in self._index:
                    self._index[norm_alias] = item

    @classmethod
    def from_json(cls, path: str | Path) -> "KnowledgeBase":
        """Load Stardew Valley items from a JSON file."""
        file_path = Path(path)
        with file_path.open("r", encoding="utf-8") as handle:
            raw_entries = json.load(handle)

        items: list[StardewItem] = []
        for entry in raw_entries:
            name = str(entry["item"]).strip()
            items.append(
                StardewItem(
                    name=name,
                    category=str(entry.get("category", "General")).strip(),
                    season=str(entry.get("season", "All")).strip(),
                    description=str(entry.get("description", "No description available.")).strip(),
                    trivia=str(entry.get("trivia", "")).strip(),
                    quick_facts=str(entry.get("quick_facts", "")).strip(),
                    aliases=tuple(str(a).strip() for a in entry.get("aliases", []) if str(a).strip()),
                )
            )
        return cls(items)

    def save_to_json(self, path: str | Path) -> None:
        """Persist items sorted cleanly by (category, item name) to JSON."""
        sorted_items = sorted(
            self._items,
            key=lambda it: (it.category.lower(), it.name.lower()),
        )
        file_path = Path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with file_path.open("w", encoding="utf-8") as handle:
            json.dump([it.to_json_dict() for it in sorted_items], handle, indent=2, ensure_ascii=False)
            handle.write("\n")

    def upsert_item(self, item: StardewItem) -> None:
        """Insert or update an item in memory and rebuild the lookup index."""
        target_key = normalize_key(item.name)
        updated = [existing for existing in self._items if normalize_key(existing.name) != target_key]
        updated.append(item)
        self._items = sorted(updated, key=lambda it: (it.category.lower(), it.name.lower()))
        self._index = {}
        for entry in self._items:
            self._index[normalize_key(entry.name)] = entry
            for alias in entry.aliases:
                norm_alias = normalize_key(alias)
                if norm_alias and norm_alias not in self._index:
                    self._index[norm_alias] = entry

    def __len__(self) -> int:
        return len(self._items)

    def lookup(self, query: str, fuzzy_cutoff: float = 0.84) -> StardewItem | None:
        """Resolve an item by exact name, alias, simple plural, or close fuzzy match."""
        key = normalize_key(query)
        if not key:
            return None

        # 1. Exact or alias match
        if key in self._index:
            return self._index[key]

        # 2. Simple plural fallback (e.g. "starfruits" -> "starfruit")
        if key.endswith("s") and key[:-1] in self._index:
            return self._index[key[:-1]]

        # 3. Close fuzzy match for minor typos (e.g. "Starfrut" -> "Starfruit")
        matches = difflib.get_close_matches(key, self._index.keys(), n=1, cutoff=fuzzy_cutoff)
        if matches:
            return self._index[matches[0]]

        return None
