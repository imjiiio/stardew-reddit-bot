"""CLI entrypoint for the Stardew Valley Reddit Bot."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from dataclasses import replace

import praw

from stardew_bot.catalog_cli import interactive_add_item, review_flagged_missing_items
from stardew_bot.config import BotConfig
from stardew_bot.database import KnowledgeBase
from stardew_bot.metrics import format_metrics_report, start_health_server
from stardew_bot.runner import StardewBotRunner
from stardew_bot.storage import StateStore
from stardew_bot.wiki_client import StardewWikiClient


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )


def build_reddit_client(config: BotConfig) -> praw.Reddit:
    """Create a PRAW Reddit client (read-only if username/password omitted in dry-run)."""
    kwargs: dict[str, str] = {
        "client_id": config.reddit_client_id,
        "client_secret": config.reddit_client_secret,
        "user_agent": config.reddit_user_agent,
    }
    if config.reddit_username and config.reddit_password:
        kwargs["username"] = config.reddit_username
        kwargs["password"] = config.reddit_password
    return praw.Reddit(**kwargs)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="stardew-bot",
        description="Stardew Valley Reddit Bot (Python + PRAW)",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Optional path to a .env file (defaults to ./.env if present).",
    )
    parser.add_argument(
        "--subreddit",
        default=None,
        help="Override TARGET_SUBREDDIT from environment.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help="Force dry-run mode (parse & log without posting replies).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Explicitly disable dry-run mode and allow posting replies.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll cycle and exit (useful for GitHub Actions / cron).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Batch size per stream when running with --once (default: 100).",
    )
    parser.add_argument(
        "--metrics",
        action="store_true",
        help="Print metrics summary from the SQLite database and exit.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Lookback window in days for --metrics (default: 30; 0 for all time).",
    )
    parser.add_argument(
        "--add-item",
        action="store_true",
        help="Launch interactive form to add/update an item and auto-sort stardew_database.json.",
    )
    parser.add_argument(
        "--review-missing",
        action="store_true",
        help="Review flagged missing items requested on Reddit and add them to stardew_database.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = BotConfig.from_env(env_file=args.env_file)

    if args.subreddit:
        config = replace(config, target_subreddit=args.subreddit)
    if args.dry_run:
        config = replace(config, dry_run=True)
    elif args.live:
        config = replace(config, dry_run=False)

    configure_logging(config.log_level)

    if args.metrics:
        with StateStore(config.database_path) as store:
            days = None if args.days <= 0 else args.days
            print(format_metrics_report(store, days=days))
        return 0

    if args.add_item:
        wiki_client = StardewWikiClient(
            user_agent=config.reddit_user_agent,
            timeout_seconds=config.wiki_timeout_seconds,
        )
        with StateStore(config.database_path) as store:
            interactive_add_item(
                items_json_path=config.items_json_path,
                wiki_client=wiki_client,
                store=store,
            )
        return 0

    if args.review_missing:
        wiki_client = StardewWikiClient(
            user_agent=config.reddit_user_agent,
            timeout_seconds=config.wiki_timeout_seconds,
        )
        with StateStore(config.database_path) as store:
            review_flagged_missing_items(
                items_json_path=config.items_json_path,
                store=store,
                wiki_client=wiki_client,
            )
        return 0

    config.validate_reddit_credentials()
    kb = KnowledgeBase.from_json(config.items_json_path)
    reddit = build_reddit_client(config)

    with StateStore(config.database_path) as store:
        runner = StardewBotRunner(reddit=reddit, config=config, kb=kb, store=store)

        def _handle_signal(signum: int, _frame: object) -> None:
            logging.getLogger(__name__).info("Received signal %s; shutting down...", signum)
            runner.request_stop()

        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

        if args.once:
            processed = runner.run_once(limit=args.limit)
            logging.getLogger(__name__).info("Single poll cycle finished (%d events).", processed)
            return 0

        server = start_health_server(config.health_port, runner.status, store)
        try:
            runner.run_forever()
        finally:
            if server is not None:
                server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
