"""Conservative bidirectional premium-equipment price control.

No automatic decrease is permitted without a current, independently approved
seller-side economic floor for the exact marketplace/SKU and four recent
observations of the buyer/seller relationship. Never infer a margin floor
from RRP, a marketplace min_price field, or a guessed commission.
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime

PREMIUM_RRP = 20000
MAX_STEP = 0.01
MIN_SAMPLES = 4
MAX_AGE = 48 * 3600
MIN_SPACING = 3 * 3600
MAX_RATIO_SPREAD = 0.005
MAX_DOWNS_PER_CYCLE = 5


def positive(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def premium_band(rrp):
    return math.ceil(rrp * 1.01), math.ceil(rrp * 1.02)


def premium_target(rrp):
    return math.ceil(rrp * 1.015)


def premium_raise(seller, buyer, target):
    """For YELLOW premium equipment, cap the seller increase and avoid overshoot."""
    if not all(positive(x) for x in (seller, buyer, target)) or buyer >= target:
        return None
    candidate = min(math.floor(seller * (1 + MAX_STEP)),
                    math.ceil(seller * target / buyer),
                    math.floor(seller + (target - buyer)))
    return candidate if candidate > seller else None


def economic_floor(platform, sku, now, config=None):
    """Secret JSON: platform -> exact offer ID -> min_seller, valid_until (UTC ISO)."""
    try:
        if config is None:
            config = json.loads(os.getenv("PRICE_ECONOMIC_FLOORS_JSON") or "{}")
        entry = config[platform][sku]
        until = datetime.fromisoformat(entry["valid_until"].replace("Z", "+00:00"))
        if until.tzinfo is None or until.timestamp() <= now:
            return None
        return positive(entry["min_seller"])
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None


def clean_samples(samples, now):
    valid = []
    for row in samples or []:
        try:
            t, seller, buyer = (float(row[k]) for k in ("at", "seller", "buyer"))
            if not all(math.isfinite(x) for x in (t, seller, buyer)):
                continue
            if now - MAX_AGE <= t <= now and 0 < buyer <= seller:
                valid.append({"at": t, "seller": seller, "buyer": buyer})
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    spaced = []
    for row in sorted(valid, key=lambda x: x["at"], reverse=True):
        if not spaced or spaced[-1]["at"] - row["at"] >= MIN_SPACING:
            spaced.append(row)
    return list(reversed(spaced))


def add_observations(history, rows, now):
    result = {}
    for sku, samples in history.items():
        clean = clean_samples(samples, now)
        if clean:
            result[sku] = clean
    for sku, seller, buyer in rows:
        if sku and positive(seller) and positive(buyer) and buyer <= seller:
            result[sku] = clean_samples(
                result.get(sku, []) + [{"at": now, "seller": seller, "buyer": buyer}], now)
    return result


def plan_decrease(*, platform, sku, seller, buyer, rrp, samples, now, config=None):
    """Return candidate and a reason; only READY may be written."""
    if not all(positive(x) for x in (seller, buyer, rrp)):
        return None, "UNVERIFIED_PRICE"
    if buyer > seller or rrp < PREMIUM_RRP or buyer <= premium_band(rrp)[1] + 10:
        return None, "NOT_ELIGIBLE"
    target = premium_target(rrp)
    # Both multiplicative and fixed-ruble discount models must leave a buffer.
    preview = max(math.ceil(seller * (1 - MAX_STEP)),
                  math.ceil(target * seller / buyer),
                  math.ceil(target + seller - buyer))
    if preview >= seller:
        return None, "NO_SAFE_STEP"
    prior = clean_samples(samples, now)
    if prior and now - prior[-1]["at"] < MIN_SPACING:
        return preview, "OBSERVATION_TOO_RECENT"
    if len(prior) < MIN_SAMPLES:
        return preview, "INSUFFICIENT_HISTORY"
    observations = prior + [{"at": now, "seller": seller, "buyer": buyer}]
    ratios = [x["buyer"] / x["seller"] for x in observations]
    if max(ratios) - min(ratios) > MAX_RATIO_SPREAD:
        return preview, "UNSTABLE_DISCOUNT"
    # Additional 0.25% seller-price uncertainty beyond the observed worst case.
    worst_ratio = min(ratios) * 0.9975
    worst_gap = max(x["seller"] - x["buyer"] for x in observations)
    conservative = max(preview, math.ceil(target / worst_ratio),
                       math.ceil((target + worst_gap) / 0.9975))
    floor = economic_floor(platform, sku, now, config)
    if floor is None:
        return preview, "NO_APPROVED_ECONOMIC_FLOOR"
    candidate = max(conservative, math.ceil(floor))
    if candidate >= seller:
        return None, "NO_SAFE_STEP"
    return candidate, "READY"


def check_after(plan, actual):
    """Classify post-write outcome. Never overwrite an unexpected third price."""
    if not actual:
        return "UNVERIFIED"
    seller, buyer = positive(actual.get("seller")), positive(actual.get("buyer"))
    if seller is None:
        return "UNVERIFIED"
    if abs(seller - plan["seller_before"]) < 0.01:
        return "NOT_APPLIED"
    if abs(seller - plan["seller_after"]) >= 0.01:
        return "CONFLICT"
    if buyer is None or buyer < premium_band(plan["rrp"])[0]:
        return "ROLLBACK"
    return "VERIFIED"

def build_plans(platform, rows, history, now, excluded=()):
    """Rows are already filtered to unique, verified, ordinary premium equipment."""
    planned = []
    for row in rows:
        sku = row["sku"]
        if sku in excluded:
            continue
        seller, buyer, rrp = row["seller"], row["buyer"], row["rrp"]
        candidate, reason = plan_decrease(platform=platform, sku=sku, seller=seller,
            buyer=buyer, rrp=rrp, samples=history.get(sku, []), now=now)
        if candidate is not None:
            planned.append({"sku": sku, "offer_id": sku, "seller_before": seller,
                            "seller_after": candidate, "seller_price_before": seller,
                            "seller_price_after": candidate, "customer_price_before": buyer,
                            "buyer_before": buyer, "rrp": rrp, "green_floor": premium_band(rrp)[0],
                            "min_price": candidate, "reason": reason})
    planned.sort(key=lambda x: x["buyer_before"] / x["rrp"], reverse=True)
    ready = [x for x in planned if x["reason"] == "READY"]
    for row in ready[MAX_DOWNS_PER_CYCLE:]:
        row["reason"] = "BATCH_LIMIT"
    return planned


def execute_decreases(plans, write, refresh, save):
    """Write at most five guarded decreases, verify, then restore unsafe changes.

    refresh() must return current independently verified seller/buyer prices.
    The original price is retained in the journal before any write.
    If no fresh quote is available, attempt one bounded rollback, then verify.
    An unexpected third seller price is a conflict, not permission to overwrite.
    """
    ready = [x for x in plans if x["reason"] == "READY"]
    if not ready:
        return True
    save(plans)
    try:
        write(ready)
    except Exception as exc:
        print("Decrease API error:", type(exc).__name__)
    try:
        actual = refresh()
    except Exception as exc:
        print("Decrease verification error:", type(exc).__name__)
        actual = {}
    undo = []
    for row in ready:
        outcome = check_after(row, actual.get(row["sku"]))
        row["outcome"] = outcome
        if outcome in ("ROLLBACK", "UNVERIFIED", "NOT_APPLIED"):
            reverse = dict(row)
            reverse.update(seller_after=row["seller_before"],
                           seller_price_after=row["seller_before"],
                           min_price=row["seller_before"])
            undo.append(reverse)
    save(plans)
    if undo:
        try:
            write(undo)
        except Exception as exc:
            print("Rollback API error:", type(exc).__name__)
        try:
            restored = refresh()
        except Exception as exc:
            print("Rollback verification error:", type(exc).__name__)
            restored = {}
        for row in ready:
            if row["outcome"] not in ("ROLLBACK", "UNVERIFIED", "NOT_APPLIED"):
                continue
            quote = restored.get(row["sku"]) or {}
            seller = positive(quote.get("seller"))
            buyer = positive(quote.get("buyer"))
            if seller is not None and abs(seller - row["seller_before"]) < 0.01:
                row["outcome"] = "ROLLED_BACK" if buyer and buyer >= row["rrp"] else "ROLLED_BACK_RRP_UNSAFE"
            else:
                row["outcome"] = "ROLLBACK_UNCONFIRMED"
    save(plans)
    return all(x.get("outcome") in ("VERIFIED", "ROLLED_BACK") for x in ready)


def report_summary(plans):
    ready = [x for x in plans if x["reason"] == "READY"]
    lines = [f"Дорогая техника: кандидатов на снижение {len(plans)}; допущено {len(ready)}; "
             f"подтверждено {sum(x.get('outcome') == 'VERIFIED' for x in ready)}."]
    reasons = {}
    for row in plans:
        reason = row.get("outcome", row["reason"])
        reasons[reason] = reasons.get(reason, 0) + 1
        if row.get("outcome") in ("ROLLBACK_UNCONFIRMED", "CONFLICT", "ROLLED_BACK_RRP_UNSAFE"):
            lines.append(f"ВНИМАНИЕ: {row['sku']} — {reason}; требуется проверка цены.")
    if reasons:
        lines.append("Результат: " + ", ".join(f"{key}: {value}" for key, value in sorted(reasons.items())))
    return lines
