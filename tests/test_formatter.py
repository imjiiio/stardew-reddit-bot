"""Tests for the Markdown reply formatter."""

from pathlib import Path

from stardew_bot.database import KnowledgeBase
from stardew_bot.formatter import build_item_reply

DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "stardew_database.json"


def test_format_known_item_with_spoiler_and_wiki_link():
    kb = KnowledgeBase.from_json(DATA_PATH)
    result = build_item_reply(("Starfruit",), kb)
    assert result.markdown is not None
    assert result.matched_items == ("Starfruit",)
    assert "**Starfruit**" in result.markdown
    assert ">!" in result.markdown and "!<" in result.markdown
    assert "https://stardewvalleywiki.com/Starfruit" in result.markdown
    assert "!optout" in result.markdown


def test_dedupes_aliases_to_single_canonical_item():
    kb = KnowledgeBase.from_json(DATA_PATH)
    result = build_item_reply(("Pig", "pigs", "truffle"), kb)
    assert result.matched_items == ("Pig",)


def test_caps_items_per_reply():
    kb = KnowledgeBase.from_json(DATA_PATH)
    queries = ("Starfruit", "Melon", "Blueberry", "Corn", "Hops", "Wheat")
    result = build_item_reply(queries, kb, max_items=3)
    assert len(result.matched_items) == 3
    assert result.truncated_count == 3
    assert "+3 more item(s) omitted" in result.markdown


def test_unknown_items_suppressed_by_default():
    kb = KnowledgeBase.from_json(DATA_PATH)
    result = build_item_reply(("NotAnItemXYZ",), kb, reply_on_unknown=False)
    assert result.markdown is None
    assert result.unknown_items == ("NotAnItemXYZ",)


def test_unknown_items_included_when_enabled():
    kb = KnowledgeBase.from_json(DATA_PATH)
    result = build_item_reply(("NotAnItemXYZ",), kb, reply_on_unknown=True)
    assert result.markdown is not None
    assert "couldn't find that item" in result.markdown
