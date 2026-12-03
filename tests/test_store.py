from sorare_bot.parse import Listing, Sale
from sorare_bot.store import (
    alerts_report,
    connect,
    daily_report,
    alerts_to_follow,
    recent_alerts,
    save_alert,
    save_listing,
    save_resales,
    save_sale,
)


def _listing(
    offer_id: str = "SingleSaleOffer:1",
    card_slug: str = "kylian-mbappe-2024-limited-1",
    player_slug: str = "kylian-mbappe",
    player_name: str = "Kylian Mbappé",
    rarity: str = "limited",
    season_year: int = 2024,
    in_season: bool = True,
    price_eur_cents: int = 800,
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


def _sale(
    offer_id: str = "SingleSaleOffer:1",
    card_slug: str = "kylian-mbappe-2024-limited-1",
    player_slug: str = "kylian-mbappe",
    rarity: str = "limited",
    season_year: int = 2024,
    in_season: bool = True,
    price_eur_cents: int = 800,
) -> Sale:
    return Sale(
        offer_id=offer_id,
        card_slug=card_slug,
        player_slug=player_slug,
        rarity=rarity,
        season_year=season_year,
        in_season=in_season,
        price_eur_cents=price_eur_cents,
    )


def test_connect_wal_on_file_and_schema(tmp_path):
    db_file = tmp_path / "sorare.db"
    conn = connect(str(db_file))
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
        cols = {row[1] for row in conn.execute("PRAGMA table_info(listings)").fetchall()}
        assert "player_name" in cols
    finally:
        conn.close()


def test_save_listing_dedupes():
    conn = connect(":memory:")
    listing = _listing()
    assert save_listing(conn, listing, "2026-12-01T10:00:00+00:00") is True
    assert save_listing(conn, listing, "2026-12-01T10:01:00+00:00") is False
    assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 1


def test_save_sale_dedupes():
    conn = connect(":memory:")
    sale = _sale()
    assert save_sale(conn, sale, "2026-12-01T10:30:00+00:00") is True
    assert save_sale(conn, sale, "2026-12-01T10:31:00+00:00") is False
    assert conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1


def test_save_alert_dedupes():
    conn = connect(":memory:")
    listing = _listing()
    assert save_alert(conn, listing, 900, 1000, 900, "2026-12-01T10:00:05+00:00") is True
    assert save_alert(conn, listing, 900, 1000, 900, "2026-12-01T10:01:05+00:00") is False
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1


def test_daily_report_counts_and_time_to_sell():
    conn = connect(":memory:")
    l1 = _listing(offer_id="SingleSaleOffer:1", rarity="limited")
    s1 = _sale(offer_id="SingleSaleOffer:1", rarity="limited")
    l2 = _listing(offer_id="SingleSaleOffer:2", card_slug="rare-card-1", rarity="rare")

    save_listing(conn, l1, "2026-12-01T10:00:00+00:00")
    save_sale(conn, s1, "2026-12-01T10:30:00+00:00")
    save_listing(conn, l2, "2026-12-01T10:05:00+00:00")

    assert daily_report(conn) == [
        {
            "day": "2026-12-01",
            "rarity": "limited",
            "listings": 1,
            "sales": 1,
            "median_minutes_to_sell": 30.0,
            "hours_covered": 1,
        },
        {
            "day": "2026-12-01",
            "rarity": "rare",
            "listings": 1,
            "sales": 0,
            "median_minutes_to_sell": None,
            "hours_covered": 1,
        },
    ]


def test_daily_report_hours_covered_across_rarities_and_sales_only_row():
    conn = connect(":memory:")
    save_listing(conn, _listing(offer_id="SingleSaleOffer:1", rarity="limited"), "2026-12-01T10:00:00+00:00")
    save_sale(conn, _sale(offer_id="SingleSaleOffer:99", rarity="rare"), "2026-12-01T12:15:00+00:00")

    assert daily_report(conn) == [
        {
            "day": "2026-12-01",
            "rarity": "limited",
            "listings": 1,
            "sales": 0,
            "median_minutes_to_sell": None,
            "hours_covered": 2,
        },
        {
            "day": "2026-12-01",
            "rarity": "rare",
            "listings": 0,
            "sales": 1,
            "median_minutes_to_sell": None,
            "hours_covered": 2,
        },
    ]


def test_alerts_report_uses_real_later_sales():
    conn = connect(":memory:")
    assert alerts_report(conn) == {
        "alerts": 0,
        "compared": 0,
        "winners": 0,
        "real_margin_eur_cents": 0,
        "unsold_cost_eur_cents": 0,
    }

    def alert(offer_id: str, player_slug: str, price: int) -> None:
        listing = _listing(offer_id=offer_id, player_slug=player_slug, price_eur_cents=price)
        save_listing(conn, listing, "2026-12-01T10:00:00+00:00")
        save_alert(conn, listing, 2000, 2000, 2000, "2026-12-01T10:00:05+00:00")

    def sale(offer_id, price, sold_at, player_slug="kylian-mbappe", rarity="limited", season_year=2024) -> None:
        save_resales(conn, player_slug, rarity, season_year, [(offer_id, price, sold_at)])

    alert("win", "kylian-mbappe", 800)
    sale("w1", 1000, "2026-12-02T10:00:00+00:00")
    sale("w2", 1200, "2026-12-03T10:00:00+00:00")
    # Ne comptent pas : l'annonce elle-même, avant l'alerte, après 7 jours, autre saison, autre rareté.
    sale("win", 800, "2026-12-01T10:12:00+00:00")
    sale("before", 9000, "2026-12-01T09:00:00+00:00")
    sale("too-late", 9000, "2026-12-08T10:00:06+00:00")
    sale("season", 9000, "2026-12-02T10:00:00+00:00", season_year=2023)
    sale("rarity", 9000, "2026-12-02T10:00:00+00:00", rarity="rare")

    alert("loss", "lamine-yamal", 1200)
    sale("l1", 1000, "2026-12-02T10:00:00+00:00", player_slug="lamine-yamal")

    alert("stuck", "jean-test", 300)

    # win : 1000 x 0,95 - 800 = +150 ; loss : 1000 x 0,95 - 1200 = -250 ; stuck : 300 immobilisés
    assert alerts_report(conn) == {
        "alerts": 3,
        "compared": 2,
        "winners": 1,
        "real_margin_eur_cents": -100,
        "unsold_cost_eur_cents": 300,
    }


def test_recent_alerts():
    conn = connect(":memory:")
    l1 = _listing(
        offer_id="SingleSaleOffer:1",
        card_slug="mbappe-card-1",
        player_name="Kylian Mbappé",
        rarity="limited",
        season_year=2024,
        in_season=True,
        price_eur_cents=800,
    )
    l2 = _listing(
        offer_id="SingleSaleOffer:2",
        card_slug="yamal-card-2",
        player_slug="lamine-yamal",
        player_name="Lamine Yamal",
        rarity="rare",
        season_year=2025,
        in_season=False,
        price_eur_cents=1200,
    )
    save_listing(conn, l1, "2026-12-01T10:00:00+00:00")
    save_alert(conn, l1, 1000, 1000, None, "2026-12-01T10:00:05+00:00")
    save_sale(conn, _sale(offer_id="SingleSaleOffer:1", price_eur_cents=800), "2026-12-01T10:12:00+00:00")

    save_listing(conn, l2, "2026-12-01T11:00:00+00:00")
    save_alert(conn, l2, 1600, 1700, 1600, "2026-12-01T11:00:05+00:00")
    save_resales(conn, "kylian-mbappe", "limited", 2024, [("SingleSaleOffer:3", 900, "2026-12-01T15:00:00+00:00")])

    rows = recent_alerts(conn)
    assert len(rows) == 2
    assert rows[0] == {
        "offer_id": "SingleSaleOffer:2",
        "sent_at": "2026-12-01T11:00:05+00:00",
        "player_name": "Lamine Yamal",
        "rarity": "rare",
        "season_year": 2025,
        "in_season": False,
        "price_eur_cents": 1200,
        "fair_eur_cents": 1600,
        "median_eur_cents": 1700,
        "floor_eur_cents": 1600,
        "margin_eur_cents": 320,
        "card_url": "https://sorare.com/football/cards/yamal-card-2",
        "sold": False,
        "minutes_to_sell": None,
        "resales": 0,
        "resale_eur_cents": None,
        "real_margin_eur_cents": None,
    }
    assert rows[1] == {
        "offer_id": "SingleSaleOffer:1",
        "sent_at": "2026-12-01T10:00:05+00:00",
        "player_name": "Kylian Mbappé",
        "rarity": "limited",
        "season_year": 2024,
        "in_season": True,
        "price_eur_cents": 800,
        "fair_eur_cents": 1000,
        "median_eur_cents": 1000,
        "floor_eur_cents": None,
        "margin_eur_cents": 150,
        "card_url": "https://sorare.com/football/cards/mbappe-card-1",
        "sold": True,
        "minutes_to_sell": 12.0,
        "resales": 1,
        "resale_eur_cents": 900,
        "real_margin_eur_cents": 55,
    }

    limited = recent_alerts(conn, limit=1)
    assert len(limited) == 1
    assert limited[0]["offer_id"] == "SingleSaleOffer:2"


def test_migration_drops_old_alerts_keeps_listings(tmp_path):
    import sqlite3

    db_file = tmp_path / "old.db"
    old_conn = sqlite3.connect(str(db_file))
    old_conn.executescript(
        """
        CREATE TABLE listings (
            offer_id TEXT PRIMARY KEY,
            card_slug TEXT NOT NULL,
            player_slug TEXT NOT NULL,
            player_name TEXT NOT NULL,
            rarity TEXT NOT NULL,
            season_year INTEGER NOT NULL,
            in_season INTEGER NOT NULL,
            price_eur_cents INTEGER NOT NULL,
            seen_at TEXT NOT NULL
        );
        CREATE TABLE sales (
            offer_id TEXT PRIMARY KEY,
            card_slug TEXT NOT NULL,
            player_slug TEXT NOT NULL,
            rarity TEXT NOT NULL,
            season_year INTEGER NOT NULL,
            in_season INTEGER NOT NULL,
            price_eur_cents INTEGER NOT NULL,
            sold_at TEXT NOT NULL
        );
        CREATE TABLE alerts (
            offer_id TEXT PRIMARY KEY,
            price_eur_cents INTEGER NOT NULL,
            fair_eur_cents INTEGER NOT NULL,
            sent_at TEXT NOT NULL
        );
        INSERT INTO listings VALUES (
            'SingleSaleOffer:keep', 'c1', 'p1', 'Player One', 'limited', 2026, 1, 500, '2026-12-01T09:00:00+00:00'
        );
        INSERT INTO alerts VALUES ('SingleSaleOffer:old', 500, 1000, '2026-12-01T09:00:01+00:00');
        PRAGMA user_version = 0;
        """
    )
    old_conn.close()

    conn = connect(str(db_file))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0
        assert conn.execute("SELECT offer_id FROM listings").fetchall() == [("SingleSaleOffer:keep",)]
        assert save_alert(conn, _listing(offer_id="SingleSaleOffer:keep"), 900, 1000, 900, "2026-12-01T10:00:00+00:00") is True
        assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 1
    finally:
        conn.close()


def test_save_resales_keeps_stream_volumes_untouched():
    conn = connect(":memory:")
    rows = [("SingleSaleOffer:9", 900, "2026-12-01T15:00:00+00:00")]
    save_resales(conn, "p", "rare", 2024, rows)
    save_resales(conn, "p", "rare", 2024, rows)
    assert conn.execute("SELECT COUNT(*) FROM resales").fetchone()[0] == 1
    assert daily_report(conn) == []


def test_alerts_to_follow_groups_card_types_and_drops_old_ones():
    conn = connect(":memory:")
    for offer_id, player, sent_at in (
        ("a", "p1", "2026-12-10T10:00:00+00:00"),
        ("b", "p1", "2026-12-12T10:00:00+00:00"),
        ("c", "p2", "2026-12-01T09:00:00+00:00"),
    ):
        listing = _listing(offer_id=offer_id, player_slug=player)
        save_listing(conn, listing, sent_at)
        save_alert(conn, listing, 1000, 1000, 1000, sent_at)
    # p2 : alerte vieille de plus de 14 jours, son résultat à 7 jours est déjà connu.
    assert alerts_to_follow(conn, "2026-12-15T10:00:00+00:00") == [
        ("p1", "limited", 2024, True, "2026-12-10T10:00:00+00:00")
    ]
