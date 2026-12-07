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
