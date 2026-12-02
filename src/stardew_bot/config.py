"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class BotConfig:
    """Typed configuration for the Stardew Valley Reddit Bot."""

    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_username: str = ""
    reddit_password: str = ""
    reddit_user_agent: str = "StardewValleyBot/2.0 (by u/Stardew-Valley-Bot)"

    target_subreddit: str = "testingground4bots"
    dry_run: bool = True
    stream_mode: str = "comments"  # "comments" | "both" | "submissions"
    reply_on_unknown: bool = False
    max_items_per_reply: int = 5
    wiki_fallback_enabled: bool = True
    wiki_cache_ttl_seconds: int = 86400
    wiki_timeout_seconds: float = 5.0
    repo_url: str = "https://github.com/imjiiio/stardew-reddit-bot"

    user_cooldown_seconds: int = 120
    thread_cooldown_seconds: int = 60
    poll_pause_seconds: float = 2.0
    backoff_base_seconds: float = 5.0
    backoff_max_seconds: float = 300.0

    database_path: Path = Path("data/bot_state.db")
    items_json_path: Path = Path("data/stardew_database.json")
    log_level: str = "INFO"
    health_port: int = 8080

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "BotConfig":
        """Load configuration from a .env file (if present) and OS environment."""
        load_dotenv(dotenv_path=env_file)

        stream_mode = os.getenv("STREAM_MODE", "comments").strip().lower()
        if stream_mode not in {"both", "comments", "submissions"}:
            raise ValueError(
                f"Invalid STREAM_MODE={stream_mode!r}. Expected 'both', 'comments', or 'submissions'."
            )

        return cls(
            reddit_client_id=os.getenv("REDDIT_CLIENT_ID", "").strip(),
            reddit_client_secret=os.getenv("REDDIT_CLIENT_SECRET", "").strip(),
            reddit_username=os.getenv("REDDIT_USERNAME", "").strip(),
            reddit_password=os.getenv("REDDIT_PASSWORD", "").strip(),
            reddit_user_agent=os.getenv(
                "REDDIT_USER_AGENT", "StardewValleyBot/2.0 (by u/Stardew-Valley-Bot)"
            ).strip(),
            target_subreddit=os.getenv("TARGET_SUBREDDIT", "testingground4bots").strip(),
            dry_run=_parse_bool(os.getenv("DRY_RUN"), default=True),
            stream_mode=stream_mode,
            reply_on_unknown=_parse_bool(os.getenv("REPLY_ON_UNKNOWN"), default=False),
            max_items_per_reply=max(1, int(os.getenv("MAX_ITEMS_PER_REPLY", "5"))),
            wiki_fallback_enabled=_parse_bool(os.getenv("WIKI_FALLBACK_ENABLED"), default=True),
            wiki_cache_ttl_seconds=max(60, int(os.getenv("WIKI_CACHE_TTL_SECONDS", "86400"))),
            wiki_timeout_seconds=max(1.0, float(os.getenv("WIKI_TIMEOUT_SECONDS", "5.0"))),
            repo_url=os.getenv(
                "BOT_REPO_URL", "https://github.com/imjiiio/stardew-reddit-bot"
            ).strip(),
            user_cooldown_seconds=max(0, int(os.getenv("USER_COOLDOWN_SECONDS", "120"))),
            thread_cooldown_seconds=max(0, int(os.getenv("THREAD_COOLDOWN_SECONDS", "60"))),
            poll_pause_seconds=max(0.5, float(os.getenv("POLL_PAUSE_SECONDS", "2.0"))),
            backoff_base_seconds=max(1.0, float(os.getenv("BACKOFF_BASE_SECONDS", "5.0"))),
            backoff_max_seconds=max(10.0, float(os.getenv("BACKOFF_MAX_SECONDS", "300.0"))),
            database_path=Path(os.getenv("DATABASE_PATH", "data/bot_state.db")),
            items_json_path=Path(os.getenv("ITEMS_JSON_PATH", "data/stardew_database.json")),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
            health_port=max(0, int(os.getenv("HEALTH_PORT", "8080"))),
        )

    def validate_reddit_credentials(self) -> None:
        """Ensure required Reddit API credentials are present."""
        missing = []
        if not self.reddit_client_id:
            missing.append("REDDIT_CLIENT_ID")
        if not self.reddit_client_secret:
            missing.append("REDDIT_CLIENT_SECRET")
        if not self.dry_run:
            if not self.reddit_username:
                missing.append("REDDIT_USERNAME")
            if not self.reddit_password:
                missing.append("REDDIT_PASSWORD")
        if missing:
            raise ValueError(
                f"Missing required Reddit environment variables: {', '.join(missing)}"
            )
