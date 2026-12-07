"""Auto-fix RED violations up to 250 RUB before Telegram."""
from __future__ import annotations
from math import ceil
from .price_alert import collect_violations

MAX_GAP = 250.0

def plan_small_red_updates(snapshot, rrp_map):
    red, _, _ = collect_violations(snapshot, rrp_map)
    items = {str(x.get("offer_id") or "").strip(): x for x in snapshot.get("items", [])}
    out = []
    for v in red:
        gap = float(v["gap_to_rrp"])
        if not (0 < gap <= MAX_GAP):
            continue
        item = items.get(v["offer_id"]) or {}
        seller = float(item.get("current_price") or 0)
        if seller <= 0:
            continue
        increase = float(ceil(gap * 2))
        min_price = float(item.get("ozon_min_price") or 0)
        if min_price >= float(ceil(seller + increase)):
            min_price = 0.0
        out.append({
            "offer_id": v["offer_id"],
            "seller_price_before": seller,
            "seller_price_after": float(ceil(seller + increase)),
            "increase": increase,
            "gap_to_rrp": gap,
            "rrp": float(v["rrp"]),
            "customer_price_before": float(v["customer_price"]),
            "green_floor": float(v["floor"]),
            "min_price": min_price,
        })
    return out


# Owner requested removal of the 250 RUB exclusion on 2026-12-07.
# Bound each increase to 20% of the current seller price; re-read actual
# buyer prices before a subsequent cycle. Never automatically reduce prices.
MAX_RED_STEP = 0.20


def plan_all_red_updates(snapshot, rrp_map):
    from math import floor, isfinite
    from .business_rules import is_clearance_sku

    red, _, _ = collect_violations(snapshot, rrp_map)
    items = {str(x.get("offer_id") or "").strip(): x for x in snapshot.get("items", [])}
    out = []
    for violation in red:
        sku = violation["offer_id"]
        item = items.get(sku) or {}
        if not sku or is_clearance_sku(sku) or item.get("eligibility") != "ELIGIBLE":
            continue
        seller = float(item.get("current_price") or 0)
        buyer = float(violation["customer_price"])
        rrp = float(violation["rrp"])
        if not all(isfinite(x) for x in (seller, buyer, rrp)) or not (seller > 0 and 0 < buyer < rrp):
            continue
        # Estimate using the observed buyer/seller ratio; it may change on Ozon.
        desired = ceil(seller * float(violation.get('correction_floor', rrp)) / buyer)
        capped = min(desired, floor(seller * (1 + MAX_RED_STEP)))
        if capped <= seller:
            continue
        out.append({
            "offer_id": sku,
            "seller_price_before": seller,
            "seller_price_after": float(capped),
            "increase": float(capped - seller),
            "gap_to_rrp": float(violation["gap_to_rrp"]),
            "rrp": rrp,
            "customer_price_before": buyer,
            "green_floor": float(violation["floor"]),
            "min_price": float(capped),
            "red_step_capped": capped < desired,
        })
    return out
