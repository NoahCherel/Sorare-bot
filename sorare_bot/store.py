"""Stockage SQLite des annonces, ventes et alertes, et génération des rapports."""

from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sorare_bot.parse import Listing, Sale
from sorare_bot.pricing import fair_value, margin

CARD_URL_PREFIX = "https://sorare.com/football/cards/"
RESALE_DAYS = 7

_SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    offer_id TEXT PRIMARY KEY,
    card_slug TEXT NOT NULL,
    player_slug TEXT NOT NULL,
    player_name TEXT NOT NULL,
    rarity TEXT NOT NULL,
    season_year INTEGER NOT NULL,
    in_season INTEGER NOT NULL,
    price_eur_cents INTEGER NOT NULL,
    seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
    offer_id TEXT PRIMARY KEY,
    card_slug TEXT NOT NULL,
    player_slug TEXT NOT NULL,
    rarity TEXT NOT NULL,
    season_year INTEGER NOT NULL,
    in_season INTEGER NOT NULL,
    price_eur_cents INTEGER NOT NULL,
    sold_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resales (
    offer_id TEXT PRIMARY KEY,
    player_slug TEXT NOT NULL,
    rarity TEXT NOT NULL,
    season_year INTEGER NOT NULL,
    price_eur_cents INTEGER NOT NULL,
    sold_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS resales_by_card_type ON resales (player_slug, rarity, season_year, sold_at);

CREATE TABLE IF NOT EXISTS alerts (
    offer_id TEXT PRIMARY KEY,
    price_eur_cents INTEGER NOT NULL,
    fair_eur_cents INTEGER NOT NULL,
    median_eur_cents INTEGER,
    floor_eur_cents INTEGER,
    sent_at TEXT NOT NULL
);
"""


def connect(path: str) -> sqlite3.Connection:
    """Ouvre la base SQLite (avec WAL sur fichier), migre le schéma si besoin et crée les tables."""
    conn = sqlite3.connect(path, check_same_thread=False)
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        conn.execute("DROP TABLE IF EXISTS alerts")
    conn.executescript(_SCHEMA)
    if version < 1:
        conn.execute("PRAGMA user_version = 1")
    conn.commit()
    return conn


def _insert_ignore(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> bool:
    cur = conn.execute(sql, params)
    conn.commit()
    return cur.rowcount == 1


def save_listing(conn: sqlite3.Connection, listing: Listing, seen_at: str) -> bool:
    """Enregistre une annonce si son `offer_id` est inédit."""
    return _insert_ignore(
        conn,
        """
        INSERT OR IGNORE INTO listings (
            offer_id, card_slug, player_slug, player_name,
            rarity, season_year, in_season, price_eur_cents, seen_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            listing.offer_id,
            listing.card_slug,
            listing.player_slug,
            listing.player_name,
            listing.rarity,
            listing.season_year,
            int(listing.in_season),
            listing.price_eur_cents,
            seen_at,
        ),
    )


def save_sale(conn: sqlite3.Connection, sale: Sale, sold_at: str) -> bool:
    """Enregistre une vente si son `offer_id` est inédit."""
    return _insert_ignore(
        conn,
        """
        INSERT OR IGNORE INTO sales (
            offer_id, card_slug, player_slug,
            rarity, season_year, in_season, price_eur_cents, sold_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sale.offer_id,
            sale.card_slug,
            sale.player_slug,
            sale.rarity,
            sale.season_year,
            int(sale.in_season),
            sale.price_eur_cents,
            sold_at,
        ),
    )


def save_alert(
    conn: sqlite3.Connection,
    listing: Listing,
    resale_eur_cents: int,
    median_eur_cents: int,
    floor_eur_cents: int | None,
    sent_at: str,
) -> bool:
    """Enregistre une alerte si son `offer_id` est inédit."""
    return _insert_ignore(
        conn,
        """
        INSERT OR IGNORE INTO alerts (
            offer_id, price_eur_cents, fair_eur_cents, median_eur_cents, floor_eur_cents, sent_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            listing.offer_id,
            listing.price_eur_cents,
            resale_eur_cents,
            median_eur_cents,
            floor_eur_cents,
            sent_at,
        ),
    )


def _minutes_between(start_iso: str, end_iso: str) -> float:
    start = datetime.fromisoformat(start_iso)
    end = datetime.fromisoformat(end_iso)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return (end - start).total_seconds() / 60.0


def _median_or_none(values: list[float]) -> float | None:
    return float(statistics.median(values)) if values else None


def daily_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Calcule les volumes quotidiens par rareté, temps de vente médian et heures couvertes."""
    listing_counts: dict[tuple[str, str], int] = {
        (day, rarity): count
        for day, rarity, count in conn.execute(
            "SELECT substr(seen_at, 1, 10) AS day, rarity, COUNT(*) FROM listings GROUP BY day, rarity"
        )
    }
    sale_counts: dict[tuple[str, str], int] = {
        (day, rarity): count
        for day, rarity, count in conn.execute(
            "SELECT substr(sold_at, 1, 10) AS day, rarity, COUNT(*) FROM sales GROUP BY day, rarity"
        )
    }
    sale_durations: dict[tuple[str, str], list[float]] = defaultdict(list)
    for day, rarity, seen_at, sold_at in conn.execute(
        """
        SELECT substr(s.sold_at, 1, 10) AS day, s.rarity, l.seen_at, s.sold_at
        FROM sales s
        JOIN listings l ON l.offer_id = s.offer_id
        """
    ):
        sale_durations[(day, rarity)].append(_minutes_between(seen_at, sold_at))

    hours_by_day: dict[str, int] = {
        day: hours
        for day, hours in conn.execute(
            """
            SELECT substr(ts, 1, 10) AS day, COUNT(DISTINCT substr(ts, 1, 13))
            FROM (
                SELECT seen_at AS ts FROM listings
                UNION ALL
                SELECT sold_at AS ts FROM sales
            )
            GROUP BY day
            """
        )
    }

    rows: list[dict[str, Any]] = []
    for day, rarity in sorted(set(listing_counts) | set(sale_counts)):
        rows.append(
            {
                "day": day,
                "rarity": rarity,
                "listings": listing_counts.get((day, rarity), 0),
                "sales": sale_counts.get((day, rarity), 0),
                "median_minutes_to_sell": _median_or_none(sale_durations.get((day, rarity), [])),
                "hours_covered": hours_by_day.get(day, 0),
            }
        )
    return rows


def alerts_to_follow(conn: sqlite3.Connection, now: str) -> list[tuple[str, str, int, bool, str]]:
    """Types de carte dont une alerte a moins de 2 x RESALE_DAYS jours, avec la date de la première."""
    since = (datetime.fromisoformat(now) - timedelta(days=2 * RESALE_DAYS)).isoformat()
    return [
        (player_slug, rarity, season_year, bool(in_season), first)
        for player_slug, rarity, season_year, in_season, first in conn.execute(
            """
            SELECT l.player_slug, l.rarity, l.season_year, l.in_season, MIN(a.sent_at)
            FROM alerts a JOIN listings l ON l.offer_id = a.offer_id
            WHERE a.sent_at > ?
            GROUP BY l.player_slug, l.rarity, l.season_year, l.in_season
            """,
            (since,),
        ).fetchall()
    ]


def save_resales(
    conn: sqlite3.Connection, player_slug: str, rarity: str, season_year: int, rows: list[tuple[str, int, str]]
) -> None:
    """Enregistre des ventes lues dans l'historique Sorare, à part de `sales` qui mesure ce que le bot a vu en direct."""
    conn.executemany(
        "INSERT OR IGNORE INTO resales VALUES (?, ?, ?, ?, ?, ?)",
        [(offer_id, player_slug, rarity, season_year, price, sold_at) for offer_id, price, sold_at in rows],
    )
    conn.commit()


def _resale_prices(
    conn: sqlite3.Connection, offer_id: str, player_slug: str, rarity: str, season_year: int, sent_at: str
) -> list[int]:
    """Prix des vraies ventes du même joueur, rareté et saison dans les RESALE_DAYS jours après l'alerte."""
    until = (datetime.fromisoformat(sent_at) + timedelta(days=RESALE_DAYS)).isoformat()
    return [
        price
        for (price,) in conn.execute(
            """
            SELECT price_eur_cents FROM resales
            WHERE player_slug = ? AND rarity = ? AND season_year = ?
              AND sold_at > ? AND sold_at <= ? AND offer_id <> ?
            """,
            (player_slug, rarity, season_year, sent_at, until, offer_id),
        )
    ]


def alerts_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Compare les alertes aux vraies ventes qui ont suivi : gagnantes, résultat net, argent resté bloqué."""
    rows = recent_alerts(conn, limit=-1)  # -1 : sans limite pour SQLite
    margins = [row["real_margin_eur_cents"] for row in rows if row["resales"]]
    return {
        "alerts": len(rows),
        "compared": len(margins),
        "winners": sum(m > 0 for m in margins),
        "real_margin_eur_cents": sum(margins),
        "unsold_cost_eur_cents": sum(row["price_eur_cents"] for row in rows if not row["resales"]),
    }


def recent_alerts(conn: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    """Renvoie les dernières alertes (plus récentes d'abord) enrichies avec vente et URL."""
    rows = conn.execute(
        """
        SELECT a.offer_id, a.sent_at, l.player_name, l.rarity, l.season_year,
               l.in_season, a.price_eur_cents, a.fair_eur_cents, a.median_eur_cents,
               a.floor_eur_cents, l.card_slug, l.player_slug, l.seen_at, s.sold_at
        FROM alerts a
        JOIN listings l ON l.offer_id = a.offer_id
        LEFT JOIN sales s ON s.offer_id = a.offer_id
        ORDER BY a.sent_at DESC, a.rowid DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    result: list[dict[str, Any]] = []
    for (
        offer_id,
        sent_at,
        player_name,
        rarity,
        season_year,
        in_season,
        price_eur_cents,
        fair_eur_cents,
        median_eur_cents,
        floor_eur_cents,
        card_slug,
        player_slug,
        seen_at,
        sold_at,
    ) in rows:
        is_sold = sold_at is not None
        resales = _resale_prices(conn, offer_id, player_slug, rarity, season_year, sent_at)
        resale = fair_value(resales, min_sales=1)
        result.append(
            {
                "offer_id": offer_id,
                "sent_at": sent_at,
                "player_name": player_name,
                "rarity": rarity,
                "season_year": season_year,
                "in_season": bool(in_season),
                "price_eur_cents": price_eur_cents,
                "fair_eur_cents": fair_eur_cents,
                "median_eur_cents": median_eur_cents,
                "floor_eur_cents": floor_eur_cents,
                "margin_eur_cents": margin(price_eur_cents, fair_eur_cents),
                "card_url": f"{CARD_URL_PREFIX}{card_slug}",
                "sold": is_sold,
                "minutes_to_sell": _minutes_between(seen_at, sold_at) if is_sold else None,
                "resales": len(resales),
                "resale_eur_cents": resale,
                "real_margin_eur_cents": None if resale is None else margin(price_eur_cents, resale),
            }
        )
    return result
