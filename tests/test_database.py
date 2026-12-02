"""Tests for the Stardew Valley KnowledgeBase."""

from pathlib import Path

from stardew_bot.database import KnowledgeBase, generate_wiki_url

DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "stardew_database.json"


def test_load_real_database():
    kb = KnowledgeBase.from_json(DATA_PATH)
    assert len(kb) >= 50


def test_exact_and_case_insensitive_lookup():
    kb = KnowledgeBase.from_json(DATA_PATH)
    item = kb.lookup("  starfruit ")
    assert item is not None
    assert item.name == "Starfruit"
    assert item.category == "Crops"


def test_alias_and_plural_lookup():
    kb = KnowledgeBase.from_json(DATA_PATH)
    assert kb.lookup("elliot").name == "Elliott"
    assert kb.lookup("pigs").name == "Pig"
    assert kb.lookup("blueberries").name == "Blueberry"
    assert kb.lookup("cat").name == "Pets"


def test_fuzzy_typo_lookup():
    kb = KnowledgeBase.from_json(DATA_PATH)
    item = kb.lookup("Starfrut")
    assert item is not None
    assert item.name == "Starfruit"


def test_unknown_item_returns_none():
    kb = KnowledgeBase.from_json(DATA_PATH)
    assert kb.lookup("totally nonexistent laser sword") is None


def test_wiki_url_encoding():
    assert generate_wiki_url("Red Cabbage") == "https://stardewvalleywiki.com/Red_Cabbage"
    assert generate_wiki_url("Coffee Bean") == "https://stardewvalleywiki.com/Coffee_Bean"
