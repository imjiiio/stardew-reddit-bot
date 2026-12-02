"""Tests for Wiki API fallback, SQLite caching, missing-item flagging, and interactive CLI form."""

from pathlib import Path
from unittest.mock import MagicMock

from stardew_bot.catalog_cli import interactive_add_item, review_flagged_missing_items
from stardew_bot.database import KnowledgeBase, StardewItem
from stardew_bot.storage import StateStore
from stardew_bot.wiki_client import StardewWikiClient, lookup_with_cache


def _mock_wiki_response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = payload
    return resp


def test_wiki_client_fetches_valid_page():
    session = MagicMock()
    session.get.return_value = _mock_wiki_response(
        {
            "query": {
                "pages": [
                    {
                        "ns": 0,
                        "title": "Iridium Sprinkler",
                        "extract": "The Iridium Sprinkler is a crafted item that waters 24 adjacent tiles every morning.",
                        "fullurl": "https://stardewvalleywiki.com/Iridium_Sprinkler",
                    }
                ]
            }
        }
    )
    client = StardewWikiClient(session=session)
    item = client.fetch_item("iridium sprinkler")
    assert item is not None
    assert item.name == "Iridium Sprinkler"
    assert item.source == "wiki"
    assert "24 adjacent tiles" in item.description


def test_wiki_client_skips_missing_and_disambiguation():
    session = MagicMock()
    session.get.return_value = _mock_wiki_response({"query": {"pages": [{"missing": True}]}})
    client = StardewWikiClient(session=session)
    assert client.fetch_item("NotARealThing") is None

    session.get.return_value = _mock_wiki_response(
        {
            "query": {
                "pages": [
                    {
                        "ns": 0,
                        "title": "Seeds",
                        "extract": "Seeds may refer to...",
                        "pageprops": {"disambiguation": ""},
                    }
                ]
            }
        }
    )
    assert client.fetch_item("Seeds") is None


def test_wiki_lookup_uses_sqlite_cache(tmp_path):
    session = MagicMock()
    session.get.return_value = _mock_wiki_response(
        {
            "query": {
                "pages": [
                    {
                        "ns": 0,
                        "title": "Junimo Hut",
                        "extract": "A farm building purchasable from the Wizard's Tower.",
                        "fullurl": "https://stardewvalleywiki.com/Junimo_Hut",
                    }
                ]
            }
        }
    )
    client = StardewWikiClient(session=session)
    with StateStore(tmp_path / "state.db") as store:
        first = lookup_with_cache("Junimo Hut", wiki_client=client, store=store, now=1000.0)
        second = lookup_with_cache("junimo hut", wiki_client=client, store=store, now=1050.0)
        assert first is not None and second is not None
        assert first.name == second.name == "Junimo Hut"
        assert session.get.call_count == 1  # Second call served from SQLite cache


def test_interactive_add_item_and_review_missing_autosorts_json(tmp_path):
    json_path = tmp_path / "stardew_database.json"
    kb = KnowledgeBase(
        [
            StardewItem(
                name="Starfruit",
                category="Crops",
                season="Summer",
                description="High-value summer crop.",
                trivia="Kegs!",
            )
        ]
    )
    kb.save_to_json(json_path)

    with StateStore(tmp_path / "state.db") as store:
        store.flag_missing_item(
            "Iridium Sprinkler",
            wiki_url="https://stardewvalleywiki.com/Iridium_Sprinkler",
            wiki_summary="Waters 24 adjacent tiles every morning.",
            subreddit="StardewValley",
            thing_id="t1_abc",
            now=2000.0,
        )
        assert len(store.get_flagged_missing_items()) == 1

        answers = iter(
            [
                "a",                 # action: add
                "",                  # accept prefilled name ("Iridium Sprinkler")
                "Crafting",          # category
                "All",               # season
                "",                  # accept prefilled description
                "Costs 1 Gold Bar + 1 Iridium Bar + 1 Battery Pack",  # quick_facts
                "Krobus sells one every Friday for 10,000g!",         # trivia
                "iridium sprinklers",                                 # aliases
            ]
        )
        added = review_flagged_missing_items(
            items_json_path=json_path,
            store=store,
            wiki_client=None,
            input_fn=lambda _prompt: next(answers),
        )
        assert added == 1
        assert store.get_flagged_missing_items() == []

    reloaded = KnowledgeBase.from_json(json_path)
    item = reloaded.lookup("iridium sprinklers")
    assert item is not None
    assert item.name == "Iridium Sprinkler"
    assert item.category == "Crafting"
    assert "Krobus" in item.trivia

    # Test direct interactive_add_item too
    answers2 = iter(["", "Crops", "Fall", "A sweet fall crop.", "", "", ""])
    interactive_add_item(
        items_json_path=json_path,
        prefill_name="Cranberries",
        wiki_client=None,
        input_fn=lambda _prompt: next(answers2),
    )
    reloaded2 = KnowledgeBase.from_json(json_path)
    assert reloaded2.lookup("Cranberries") is not None
