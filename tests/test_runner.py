"""Tests for StardewBotRunner: guardrails, dry-run, live reply, and error recovery."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from praw.exceptions import RedditAPIException, RedditErrorItem
from prawcore.exceptions import ServerError

from stardew_bot.config import BotConfig
from stardew_bot.database import KnowledgeBase, StardewItem
from stardew_bot.metrics import format_metrics_report
from stardew_bot.runner import StardewBotRunner, parse_ratelimit_wait_seconds
from stardew_bot.storage import StateStore

DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "stardew_database.json"


def _fake_comment(
    comment_id: str = "c1",
    author: str | None = "farmer1",
    body: str = "Tell me about [[Starfruit]]",
    thread_id: str = "t1",
) -> MagicMock:
    obj = MagicMock()
    obj.id = comment_id
    obj.fullname = f"t1_{comment_id}"
    obj.subreddit = SimpleNamespace(display_name="testingground4bots")
    obj.author = SimpleNamespace(name=author) if author is not None else None
    obj.link_id = f"t3_{thread_id}"
    obj.author_flair_text = None
    obj.body = body
    obj.created_utc = 1755000000.0
    return obj


def _make_runner(tmp_path: Path, *, dry_run: bool = False, clock_val: list[float] | None = None):
    now_ref = clock_val if clock_val is not None else [1000.0]
    sleeps: list[float] = []
    config = BotConfig(
        target_subreddit="testingground4bots",
        dry_run=dry_run,
        stream_mode="comments",
        wiki_fallback_enabled=False,
        user_cooldown_seconds=120,
        thread_cooldown_seconds=60,
        backoff_base_seconds=2.0,
        backoff_max_seconds=10.0,
        database_path=tmp_path / "state.db",
        items_json_path=DATA_PATH,
    )
    kb = KnowledgeBase.from_json(DATA_PATH)
    store = StateStore(config.database_path)
    reddit = MagicMock()
    runner = StardewBotRunner(
        reddit=reddit,
        config=config,
        kb=kb,
        store=store,
        bot_username="Stardew-Valley-Bot",
        sleep_fn=sleeps.append,
        clock_fn=lambda: now_ref[0],
    )
    return runner, store, sleeps, now_ref


def test_dry_run_logs_without_calling_reply(tmp_path):
    runner, store, _, _ = _make_runner(tmp_path, dry_run=True)
    try:
        comment = _fake_comment()
        action = runner.process_thing(comment, "comment")
        assert action == "dry_run_reply"
        comment.reply.assert_not_called()
        assert store.has_replied("t1_c1")
    finally:
        store.close()


def test_live_reply_and_duplicate_prevention(tmp_path):
    runner, store, _, now_ref = _make_runner(tmp_path, dry_run=False)
    try:
        comment = _fake_comment(comment_id="dup1")
        assert runner.process_thing(comment, "comment") == "replied"
        comment.reply.assert_called_once()

        # Advance past cooldowns and replay same comment — must still skip as duplicate
        now_ref[0] += 500.0
        assert runner.process_thing(comment, "comment") == "skipped_duplicate"
        assert comment.reply.call_count == 1
    finally:
        store.close()


def test_self_and_deleted_author_skipped(tmp_path):
    runner, store, _, _ = _make_runner(tmp_path, dry_run=False)
    try:
        self_comment = _fake_comment(comment_id="s1", author="Stardew-Valley-Bot")
        deleted_comment = _fake_comment(comment_id="d1", author=None)
        assert runner.process_thing(self_comment, "comment") == "skipped_self"
        assert runner.process_thing(deleted_comment, "comment") == "skipped_deleted_author"
        self_comment.reply.assert_not_called()
        deleted_comment.reply.assert_not_called()
    finally:
        store.close()


def test_user_and_thread_cooldowns(tmp_path):
    runner, store, _, now_ref = _make_runner(tmp_path, dry_run=False)
    try:
        c1 = _fake_comment(comment_id="c1", author="alice", thread_id="th1")
        c2 = _fake_comment(comment_id="c2", author="alice", thread_id="th2")
        c3 = _fake_comment(comment_id="c3", author="bob", thread_id="th1")

        assert runner.process_thing(c1, "comment") == "replied"
        assert runner.process_thing(c2, "comment") == "skipped_cooldown_user"
        assert runner.process_thing(c3, "comment") == "skipped_cooldown_thread"

        now_ref[0] += 130.0
        assert runner.process_thing(c2, "comment") == "replied"
    finally:
        store.close()


def test_optout_and_optin_flow(tmp_path):
    runner, store, _, _ = _make_runner(tmp_path, dry_run=False)
    try:
        c_out = _fake_comment(comment_id="o1", author="carol", body="!optout")
        c_lookup = _fake_comment(comment_id="o2", author="carol", body="[[Abigail]]")
        c_in = _fake_comment(comment_id="o3", author="carol", body="!optin")
        c_lookup2 = _fake_comment(comment_id="o4", author="carol", body="[[Abigail]]")

        assert runner.process_thing(c_out, "comment") == "opted_out"
        assert runner.process_thing(c_lookup, "comment") == "skipped_opted_out"
        assert runner.process_thing(c_in, "comment") == "opted_in"
        assert runner.process_thing(c_lookup2, "comment") == "replied"
    finally:
        store.close()


def test_ratelimit_exception_sleeps_and_does_not_mark_replied(tmp_path):
    runner, store, sleeps, _ = _make_runner(tmp_path, dry_run=False)
    try:
        comment = _fake_comment(comment_id="rl1")
        err_item = RedditErrorItem(
            error_type="RATELIMIT",
            message="Looks like you've been doing that a lot. Take a break for 2 minutes before trying again.",
            field="ratelimit",
        )
        comment.reply.side_effect = RedditAPIException([err_item])

        action = runner.process_thing(comment, "comment")
        assert action == "error_ratelimit"
        assert not store.has_replied("t1_rl1")
        assert sleeps and sleeps[0] >= 120.0
    finally:
        store.close()


def test_run_once_and_metrics_report(tmp_path):
    runner, store, _, _ = _make_runner(tmp_path, dry_run=True)
    try:
        fake_sub = MagicMock()
        fake_sub.comments.return_value = [_fake_comment(comment_id="once1")]
        fake_sub.new.return_value = []
        runner.reddit.subreddit.return_value = fake_sub

        count = runner.run_once(limit=10)
        assert count == 1
        report = format_metrics_report(store, days=None)
        assert "Starfruit: 1" in report
        assert "dry_run_reply: 1" in report
    finally:
        store.close()


def test_parse_ratelimit_wait_seconds():
    assert parse_ratelimit_wait_seconds(Exception("Take a break for 3 minutes")) == 185.0
    assert parse_ratelimit_wait_seconds(Exception("Try again in 45 seconds")) == 47.0
    assert parse_ratelimit_wait_seconds(Exception("Unknown limit"), fallback=30.0) == 30.0


def test_stream_recovers_from_transient_prawcore_error(tmp_path):
    runner, store, sleeps, _ = _make_runner(tmp_path, dry_run=True)
    try:
        fake_sub = MagicMock()
        good_comment = _fake_comment(comment_id="ok1")

        calls = {"n": 0}

        def _flaky_comments(**_kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ServerError(MagicMock(status_code=503))
            yield good_comment
            runner.request_stop()
            yield None

        fake_sub.stream.comments.side_effect = _flaky_comments
        fake_sub.stream.submissions.side_effect = lambda **_kwargs: iter([None])
        runner.reddit.subreddit.return_value = fake_sub

        runner.run_forever()
        assert store.has_replied("t1_ok1")
        assert runner.status.total_errors == 1
        assert len(sleeps) >= 1
    finally:
        store.close()


def test_wiki_fallback_replies_and_flags_missing_item_while_tier3_is_silent(tmp_path):
    config = BotConfig(
        target_subreddit="testingground4bots",
        dry_run=False,
        stream_mode="comments",
        wiki_fallback_enabled=True,
        database_path=tmp_path / "state.db",
        items_json_path=DATA_PATH,
    )
    kb = KnowledgeBase.from_json(DATA_PATH)
    wiki_client = MagicMock()
    wiki_client.fetch_item.side_effect = lambda q: (
        StardewItem(
            name="Return Scepter",
            category="Wiki Lookup",
            season="",
            description="A golden tool sold by Krobus that warps you straight to your farmhouse door.",
            trivia="",
            source="wiki",
            custom_wiki_url="https://stardewvalleywiki.com/Return_Scepter",
        )
        if "scepter" in q.lower()
        else None
    )

    with StateStore(config.database_path) as store:
        runner = StardewBotRunner(
            reddit=MagicMock(),
            config=config,
            kb=kb,
            store=store,
            wiki_client=wiki_client,
            bot_username="Stardew-Valley-Bot",
            clock_fn=lambda: 5000.0,
        )
        c_wiki = _fake_comment(comment_id="w1", author="farmerA", body="Need [[Return Scepter]]", thread_id="tw1")
        c_miss = _fake_comment(comment_id="w2", author="farmerB", body="What is [[NotARealThing999]]?", thread_id="tw2")

        assert runner.process_thing(c_wiki, "comment") == "replied"
        c_wiki.reply.assert_called_once()
        flagged = store.get_flagged_missing_items()
        assert len(flagged) == 1
        assert flagged[0]["display_name"] == "Return Scepter"

        assert runner.process_thing(c_miss, "comment") == "skipped_unknown_items"
        c_miss.reply.assert_not_called()
