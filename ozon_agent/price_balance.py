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
from datetime import datetime, timezone

PREMIUM_RRP = 20000
MAX_STEP = 0.01
MIN_SAMPLES = 4
MAX_AGE = 48 * 3600
MIN_SPACING = 3 * 3600
MAX_RATIO_SPREAD = 0.005
MAX_DAILY_DOWNS = 5


def positive(value):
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
