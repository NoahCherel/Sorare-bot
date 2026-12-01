from sorare_bot.pricing import fair_value, is_deal, margin


def test_fair_value():
    assert fair_value([300, 100, 200]) == 200
    assert fair_value([1, 2, 3, 4]) == 2
    assert fair_value([100, 200]) is None


def test_is_deal_boundary():
    assert is_deal(800, 1000, 0.20) is True
    assert is_deal(801, 1000, 0.20) is False


def test_margin():
    assert margin(800, 1000) == 150
