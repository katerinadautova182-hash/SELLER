from datetime import date

from ozon_agent.promo_policy import (
    effective_rrp,
    is_promo_offer,
    promo_rrp,
    target_buyer_price,
)


def test_promo_scope():
    assert is_promo_offer("206")
    assert is_promo_offer("201")
    assert is_promo_offer("ms702")
    assert is_promo_offer("ms702 ripple")
    assert is_promo_offer("MS9905")
    assert is_promo_offer("ms8862 BLACK")
    assert is_promo_offer("ms8862 DARK BLUE")
    assert is_promo_offer("MS8828YELLOW")
    assert is_promo_offer("MS8828 RED")
    assert not is_promo_offer("MS8828 BLACK")
    assert not is_promo_offer("MS9903")


def test_promo_only_inside_date_window():
    rrp = {"MS9905": 1000.0}
    assert effective_rrp("MS9905", 1000.0, rrp, date(2026, 10, 18)) == 1000.0
    assert effective_rrp("MS9905", 1000.0, rrp, date(2026, 10, 19)) == 700.0
    assert effective_rrp("MS9905", 1000.0, rrp, date(2026, 12, 15)) == 2597.0
    assert effective_rrp("MS9905", 1000.0, rrp, date(2026, 12, 31)) == 2597.0
    assert effective_rrp("MS9905", 1000.0, rrp, date(2027, 1, 1)) == 1000.0


def test_8828_nonblack_uses_common_family_base():
    rrp = {
        "MS8828YELLOW": 1000.0,
        "MS8828RED": 990.0,
        "MS8828 PURPLE": 1000.0,
        "MS8828 BLACK": 1100.0,
    }
    assert promo_rrp("MS8828RED", 990.0, rrp, date(2026, 10, 20)) == 701.0
    assert promo_rrp("MS8828YELLOW", 1000.0, rrp, date(2026, 10, 20)) == 701.0
    assert promo_rrp("MS8828 BLACK", 1100.0, rrp) == 1100.0


def test_promo_target_stays_in_new_rrp_plus_200_1000_band(monkeypatch):
    monkeypatch.setattr("ozon_agent.promo_policy.moscow_date", lambda: date(2026, 12, 18))
    rrp = {"MS9905": 1000.0}
    assert target_buyer_price("MS9905", 1000.0, rrp, mode="promo") == 2797.0
    assert target_buyer_price("MS9905", 1000.0, rrp, mode="restore") == 1200.0
    assert target_buyer_price("J304", 1000.0, rrp, mode="promo") is None


# Fresh price list already contains discounted prices, not the pre-promo values.
def test_december_price_list_exact_and_not_discounted_twice():
    expected = {
        "ms702": 963.0,
        "206": 9299.0,
        "201": 3248.0,
        "ms702 ripple": 1245.0,
        "ms9905": 2597.0,
        "MS8828 YELLOW": 2547.0,
        "MS8828 RED": 2547.0,
        "MS8828 PURPLE": 2547.0,
        "ms8862 DARK MAGENTA": 2288.0,
        "ms8862 DARK BLUE": 2288.0,
        "ms8862 DARK PURPLE": 2288.0,
        "ms8862 BLACK": 2553.0,
        "ms8862": 2553.0,
    }
    for sku, price in expected.items():
        for day in (date(2026, 12, 18), date(2026, 12, 31)):
            assert effective_rrp(sku, price, {}, day) == price
            assert effective_rrp(sku, price / 0.7, {}, day) == price
        assert effective_rrp(sku, 12345.0, {}, date(2027, 1, 1)) == 12345.0
    assert effective_rrp("MS8828 BLACK", 3635.0, {}, date(2026, 12, 18)) == 3635.0


def test_ordinary_december_update_only_mark_shmidt():
    from ozon_agent.business_rules import manual_rrp
    assert manual_rrp("706 GRAY") == 9285.0
    assert manual_rrp("MS304") == 3614.0
    assert manual_rrp("MS301") == 3330.0
    assert manual_rrp("MS402") == 3392.0
    assert manual_rrp("304") == 3614.0
    assert manual_rrp("MS6617") == 660.0
    assert manual_rrp("J304") is None
