import json
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from threading import Thread

import pytest

from sorare_bot.parse import Listing
from sorare_bot.store import connect, save_alert, save_listing
from sorare_bot.web import make_server


def _start_server(db_path: str, state: dict):
    server = make_server(db_path, state, port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop_server(server, thread: Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2.0)


def _base_url(server) -> str:
    host, port = server.server_address
    return f"http://{host}:{port}"


def test_index_served(tmp_path):
    db_path = str(tmp_path / "sorare.db")
    connect(db_path).close()
    server, thread = _start_server(db_path, {})
    try:
        with urllib.request.urlopen(f"{_base_url(server)}/") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type", "").startswith("text/html")
            assert "Access-Control-Allow-Origin" not in resp.headers
            body = resp.read().decode("utf-8")
            assert "Sorare bot" in body
    finally:
        _stop_server(server, thread)


def test_api_alerts(tmp_path):
    db_path = str(tmp_path / "sorare.db")
    conn = connect(db_path)
    try:
        listing = Listing(
            offer_id="SingleSaleOffer:1",
            card_slug="kylian-mbappe-2024-limited-1",
            player_slug="kylian-mbappe",
            player_name="Kylian Mbappé",
            rarity="limited",
            season_year=2024,
            in_season=True,
            price_eur_cents=700,
        )
        save_listing(conn, listing, "2026-12-01T10:00:00+00:00")
        save_alert(conn, listing, 900, 1000, 900, "2026-12-01T10:00:05+00:00")
    finally:
        conn.close()

    server, thread = _start_server(db_path, {})
    try:
        with urllib.request.urlopen(f"{_base_url(server)}/api/alerts") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type", "").startswith("application/json")
            assert "Access-Control-Allow-Origin" not in resp.headers
            data = json.loads(resp.read().decode("utf-8"))
            assert len(data) == 1
            assert data[0]["player_name"] == "Kylian Mbappé"
            assert data[0]["card_url"] == "https://sorare.com/football/cards/kylian-mbappe-2024-limited-1"
            assert data[0]["fair_eur_cents"] == 900
            assert data[0]["median_eur_cents"] == 1000
            assert data[0]["floor_eur_cents"] == 900
    finally:
        _stop_server(server, thread)


def test_api_status(tmp_path):
    db_path = str(tmp_path / "sorare.db")
    connect(db_path).close()
    now_iso = datetime.now(UTC).isoformat()
    state: dict = {"last_event_at": now_iso}

    server, thread = _start_server(db_path, state)
    try:
        with urllib.request.urlopen(f"{_base_url(server)}/api/status") as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert set(data.keys()) >= {"daily", "alerts", "last_event_at", "connected", "skipped"}
            assert data["last_event_at"] == now_iso
            assert data["connected"] is True
            assert data["skipped"] == 0

        state.clear()
        state["skipped"] = 7
        with urllib.request.urlopen(f"{_base_url(server)}/api/status") as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["connected"] is False
            assert data["skipped"] == 7

        state["last_event_at"] = (datetime.now(UTC) - timedelta(seconds=301)).isoformat()
        with urllib.request.urlopen(f"{_base_url(server)}/api/status") as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["connected"] is False
    finally:
        _stop_server(server, thread)


def test_unknown_path_404(tmp_path):
    db_path = str(tmp_path / "sorare.db")
    connect(db_path).close()
    server, thread = _start_server(db_path, {})
    try:
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{_base_url(server)}/nope")
        assert exc_info.value.code == 404
    finally:
        _stop_server(server, thread)


def test_server_listens_on_localhost_only(tmp_path):
    db_path = str(tmp_path / "sorare.db")
    connect(db_path).close()
    server = make_server(db_path, {}, port=0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.server_close()


def test_second_server_on_same_port_fails(tmp_path):
    db_path = str(tmp_path / "sorare.db")
    connect(db_path).close()
    server = make_server(db_path, {}, port=0)
    try:
        _, port = server.server_address
        with pytest.raises(OSError):
            make_server(db_path, {}, port=port)
    finally:
        server.server_close()
