"""Resilient PRAW stream/poll runner with backoff, guardrails, and observability."""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from praw.exceptions import RedditAPIException
from prawcore.exceptions import PrawcoreException

from stardew_bot.config import BotConfig
from stardew_bot.database import KnowledgeBase, StardewItem
from stardew_bot.formatter import build_item_reply
from stardew_bot.parser import EventRecord, parse_comment, parse_submission
from stardew_bot.storage import StateStore
from stardew_bot.wiki_client import StardewWikiClient, lookup_with_cache

logger = logging.getLogger(__name__)

_RATELIMIT_MIN_RE = re.compile(r"(\d+)\s+minute", re.IGNORECASE)
_RATELIMIT_SEC_RE = re.compile(r"(\d+)\s+second", re.IGNORECASE)


def parse_ratelimit_wait_seconds(exc: Exception, fallback: float = 60.0) -> float:
    """Extract wait duration in seconds from a Reddit RATELIMIT exception message."""
    message = str(exc)
    minutes_match = _RATELIMIT_MIN_RE.search(message)
    if minutes_match:
        return float(int(minutes_match.group(1)) * 60 + 5)
    seconds_match = _RATELIMIT_SEC_RE.search(message)
    if seconds_match:
        return float(int(seconds_match.group(1)) + 2)
    return fallback


def compute_backoff(attempt: int, base: float, maximum: float, jitter_ratio: float = 0.2) -> float:
    """Compute bounded exponential backoff with jitter."""
    raw = min(maximum, base * (2 ** max(0, attempt - 1)))
    jitter = raw * jitter_ratio * random.random()
    return raw + jitter


@dataclass
class RuntimeStatus:
    """Live in-memory health & uptime metrics for the running worker."""

    started_at: float = field(default_factory=time.time)
    last_heartbeat_at: float = field(default_factory=time.time)
    events_processed: int = 0
    replies_sent: int = 0
    dry_run_replies: int = 0
    consecutive_errors: int = 0
    total_errors: int = 0
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        now = time.time()
        return {
            "status": "degraded" if self.consecutive_errors >= 5 else "ok",
            "uptime_seconds": round(now - self.started_at, 1),
            "last_heartbeat_age_seconds": round(now - self.last_heartbeat_at, 1),
            "events_processed": self.events_processed,
            "replies_sent": self.replies_sent,
            "dry_run_replies": self.dry_run_replies,
            "consecutive_errors": self.consecutive_errors,
            "total_errors": self.total_errors,
            "last_error": self.last_error,
        }


class StardewBotRunner:
    """Coordinates PRAW streams, parsing, guardrails, replies, and error recovery."""

    def __init__(
        self,
        *,
        reddit: Any,
        config: BotConfig,
        kb: KnowledgeBase,
        store: StateStore,
        wiki_client: StardewWikiClient | None = None,
        bot_username: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.time,
    ) -> None:
        self.reddit = reddit
        self.config = config
        self.kb = kb
        self.store = store
        self.wiki_client = wiki_client
        if self.wiki_client is None and config.wiki_fallback_enabled:
            self.wiki_client = StardewWikiClient(
                user_agent=config.reddit_user_agent,
                timeout_seconds=config.wiki_timeout_seconds,
            )
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._stop_requested = False
        self.status = RuntimeStatus(started_at=clock_fn(), last_heartbeat_at=clock_fn())
        self.bot_username = (bot_username or config.reddit_username or "").lower()

    def request_stop(self) -> None:
        """Signal the main loop to exit cleanly after the current cycle."""
        self._stop_requested = True

    def resolve_bot_username(self) -> str:
        """Cache authenticated bot username once at startup."""
        if self.bot_username:
            return self.bot_username
        try:
            me = self.reddit.user.me()
            if me is not None and getattr(me, "name", None):
                self.bot_username = str(me.name).lower()
        except Exception as exc:  # pragma: no cover - defensive in read-only mode
            logger.debug("Could not resolve authenticated username (read-only mode): %s", exc)
        return self.bot_username

    def process_thing(self, reddit_obj: Any, kind: str) -> str:
        """Parse, guard-check, and act on a single Reddit comment or submission.

        Returns the action label recorded in SQLite (e.g. 'replied', 'dry_run_reply',
        'skipped_duplicate', 'skipped_cooldown_user', 'opted_out', etc.).
        """
        record: EventRecord = (
            parse_comment(reddit_obj) if kind == "comment" else parse_submission(reddit_obj)
        )
        now = self._clock()
        self.status.events_processed += 1
        self.status.last_heartbeat_at = now

        # 1. Ignore deleted/removed authors
        if record.author is None:
            self.store.log_event(record, action="skipped_deleted_author", now=now)
            return "skipped_deleted_author"

        # 2. Never reply to self
        if self.bot_username and record.author.lower() == self.bot_username:
            self.store.log_event(record, action="skipped_self", now=now)
            return "skipped_self"

        # 3. Handle !optout / !optin commands
        if record.intent == "optout":
            self.store.set_opted_out(record.author, True, now=now)
            self.store.log_event(record, action="opted_out", detail="User opted out", now=now)
            logger.info("User u/%s opted out via %s", record.author, record.thing_id)
            return "opted_out"

        if record.intent == "optin":
            self.store.set_opted_out(record.author, False, now=now)
            self.store.log_event(record, action="opted_in", detail="User opted back in", now=now)
            logger.info("User u/%s opted back in via %s", record.author, record.thing_id)
            return "opted_in"

        # 4. Respect opt-out preference
        if self.store.is_opted_out(record.author):
            self.store.log_event(record, action="skipped_opted_out", now=now)
            return "skipped_opted_out"

        # 5. Ignore items without [[item]] lookup triggers (still logged for analytics if question)
        if not record.requested_items:
            action = "observed_question" if record.intent == "question" else "ignored_no_trigger"
            self.store.log_event(record, action=action, now=now)
            return action

        # 6. Strict duplicate-reply prevention (persisted in SQLite)
        if self.store.has_replied(record.thing_id):
            self.store.log_event(record, action="skipped_duplicate", now=now)
            return "skipped_duplicate"

        # 7. Per-user & per-thread cooldowns
        if self.store.is_on_cooldown(
            "user", record.author, self.config.user_cooldown_seconds, now=now
        ):
            self.store.log_event(record, action="skipped_cooldown_user", now=now)
            return "skipped_cooldown_user"

        if self.store.is_on_cooldown(
            "thread", record.thread_id, self.config.thread_cooldown_seconds, now=now
        ):
            self.store.log_event(record, action="skipped_cooldown_thread", now=now)
            return "skipped_cooldown_thread"

        # 8. Resolve items (Tier 1: local JSON -> Tier 2: cached Wiki API -> Tier 3: silent ignore)
        wiki_lookup_fn: Callable[[str], StardewItem | None] | None = None
        if self.config.wiki_fallback_enabled and self.wiki_client is not None:
            client = self.wiki_client

            def _wiki_lookup(q: str) -> StardewItem | None:
                return lookup_with_cache(
                    q,
                    wiki_client=client,
                    store=self.store,
                    ttl_seconds=self.config.wiki_cache_ttl_seconds,
                    now=now,
                )

            wiki_lookup_fn = _wiki_lookup

        formatted = build_item_reply(
            record.requested_items,
            self.kb,
            max_items=self.config.max_items_per_reply,
            reply_on_unknown=self.config.reply_on_unknown,
            wiki_lookup_fn=wiki_lookup_fn,
            repo_url=self.config.repo_url,
        )

        # Flag any Wiki-fallback items in SQLite so the operator can curate them into local JSON
        for wiki_item in formatted.wiki_fallback_items:
            self.store.flag_missing_item(
                wiki_item.name,
                wiki_url=wiki_item.wiki_url,
                wiki_summary=wiki_item.description,
                subreddit=record.subreddit,
                thing_id=record.thing_id,
                now=now,
            )

        if not formatted.markdown:
            self.store.log_event(
                record,
                action="skipped_unknown_items",
                detail=f"Unknown: {', '.join(formatted.unknown_items)}",
                now=now,
            )
            return "skipped_unknown_items"

        # 9. Dry-run (shadow mode) vs Live reply
        if self.config.dry_run:
            self.store.mark_replied(record, dry_run=True, now=now)
            self.store.touch_cooldown("user", record.author, now=now)
            self.store.touch_cooldown("thread", record.thread_id, now=now)
            self.store.log_event(
                record,
                action="dry_run_reply",
                matched_items=formatted.matched_items,
                detail=f"Would reply with {len(formatted.matched_items)} item(s)",
                now=now,
            )
            self.status.dry_run_replies += 1
            logger.info(
                "[DRY-RUN] %s by u/%s in r/%s -> items=%s",
                record.thing_id,
                record.author,
                record.subreddit,
                list(formatted.matched_items),
            )
            return "dry_run_reply"

        return self._send_reply_with_handling(reddit_obj, record, formatted.markdown, formatted.matched_items, now)

    def _send_reply_with_handling(
        self,
        reddit_obj: Any,
        record: EventRecord,
        markdown: str,
        matched_items: tuple[str, ...],
        now: float,
    ) -> str:
        try:
            reddit_obj.reply(markdown)
        except RedditAPIException as exc:
            self.status.total_errors += 1
            self.status.last_error = str(exc)
            is_ratelimit = any(
                getattr(item, "error_type", "").upper() == "RATELIMIT"
                for item in getattr(exc, "items", [])
            ) or "RATELIMIT" in str(exc).upper()

            if is_ratelimit:
                wait_s = parse_ratelimit_wait_seconds(exc, fallback=self.config.backoff_base_seconds)
                logger.warning("Reddit RATELIMIT hit on %s; sleeping %.1fs", record.thing_id, wait_s)
                self.store.log_event(
                    record,
                    action="error_ratelimit",
                    matched_items=matched_items,
                    detail=f"Sleeping {wait_s:.1f}s: {exc}",
                    now=now,
                )
                self._sleep(wait_s)
                return "error_ratelimit"

            logger.error("RedditAPIException replying to %s: %s", record.thing_id, exc)
            self.store.log_event(
                record,
                action="error_api",
                matched_items=matched_items,
                detail=str(exc),
                now=now,
            )
            return "error_api"
        except Exception as exc:
            self.status.total_errors += 1
            self.status.last_error = str(exc)
            logger.error("Unexpected error replying to %s: %s", record.thing_id, exc)
            self.store.log_event(
                record,
                action="error_unexpected",
                matched_items=matched_items,
                detail=str(exc),
                now=now,
            )
            return "error_unexpected"

        self.store.mark_replied(record, dry_run=False, now=now)
        self.store.touch_cooldown("user", record.author or "", now=now)
        self.store.touch_cooldown("thread", record.thread_id, now=now)
        self.store.log_event(
            record,
            action="replied",
            matched_items=matched_items,
            detail=f"Replied with {len(matched_items)} item(s)",
            now=now,
        )
        self.status.replies_sent += 1
        logger.info(
            "Replied to %s by u/%s in r/%s -> items=%s",
            record.thing_id,
            record.author,
            record.subreddit,
            list(matched_items),
        )
        return "replied"

    def run_once(self, limit: int = 25) -> int:
        """Poll a single batch of recent submissions/comments and exit (ideal for cron/GitHub Actions)."""
        self.resolve_bot_username()
        subreddit = self.reddit.subreddit(self.config.target_subreddit)
        processed = 0

        if self.config.stream_mode in {"both", "comments"}:
            for comment in subreddit.comments(limit=limit):
                if self._stop_requested:
                    break
                self.process_thing(comment, "comment")
                processed += 1

        if self.config.stream_mode in {"both", "submissions"}:
            for submission in subreddit.new(limit=limit):
                if self._stop_requested:
                    break
                self.process_thing(submission, "submission")
                processed += 1

        return processed

    def run_forever(self) -> None:
        """Continuously stream comments/submissions with exponential backoff on transient failures."""
        self.resolve_bot_username()
        logger.info(
            "Starting Stardew Valley Bot | subreddit=r/%s | mode=%s | dry_run=%s | items=%d",
            self.config.target_subreddit,
            self.config.stream_mode,
            self.config.dry_run,
            len(self.kb),
        )

        while not self._stop_requested:
            try:
                subreddit = self.reddit.subreddit(self.config.target_subreddit)
                streams: list[tuple[str, Iterator[Any]]] = []
                if self.config.stream_mode in {"both", "comments"}:
                    streams.append(
                        ("comment", subreddit.stream.comments(skip_existing=True, pause_after=-1))
                    )
                if self.config.stream_mode in {"both", "submissions"}:
                    streams.append(
                        ("submission", subreddit.stream.submissions(skip_existing=True, pause_after=-1))
                    )

                self.status.consecutive_errors = 0

                while not self._stop_requested:
                    any_item = False
                    for kind, stream in streams:
                        for reddit_obj in stream:
                            if reddit_obj is None or self._stop_requested:
                                break
                            any_item = True
                            self.process_thing(reddit_obj, kind)
                    self.status.last_heartbeat_at = self._clock()
                    if not any_item and not self._stop_requested:
                        self._sleep(self.config.poll_pause_seconds)

            except KeyboardInterrupt:
                logger.info("Shutdown signal received; stopping cleanly.")
                break
            except (PrawcoreException, RedditAPIException, OSError) as exc:
                self.status.consecutive_errors += 1
                self.status.total_errors += 1
                self.status.last_error = str(exc)
                delay = compute_backoff(
                    self.status.consecutive_errors,
                    self.config.backoff_base_seconds,
                    self.config.backoff_max_seconds,
                )
                logger.warning(
                    "Stream error (attempt %d): %s — retrying in %.1fs",
                    self.status.consecutive_errors,
                    exc,
                    delay,
                )
                self._sleep(delay)
            except Exception as exc:
                self.status.consecutive_errors += 1
                self.status.total_errors += 1
                self.status.last_error = str(exc)
                delay = compute_backoff(
                    self.status.consecutive_errors,
                    self.config.backoff_base_seconds,
                    self.config.backoff_max_seconds,
                )
                logger.exception(
                    "Unexpected stream error (attempt %d); retrying in %.1fs",
                    self.status.consecutive_errors,
                    delay,
                )
                self._sleep(delay)
