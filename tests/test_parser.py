"""Tests for structured Reddit comment and submission parsing."""

from types import SimpleNamespace

from stardew_bot.parser import extract_item_queries, parse_comment, parse_submission


def test_extract_item_queries_dedupes_preserving_order():
    text = "I love [[Starfruit]] and [[starfruit]] and [[Coffee   Bean]] and [[Abigail]]!"
    assert extract_item_queries(text) == ("Starfruit", "Coffee Bean", "Abigail")


def test_extract_item_queries_ignores_quotes_and_code_blocks():
    text = (
        "> Mention items with [[Item Name]]\n"
        "Here is inline code `[[Melon]]` and a fenced block:\n"
        "```\n[[Parsnip]]\n```\n"
        r"Actually tell me about \[\[Starfruit\]\]!"
    )
    assert extract_item_queries(text) == ("Starfruit",)


def test_parse_comment_with_items():
    comment = SimpleNamespace(
        id="abc123",
        fullname="t1_abc123",
        subreddit=SimpleNamespace(display_name="StardewValley"),
        author=SimpleNamespace(name="farmer_joja"),
        link_id="t3_post99",
        author_flair_text="Year 4",
        body="Should I plant [[Starfruit]] or [[Ancient Fruit]]?",
        created_utc=1755000000.0,
    )
    record = parse_comment(comment)
    assert record.thing_id == "t1_abc123"
    assert record.kind == "comment"
    assert record.author == "farmer_joja"
    assert record.thread_id == "post99"
    assert record.flair == "Year 4"
    assert record.requested_items == ("Starfruit", "Ancient Fruit")
    assert record.intent == "lookup"


def test_parse_comment_deleted_author_does_not_crash():
    comment = SimpleNamespace(
        id="del1",
        fullname="t1_del1",
        subreddit=SimpleNamespace(display_name="StardewValley"),
        author=None,
        link_id="t3_post1",
        author_flair_text=None,
        body="[[Melon]]",
        created_utc=1755000000.0,
    )
    record = parse_comment(comment)
    assert record.author is None
    assert record.requested_items == ("Melon",)


def test_parse_submission_with_flair_and_body_triggers():
    submission = SimpleNamespace(
        id="xyz789",
        fullname="t3_xyz789",
        subreddit=SimpleNamespace(display_name="StardewValley"),
        author=SimpleNamespace(name="new_farmer"),
        link_flair_text="Question",
        title="Help with [[Prismatic Shard]]",
        selftext="Should I donate it or get [[Galaxy Sword]]?",
        created_utc=1755000100.0,
    )
    record = parse_submission(submission)
    assert record.kind == "submission"
    assert record.thread_id == "xyz789"
    assert record.flair == "Question"
    assert record.requested_items == ("Prismatic Shard", "Galaxy Sword")
    assert record.intent == "lookup"


def test_parse_optout_and_optin_intents():
    c_out = SimpleNamespace(
        id="o1",
        fullname="t1_o1",
        subreddit="testingground4bots",
        author=SimpleNamespace(name="user1"),
        link_id="t3_t1",
        body="Please !optout from replies",
        created_utc=1.0,
    )
    c_in = SimpleNamespace(
        id="o2",
        fullname="t1_o2",
        subreddit="testingground4bots",
        author=SimpleNamespace(name="user1"),
        link_id="t3_t1",
        body="!opt-in again please",
        created_utc=2.0,
    )
    assert parse_comment(c_out).intent == "optout"
    assert parse_comment(c_in).intent == "optin"
