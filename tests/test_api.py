import io
import json
import threading
import time
import urllib.error
import urllib.request
from email.message import Message

import pytest

from sorare_bot import api, queries
from sorare_bot.api import ApiError, eth_rates, floor_price, graphql, recent_prices

RATES = {"eurCents": 150000, "usdCents": 160000, "gbpCents": 130000, "lamport": 10_000_000_000}


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def test_graphql_paces_calls(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(api, "_last_call", 99.0)
    monkeypatch.setattr(api.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(api.time, "sleep", sleeps.append)
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: _FakeResponse({"data": {}}))

    assert graphql("query { x }", {}) == {}
    assert len(sleeps) == 1
    assert sleeps[0] == pytest.approx(2.0)

    sleeps.clear()
    monkeypatch.setattr(api, "_last_call", 99.0)
    assert graphql("query { x }", {}, api_key="k") == {}
    assert all(s <= 0 for s in sleeps)


def test_graphql_retries_after_429(monkeypatch):
    calls = 0
    monkeypatch.setattr(api, "_last_call", 0.0)

    def fake_urlopen(req, timeout=30):
        nonlocal calls
        calls += 1
        if calls == 1:
            headers = Message()
            headers["Retry-After"] = "0"
            raise urllib.error.HTTPError(
                api.API_URL, 429, "Too Many Requests", headers, io.BytesIO(b"")
            )
        return _FakeResponse({"data": {"x": 1}})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    assert graphql("query { x }", {}) == {"x": 1}
    assert calls == 2


def test_graphql_raises_on_errors(monkeypatch):
    monkeypatch.setattr(api, "_last_call", 0.0)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda req, timeout=30: _FakeResponse({"errors": [{"message": "boom"}]}),
    )

    with pytest.raises(ApiError):
        graphql("query { x }", {})


def test_recent_prices_keeps_latest_20(monkeypatch):
    captured: dict = {}

    entries = [
        {
            "date": f"2026-11-{day:02d}T12:00:00Z",
            "amounts": {"eurCents": 100 * day, "referenceCurrency": "EUR"},
            "deal": {"__typename": "TokenOffer", "type": "SINGLE_SALE_OFFER"},
        }
        for day in range(1, 26)
    ]
    entries.append(
        {
            "date": "2026-11-15T18:00:00Z",
            "amounts": {
                "eurCents": None,
                "usdCents": None,
                "gbpCents": None,
                "wei": None,
                "lamport": None,
                "referenceCurrency": "EUR",
            },
            "deal": {"__typename": "TokenOffer", "type": "SINGLE_SALE_OFFER"},
        }
    )
    entries.append(
        {
            "date": "2026-11-26T12:00:00Z",
            "amounts": {
                "eurCents": None,
                "wei": "10000000000000000",
                "referenceCurrency": "WEI",
            },
            "deal": {"__typename": "TokenOffer", "type": "SINGLE_SALE_OFFER"},
        }
    )

    def fake_graphql(query, variables, api_key=None):
        captured["query"] = query
        captured["variables"] = variables
        captured["api_key"] = api_key
        return {"tokens": {"tokenPrices": entries}}

    monkeypatch.setattr(api, "graphql", fake_graphql)

    prices = recent_prices("p", "limited", 2024, False, RATES)

    assert len(prices) == 20
    assert prices[0] == 1500
    assert prices[1:] == [100 * day for day in range(25, 6, -1)]
    assert captured["variables"]["season"] == 2024
    assert captured["variables"]["eligibility"] == "CLASSIC"


def test_eth_rates(monkeypatch):
    monkeypatch.setattr(
        api,
        "graphql",
        lambda query, variables, api_key=None: {
            "config": {
                "exchangeRate": {
                    "ethRates": {
                        "eurCents": 156372,
                        "usdCents": 170772,
                        "gbpCents": 130648,
                        "lamport": "23195796135",
                    }
                }
            }
        },
    )

    assert eth_rates() == {
        "eurCents": 156372,
        "usdCents": 170772,
        "gbpCents": 130648,
        "lamport": 23195796135,
    }


def test_recent_prices_keeps_only_resales(monkeypatch):
    entries = [
        {
            "date": "2026-11-20T12:00:00Z",
            "amounts": {"eurCents": 500, "referenceCurrency": "EUR"},
            "deal": {"__typename": "TokenPrimaryOffer"},
        },
        {
            "date": "2026-11-21T12:00:00Z",
            "amounts": {"eurCents": 600, "referenceCurrency": "EUR"},
            "deal": {"__typename": "TokenAuction"},
        },
        {
            "date": "2026-11-22T12:00:00Z",
            "amounts": {"eurCents": 400, "referenceCurrency": "EUR"},
            "deal": {"__typename": "TokenOffer", "type": "SINGLE_BUY_OFFER"},
        },
        {
            "date": "2026-11-23T12:00:00Z",
            "amounts": {"eurCents": 250, "referenceCurrency": "EUR"},
            "deal": {"__typename": "TokenOffer", "type": "SINGLE_SALE_OFFER"},
        },
        {
            "date": "2026-11-24T12:00:00Z",
            "amounts": {"eurCents": 300, "referenceCurrency": "EUR"},
            "deal": {"__typename": "TokenOffer", "type": "SINGLE_SALE_OFFER"},
        },
    ]

    monkeypatch.setattr(api, "graphql", lambda query, variables, api_key=None: {"tokens": {"tokenPrices": entries}})

    assert recent_prices("p", "limited", 2026, True, RATES) == [300, 250]


def _floor_hit(offer_id: str | None, eur_cents: int | None) -> dict:
    if offer_id is None:
        return {"slug": "card-null", "card": {"liveSingleSaleOffer": None}}
    return {
        "slug": f"card-{offer_id}",
        "card": {
            "liveSingleSaleOffer": {
                "id": offer_id,
                "receiverSide": {
                    "amounts": {"eurCents": eur_cents, "referenceCurrency": "EUR"},
                },
            }
        },
    }


def test_floor_price_skips_own_offer(monkeypatch):
    captured: dict = {}

    def fake_graphql(query, variables, api_key=None):
        captured["query"] = query
        captured["variables"] = variables
        captured["api_key"] = api_key
        return {
            "searchCards": {
                "hits": [
                    _floor_hit("SingleSaleOffer:mine", 200),
                    _floor_hit("SingleSaleOffer:other1", 250),
                    _floor_hit("SingleSaleOffer:other2", 300),
                ]
            }
        }

    monkeypatch.setattr(api, "graphql", fake_graphql)

    price = floor_price("p", "limited", 2026, "SingleSaleOffer:mine", RATES, api_key="k")
    assert price == 250
    assert captured["variables"]["season"] == "2026"
    assert captured["api_key"] == "k"


def test_floor_price_skips_null_offer_and_none(monkeypatch):
    monkeypatch.setattr(
        api,
        "graphql",
        lambda query, variables, api_key=None: {
            "searchCards": {
                "hits": [
                    _floor_hit(None, None),
                    _floor_hit("SingleSaleOffer:next", 400),
                ]
            }
        },
    )
    assert floor_price("p", "limited", 2026, "SingleSaleOffer:mine", RATES) == 400

    monkeypatch.setattr(
        api,
        "graphql",
        lambda query, variables, api_key=None: {"searchCards": {"hits": []}},
    )
    assert floor_price("p", "limited", 2026, "SingleSaleOffer:mine", RATES) is None


def test_resales_returns_offer_price_and_date_newest_first(monkeypatch):
    sent = {}

    def entry(offer_id, day, price, typename="TokenOffer", kind="SINGLE_SALE_OFFER"):
        return {
            "date": f"2026-12-{day:02d}T10:00:00Z",
            "amounts": {"eurCents": price, "referenceCurrency": "EUR"},
            "deal": {"__typename": typename, "id": offer_id, "type": kind},
        }

    def fake_graphql(query, variables, api_key=None):
        sent.update(variables)
        return {"tokens": {"tokenPrices": [entry("old", 1, 100), entry("new", 3, 300), entry("auction", 2, 900, "TokenAuction", None)]}}

    monkeypatch.setattr(api, "graphql", fake_graphql)
    assert api.resales("p", "rare", 2024, False, "2026-12-01T00:00:00+00:00", None) == [
        ("new", 300, "2026-12-03T10:00:00+00:00"),
        ("old", 100, "2026-12-01T10:00:00+00:00"),
    ]
    assert sent["from"] == "2026-12-01T00:00:00+00:00"
    assert "id" in queries.RECENT_PRICES.split("on TokenOffer {")[1].split("}")[0].split()


def test_graphql_paces_calls_from_several_threads(monkeypatch):
    calls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"data": {}}'

    def fake_urlopen(req, timeout=None):
        calls.append(time.monotonic())
        return Resp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(api, "_last_call", time.monotonic())
    threads = [threading.Thread(target=api.graphql, args=("q", {}, "k")) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    calls.sort()
    assert all(b - a >= 0.25 for a, b in zip(calls, calls[1:])), calls
