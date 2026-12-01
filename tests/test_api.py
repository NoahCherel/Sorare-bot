import io
import json
import urllib.error
import urllib.request
from email.message import Message

import pytest

from sorare_bot import api
from sorare_bot.api import ApiError, eth_rates, graphql, recent_prices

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
