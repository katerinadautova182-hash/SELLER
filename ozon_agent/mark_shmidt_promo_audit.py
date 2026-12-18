"""Read-only live buyer-price audit for current Mark Shmidt promo positions only."""
import argparse
import json
import os
from math import ceil
from pathlib import Path
from ozon_agent.catalog import normalize_sku
from ozon_agent.promo_policy import DECEMBER_PROMO_RRP, promo_active
from ozon_agent.business_rules import manual_rrp, is_clearance_sku
from ozon_agent.pricing_policy import target_band

REF = dict(DECEMBER_PROMO_RRP)
for sku in ("706 GRAY", "706 MAROON"):
    REF[normalize_sku(sku)] = manual_rrp(sku)

def relevant(sku):
    return not is_clearance_sku(sku) and normalize_sku(sku) in REF

def emit(platform, sku, price, verified, status=None):
    if not relevant(sku):
        return
    rrp = REF[normalize_sku(sku)]
    if platform == "WB":
        target = ceil(rrp * 1.05)
        # Match existing WB control: small articles allow up to 200% RRP.
        upper = rrp * 2 if rrp <= 1500 else target
    else:
        ranges = target_band(rrp, sku)
        target, upper = ranges or (rrp, rrp)
    if verified and price is not None:
        price = float(price)
        status = "BELOW_RRP" if price < rrp else ("HIGH" if price > upper else ("BELOW_TARGET" if price < target else "OK"))
    print("MARK_PROMO " + json.dumps({"platform": platform, "sku": sku, "rrp": rrp,
          "buyer": price if verified else None, "target": target,
          "upper": upper, "status": status or "UNVERIFIED"}, ensure_ascii=False))

def ozon(path):
    records = json.loads(Path(path).read_text(encoding="utf-8"))["items"]
    for row in records:
        sku = str(row.get("offer_id") or "")
        if relevant(sku):
            emit("Ozon", sku, row.get("customer_price"),
                 row.get("customer_price_verified") and row.get("eligibility") == "ELIGIBLE",
                 row.get("eligibility"))

def yandex():
    from yandex_agent.client import YandexMarketClient
    from yandex_agent.price_check import _catalog
    from yandex_agent.official_prices import obtain_report, number
    client = YandexMarketClient()
    catalog, _, _ = _catalog(client)
    for business in sorted({int(row["business_id"]) for row in catalog}):
        for row in obtain_report(client, business):
            sku = str(row.get("offerId") or row.get("OFFER_ID") or "")
            if relevant(sku):
                price = number(row.get("onDisplay") if "onDisplay" in row else row.get("ON_DISPLAY"))
                emit("Yandex", sku, price, price is not None)

def wb():
    from wb_agent.price_check import fetch_catalog
    from wb_agent.buyer_price import fetch_buyer_prices, BuyerPriceUnavailable
    items = [row for row in fetch_catalog(os.environ["WB_API_KEY"]) if relevant(row.get("vendorCode"))]
    try:
        prices = fetch_buyer_prices([row["nmID"] for row in items])
    except BuyerPriceUnavailable:
        print("MARK_PROMO WB_BUYER_PRICE_UNAVAILABLE")
        prices = {}
    for row in items:
        sku = row["vendorCode"]
        observed = prices.get(int(row["nmID"]))
        emit("WB", sku, observed.wallet_price_rub if observed else None, observed is not None)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=("ozon", "yandex", "wb"))
    parser.add_argument("--snapshot")
    args = parser.parse_args()
    if not promo_active():
        raise SystemExit("Promo is not active; refusing stale audit.")
    if args.platform == "ozon":
        ozon(args.snapshot)
    elif args.platform == "yandex":
        yandex()
    else:
        wb()
