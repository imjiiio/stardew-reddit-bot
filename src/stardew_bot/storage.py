"""SQLite-backed state store for deduplication, cooldowns, opt-outs, and metrics."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from stardew_bot.database import StardewItem, normalize_key
from stardew_bot.parser import EventRecord

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS replied_things (
    thing_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    subreddit TEXT NOT NULL,
    author TEXT,
    thread_id TEXT NOT NULL,
    replied_at REAL NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cooldowns (
    scope TEXT NOT NULL,       -- 'user' | 'thread'
    scope_key TEXT NOT NULL,
    last_action_at REAL NOT NULL,
    PRIMARY KEY (scope, scope_key)
);

CREATE TABLE IF NOT EXISTS opted_out_users (
    username TEXT PRIMARY KEY,
    opted_out_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS event_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thing_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    subreddit TEXT NOT NULL,
    author TEXT,
    flair TEXT,
    intent TEXT NOT NULL,
    matched_items TEXT NOT NULL,  -- JSON array of resolved canonical item names
    action TEXT NOT NULL,         -- replied | dry_run_reply | skipped_* | opted_out | opted_in | error
    detail TEXT,
    processed_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_event_logs_processed_at ON event_logs(processed_at);
CREATE INDEX IF NOT EXISTS idx_event_logs_action ON event_logs(action);

CREATE TABLE IF NOT EXISTS missing_items (
    normalized_key TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    wiki_url TEXT,
    wiki_summary TEXT,
    request_count INTEGER NOT NULL DEFAULT 1,
    first_seen_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    last_subreddit TEXT,
    last_thing_id TEXT,
    resolved INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS wiki_cache (
    normalized_key TEXT PRIMARY KEY,
    found INTEGER NOT NULL,
    title TEXT,
    description TEXT,
    wiki_url TEXT,
    fetched_at REAL NOT NULL
);
"""


class StateStore:
    """Thread-safe SQLite store for bot idempotency, guardrails, and telemetry."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            str(self.db_path),
            timeout=15.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # --- Deduplication ---

    def has_replied(self, thing_id: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM replied_things WHERE thing_id = ?", (thing_id,)
        ).fetchone()
        return row is not None

    def mark_replied(
        self,
        record: EventRecord,
        *,
        dry_run: bool = False,
        now: float | None = None,
    ) -> None:
        ts = now if now is not None else time.time()
        with self._conn:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO replied_things
                    (thing_id, kind, subreddit, author, thread_id, replied_at, dry_run)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.thing_id,
                    record.kind,
                    record.subreddit,
                    record.author,
                    record.thread_id,
                    ts,
                    1 if dry_run else 0,
                ),
            )

    # --- Cooldowns ---

    def is_on_cooldown(
        self,
        scope: str,
        scope_key: str,
        cooldown_seconds: int,
        *,
        now: float | None = None,
    ) -> bool:
        if cooldown_seconds <= 0 or not scope_key:
            return False
        ts = now if now is not None else time.time()
        row = self._conn.execute(
            "SELECT last_action_at FROM cooldowns WHERE scope = ? AND scope_key = ?",
            (scope, scope_key.lower()),
        ).fetchone()
        if row is None:
            return False
        return (ts - float(row["last_action_at"])) < cooldown_seconds

    def touch_cooldown(
        self,
        scope: str,
        scope_key: str,
        *,
        now: float | None = None,
    ) -> None:
        if not scope_key:
            return
        ts = now if now is not None else time.time()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO cooldowns (scope, scope_key, last_action_at)
                VALUES (?, ?, ?)
                ON CONFLICT(scope, scope_key) DO UPDATE SET last_action_at = excluded.last_action_at
                """,
                (scope, scope_key.lower(), ts),
            )

    # --- Opt-out / Opt-in ---

    def is_opted_out(self, username: str | None) -> bool:
        if not username:
            return False
        row = self._conn.execute(
            "SELECT 1 FROM opted_out_users WHERE username = ?",
            (username.lower(),),
        ).fetchone()
        return row is not None

    def set_opted_out(self, username: str, opted_out: bool, *, now: float | None = None) -> None:
        key = username.lower()
        ts = now if now is not None else time.time()
        with self._conn:
            if opted_out:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO opted_out_users (username, opted_out_at)
                    VALUES (?, ?)
                    """,
                    (key, ts),
                )
            else:
                self._conn.execute(
                    "DELETE FROM opted_out_users WHERE username = ?",
                    (key,),
                )

    # --- Event & Action Logging ---

    def log_event(
        self,
        record: EventRecord,
        *,
        action: str,
        matched_items: list[str] | tuple[str, ...] = (),
        detail: str | None = None,
        now: float | None = None,
    ) -> None:
        ts = now if now is not None else time.time()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO event_logs
                    (thing_id, kind, subreddit, author, flair, intent, matched_items, action, detail, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.thing_id,
                    record.kind,
                    record.subreddit,
                    record.author,
                    record.flair,
                    record.intent,
                    json.dumps(list(matched_items)),
                    action,
                    detail,
                    ts,
                ),
            )

    # --- Wiki API Cache ---

    def get_wiki_cache(
        self,
        normalized_key: str,
        *,
        ttl_seconds: int = 86400,
        now: float | None = None,
    ) -> tuple[bool, StardewItem | None]:
        """Return (cache_hit, StardewItem | None) if a fresh cache entry exists."""
        ts = now if now is not None else time.time()
        row = self._conn.execute(
            "SELECT found, title, description, wiki_url, fetched_at FROM wiki_cache WHERE normalized_key = ?",
            (normalized_key,),
        ).fetchone()
        if row is None or (ts - float(row["fetched_at"])) >= ttl_seconds:
            return False, None
        if not row["found"]:
            return True, None
        return True, StardewItem(
            name=str(row["title"]),
            category="Wiki Lookup",
            season="",
            description=str(row["description"]),
            trivia="",
            source="wiki",
            custom_wiki_url=str(row["wiki_url"]),
        )

    def set_wiki_cache(
        self,
        normalized_key: str,
        item: StardewItem | None,
        *,
        now: float | None = None,
    ) -> None:
        ts = now if now is not None else time.time()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO wiki_cache (normalized_key, found, title, description, wiki_url, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(normalized_key) DO UPDATE SET
                    found = excluded.found,
                    title = excluded.title,
                    description = excluded.description,
                    wiki_url = excluded.wiki_url,
                    fetched_at = excluded.fetched_at
                """,
                (
                    normalized_key,
                    1 if item is not None else 0,
                    item.name if item is not None else None,
                    item.description if item is not None else None,
                    item.wiki_url if item is not None else None,
                    ts,
                ),
            )

    # --- Flagged Missing Items Queue ---

    def flag_missing_item(
        self,
        display_name: str,
        *,
        wiki_url: str | None = None,
        wiki_summary: str | None = None,
        subreddit: str | None = None,
        thing_id: str | None = None,
        now: float | None = None,
    ) -> None:
        """Record or increment a missing local-JSON item requested by Redditors."""
        key = normalize_key(display_name)
        if not key:
            return
        ts = now if now is not None else time.time()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO missing_items
                    (normalized_key, display_name, wiki_url, wiki_summary, request_count,
                     first_seen_at, last_seen_at, last_subreddit, last_thing_id, resolved)
                VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, 0)
                ON CONFLICT(normalized_key) DO UPDATE SET
                    request_count = missing_items.request_count + 1,
                    wiki_url = COALESCE(excluded.wiki_url, missing_items.wiki_url),
                    wiki_summary = COALESCE(excluded.wiki_summary, missing_items.wiki_summary),
                    last_seen_at = excluded.last_seen_at,
                    last_subreddit = excluded.last_subreddit,
                    last_thing_id = excluded.last_thing_id,
                    resolved = 0
                """,
                (key, display_name.strip(), wiki_url, wiki_summary, ts, ts, subreddit, thing_id),
            )

    def get_flagged_missing_items(self, limit: int = 25) -> list[dict[str, Any]]:
        """Return unresolved flagged missing items ordered by request_count desc."""
        rows = self._conn.execute(
            """
            SELECT normalized_key, display_name, wiki_url, wiki_summary,
                   request_count, first_seen_at, last_seen_at, last_subreddit
            FROM missing_items
            WHERE resolved = 0
            ORDER BY request_count DESC, last_seen_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def mark_missing_item_resolved(self, item_name: str) -> None:
        key = normalize_key(item_name)
        with self._conn:
            self._conn.execute(
                "UPDATE missing_items SET resolved = 1 WHERE normalized_key = ?",
                (key,),
            )

    # --- Metrics Queries ---

    def get_metrics_summary(self, since_utc: float | None = None) -> dict[str, Any]:
        """Aggregate event counts, action breakdown, and top looked-up items."""
        where = ""
        params: tuple[Any, ...] = ()
        if since_utc is not None:
            where = "WHERE processed_at >= ?"
            params = (since_utc,)

        total_events = self._conn.execute(
            f"SELECT COUNT(*) AS c FROM event_logs {where}", params
        ).fetchone()["c"]

        action_rows = self._conn.execute(
            f"SELECT action, COUNT(*) AS c FROM event_logs {where} GROUP BY action ORDER BY c DESC",
            params,
        ).fetchall()
        actions = {row["action"]: row["c"] for row in action_rows}

        kind_rows = self._conn.execute(
            f"SELECT kind, COUNT(*) AS c FROM event_logs {where} GROUP BY kind",
            params,
        ).fetchall()
        kinds = {row["kind"]: row["c"] for row in kind_rows}

        item_counts: dict[str, int] = {}
        item_rows = self._conn.execute(
            f"SELECT matched_items FROM event_logs {where}", params
        ).fetchall()
        for row in item_rows:
            for item_name in json.loads(row["matched_items"]):
                item_counts[item_name] = item_counts.get(item_name, 0) + 1

        top_items = sorted(item_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:10]

        opted_out_count = self._conn.execute(
            "SELECT COUNT(*) AS c FROM opted_out_users"
        ).fetchone()["c"]
        replied_total = self._conn.execute(
            "SELECT COUNT(*) AS c FROM replied_things"
        ).fetchone()["c"]
        flagged_missing = self.get_flagged_missing_items(limit=10)

        return {
            "total_events": total_events,
            "replied_things_total": replied_total,
            "opted_out_users": opted_out_count,
            "by_kind": kinds,
            "by_action": actions,
            "top_items": [{"item": name, "count": count} for name, count in top_items],
            "flagged_missing_items": flagged_missing,
        }
