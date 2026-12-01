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
MAX_LISTING_AGE_SECONDS = 120
MAX_QUEUE = 1000
SKIP_LOG_INTERVAL_SECONDS = 60.0
_CARD_URL_PREFIX = "https://sorare.com/football/cards/"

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
    discount: float = 0.20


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
    raw_discount = env.get("DISCOUNT")
    discount = float(raw_discount) if raw_discount else 0.20
    return Settings(db_path=db_path, api_key=api_key, discount=discount)


def evaluate(
    listing: Listing,
    conn: sqlite3.Connection,
    settings: Settings,
    cache: dict[tuple[str, str, int, bool], tuple[float, list[int]]],
    eth_rates: EthRates | None,
    prices_fn: Callable[..., list[int]] = api.recent_prices,
    now: Callable[[], float] = time.time,
) -> bool:
    """Évalue une annonce avec cache 6 h et enregistre une alerte si c'est une bonne affaire."""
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

    fair = pricing.fair_value(prices)
    if fair is None:
        return False
    if not pricing.is_deal(listing.price_eur_cents, fair, settings.discount):
        return False

    sent_at = datetime.now(UTC).isoformat()
    if store.save_alert(conn, listing, fair, sent_at):
        logger.info(
            "Alerte : %s — %.2f € (valeur estimée %.2f €) %s%s",
            listing.player_name,
            listing.price_eur_cents / 100,
            fair / 100,
            _CARD_URL_PREFIX,
            listing.card_slug,
        )
        return True
    return False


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

    try:
        async for name, data in cable.stream(queries.SUBSCRIPTIONS, api_key=settings.api_key):
            now_iso = datetime.now(UTC).isoformat()
            state["last_event_at"] = now_iso
            rates = state["eth_rates"]

            if name == "OnListing":
                listing = parse.parse_listing(data, rates)
                if listing is not None and store.save_listing(conn, listing, now_iso):
                    offer = ((data.get("anyCardWasUpdated") or {}).get("card") or {}).get("liveSingleSaleOffer") or {}
                    amounts = (offer.get("receiverSide") or {}).get("amounts") or {}
                    currency = amounts.get("referenceCurrency")
                    if currency and currency != "EUR":
                        logger.info(
                            "Annonce hors EUR enregistrée (%s -> %.2f €) : %s",
                            currency,
                            listing.price_eur_cents / 100,
                            listing.card_slug,
                        )
                    queue.put(listing)
            elif name == "OnOffer":
                sale = parse.parse_sale(data, rates)
                if sale is not None:
                    store.save_sale(conn, sale, now_iso)
    finally:
        rates_task.cancel()
        worker_task.cancel()
        await asyncio.gather(rates_task, worker_task, return_exceptions=True)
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
    median_str = (
        "-" if summary["median_minutes_to_sell"] is None else f"{summary['median_minutes_to_sell']:.1f} min"
    )
    margin_eur = summary["total_margin_eur_cents"] / 100
    print(
        f"\nAlertes : {summary['alerts']} | Vendues : {summary['sold']} | "
        f"Temps de vente médian : {median_str} | Marge théorique totale : {margin_eur:.2f} €"
    )
