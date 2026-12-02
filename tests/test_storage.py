"""Tests for SQLite persistence: deduplication, cooldowns, opt-outs, and metrics."""

from stardew_bot.parser import EventRecord
from stardew_bot.storage import StateStore


def _make_record(thing_id: str = "t1_1", author: str = "alice", thread_id: str = "th1") -> EventRecord:
    return EventRecord(
        thing_id=thing_id,
        short_id=thing_id.split("_")[-1],
        kind="comment",
        subreddit="testingground4bots",
        author=author,
        thread_id=thread_id,
        flair=None,
        title="",
        body="[[Starfruit]]",
        created_utc=1000.0,
        requested_items=("Starfruit",),
        intent="lookup",
    )


def test_deduplication_persists_across_restarts(tmp_path):
    db_file = tmp_path / "state.db"
    rec = _make_record("t1_persist")

    with StateStore(db_file) as store:
        assert not store.has_replied(rec.thing_id)
        store.mark_replied(rec, dry_run=False, now=1000.0)
        assert store.has_replied(rec.thing_id)

    # Re-open fresh connection to simulate process restart
    with StateStore(db_file) as reopened:
        assert reopened.has_replied(rec.thing_id)


def test_cooldowns_enforce_and_expire(tmp_path):
    with StateStore(tmp_path / "state.db") as store:
        assert not store.is_on_cooldown("user", "Alice", 120, now=1000.0)
        store.touch_cooldown("user", "Alice", now=1000.0)

        # Case-insensitive & active within 120s
        assert store.is_on_cooldown("user", "alice", 120, now=1060.0)
        # Expired at 120s
        assert not store.is_on_cooldown("user", "alice", 120, now=1120.0)


def test_optout_and_optin_persistence(tmp_path):
    with StateStore(tmp_path / "state.db") as store:
        assert not store.is_opted_out("Bob")
        store.set_opted_out("Bob", True, now=500.0)
        assert store.is_opted_out("bob")
        store.set_opted_out("bob", False, now=600.0)
        assert not store.is_opted_out("Bob")


def test_metrics_summary_aggregates_events_and_top_items(tmp_path):
    with StateStore(tmp_path / "state.db") as store:
        r1 = _make_record("t1_1", author="u1")
        r2 = _make_record("t1_2", author="u2")
        store.mark_replied(r1, now=2000.0)
        store.log_event(r1, action="replied", matched_items=["Starfruit", "Abigail"], now=2000.0)
        store.log_event(r2, action="dry_run_reply", matched_items=["Starfruit"], now=2010.0)

        summary = store.get_metrics_summary(since_utc=1900.0)
        assert summary["total_events"] == 2
        assert summary["replied_things_total"] == 1
        assert summary["by_action"]["replied"] == 1
        assert summary["by_action"]["dry_run_reply"] == 1
        assert summary["top_items"][0] == {"item": "Starfruit", "count": 2}
