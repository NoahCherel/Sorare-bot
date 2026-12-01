"""Serveur HTTP local (127.0.0.1 uniquement) pour la page d'alertes et de rapport."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sorare_bot import store

HOST = "127.0.0.1"
PORT = 8765

_PAGE_PATH = Path(__file__).with_name("page.html")
_CONNECTED_WINDOW_SECONDS = 300.0

logger = logging.getLogger(__name__)


class _LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def _is_connected(last_event_at: Any) -> bool:
    if not isinstance(last_event_at, str) or not last_event_at:
        return False
    try:
        dt = datetime.fromisoformat(last_event_at)
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return (datetime.now(UTC) - dt).total_seconds() < _CONNECTED_WINDOW_SECONDS


def make_server(db_path: str, state: dict[str, Any], port: int = PORT) -> ThreadingHTTPServer:
    """Crée le serveur local sur 127.0.0.1 sans réutilisation de port ni CORS."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/":
                self._send_bytes(200, "text/html; charset=utf-8", _PAGE_PATH.read_bytes())
                return

            if path == "/api/alerts":
                conn = sqlite3.connect(db_path, timeout=5.0)
                try:
                    data = store.recent_alerts(conn)
                finally:
                    conn.close()
                self._send_json(data)
                return

            if path == "/api/status":
                conn = sqlite3.connect(db_path, timeout=5.0)
                try:
                    daily = store.daily_report(conn)
                    alerts = store.alerts_report(conn)
                finally:
                    conn.close()
                last_event_at = state.get("last_event_at")
                self._send_json(
                    {
                        "daily": daily,
                        "alerts": alerts,
                        "last_event_at": last_event_at,
                        "connected": _is_connected(last_event_at),
                        "skipped": state.get("skipped", 0),
                    }
                )
                return

            self._send_bytes(404, "text/plain; charset=utf-8", b"Introuvable")

        def _send_json(self, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", body)

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("HTTP %s - " + format, self.address_string(), *args)

    return _LocalHTTPServer((HOST, port), Handler)
