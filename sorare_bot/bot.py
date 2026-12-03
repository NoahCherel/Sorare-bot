"""Configuration, évaluation des annonces, boucle principale et rapport terminal."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
import webbrowser
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Thread
from typing import Any

from sorare_bot import api, cable, parse, pricing, queries, store, web
from sorare_bot.parse import EthRates, Listing

CACHE_TTL_SECONDS = 6 * 3600
RATES_REFRESH_SECONDS = 3600
RATES_RETRY_SECONDS = 60
FOLLOW_SECONDS = 6 * 3600
MAX_LISTING_AGE_SECONDS = 120
MAX_QUEUE = 1000
SKIP_LOG_INTERVAL_SECONDS = 60.0

logger = logging.getLogger(__name__)


class FreshQueue:
    """Annonces à évaluer : la plus récente d'abord ; trop anciennes ou en surplus, jetées."""

    def __init__(
        self,
        max_age: float = MAX_LISTING_AGE_SECONDS,
        maxlen: int = MAX_QUEUE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_age = max_age
        self._clock = clock
        self._items: deque[tuple[float, Listing]] = deque(maxlen=maxlen)
        self._has_item = asyncio.Event()
        self.skipped: int = 0

    def put(self, listing: Listing) -> None:
        """Ajoute une annonce ; si la file est pleine, la plus ancienne est jetée."""
        if self._items.maxlen is not None and len(self._items) >= self._items.maxlen:
            self.skipped += 1
        self._items.append((self._clock(), listing))
        if self._items:
            self._has_item.set()

    async def get(self) -> Listing:
        """Attend une annonce ; renvoie la plus récente encore fraîche et jette les trop vieilles."""
        while True:
            while not self._items:
                self._has_item.clear()
                if self._items:
                    break
                await self._has_item.wait()
            ts, listing = self._items.pop()
            if self._clock() - ts > self._max_age:
                self.skipped += 1
                continue
            return listing


@dataclass(frozen=True)
class Settings:
    """Paramètres d'exécution du bot."""

    db_path: str = "sorare.db"
    api_key: str | None = None
    min_margin_cents: int = 100
    min_margin_pct: float = 0.15


def load_dotenv(path: str = ".env") -> None:
    """Charge un fichier .env (KEY=VALUE) sans écraser les variables déjà présentes."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def load_settings(env: Mapping[str, str]) -> Settings:
    """Construit Settings depuis un dictionnaire de variables d'environnement."""
    db_path = env.get("DB_PATH") or "sorare.db"
    api_key = env.get("SORARE_API_KEY") or None
    raw_eur = env.get("MIN_MARGIN_EUR")
    min_margin_cents = round(float(raw_eur) * 100) if raw_eur else 100
    raw_pct = env.get("MIN_MARGIN_PCT")
    min_margin_pct = float(raw_pct) if raw_pct else 0.15
    return Settings(
        db_path=db_path,
        api_key=api_key,
        min_margin_cents=min_margin_cents,
        min_margin_pct=min_margin_pct,
    )


def evaluate(
    listing: Listing,
    conn: sqlite3.Connection,
    settings: Settings,
    cache: dict[tuple[str, str, int, bool], tuple[float, list[int]]],
    eth_rates: EthRates | None,
    prices_fn: Callable[..., list[int]] = api.recent_prices,
    floor_fn: Callable[..., int | None] = api.floor_price,
    now: Callable[[], float] = time.time,
) -> bool:
    """Évalue une annonce selon la médiane des reventes et le plancher en direct, et alerte si la marge nette suffit."""
    key = (listing.player_slug, listing.rarity, listing.season_year, listing.in_season)
    current = now()
    cached = cache.get(key)
    if cached is not None and current - cached[0] < CACHE_TTL_SECONDS:
        prices = cached[1]
    else:
        prices = prices_fn(
            listing.player_slug,
            listing.rarity,
            listing.season_year,
            listing.in_season,
            eth_rates,
            api_key=settings.api_key,
        )
        cache[key] = (current, prices)

    median = pricing.fair_value(prices)
    # prices va de la vente la plus récente à la plus ancienne : sous la médiane, le prix est en train de baisser.
    if median is None or prices[0] < median:
        return False
    if not pricing.is_deal(
        listing.price_eur_cents,
        median,
        settings.min_margin_cents,
        settings.min_margin_pct,
    ):
        return False

    floor = floor_fn(
        listing.player_slug,
        listing.rarity,
        listing.season_year,
        listing.offer_id,
        eth_rates,
        api_key=settings.api_key,
    )
    if floor is None:
        return False
    resale = min(median, floor)
    if not pricing.is_deal(
        listing.price_eur_cents,
        resale,
        settings.min_margin_cents,
        settings.min_margin_pct,
    ):
        return False

    sent_at = datetime.now(UTC).isoformat()
    if store.save_alert(conn, listing, resale, median, floor, sent_at):
        net_margin = pricing.margin(listing.price_eur_cents, resale)
        logger.info(
            "Alerte : %s — %.2f € | revente estimée %.2f € (plancher %.2f €, médiane %.2f €) | marge nette %.2f € | %s%s",
            listing.player_name,
            listing.price_eur_cents / 100,
            resale / 100,
            floor / 100,
            median / 100,
            net_margin / 100,
            store.CARD_URL_PREFIX,
            listing.card_slug,
        )
        return True
    return False


def follow_alerts(
    conn: sqlite3.Connection,
    settings: Settings,
    eth_rates: EthRates | None,
    resales_fn: Callable[..., list[tuple[str, int, str]]] = api.resales,
) -> None:
    """Relit dans l'historique Sorare les ventes qui ont suivi chaque alerte, même celles faites PC éteint."""
    for player_slug, rarity, season_year, in_season, since in store.alerts_to_follow(conn, datetime.now(UTC).isoformat()):
        try:
            rows = resales_fn(player_slug, rarity, season_year, in_season, since, eth_rates, api_key=settings.api_key)
        except api.ApiError as exc:
            logger.warning("Suivi des ventes impossible pour %s (%s)", player_slug, exc)
            continue
        store.save_resales(conn, player_slug, rarity, season_year, rows)


async def run(settings: Settings) -> None:
    """Lance le serveur local, la boucle de taux, le flux websocket et le worker d'évaluation."""
    conn = store.connect(settings.db_path)
    state: dict[str, Any] = {"eth_rates": None, "last_event_at": None, "skipped": 0}

    try:
        server = web.make_server(settings.db_path, state)
    except OSError:
        logger.error("Le port %d est déjà utilisé : le bot tourne peut-être déjà.", web.PORT)
        conn.close()
        return

    Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://localhost:{web.PORT}"
    logger.info("Interface locale ouverte sur %s", url)
    try:
        webbrowser.open(url)
    except Exception as exc:
        logger.warning("Impossible d'ouvrir le navigateur automatiquement (%s)", exc)

    queue = FreshQueue()

    async def refresh_rates() -> None:
        while True:
            try:
                state["eth_rates"] = await asyncio.to_thread(api.eth_rates, settings.api_key)
                delay = RATES_REFRESH_SECONDS
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Échec de mise à jour des taux ETH (%s), nouvelle tentative dans %d s",
                    exc,
                    RATES_RETRY_SECONDS,
                )
                delay = RATES_RETRY_SECONDS
            await asyncio.sleep(delay)

    async def follow_loop() -> None:
        while state["eth_rates"] is None:
            await asyncio.sleep(1)
        while True:
            try:
                await asyncio.to_thread(follow_alerts, conn, settings, state["eth_rates"])
            except Exception:
                logger.exception("Erreur lors du suivi des alertes")
            await asyncio.sleep(FOLLOW_SECONDS)

    async def eval_worker() -> None:
        cache: dict[tuple[str, str, int, bool], tuple[float, list[int]]] = {}
        last_logged_skipped = 0
        last_skip_log: float | None = None
        while True:
            listing = await queue.get()
            skipped = queue.skipped
            state["skipped"] = skipped
            now = time.monotonic()
            if skipped > last_logged_skipped and (
                last_skip_log is None or now - last_skip_log >= SKIP_LOG_INTERVAL_SECONDS
            ):
                logger.info(
                    "%d annonces ignorées depuis le démarrage (évaluées trop tard). Une clé API (SORARE_API_KEY) augmente la capacité.",
                    skipped,
                )
                last_logged_skipped = skipped
                last_skip_log = now
            try:
                await asyncio.to_thread(
                    evaluate,
                    listing,
                    conn,
                    settings,
                    cache,
                    state["eth_rates"],
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Erreur lors de l'évaluation de %s", listing.card_slug)

    rates_task = asyncio.create_task(refresh_rates())
    worker_task = asyncio.create_task(eval_worker())
    follow_task = asyncio.create_task(follow_loop())

    try:
        async for name, data in cable.stream(queries.SUBSCRIPTIONS, api_key=settings.api_key):
            now_iso = datetime.now(UTC).isoformat()
            state["last_event_at"] = now_iso
            rates = state["eth_rates"]

            if name == "OnListing":
                listing = parse.parse_listing(data, rates)
                if listing is not None and store.save_listing(conn, listing, now_iso):
                    queue.put(listing)
            elif name == "OnOffer":
                sale = parse.parse_sale(data, rates)
                if sale is not None:
                    store.save_sale(conn, sale, now_iso)
    finally:
        rates_task.cancel()
        worker_task.cancel()
        follow_task.cancel()
        await asyncio.gather(rates_task, worker_task, follow_task, return_exceptions=True)
        server.shutdown()
        server.server_close()
        conn.close()


def print_report(conn: sqlite3.Connection) -> None:
    """Affiche dans le terminal le tableau quotidien et le résumé des alertes."""
    rows = store.daily_report(conn)
    if not rows:
        print("Aucune donnée enregistrée.")
    else:
        headers = ("jour", "rareté", "annonces", "ventes", "temps médian", "heures couvertes")
        table_rows = [
            (
                row["day"],
                row["rarity"],
                str(row["listings"]),
                str(row["sales"]),
                "-" if row["median_minutes_to_sell"] is None else f"{row['median_minutes_to_sell']:.1f} min",
                str(row["hours_covered"]),
            )
            for row in rows
        ]
        widths = [max(len(h), *(len(r[i]) for r in table_rows)) for i, h in enumerate(headers)]
        fmt = "  ".join(f"{{:<{w}}}" for w in widths)
        print(fmt.format(*headers))
        print("  ".join("-" * w for w in widths))
        for r in table_rows:
            print(fmt.format(*r))

    summary = store.alerts_report(conn)
    print(
        f"\nAlertes : {summary['alerts']} | Suivies d'une vraie vente : {summary['compared']} | "
        f"Gagnantes : {summary['winners']} | "
        f"Résultat net aux prix réels : {summary['real_margin_eur_cents'] / 100:+.2f} € | "
        f"Argent bloqué, sans vente depuis : {summary['unsold_cost_eur_cents'] / 100:.2f} €"
    )
