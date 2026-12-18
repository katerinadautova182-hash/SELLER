from ozon_agent.mark_shmidt_promo_correct_once import plan, unique_quotes, status

def row(sku, buyer, seller):
    return {"sku":sku,"buyer":buyer,"seller":seller}

def test_only_exact_promo_and_outside_band():
    q=unique_quotes([row("206",13252,20000),row("201",3700,5000),
                    row("2025CB",30000,50000),row("206-УЦ",14000,20000),
                    row("MS8828 BLACK",6000,8000),row("706 GRAY",11696,17000)])
    plans=plan("ozon",q,q,0)
    assert {x["sku"] for x in plans} == {"206","706 GRAY"}
    assert all(x["after"] < x["seller"] for x in plans)
    assert all(x["after"] >= x["seller"] * .65 for x in plans)
    assert all(x["after"] >= x["rrp"] for x in plans)

def test_price_unverified_and_duplicate_not_touched():
    q=unique_quotes([row("206",13252,20000),row("206",13000,20000),
                    row("201",None,5500)])
    assert plan("ozon",q,q,0)==[]

def test_floor_and_cap(monkeypatch):
    q=unique_quotes([row("206",13252,20000)])
    monkeypatch.setattr("ozon_agent.mark_shmidt_promo_correct_once.economic_floor",
                        lambda *args: 19000)
    p=plan("ozon",q,q,0)
    assert p[0]["after"] == 19000
