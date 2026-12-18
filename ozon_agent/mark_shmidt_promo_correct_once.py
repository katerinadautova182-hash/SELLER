"""Owner-approved, bounded, one-off Mark Shmidt promo correction, 18 Dec 2026.

Only exact December promo article IDs plus the two 706 colours. No recurring
writes or edits to JRL, unrelated products, stock, or normal control settings.
Prints public buyer prices only, never secrets/private seller prices.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

from .catalog import normalize_sku
from .mark_shmidt_promo_audit import REF, relevant
from .promo_policy import moscow_date, promo_active
from .price_balance import positive, economic_floor
from .pricing_policy import target_band, TARGET_TOLERANCE_RUB

MAX_ITEMS = len(REF)
MAX_DOWN = 0.35
MAX_UP = 0.20
DAY = date(2026, 12, 18)


def assert_approved():
    if (os.getenv("MARK_SHMIDT_PROMO_APPROVED") != "YES"
            or os.getenv("GITHUB_EVENT_NAME") != "push"
            or os.getenv("GITHUB_RUN_ATTEMPT") != "1"
            or moscow_date().isoformat() != DAY.isoformat()
            or not promo_active()):
        raise RuntimeError("One-time approval/date guard refused all writes")


def public_log(prefix, platform, sku, **fields):
    print(prefix + " " + json.dumps({"platform": platform, "sku": sku, **fields},
                                    ensure_ascii=False), flush=True)


def unique_quotes(rows):
    result = {}
    ambiguous = set()
    for row in rows:
        key = normalize_sku(row.get("sku"))
        if not relevant(row.get("sku")):
            continue
        if key in result:
            # Even identical alternate offer IDs need separate confirmation.
            if row != result[key]:
                ambiguous.add(key)
            continue
        result[key] = row
    return {k: v for k, v in result.items() if k not in ambiguous}


def status(row):
    buyer = positive(row.get("buyer"))
    rrp = REF[normalize_sku(row["sku"])]
    lo, hi = target_band(rrp, row["sku"])
    if buyer is None:
        return "UNVERIFIED"
    if buyer < rrp:
        return "BELOW_RRP"
    if buyer < lo - TARGET_TOLERANCE_RUB:
        return "LOW"
    if buyer > hi + TARGET_TOLERANCE_RUB:
        return "HIGH"
    return "OK"


def plan(platform, rows, baseline, now):
    result = []
    for key, row in rows.items():
        state = status(row)
        if state not in ("HIGH", "LOW", "BELOW_RRP"):
            continue
        buyer, seller = positive(row.get("buyer")), positive(row.get("seller"))
        origin = positive(baseline.get(key, {}).get("seller"))
        if not buyer or not seller or not origin or buyer > seller:
            continue
        rrp = REF[key]
        lo, hi = target_band(rrp, row["sku"])
        # Steer inside the approved band rather than sit on the RRP boundary.
        # This allows a small shift in platform-funded discount after the write.
        target = min(hi, lo + 250)
        candidate = math.ceil(seller * target / buyer)
        # Respect an existing seller-side economic floor when configured.
        floor = economic_floor(platform, row["sku"], now)
        if state == "HIGH":
            candidate = max(candidate, math.ceil(origin * (1 - MAX_DOWN)), math.ceil(rrp))
            if floor:
                candidate = max(candidate, math.ceil(floor))
            if candidate >= seller:
                continue
        else:
            candidate = min(candidate, math.floor(seller * (1 + MAX_UP)),
                            math.floor(origin * (1 + MAX_UP)))
            if candidate <= seller:
                continue
        result.append({**row, "key": key, "rrp": rrp, "target": target,
                       "after": int(candidate), "status_before": state})
    if len(result) > MAX_ITEMS:
        raise RuntimeError("SKU whitelist cap exceeded")
    return result


def ozon_snapshot():
    from .pricing import fetch_price_rows
    from ozon_export.client import OzonClient
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "snapshot.json"
        subprocess.run([sys.executable, "-m", "ozon_agent.live_snapshot",
                        "--output", str(path)], check=True)
        items = json.loads(path.read_text(encoding="utf-8"))["items"]
    selected = [x for x in items if relevant(x.get("offer_id"))]
    raw = fetch_price_rows(OzonClient(), [int(x["product_id"]) for x in selected
                                        if x.get("product_id")])
    by_id = {int(x["product_id"]): (x.get("price") or {}) for x in raw
             if x.get("product_id")}
    return unique_quotes([
        {"sku": str(x["offer_id"]), "buyer": x.get("customer_price")
         if x.get("customer_price_verified") and x.get("eligibility") == "ELIGIBLE" else None,
         "seller": x.get("current_price"), "product_id": x.get("product_id"),
         "old_price": positive(by_id.get(int(x.get("product_id") or 0), {}).get("old_price")) or 0,
         "min_price": positive(x.get("ozon_min_price")) or 0,
         "eligibility": x.get("eligibility")}
        for x in selected])


def write_ozon(rows, undo=False):
    from ozon_export.client import OzonClient
    from .pricing import fetch_price_rows
    client = OzonClient()
    current = fetch_price_rows(client, [int(x["product_id"]) for x in rows if x.get("product_id")])
    observed = {int(x["product_id"]): positive((x.get("price") or {}).get("price"))
                for x in current if x.get("product_id")}
    attempted = {}
    for row in rows:
        assert_approved()
        if not relevant(row["sku"]) or not row.get("product_id"):
            continue
        expected = row["after"] if undo else row["seller"]
        if observed.get(int(row["product_id"])) != expected:
            public_log("MARK_WRITE", "Ozon", row["sku"], result="PRICE_CHANGED_EXTERNALLY")
            continue
        value = row["seller"] if undo else row["after"]
        old_price = row["old_price"] if row["old_price"] > value else 0
        # Keep an existing strikethrough price; avoid resetting it merely
        # because the ordinary correction utility resets that field.
        min_price = row["min_price"] if undo else value
        payload = {"prices": [{"offer_id": row["sku"], "price": str(int(value)),
                               "min_price": str(int(min_price)),
                               "old_price": str(int(old_price))}]}
        attempted[row["key"]] = row
        try:
            response = client.post("/v1/product/import/prices", payload)
            result = (response.get("result") or [{}])[0]
            accepted = result.get("updated") is True
            public_log("MARK_WRITE", "Ozon", row["sku"], result="ACCEPTED" if accepted else "REJECTED",
                       rollback=undo)
        except Exception as exc:
            public_log("MARK_WRITE", "Ozon", row["sku"], result=type(exc).__name__, rollback=undo)
    return attempted


def yandex_setup():
    from yandex_agent.client import YandexMarketClient
    from yandex_agent.official_prices import obtain_report, number
    from yandex_agent.price_check import _catalog
    from yandex_agent.one_shot_reprice import apply_one_shot
    client = YandexMarketClient()
    catalog, _, _ = _catalog(client)
    businesses = {int(row["business_id"]) for row in catalog}
    if len(businesses) != 1:
        raise RuntimeError("Yandex business not unique")
    business = businesses.pop()
    def snapshot():
        return unique_quotes([
            {"sku": str(x.get("offerId") or x.get("OFFER_ID") or ""),
             "buyer": number(x.get("onDisplay") if "onDisplay" in x else x.get("ON_DISPLAY")),
             "seller": number(x.get("basicPrice") if "basicPrice" in x else x.get("BASIC_PRICE"))}
            for x in obtain_report(client, business)])
    def write(rows, undo=False):
        assert_approved()
        rows = [r for r in rows if relevant(r["sku"])]
        if len(rows) > MAX_ITEMS:
            raise RuntimeError("SKU whitelist cap exceeded")
        if not rows:
            return {}
        try:
            apply_one_shot(client, business, [{"sku": r["sku"],
                        "seller_after": r["seller"] if undo else r["after"]} for r in rows])
            for row in rows:
                public_log("MARK_WRITE", "Yandex", row["sku"], result="ACCEPTED", rollback=undo)
        except Exception as exc:
            for row in rows:
                public_log("MARK_WRITE", "Yandex", row["sku"], result=type(exc).__name__, rollback=undo)
        return {r["key"]: r for r in rows}
    return snapshot, write


def run(platform):
    assert_approved()
    if platform == "ozon":
        if os.getenv("OZON_PRICE_WRITES_ENABLED") != "YES":
            raise RuntimeError("Ozon writes disabled")
        snapshot, write, delay = ozon_snapshot, write_ozon, 65
    else:
        snapshot, write, delay = *yandex_setup(), 130
    name = "Ozon" if platform == "ozon" else "Yandex"
    before = snapshot()
    current = before
    for key,row in before.items():
        public_log("MARK_BEFORE", name, row["sku"], buyer=row.get("buyer"),
                   rrp=REF[key], status=status(row))
    blocked = set()
    for round_no in (1, 2):
        planned = plan(platform, {k:v for k,v in current.items() if k not in blocked},
                       before, time.time())
        if not planned:
            break
        for row in planned:
            public_log("MARK_PLAN", name, row["sku"], buyer=row.get("buyer"),
                       target=row["target"], round=round_no)
        attempted = write(planned)
        if not attempted:
            break
        time.sleep(delay)
        current = snapshot()
        # If seller accepted the change but storefront still shows the exact old
        # price, wait for propagation before computing another adjustment.
        if any((current.get(key) or {}).get("seller") == row["after"]
               and (current.get(key) or {}).get("buyer") == row["buyer"]
               for key, row in attempted.items()):
            time.sleep(delay)
            current = snapshot()
        undo = []
        for key,row in attempted.items():
            actual = current.get(key)
            if actual is None or positive(actual.get("seller")) is None:
                blocked.add(key)
                public_log("MARK_WARNING", name, row["sku"], result="UNVERIFIED_NO_SAFE_ROLLBACK")
                continue
            if actual["seller"] != row["after"]:
                if actual["seller"] != row["seller"]:
                    blocked.add(key)
                    public_log("MARK_WARNING", name, row["sku"], result="EXTERNAL_PRICE_CONFLICT")
                continue
            if actual.get("buyer") == row["buyer"]:
                blocked.add(key)
                public_log("MARK_WARNING", name, row["sku"], result="STOREFRONT_NOT_PROPAGATED")
                continue
            # Restore a reduction if the confirmed buyer price falls below
            # RRP, or the new seller value is present but buyer is unverifiable.
            if row["after"] < row["seller"] and (positive(actual.get("buyer")) is None
                                               or actual["buyer"] < row["rrp"]):
                undo.append(row)
                blocked.add(key)
        if undo:
            write(undo, undo=True)
            time.sleep(delay)
            current = snapshot()
    for key,row in current.items():
        public_log("MARK_FINAL", name, row["sku"], buyer=row.get("buyer"),
                   before=before.get(key, {}).get("buyer"), rrp=REF[key],
                   status=status(row))
    for key,row in before.items():
        if key not in current:
            public_log("MARK_FINAL", name, row["sku"], buyer=None,
                       before=row.get("buyer"), rrp=REF[key], status="UNVERIFIED")
    print("MARK_SUMMARY " + json.dumps({"platform":name, "seen":len(current),
          "ok":sum(status(r) == "OK" for r in current.values()),
          "unverified":sum(status(r) == "UNVERIFIED" for r in current.values())}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=("ozon", "yandex"))
    run(parser.parse_args().platform)
