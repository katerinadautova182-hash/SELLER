from ozon_agent.auto_fix_yellow import plan_yellow_updates


def test_plans_only_yellow_and_raises_seller_price_3_percent():
    snapshot = {
        "items": [
            {
                "offer_id": "MS701",
                "eligibility": "ELIGIBLE",
                "customer_price_verified": True,
                "customer_price": 102.0,
                "current_price": 200.0,
                "ozon_min_price": 0.0,
            },
            {
                "offer_id": "B",
                "eligibility": "ELIGIBLE",
                "customer_price_verified": True,
                "customer_price": 90.0,
                "current_price": 200.0,
                "ozon_min_price": 0.0,
            },
            {
                "offer_id": "C-УЦ",
                "eligibility": "CLEARANCE",
                "customer_price_verified": False,
                "customer_price": None,
                "current_price": 200.0,
                "ozon_min_price": 0.0,
            },
        ]
    }
    rrp = {"MS701": 100.0, "B": 100.0, "CУЦ": 100.0}
    planned = plan_yellow_updates(snapshot, rrp)
    assert len(planned) == 1
    assert planned[0]["offer_id"] == "MS701"
    assert planned[0]["seller_price_before"] == 200.0
    assert planned[0]["seller_price_after"] == 206.0


def test_706_owner_price_overrides_stale_private_map():
    from ozon_agent.price_alert import collect_violations

    offers = ("706 GRAY", "706 MAROON")
    snapshot = {"items": [
        {"offer_id": sku, "eligibility": "ELIGIBLE",
         "customer_price_verified": True, "customer_price": 9700.0,
         "current_price": 13000.0, "ozon_min_price": 0.0}
        for sku in offers
    ]}
    stale = {"706GRAY": 11900.0, "706MAROON": 11900.0}
    red, yellow, _ = collect_violations(snapshot, stale)
    assert not red
    assert {row["offer_id"] for row in yellow} == set(offers)
    assert all(row["rrp"] == 9600.0 for row in yellow)


def test_all_red_gaps_use_verified_ratio_and_bounded_step():
    from ozon_agent.small_red_policy import plan_all_red_updates

    def row(sku, buyer, seller, eligibility="ELIGIBLE", verified=True):
        return {"offer_id": sku, "eligibility": eligibility,
                "customer_price_verified": verified, "customer_price": buyer,
                "current_price": seller}
    snap = {"items": [
        row("BIG", 8500, 17000),
        row("CAPPED", 4000, 10000),
        row("SMALL", 9950, 19900),
        row("OK", 10000, 20000),
        row("NO-STOCK", 5000, 10000, "OUT_OF_STOCK"),
        row("UNVERIFIED", 5000, 10000, verified=False),
        row("BADSELLER", 5000, 0),
        row("ITEM-УЦ", 5000, 10000),
    ]}
    from ozon_agent.catalog import normalize_sku
    prices = {normalize_sku(x["offer_id"]): 10000.0 for x in snap["items"]}
    result = {x["offer_id"]: x for x in plan_all_red_updates(snap, prices)}
    assert set(result) == {"BIG", "CAPPED", "SMALL"}
    assert result["BIG"]["seller_price_after"] == 20000
    assert result["CAPPED"]["seller_price_after"] == 12000
    assert result["CAPPED"]["red_step_capped"]
    assert result["SMALL"]["seller_price_after"] == 20000


def test_red_only_mode_does_not_touch_yellow():
    from ozon_agent.auto_fix_yellow import plan_zone_updates
    snapshot = {"items": [
        {"offer_id": "MS701", "eligibility": "ELIGIBLE",
         "customer_price_verified": True, "customer_price": 10500,
         "current_price": 21000},
        {"offer_id": "706 GRAY", "eligibility": "ELIGIBLE",
         "customer_price_verified": True, "customer_price": 9700,
         "current_price": 19400},
        {"offer_id": "DI2025B", "eligibility": "ELIGIBLE",
         "customer_price_verified": True, "customer_price": 34000,
         "current_price": 68000},
    ]}
    yellow, red = plan_zone_updates(snapshot, {"MS701": 10500}, "red")
    assert yellow == []
    assert [row["offer_id"] for row in red] == ["DI2025B"]
    assert red[0]["seller_price_after"] == 70160
    yellow, red = plan_zone_updates(snapshot, {"MS701": 10500}, "all")
    assert {row["offer_id"] for row in yellow} == {"MS701", "706 GRAY"}


def test_ghost3_once_only_explicit_sku():
    from ozon_agent.auto_fix_yellow import plan_ghost3_once
    import pytest
    row = {"offer_id": "GH2024-3", "eligibility": "ELIGIBLE", "customer_price_verified": True,
           "customer_price": 50601, "current_price": 104000}
    snap = {"items": [row, {"offer_id": "GH2024-1", "current_price": 50000}]}
    plan = plan_ghost3_once(snap, {"GH20243": 50126})
    assert len(plan) == 1 and plan[0]["seller_price_after"] == 105000
    row["current_price"] = 105000
    assert plan_ghost3_once(snap, {"GH20243": 50126}) == []
    row["current_price"] = 106000
    with pytest.raises(RuntimeError):
        plan_ghost3_once(snap, {"GH20243": 50126})
