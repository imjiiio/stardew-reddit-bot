# Stardew Valley Reddit Bot

A resilient, production-hardened **Python + PRAW** automation bot built for Stardew Valley Reddit communities (`r/StardewValley` & sandbox subreddits). It monitors comments for `[[Item Name]]` lookups and `!optout` commands, resolves items through a **3-tier pipeline** (Git-versioned local JSON → cached Stardew Valley Wiki API fallback + missing-item flagging → silent ignore), enforces persistent SQLite deduplication and cooldown guardrails, recovers automatically from Reddit API rate limits and network errors, and exposes live health & usage metrics.

---

## Architecture

```mermaid
flowchart LR
    Reddit["Reddit API (PRAW)"] -->|"Comment Stream / Poll"| Runner["Resilient Runner\n(exponential backoff + RATELIMIT)"]
    Runner --> Parser["Comment Parser\n([[item]] tags, !optout,\nignores quotes & code blocks)"]
    Parser --> Guard["SQLite Guardrails (WAL)\n• Persistent Deduplication\n• User & Thread Cooldowns\n• Opt-Out Preferences"]
    Guard --> Tier1["Tier 1: Local JSON\n(exact, alias, plural, fuzzy\n+ Quick Facts & DYK trivia)"]
    Tier1 -->|"Miss"| Tier2["Tier 2: Stardew Wiki API\n(24h SQLite cache +\nflag in missing_items queue)"]
    Tier1 -->|"Hit"| Formatter["Markdown Reply Builder"]
    Tier2 -->|"Hit"| Formatter
    Tier2 -->|"Miss (Tier 3)"| Silent["Silent Ignore (Zero Spam)"]
    Formatter -->|"DRY_RUN=false"| Reddit
    Formatter -->|"DRY_RUN=true (Shadow)"| Store["SQLite Telemetry & Metrics"]
    Store --> CLI["Interactive Catalog CLI\n(--review-missing / --add-item)\nauto-sorts local JSON"]
```

---

## Key Engineering Features

- **3-Tier Item Resolution & Self-Improving Catalog**:
  - **Tier 1 (Local JSON, `<1 ms`)**: Curated crops, animals, villagers, minerals, and weapons with case-insensitive, alias/plural (`[[elliot]]` → `Elliott`, `[[pigs]]` → `Pig`), and `difflib` fuzzy matching, plus `Quick Facts` (Loved Gifts, growth/keg profit) and spoiler-tagged `DYK?` trivia.
  - **Tier 2 (Stardew Valley Wiki MediaWiki API + 24h SQLite Cache)**: Automatically handles items not yet in local JSON (with `redirects=1` and disambiguation filtering) and flags them in SQLite's `missing_items` queue ranked by Redditor demand.
  - **Tier 3 (Silent Ignore)**: Unrecognized non-wiki `[[...]]` tags are silently ignored so the bot never spams threads.
- **Interactive Catalog Manager CLI**: Run `python -m stardew_bot --review-missing` (or `--add-item`) to review flagged items, pre-fill summaries from the Wiki API, add custom `Quick Facts` / `DYK?` trivia, and automatically sort `data/stardew_database.json` by category and name.
- **Markdown-Safe Comment Parsing**: Strips Reddit blockquotes (`> ...`), fenced code blocks, and inline backticks before extracting `[[item]]` tags so quoting the bot's footer never triggers false replies.
- **Persistent Guardrails (SQLite WAL)**:
  - `replied_things` table guarantees restarts never double-reply.
  - Per-user (`120s`) and per-thread (`60s`) cooldowns prevent reply loops.
  - `!optout` / `!optin` commands let any Redditor opt out permanently.
  - Deleted-author (`author=None`) and self-reply guards prevent runtime crashes.
- **Safe Rollout Strategy**:
  1. **Live Sandbox Mode** (`TARGET_SUBREDDIT=testingground4bots`, `DRY_RUN=false`) for end-to-end verification.
  2. **Shadow Mode** (`TARGET_SUBREDDIT=StardewValley`, `DRY_RUN=true`) to monitor live volume, collect metrics, and discover missing items without posting replies.
  3. **Live Subreddit Mode** (`DRY_RUN=false`) after moderator approval.
- **Fault Tolerance & Observability**: Parses Reddit `RATELIMIT` wait durations, applies exponential backoff with jitter on `prawcore` 5xx/network errors, exposes `/health` and `/metrics` HTTP endpoints, and writes GitHub Actions Job Summary dashboards.

---

## Local Setup

### 1. Create a virtual environment and install
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. Configure environment variables
Copy `.env.example` to `.env` and fill in your Reddit script app credentials (from `https://www.reddit.com/prefs/apps`):
```bash
cp .env.example .env
```

> **Security**: Never commit `.env` or hardcode credentials. `.env` is gitignored by default.

### 3. CLI Usage
```bash
# Safe shadow / dry-run mode on r/StardewValley (zero replies posted)
python -m stardew_bot --dry-run --subreddit StardewValley

# Live sandbox mode on r/testingground4bots
python -m stardew_bot --live --subreddit testingground4bots

# Single poll cycle (used by GitHub Actions cron)
python -m stardew_bot --once --limit 100

# View 30-day metrics + flagged missing items
python -m stardew_bot --metrics --days 30

# Curate flagged missing items or add new items via interactive CLI form
python -m stardew_bot --review-missing
python -m stardew_bot --add-item
```

---

## Running Tests

```bash
pytest --cov=stardew_bot --cov-report=term-missing
```

Latest verified test run:
- **35 / 35 tests passing** across `test_database.py`, `test_parser.py`, `test_storage.py`, `test_formatter.py`, `test_runner.py`, and `test_wiki_and_catalog.py`.
- Covers: exact/alias/fuzzy lookup, quote & code-block stripping, deleted-author safety, persistent SQLite deduplication across reconnects, user/thread cooldown expiry, `!optout`/`!optin`, `RATELIMIT` wait parsing, transient 503 stream recovery, Wiki API fallback + 24h cache + missing-item flagging, and interactive CLI auto-sorting.

---

## Cloud Deployment

### Option A: \$0 Lifetime — GitHub Actions Scheduled Polling (Primary)
Included in `.github/workflows/bot-poll.yml` (runs every 10 minutes with `--once --limit 100`, caches SQLite between runs, and posts a live metrics summary to the Actions Job Summary):
1. Add repository secrets in **Settings → Secrets and variables → Actions**:
   - `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USERNAME`, `REDDIT_PASSWORD`, `REDDIT_USER_AGENT`
2. Optionally set repository variables `TARGET_SUBREDDIT` and `DRY_RUN` (`true` or `false`).
3. Trigger a manual test run from **Actions → Scheduled Bot Poll → Run workflow**.

### Option B: Always-On 24/7 Container (Docker / Fly.io / Render)
- **Local Docker**:
  ```bash
  docker compose up -d --build
  curl http://localhost:8080/health
  curl http://localhost:8080/metrics
  ```
- **Fly.io** (`fly.toml` included with persistent SQLite volume & `/health` probe)
- **Render** (`render.yaml` Blueprint included)

---

## Project Structure

```text
stardew-reddit-bot/
├── .github/workflows/
│   ├── ci.yml                     # Automated pytest CI on push/PR
│   └── bot-poll.yml               # $0 scheduled polling (--once --limit 100) + Job Summary
├── data/
│   └── stardew_database.json      # 54 curated Stardew Valley entries (sorted by category, name)
├── src/stardew_bot/
│   ├── config.py                  # Typed env-driven configuration
│   ├── database.py                # Local JSON KnowledgeBase (exact, alias, plural, fuzzy, sort)
│   ├── wiki_client.py             # Tier 2 Stardew Wiki MediaWiki API client + SQLite cache
│   ├── parser.py                  # Markdown-safe EventRecord parser
│   ├── storage.py                 # SQLite WAL store (dedup, cooldowns, opt-out, cache, missing queue)
│   ├── formatter.py               # Context-aware Markdown reply builder
│   ├── runner.py                  # Resilient PRAW loop + RATELIMIT & backoff recovery
│   ├── catalog_cli.py             # Interactive --add-item & --review-missing CLI form
│   ├── metrics.py                 # HTTP /health & /metrics + CLI summary report
│   └── main.py                    # CLI entrypoint
├── tests/                         # 35 pytest unit & recovery tests
├── Dockerfile
├── docker-compose.yml
├── fly.toml
├── render.yaml
├── pyproject.toml
└── .env.example
```
