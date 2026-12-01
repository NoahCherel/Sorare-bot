import asyncio

from sorare_bot.bot import Settings, evaluate, load_dotenv, load_settings, print_report
from sorare_bot.parse import Listing
from sorare_bot.store import connect, save_alert, save_listing, save_sale
from sorare_bot.parse import Sale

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

    assert evaluate(listing, conn, settings, cache, RATES, prices_fn=fake_prices) is True
    assert evaluate(listing, conn, settings, cache, RATES, prices_fn=fake_prices) is False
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
        )
    )
    assert result is True
    conn.close()


def test_evaluate_no_alert_when_few_sales():
    conn = connect(":memory:")

    def fake_prices(player_slug, rarity, season_year, in_season, eth_rates, api_key=None):
        return [1000, 1000]

    listing = _listing(price_eur_cents=100)
    assert evaluate(listing, conn, Settings(), {}, RATES, prices_fn=fake_prices) is False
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

    assert evaluate(l1, conn, settings, cache, RATES, prices_fn=fake_prices, now=lambda: current_time) is True
    assert evaluate(l2, conn, settings, cache, RATES, prices_fn=fake_prices, now=lambda: current_time) is True
    assert len(calls) == 1

    assert (
        evaluate(l_other_season, conn, settings, cache, RATES, prices_fn=fake_prices, now=lambda: current_time)
        is True
    )
    assert len(calls) == 2

    current_time += 6 * 3600 + 1
    l3 = _listing(offer_id="SingleSaleOffer:4", season_year=2024, price_eur_cents=700)
    assert evaluate(l3, conn, settings, cache, RATES, prices_fn=fake_prices, now=lambda: current_time) is True
    assert len(calls) == 3


def test_load_settings():
    defaults = load_settings({})
    assert defaults == Settings(db_path="sorare.db", api_key=None, discount=0.20)

    custom = load_settings({"DISCOUNT": "0.3", "SORARE_API_KEY": "k"})
    assert custom.discount == 0.3
    assert custom.api_key == "k"
    assert custom.db_path == "sorare.db"


def test_load_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# commentaire\n\nSORARE_API_KEY=secret\nDISCOUNT=0.25\nEXISTING=new\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("SORARE_API_KEY", raising=False)
    monkeypatch.delenv("DISCOUNT", raising=False)
    monkeypatch.setenv("EXISTING", "keep")

    load_dotenv(str(env_file))

    import os

    assert os.environ["SORARE_API_KEY"] == "secret"
    assert os.environ["DISCOUNT"] == "0.25"
    assert os.environ["EXISTING"] == "keep"


def test_print_report_outputs_tables(capsys):
    conn = connect(":memory:")
    l1 = _listing(offer_id="SingleSaleOffer:1", price_eur_cents=800)
    save_listing(conn, l1, "2026-12-01T10:00:00+00:00")
    save_alert(conn, l1, 1000, "2026-12-01T10:00:05+00:00")
    save_sale(conn, Sale("SingleSaleOffer:1", l1.card_slug, l1.player_slug, "limited", 2024, True, 800), "2026-12-01T10:12:00+00:00")

    print_report(conn)
    out = capsys.readouterr().out
    assert "heures couvertes" in out.lower()
    assert "2026-12-01" in out
    assert "limited" in out
    assert "1.50" in out or "1,50" in out
