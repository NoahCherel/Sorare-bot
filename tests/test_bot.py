import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from sorare_bot.bot import (
    FreshQueue,
    Settings,
    evaluate,
    follow_alerts,
    load_dotenv,
    load_settings,
    print_report,
)
from sorare_bot.parse import Listing
from sorare_bot.api import ApiError
from sorare_bot.store import alerts_report, connect, save_alert, save_listing, save_resales

RATES = {"eurCents": 150000, "usdCents": 160000, "gbpCents": 130000, "lamport": 10_000_000_000}


def _listing(
    offer_id: str = "SingleSaleOffer:1",
    card_slug: str = "kylian-mbappe-2024-limited-1",
    player_slug: str = "kylian-mbappe",
    player_name: str = "Kylian Mbappé",
    rarity: str = "limited",
    season_year: int = 2024,
    in_season: bool = True,
    price_eur_cents: int = 700,
) -> Listing:
    return Listing(
        offer_id=offer_id,
        card_slug=card_slug,
        player_slug=player_slug,
        player_name=player_name,
        rarity=rarity,
        season_year=season_year,
        in_season=in_season,
        price_eur_cents=price_eur_cents,
    )


def test_evaluate_alerts_once():
    conn = connect(":memory:")
    calls: list[tuple] = []

    def fake_prices(player_slug, rarity, season_year, in_season, eth_rates, api_key=None):
        calls.append((player_slug, rarity, season_year, in_season, eth_rates, api_key))
        return [1000] * 5

    listing = _listing(price_eur_cents=700)
    cache: dict = {}
    settings = Settings()

    assert evaluate(listing, conn, settings, cache, RATES, prices_fn=fake_prices, floor_fn=lambda *a, **kw: 900) is True
    assert evaluate(listing, conn, settings, cache, RATES, prices_fn=fake_prices, floor_fn=lambda *a, **kw: 900) is False
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_evaluate_in_worker_thread():
    conn = connect(":memory:")

    def fake_prices(player_slug, rarity, season_year, in_season, eth_rates, api_key=None):
        return [1000] * 5

    listing = _listing(price_eur_cents=700)
    result = asyncio.run(
        asyncio.to_thread(
            evaluate,
            listing,
            conn,
            Settings(),
            {},
            RATES,
            prices_fn=fake_prices,
            floor_fn=lambda *a, **kw: 900,
        )
    )
    assert result is True
    conn.close()


def test_evaluate_no_alert_when_few_sales():
    conn = connect(":memory:")

    def fake_prices(player_slug, rarity, season_year, in_season, eth_rates, api_key=None):
        return [1000, 1000]

    listing = _listing(price_eur_cents=100)
    assert evaluate(listing, conn, Settings(), {}, RATES, prices_fn=fake_prices, floor_fn=lambda *a, **kw: 900) is False
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_evaluate_uses_cache():
    conn = connect(":memory:")
    calls: list[tuple] = []
    current_time = 1_000_000.0

    def fake_prices(player_slug, rarity, season_year, in_season, eth_rates, api_key=None):
        calls.append((player_slug, rarity, season_year, in_season, eth_rates, api_key))
        return [1000] * 5

    cache: dict = {}
    settings = Settings()
    l1 = _listing(offer_id="SingleSaleOffer:1", season_year=2024, price_eur_cents=700)
    l2 = _listing(offer_id="SingleSaleOffer:2", season_year=2024, price_eur_cents=700)
    l_other_season = _listing(offer_id="SingleSaleOffer:3", season_year=2023, price_eur_cents=700)

    assert (
        evaluate(
            l1,
            conn,
            settings,
            cache,
            RATES,
            prices_fn=fake_prices,
            floor_fn=lambda *a, **kw: 1000,
            now=lambda: current_time,
        )
        is True
    )
    assert (
        evaluate(
            l2,
            conn,
            settings,
            cache,
            RATES,
            prices_fn=fake_prices,
            floor_fn=lambda *a, **kw: 1000,
            now=lambda: current_time,
        )
        is True
    )
    assert len(calls) == 1

    assert (
        evaluate(
            l_other_season,
            conn,
            settings,
            cache,
            RATES,
            prices_fn=fake_prices,
            floor_fn=lambda *a, **kw: 1000,
            now=lambda: current_time,
        )
        is True
    )
    assert len(calls) == 2

    current_time += 6 * 3600 + 1
    l3 = _listing(offer_id="SingleSaleOffer:4", season_year=2024, price_eur_cents=700)
    assert (
        evaluate(
            l3,
            conn,
            settings,
            cache,
            RATES,
            prices_fn=fake_prices,
            floor_fn=lambda *a, **kw: 1000,
            now=lambda: current_time,
        )
        is True
    )
    assert len(calls) == 3


def test_evaluate_uses_floor_when_lower():
    conn = connect(":memory:")
    floor_calls: list[tuple] = []

    def fake_floor(player_slug, rarity, season_year, exclude_offer_id, eth_rates, api_key=None):
        floor_calls.append((player_slug, rarity, season_year, exclude_offer_id, eth_rates, api_key))
        return 320

    listing = _listing(price_eur_cents=300)
    assert (
        evaluate(
            listing,
            conn,
            Settings(),
            {},
            RATES,
            prices_fn=lambda *a, **kw: [1000] * 5,
            floor_fn=fake_floor,
        )
        is False
    )
    assert len(floor_calls) == 1
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_evaluate_alerts_with_real_margin():
    conn = connect(":memory:")
    listing = _listing(price_eur_cents=300)

    assert (
        evaluate(
            listing,
            conn,
            Settings(),
            {},
            RATES,
            prices_fn=lambda *a, **kw: [1000] * 5,
            floor_fn=lambda *a, **kw: 900,
        )
        is True
    )
    row = conn.execute(
        "SELECT fair_eur_cents, median_eur_cents, floor_eur_cents FROM alerts"
    ).fetchone()
    assert row == (900, 1000, 900)


def test_evaluate_skips_floor_call_when_median_not_a_deal():
    conn = connect(":memory:")
    floor_calls: list[tuple] = []

    def fake_floor(*args, **kwargs):
        floor_calls.append(args)
        return 900

    listing = _listing(price_eur_cents=990)
    assert (
        evaluate(
            listing,
            conn,
            Settings(),
            {},
            RATES,
            prices_fn=lambda *a, **kw: [1000] * 5,
            floor_fn=fake_floor,
        )
        is False
    )
    assert floor_calls == []


def test_evaluate_no_alert_without_competitor():
    conn = connect(":memory:")
    listing = _listing(price_eur_cents=300)

    assert (
        evaluate(
            listing,
            conn,
            Settings(),
            {},
            RATES,
            prices_fn=lambda *a, **kw: [1000] * 5,
            floor_fn=lambda *a, **kw: None,
        )
        is False
    )
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_evaluate_no_alert_when_last_sale_below_median():
    conn = connect(":memory:")
    listing = _listing(price_eur_cents=3000)

    # Cas réel (Hervé Koffi) : dernière vente 48,11 €, médiane 84,14 €.
    assert (
        evaluate(
            listing,
            conn,
            Settings(),
            {},
            RATES,
            prices_fn=lambda *a, **kw: [4811, 8454, 8414],
            floor_fn=lambda *a, **kw: 9000,
        )
        is False
    )
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0


def test_load_settings():
    defaults = load_settings({})
    assert defaults == Settings(db_path="sorare.db", api_key=None, min_margin_cents=100, min_margin_pct=0.15)

    custom = load_settings({"MIN_MARGIN_EUR": "2.5", "MIN_MARGIN_PCT": "0.3", "SORARE_API_KEY": "k"})
    assert custom.min_margin_cents == 250
    assert custom.min_margin_pct == 0.3
    assert custom.api_key == "k"
    assert custom.db_path == "sorare.db"


def test_load_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# commentaire\n\nSORARE_API_KEY=secret\nMIN_MARGIN_EUR=1.50\nEXISTING=new\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("SORARE_API_KEY", raising=False)
    monkeypatch.delenv("MIN_MARGIN_EUR", raising=False)
    monkeypatch.setenv("EXISTING", "keep")

    load_dotenv(str(env_file))

    import os

    assert os.environ["SORARE_API_KEY"] == "secret"
    assert os.environ["MIN_MARGIN_EUR"] == "1.50"
    assert os.environ["EXISTING"] == "keep"


def test_print_report_outputs_tables(capsys):
    conn = connect(":memory:")
    l1 = _listing(offer_id="SingleSaleOffer:1", price_eur_cents=800)
    save_listing(conn, l1, "2026-12-01T10:00:00+00:00")
    save_alert(conn, l1, 1000, 1000, 1000, "2026-12-01T10:00:05+00:00")
    save_resales(conn, l1.player_slug, "limited", 2024, [("SingleSaleOffer:2", 1000, "2026-12-02T10:00:00+00:00")])

    print_report(conn)
    out = capsys.readouterr().out
    assert "heures couvertes" in out.lower()
    assert "2026-12-01" in out
    assert "limited" in out
    assert "+1.50 €" in out


def test_fresh_queue_newest_first():
    async def scenario():
        now = [0.0]
        q = FreshQueue(clock=lambda: now[0])
        a = _listing(offer_id="SingleSaleOffer:a")
        b = _listing(offer_id="SingleSaleOffer:b")
        c = _listing(offer_id="SingleSaleOffer:c")
        q.put(a)
        q.put(b)
        q.put(c)
        assert await q.get() is c
        assert await q.get() is b
        assert await q.get() is a

    asyncio.run(scenario())


def test_fresh_queue_drops_stale():
    async def scenario():
        now = [0.0]
        q = FreshQueue(max_age=120, clock=lambda: now[0])
        a = _listing(offer_id="SingleSaleOffer:a")
        b = _listing(offer_id="SingleSaleOffer:b")
        q.put(a)
        now[0] = 100.0
        q.put(b)
        now[0] = 200.0

        assert await q.get() is b
        assert q.skipped == 0

        with pytest.raises(TimeoutError):
            await asyncio.wait_for(q.get(), 0.05)
        assert q.skipped == 1

    asyncio.run(scenario())


def test_fresh_queue_bounded():
    async def scenario():
        now = [0.0]
        q = FreshQueue(maxlen=2, clock=lambda: now[0])
        a = _listing(offer_id="SingleSaleOffer:a")
        b = _listing(offer_id="SingleSaleOffer:b")
        c = _listing(offer_id="SingleSaleOffer:c")
        q.put(a)
        q.put(b)
        q.put(c)
        assert q.skipped == 1
        assert await q.get() is c
        assert await q.get() is b

    asyncio.run(scenario())


def test_fresh_queue_get_waits_for_put():
    async def scenario():
        now = [0.0]
        q = FreshQueue(clock=lambda: now[0])
        a = _listing(offer_id="SingleSaleOffer:a")
        getter = asyncio.create_task(q.get())
        await asyncio.sleep(0.01)
        assert not getter.done()
        q.put(a)
        assert await asyncio.wait_for(getter, 1.0) is a

    asyncio.run(scenario())


def test_follow_alerts_stores_real_sales_and_survives_api_errors():
    conn = connect(":memory:")
    now = datetime.now(UTC)
    for offer_id, player in (("broken", "p-broken"), ("ok", "p-ok")):
        listing = _listing(offer_id=offer_id, player_slug=player, price_eur_cents=800)
        save_listing(conn, listing, now.isoformat())
        save_alert(conn, listing, 1000, 1000, 1000, now.isoformat())

    def fake_resales(player_slug, rarity, season_year, in_season, since, eth_rates, api_key=None):
        if player_slug == "p-broken":
            raise ApiError("boom")
        assert (rarity, season_year, in_season, since) == ("limited", 2024, True, now.isoformat())
        return [("SingleSaleOffer:later", 1000, (now + timedelta(hours=1)).isoformat())]

    follow_alerts(conn, Settings(), RATES, resales_fn=fake_resales)
    report = alerts_report(conn)
    assert (report["compared"], report["real_margin_eur_cents"], report["unsold_cost_eur_cents"]) == (1, 150, 800)
