from datetime import datetime, timezone

import pytest

from ozon_agent.price_balance import (
    add_observations, build_plans, economic_floor, execute_decreases,
    plan_decrease, premium_band, premium_raise, premium_target,
)
from ozon_agent.pricing_policy import target_band, steering_price
from ozon_agent.scheduled_balance import eligible_rows
from yandex_agent.scheduled_control import eligible_down_rows

NOW = 1796932800.0
SKU = "DI2025Y"
RRP = 35080
SELLER = 50000
BUYER = 39267
RATIO = BUYER / SELLER


def config(floor=40000):
    return {"ozon": {SKU: {"min_seller": floor,
                            "valid_until": "2027-01-01T00:00:00Z"}}}


def history():
    return [{"at": NOW - 6 * 3600 * i, "seller": SELLER, "buyer": BUYER}
            for i in range(1, 5)]


def plan(**kw):
    params = dict(platform="ozon", sku=SKU, seller=SELLER, buyer=BUYER,
                  rrp=RRP, samples=history(), now=NOW, config=config())
    params.update(kw)
    return plan_decrease(**params)


def test_premium_targets_and_other_equipment():
    assert premium_band(35080) == (35431, 35782)
    assert premium_target(35080) == 35607
    assert target_band(35080, SKU) == (35431., 35782.)
    assert steering_price(35080, SKU) == 35607.
    assert target_band(19999, "2020C") == (20199., 20999.)
    assert target_band(35080, "JRL-BR1-32") is None


def test_capped_raise_and_decrease():
    assert premium_raise(50000, 35200, 35607) == 50407
    assert premium_raise(50000, 34000, 35607) == 50500
    assert premium_raise(50000, 35607, 35607) is None
    candidate, reason = plan()
    assert reason == "READY" and candidate == 49500
    assert candidate >= SELLER * .99
    assert candidate * RATIO >= premium_target(RRP)


def test_no_write_without_approved_floor_or_stable_history():
    assert plan(config={})[1] == "NO_APPROVED_ECONOMIC_FLOOR"
    assert plan(samples=[])[1] == "INSUFFICIENT_HISTORY"
    assert plan(config=config(50100)) == (None, "NO_SAFE_STEP")
    assert plan(samples=history() + [{"at": NOW - 30 * 3600,
        "seller": SELLER, "buyer": 37000}])[1] == "UNSTABLE_DISCOUNT"
    assert plan(buyer=35780)[1] == "NOT_ELIGIBLE"
    assert plan(buyer=51000)[1] == "NOT_ELIGIBLE"
    assert plan(config={"ozon": {SKU: {"min_seller": 40000,
               "valid_until": "2020-01-01T00:00:00Z"}}})[1] == "NO_APPROVED_ECONOMIC_FLOOR"


def test_history_does_not_count_duplicate_observations():
    samples = history()
    result = add_observations({SKU: samples}, [(SKU, SELLER, BUYER)], NOW)
    assert len(result[SKU]) == 5
    result = add_observations(result, [(SKU, SELLER, BUYER)], NOW + 60)
    assert len(result[SKU]) == 5


def test_platform_adapters_require_unique_verified_regular_prices():
    item = {"offer_id": SKU, "name": "JRL машинка для стрижки", "eligibility": "ELIGIBLE",
            "customer_price_verified": True, "current_price": SELLER,
            "customer_price": BUYER, "ozon_min_price": SELLER, "marketing_price": SELLER}
    snapshot = {"items": [item]}
    rows, _ = eligible_rows(snapshot, {})
    assert len(rows) == 1
    assert not eligible_rows({"items": [item, item]}, {})[0]
    assert not eligible_rows({"items": [{**item, "customer_price_verified": False}]}, {})[0]
    assert not eligible_rows({"items": [{**item, "ozon_min_price": 40000}]}, {})[0]
    assert not eligible_rows({"items": [{**item, "marketing_price": 40000}]}, {})[0]
    y = {"offerId": SKU, "basicPrice": SELLER, "onDisplay": BUYER}
    assert len(eligible_down_rows([y], {})[0]) == 1
    assert not eligible_down_rows([y, y], {})[0]


def example():
    return [{"sku": SKU, "rrp": RRP, "seller_before": SELLER,
             "seller_after": 49500, "reason": "READY"}]


def test_verification_and_rollback_on_unsafe_price():
    p = example()
    writes = []
    actual = iter([{SKU: {"seller": 49500, "buyer": 35000}},
                   {SKU: {"seller": SELLER, "buyer": BUYER}}])
    assert execute_decreases(p, lambda b: writes.append([x["seller_after"] for x in b]),
                             lambda: next(actual), lambda x: None)
    assert writes == [[49500], [SELLER]]
    assert p[0]["outcome"] == "ROLLED_BACK"


def test_verified_price_and_conflict():
    p = example()
    writes = []
    assert execute_decreases(p, lambda b: writes.append(b),
        lambda: {SKU: {"seller": 49500, "buyer": 38874}}, lambda x: None)
    assert len(writes) == 1 and p[0]["outcome"] == "VERIFIED"
    p = example()
    writes = []
    assert not execute_decreases(p, lambda b: writes.append(b),
        lambda: {SKU: {"seller": 48000, "buyer": 35000}}, lambda x: None)
    assert len(writes) == 1 and p[0]["outcome"] == "CONFLICT"


def test_missing_verification_rolls_back_and_blocks_if_unconfirmed():
    p = example()
    writes = []
    assert not execute_decreases(p, lambda b: writes.append([x["seller_after"] for x in b]),
                                 lambda: {}, lambda x: None)
    assert writes == [[49500], [SELLER]]
    assert p[0]["outcome"] == "ROLLBACK_UNCONFIRMED"


def test_preview_never_calls_write():
    p = example()
    p[0]["reason"] = "NO_APPROVED_ECONOMIC_FLOOR"
    assert execute_decreases(p, lambda b: pytest.fail("write called"),
                             lambda: pytest.fail("refresh called"), lambda x: None)
