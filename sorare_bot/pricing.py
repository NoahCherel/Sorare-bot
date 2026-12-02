"""Calculs purs d'estimation de valeur, de détection de bonne affaire et de marge."""

from __future__ import annotations

import statistics

LOOKBACK_DAYS = 30
MIN_SALES = 3
MAX_SALES = 20
FEE_RATE = 0.05  # frais de marché Sorare : config.marketFeeRateBasisPoints = 500 (vérifié le 2026-12-01)


def fair_value(prices_eur_cents: list[int], min_sales: int = MIN_SALES) -> int | None:
    """Estime la valeur en centimes d'euro via la médiane basse des ventes récentes."""
    if not prices_eur_cents or len(prices_eur_cents) < min_sales:
        return None
    return int(statistics.median_low(prices_eur_cents))


def is_deal(price: int, resale: int, min_margin_cents: int, min_margin_pct: float) -> bool:
    """Indique si la marge nette atteint à la fois le seuil en centimes et le pourcentage minimal du prix."""
    net_margin = margin(price, resale)
    return net_margin >= min_margin_cents and net_margin >= price * min_margin_pct


def margin(price: int, fair: int) -> int:
    """Calcule la marge théorique en centimes d'euro après frais de marché Sorare."""
    return round(fair * (1 - FEE_RATE)) - price
