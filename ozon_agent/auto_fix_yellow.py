"""Automatically correct YELLOW-zone and RED-zone Ozon seller prices.

Safety rules:
- only ordinary, in-stock products classified using verified customer_price;
- use current seller price from the live snapshot ("price.price" from /v5/product/info/prices);
- raise by exactly 3% per run, rounded up to whole RUB;
- all RED gaps use the observed buyer/seller ratio to target RRP, capped at +20% per cycle;
- when a price is sent to Ozon, min_price is set to exactly the same value as price;
- after update the workflow rebuilds the live snapshot and rechecks customer_price.
"""
from __future__ import annotations

import argparse
import json
import os
from math import ceil
from pathlib import Path

from .price_alert import load_rrp_map, collect_violations
from .small_red_policy import plan_all_red_updates
from .pricing_policy import is_main_equipment
from .price_balance import PREMIUM_RRP, premium_raise, premium_target

RAISE_FACTOR = 1.03


def plan_yellow_updates(snapshot: dict, rrp_map: dict[str, float]) -> list[dict]:
    _, yellow, _ = collect_violations(snapshot, rrp_map)
    by_offer = {
        str(item.get("offer_id") or "").strip(): item
        for item in snapshot.get("items", [])
    }
    planned: list[dict] = []
    for violation in yellow:
        offer_id = violation["offer_id"]
        item = by_offer.get(offer_id) or {}
        current = float(item.get("current_price") or 0)
        if current <= 0:
            continue
        rrp = float(violation['rrp'])
        if rrp >= PREMIUM_RRP and is_main_equipment(offer_id, item.get('name')):
            candidate = premium_raise(current, float(violation['customer_price']), premium_target(rrp))
            if candidate is None:
                continue
            new_price = float(candidate)
        else:
            new_price = float(ceil(current * RAISE_FACTOR))
        planned.append({
            "offer_id": offer_id,
            "seller_price_before": current,
            "seller_price_after": new_price,
            "customer_price_before": float(violation["customer_price"]),
            "rrp": float(violation["rrp"]),
            "green_floor": float(violation["floor"]),
            "min_price": new_price,
        })
    return planned


def apply_updates(client, planned: list[dict]) -> list[dict]:
    # Price writes are paused by default, even for manual script invocations.
    if os.getenv("OZON_PRICE_WRITES_ENABLED", "").strip().upper() != "YES":
        raise RuntimeError("Ozon price writes are paused (OZON_PRICE_WRITES_ENABLED is not YES)")
    results: list[dict] = []
    for row in planned:
        seller_price = int(row["seller_price_after"])
        payload = {
            "prices": [{
                "offer_id": row["offer_id"],
                "price": str(seller_price),
                "min_price": str(seller_price),
                "old_price": "0",
            }]
        }
        try:
            data = client.post("/v1/product/import/prices", payload)
            result = (data.get("result") or [{}])[0]
            updated = bool(result.get("updated"))
            errors = result.get("errors") or []
            results.append({
                **row,
                "min_price": float(seller_price),
                "api_updated": updated,
                "api_errors": errors,
            })
        except Exception as exc:
            results.append({
                **row,
                "min_price": float(seller_price),
                "api_updated": False,
                "api_errors": [str(exc)[:500]],
            })
    return results


def plan_zone_updates(snapshot, rrp_map, zone="all"):
    """Red-only mode never plans changes for currently yellow offers."""
    if zone not in ("all", "red"):
        raise ValueError(f"Unknown correction zone: {zone}")
    red = plan_all_red_updates(snapshot, rrp_map)
    yellow = plan_yellow_updates(snapshot, rrp_map) if zone == "all" else []
    return yellow, red


def plan_ghost3_once(snapshot, rrp_map):
    """Owner-approved one-time +1000 RUB from confirmed 104000 seller price.
    An already applied or changed price is never increased a second time.
    """
    rows = [x for x in snapshot.get("items", []) if x.get("offer_id") == "GH2024-3"]
    if len(rows) != 1:
        raise RuntimeError("GH2024-3 not uniquely identified")
    item = rows[0]
    if item.get("eligibility") != "ELIGIBLE" or not item.get("customer_price_verified"):
        raise RuntimeError("GH2024-3 not eligible or buyer price unverified")
    seller = float(item.get("current_price") or 0)
    if seller == 105000:
        return []
    if seller != 104000:
        raise RuntimeError("GH2024-3 seller price changed; refusing stale one-time increase")
    from .catalog import normalize_sku
    rrp = float(rrp_map[normalize_sku("GH2024-3")])
    return [{"offer_id": "GH2024-3", "seller_price_before": seller,
             "seller_price_after": 105000.0, "customer_price_before": float(item["customer_price"]),
             "rrp": rrp, "green_floor": float(ceil(rrp * 1.01)), "min_price": 105000.0}]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default="artifacts/ozon_catalog.json")
    ap.add_argument("--output", default="artifacts/auto_fix_yellow.json")
    ap.add_argument("--zone", choices=("all", "red", "ghost3"), default="all")
    args = ap.parse_args()

    event_name = os.getenv("GITHUB_EVENT_NAME", "").strip()
    approved_push = (event_name == "push"
                     and os.getenv("OZON_APPROVED_PUSH_RUN") == "YES"
                     and os.getenv("GITHUB_RUN_ATTEMPT") == "1")
    if event_name not in ("schedule", "workflow_dispatch") and not approved_push:
        print(f"Event {event_name or 'unknown'} is not allowed to change prices; skipped.")
        return 0

    if os.getenv("AUTO_FIX_YELLOW_ENABLED", "").strip().upper() != "YES":
        print("AUTO_FIX_YELLOW_ENABLED is not YES; no prices changed.")
        return 0

    rrp_map = load_rrp_map()
    if not rrp_map:
        raise RuntimeError("RRP_MAP_B64 is not configured")

    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    if args.zone == "ghost3":
        yellow_planned, red_planned = [], []
        planned = plan_ghost3_once(snapshot, rrp_map)
    else:
        yellow_planned, red_planned = plan_zone_updates(snapshot, rrp_map, args.zone)
        planned = yellow_planned + red_planned
    print(
        f"Auto price updates planned: zone={args.zone}, total={len(planned)}, "
        f"yellow={len(yellow_planned)}, red={len(red_planned)}, "
        f"red_capped={sum(row.get('red_step_capped', False) for row in red_planned)}"
    )

    if not planned:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text("[]", encoding="utf-8")
        return 0

    from ozon_export.client import OzonClient
    client = OzonClient()
    results = apply_updates(client, planned)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    ok = [x for x in results if x["api_updated"]]
    failed = [x for x in results if not x["api_updated"]]
    print(f"Auto prices updated: {len(ok)}; failed: {len(failed)}")
    for x in ok:
        print(
            f"UPDATED {x['offer_id']}: seller {x['seller_price_before']:.0f} -> "
            f"{x['seller_price_after']:.0f}; min price {x['min_price']:.0f}; "
            f"customer before {x['customer_price_before']:.0f}; "
            f"green floor {x['green_floor']:.0f}"
        )
    for x in failed:
        print(f"FAILED {x['offer_id']}: {x['api_errors'][:2]}")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
