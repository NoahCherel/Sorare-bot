"""Client GraphQL HTTP pour Sorare (espacement des appels, gestion du 429, prix récents)."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from typing import Any

from . import parse, pricing, queries
from .parse import EthRates

API_URL = "https://api.sorare.com/graphql"
_MAX_RETRIES = 3
_DEFAULT_RETRY_AFTER = 5

_last_call: float = 0.0  # time.monotonic() du dernier appel HTTP
_pace_lock = threading.Lock()  # évaluation, taux et suivi des alertes appellent l'API depuis des threads différents


class ApiError(Exception):
    """Erreur retournée par l'API GraphQL Sorare ou lors d'un appel HTTP."""


def _parse_retry_after(exc: urllib.error.HTTPError) -> int:
    raw = exc.headers.get("Retry-After") if exc.headers else None
    if raw is None:
        return _DEFAULT_RETRY_AFTER
    try:
        return max(0, int(raw))
    except ValueError:
        return _DEFAULT_RETRY_AFTER


def graphql(
    query: str,
    variables: dict[str, Any],
    api_key: str | None = None,
) -> dict[str, Any]:
    """Exécute une requête GraphQL POST vers Sorare en respectant l'espacement et les 429."""
    global _last_call

    min_interval = 0.3 if api_key else 3.0
    with _pace_lock:
        wait = min_interval - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()

    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "sorare-bot",
    }
    if api_key:
        headers["APIKEY"] = api_key

    req = urllib.request.Request(API_URL, data=payload, headers=headers, method="POST")

    raw_body: bytes | None = None
    for attempt in range(_MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw_body = resp.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < _MAX_RETRIES:
                time.sleep(_parse_retry_after(exc))
                _last_call = time.monotonic()
                continue
            raise ApiError(f"Erreur HTTP {exc.code}: {exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise ApiError(f"Erreur réseau: {exc.reason}") from exc

    assert raw_body is not None
    try:
        body = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError("Réponse JSON invalide de l'API Sorare") from exc

    if not isinstance(body, dict):
        raise ApiError("Réponse GraphQL inattendue")
    if body.get("errors"):
        raise ApiError(str(body["errors"]))

    data = body.get("data")
    if not isinstance(data, dict):
        raise ApiError("Réponse GraphQL sans champ data")
    return data


def eth_rates(api_key: str | None = None) -> EthRates:
    """Récupère les taux de conversion d'1 ETH en centimes et lamports."""
    data = graphql(queries.EXCHANGE_RATE, {}, api_key=api_key)
    try:
        raw = data["config"]["exchangeRate"]["ethRates"]
        return {
            key: int(raw[key])
            for key in ("eurCents", "usdCents", "gbpCents", "lamport")
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ApiError("Taux de change absents ou invalides dans la réponse") from exc


def recent_prices(
    player_slug: str,
    rarity: str,
    season_year: int,
    in_season: bool,
    eth_rates: EthRates | None,
    api_key: str | None = None,
) -> list[int]:
    """Récupère jusqu'à MAX_SALES ventes récentes converties en centimes d'euro, la plus récente d'abord."""
    since = (datetime.now(UTC) - timedelta(days=pricing.LOOKBACK_DAYS)).isoformat()
    sales = resales(player_slug, rarity, season_year, in_season, since, eth_rates, api_key=api_key)
    return [price for _, price, _ in sales[: pricing.MAX_SALES]]


def resales(
    player_slug: str,
    rarity: str,
    season_year: int,
    in_season: bool,
    since: str,
    eth_rates: EthRates | None,
    api_key: str | None = None,
) -> list[tuple[str, int, str]]:
    """Reventes entre joueurs depuis `since` : (offer_id, centimes d'euro, date ISO), la plus récente d'abord."""
    variables = {
        "playerSlug": player_slug,
        "rarity": rarity,
        "season": season_year,
        "eligibility": "IN_SEASON" if in_season else "CLASSIC",
        "from": since,
    }
    data = graphql(queries.RECENT_PRICES, variables, api_key=api_key)

    tokens = data.get("tokens")
    raw_prices = tokens.get("tokenPrices") if isinstance(tokens, dict) else None
    if not isinstance(raw_prices, list):
        return []

    dated: list[tuple[datetime, int, str]] = []
    for entry in raw_prices:
        if not isinstance(entry, dict):
            continue
        deal = entry.get("deal")
        if (
            not isinstance(deal, dict)
            or deal.get("__typename") != "TokenOffer"
            or deal.get("type") != "SINGLE_SALE_OFFER"
        ):
            continue
        date_str = entry.get("date")
        if not isinstance(date_str, str):
            continue
        try:
            dt = datetime.fromisoformat(date_str)
        except ValueError:
            continue
        price = parse.to_eur_cents(entry.get("amounts"), eth_rates)
        if price is None:
            continue
        dated.append((dt, price, deal.get("id")))

    # shortcut: taux du jour pour des ventes jusqu'à 30 jours plus tôt, à revoir si l'ETH bouge fortement.
    dated.sort(key=lambda item: item[0], reverse=True)
    return [(offer_id, price, dt.isoformat()) for dt, price, offer_id in dated]


def floor_price(
    player_slug: str,
    rarity: str,
    season_year: int,
    exclude_offer_id: str,
    eth_rates: EthRates | None,
    api_key: str | None = None,
) -> int | None:
    """Récupère le prix plancher concurrent (en centimes d'euro), hors `exclude_offer_id`."""
    variables = {
        "playerSlug": player_slug,
        "rarity": rarity,
        "season": str(season_year),
    }
    data = graphql(queries.FLOOR_LISTINGS, variables, api_key=api_key)

    search = data.get("searchCards")
    hits = search.get("hits") if isinstance(search, dict) else None
    if not isinstance(hits, list):
        return None

    for hit in hits:
        if not isinstance(hit, dict):
            continue
        card = hit.get("card")
        offer = card.get("liveSingleSaleOffer") if isinstance(card, dict) else None
        if not isinstance(offer, dict) or offer.get("id") == exclude_offer_id:
            continue
        receiver = offer.get("receiverSide")
        amounts = receiver.get("amounts") if isinstance(receiver, dict) else None
        price = parse.to_eur_cents(amounts, eth_rates)
        if price is not None:
            return price
    return None
