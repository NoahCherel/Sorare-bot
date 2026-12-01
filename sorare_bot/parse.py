"""Analyse des payloads GraphQL Sorare en annonces (Listing) et ventes (Sale)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

EthRates = dict[str, int]

RARITIES = {"limited", "rare"}
ACCEPTED_STATUS = "accepted"

_CURRENCY_SPEC: dict[str, tuple[str, int | str]] = {
    "WEI": ("wei", 10**18),
    "USD": ("usdCents", "usdCents"),
    "GBP": ("gbpCents", "gbpCents"),
    "LAMPORT": ("lamport", "lamport"),
}


@dataclass(frozen=True)
class Listing:
    """Annonce de mise en vente simple (SINGLE_SALE_OFFER) convertie en centimes d'euro."""

    offer_id: str
    card_slug: str
    player_slug: str
    player_name: str
    rarity: str
    season_year: int
    in_season: bool
    price_eur_cents: int


@dataclass(frozen=True)
class Sale:
    """Vente simple acceptée (SINGLE_SALE_OFFER) convertie en centimes d'euro."""

    offer_id: str
    card_slug: str
    player_slug: str
    rarity: str
    season_year: int
    in_season: bool
    price_eur_cents: int


def to_eur_cents(amounts: dict[str, Any] | None, eth_rates: EthRates | None) -> int | None:
    """Convertit un bloc `amounts` Sorare en centimes d'euro entiers, ou `None` si impossible."""
    if not isinstance(amounts, dict):
        return None

    eur_cents = amounts.get("eurCents")
    if eur_cents is not None:
        return int(eur_cents)

    if not isinstance(eth_rates, dict):
        return None
    eur_per_eth = eth_rates.get("eurCents")
    if not isinstance(eur_per_eth, int) or eur_per_eth <= 0:
        return None

    spec = _CURRENCY_SPEC.get(amounts.get("referenceCurrency") or "")
    if spec is None:
        return None

    field, denom_ref = spec
    raw_amount = amounts.get(field)
    if raw_amount is None:
        return None

    denom = denom_ref if isinstance(denom_ref, int) else eth_rates.get(denom_ref)
    if not isinstance(denom, int) or denom <= 0:
        return None

    try:
        numeric_amount = int(raw_amount)
    except (TypeError, ValueError):
        return None

    return round(numeric_amount * eur_per_eth / denom)


def _extract_card_meta(
    card: Any, *, require_player_name: bool
) -> tuple[str, str, str | None, str, int, bool] | None:
    if not isinstance(card, dict):
        return None

    card_slug = card.get("slug")
    rarity = card.get("rarityTyped")
    season_year = card.get("seasonYear")
    in_season = card.get("inSeasonEligible")
    player = card.get("anyPlayer")

    if (
        not isinstance(card_slug, str)
        or not card_slug
        or rarity not in RARITIES
        or type(season_year) is not int
        or not isinstance(in_season, bool)
        or not isinstance(player, dict)
    ):
        return None

    player_slug = player.get("slug")
    if not isinstance(player_slug, str) or not player_slug:
        return None

    player_name = player.get("displayName")
    if require_player_name and (not isinstance(player_name, str) or not player_name):
        return None

    return (card_slug, player_slug, player_name, rarity, season_year, in_season)


def parse_listing(data: dict[str, Any], eth_rates: EthRates | None) -> Listing | None:
    """Extrait une annonce `Listing` depuis `result.data` de `OnListing`, ou `None`."""
    if not isinstance(data, dict):
        return None

    event = data.get("anyCardWasUpdated")
    if not isinstance(event, dict):
        return None

    card = event.get("card")
    meta = _extract_card_meta(card, require_player_name=True)
    if meta is None:
        return None

    offer = card.get("liveSingleSaleOffer")
    if not isinstance(offer, dict):
        return None

    offer_id = offer.get("id")
    if not isinstance(offer_id, str) or not offer_id:
        return None

    sender_side = offer.get("senderSide")
    if isinstance(sender_side, dict):
        sender_cards = sender_side.get("anyCards")
        if isinstance(sender_cards, list) and len(sender_cards) != 1:
            return None

    receiver_side = offer.get("receiverSide")
    amounts = receiver_side.get("amounts") if isinstance(receiver_side, dict) else None
    price = to_eur_cents(amounts, eth_rates)
    if price is None or price <= 0:
        return None

    card_slug, player_slug, player_name, rarity, season_year, in_season = meta
    assert player_name is not None
    return Listing(
        offer_id=offer_id,
        card_slug=card_slug,
        player_slug=player_slug,
        player_name=player_name,
        rarity=rarity,
        season_year=season_year,
        in_season=in_season,
        price_eur_cents=price,
    )


def parse_sale(data: dict[str, Any], eth_rates: EthRates | None) -> Sale | None:
    """Extrait une vente `Sale` depuis `result.data` de `OnOffer`, ou `None`."""
    if not isinstance(data, dict):
        return None

    offer = data.get("tokenOfferWasUpdated")
    if not isinstance(offer, dict):
        return None

    if offer.get("status") != ACCEPTED_STATUS or offer.get("type") != "SINGLE_SALE_OFFER":
        return None

    offer_id = offer.get("id")
    if not isinstance(offer_id, str) or not offer_id:
        return None

    sender_side = offer.get("senderSide")
    receiver_side = offer.get("receiverSide")
    if not isinstance(sender_side, dict) or not isinstance(receiver_side, dict):
        return None

    sender_cards = sender_side.get("anyCards")
    if not isinstance(sender_cards, list) or len(sender_cards) != 1:
        return None

    receiver_cards = receiver_side.get("anyCards")
    if receiver_cards:
        return None

    meta = _extract_card_meta(sender_cards[0], require_player_name=False)
    if meta is None:
        return None

    price = to_eur_cents(receiver_side.get("amounts"), eth_rates)
    if price is None or price <= 0:
        return None

    card_slug, player_slug, _, rarity, season_year, in_season = meta
    return Sale(
        offer_id=offer_id,
        card_slug=card_slug,
        player_slug=player_slug,
        rarity=rarity,
        season_year=season_year,
        in_season=in_season,
        price_eur_cents=price,
    )
