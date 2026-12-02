"""Observability: lightweight HTTP health/metrics endpoint + CLI summary formatter."""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from stardew_bot.runner import RuntimeStatus
from stardew_bot.storage import StateStore

logger = logging.getLogger(__name__)


def format_metrics_report(store: StateStore, days: int | None = 30) -> str:
    """Format a human-readable telemetry report from SQLite event logs."""
    since_utc = (time.time() - days * 86400) if days is not None else None
    summary = store.get_metrics_summary(since_utc=since_utc)
    window_label = f"Last {days} days" if days is not None else "All time"

    lines = [
        f"=== Stardew Valley Reddit Bot Metrics ({window_label}) ===",
        f"Total parsed events : {summary['total_events']}",
        f"Unique replies saved: {summary['replied_things_total']}",
        f"Opted-out users     : {summary['opted_out_users']}",
        "",
        "By event kind:",
    ]
    if summary["by_kind"]:
        for kind, count in summary["by_kind"].items():
            lines.append(f"  - {kind}: {count}")
    else:
        lines.append("  (none yet)")

    lines.append("")
    lines.append("By action:")
    if summary["by_action"]:
        for action, count in summary["by_action"].items():
            lines.append(f"  - {action}: {count}")
    else:
        lines.append("  (none yet)")

    lines.append("")
    lines.append("Top looked-up Stardew items:")
    if summary["top_items"]:
        for entry in summary["top_items"]:
            lines.append(f"  - {entry['item']}: {entry['count']}")
    else:
        lines.append("  (none yet)")

    lines.append("")
    lines.append("Flagged missing items (not yet in local JSON):")
    flagged = summary.get("flagged_missing_items", [])
    if flagged:
        for entry in flagged:
            lines.append(
                f"  - {entry['display_name']} (requested {entry['request_count']}x) -> {entry.get('wiki_url') or 'no wiki url'}"
            )
    else:
        lines.append("  (none flagged)")

    return "\n".join(lines)


def start_health_server(
    port: int,
    status: RuntimeStatus,
    store: StateStore,
) -> ThreadingHTTPServer | None:
    """Start a background HTTP server exposing /health and /metrics JSON endpoints."""
    if port <= 0:
        return None

    class _Handler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in {"/", "/health", "/healthz"}:
                payload = status.to_dict()
                code = 200 if payload["status"] == "ok" else 503
                self._send_json(code, payload)
            elif self.path == "/metrics":
                payload = {
                    "runtime": status.to_dict(),
                    "last_30_days": store.get_metrics_summary(
                        since_utc=time.time() - 30 * 86400
                    ),
                }
                self._send_json(200, payload)
            else:
                self._send_json(404, {"error": "not_found"})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.debug("Health HTTP: " + format, *args)

    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="health-http")
    thread.start()
    logger.info("Health & metrics server listening on http://0.0.0.0:%d/health", port)
    return server
