import copy
import json
from pathlib import Path

from sorare_bot.parse import (
    ACCEPTED_STATUS,
    RARITIES,
    Listing,
    Sale,
    parse_listing,
    parse_sale,
    to_eur_cents,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
RATES = {"eurCents": 150000, "usdCents": 160000, "gbpCents": 130000, "lamport": 10_000_000_000}


def _load_fixtures(prefix: str) -> list[dict]:
    files = sorted(
        FIXTURES_DIR.glob(f"{prefix}_*.json"),
        key=lambda p: int(p.stem.split("_")[-1]),
    )
    return [json.loads(p.read_text(encoding="utf-8")) for p in files]


def _first_accepted_sale_fixture() -> dict:
    for data in _load_fixtures("OnOffer"):
        offer = data.get("tokenOfferWasUpdated")
        if offer and offer.get("status") == ACCEPTED_STATUS and offer.get("type") == "SINGLE_SALE_OFFER":
            return data
    raise AssertionError("Aucune fixture OnOffer acceptée de type SINGLE_SALE_OFFER trouvée")


def test_to_eur_cents_converts_other_currencies():
    assert to_eur_cents({"eurCents": 700, "referenceCurrency": "EUR"}, RATES) == 700
    assert to_eur_cents({"eurCents": None, "wei": "10000000000000000", "referenceCurrency": "WEI"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "usdCents": 1600, "referenceCurrency": "USD"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "gbpCents": 1300, "referenceCurrency": "GBP"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "lamport": "100000000", "referenceCurrency": "LAMPORT"}, RATES) == 1500
    assert to_eur_cents({"eurCents": None, "wei": None, "referenceCurrency": "WEI"}, RATES) is None
    assert to_eur_cents({"eurCents": None, "wei": "1", "referenceCurrency": "WEI"}, None) is None
    assert to_eur_cents(None, RATES) is None


def test_parse_listing_from_fixture():
    fixtures = _load_fixtures("OnListing")
    parsed_listings: list[Listing] = []
    non_eur_listings: list[Listing] = []

    for data in fixtures:
        result = parse_listing(data, RATES)
        if result is None:
            continue
        assert isinstance(result, Listing)
        assert result.rarity in RARITIES
        assert result.price_eur_cents > 0
        assert result.offer_id.startswith("SingleSaleOffer:")
        parsed_listings.append(result)

        amounts = data["anyCardWasUpdated"]["card"]["liveSingleSaleOffer"]["receiverSide"]["amounts"]
        if amounts["referenceCurrency"] != "EUR":
            non_eur_listings.append(result)

    assert len(parsed_listings) >= 1
    assert len(non_eur_listings) >= 1


def test_parse_listing_ignores_card_without_live_offer():
    source = next(
        d for d in _load_fixtures("OnListing")
        if (d.get("anyCardWasUpdated") or {}).get("card", {}).get("liveSingleSaleOffer") is not None
    )
    modified = copy.deepcopy(source)
    modified["anyCardWasUpdated"]["card"]["liveSingleSaleOffer"] = None
    assert parse_listing(modified, RATES) is None


def test_parse_ignores_null_first_frame():
    assert parse_listing({"anyCardWasUpdated": None}, RATES) is None
    assert parse_sale({"tokenOfferWasUpdated": None}, RATES) is None


def test_parse_sale_from_accepted_fixture():
    data = _first_accepted_sale_fixture()
    sale = parse_sale(data, RATES)
    assert isinstance(sale, Sale)
    assert sale.price_eur_cents > 0
    assert sale.card_slug == data["tokenOfferWasUpdated"]["senderSide"]["anyCards"][0]["slug"]


def test_parse_sale_ignores_non_simple_sales():
    base = _first_accepted_sale_fixture()

    opened = copy.deepcopy(base)
    opened["tokenOfferWasUpdated"]["status"] = "opened"
    assert parse_sale(opened, RATES) is None

    cancelled = copy.deepcopy(base)
    cancelled["tokenOfferWasUpdated"]["status"] = "cancelled"
    assert parse_sale(cancelled, RATES) is None

    direct = copy.deepcopy(base)
    direct["tokenOfferWasUpdated"]["type"] = "DIRECT_OFFER"
    assert parse_sale(direct, RATES) is None

    two_cards = copy.deepcopy(base)
    card_copy = copy.deepcopy(two_cards["tokenOfferWasUpdated"]["senderSide"]["anyCards"][0])
    two_cards["tokenOfferWasUpdated"]["senderSide"]["anyCards"].append(card_copy)
    assert parse_sale(two_cards, RATES) is None

    super_rare = copy.deepcopy(base)
    super_rare["tokenOfferWasUpdated"]["senderSide"]["anyCards"][0]["rarityTyped"] = "super_rare"
    assert parse_sale(super_rare, RATES) is None

    no_amounts = copy.deepcopy(base)
    amounts = no_amounts["tokenOfferWasUpdated"]["receiverSide"]["amounts"]
    for key in list(amounts):
        amounts[key] = None
    assert parse_sale(no_amounts, RATES) is None

    trade = copy.deepcopy(base)
    trade["tokenOfferWasUpdated"]["receiverSide"]["anyCards"] = [{"slug": "other-card"}]
    assert parse_sale(trade, RATES) is None
