"""Scheduled Ozon premium-price decrease with independent verification."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from .auto_fix_yellow import apply_updates
from .price_alert import collect_violations, load_rrp_map
from .price_balance import (add_observations, build_plans, execute_decreases,
                            positive, report_summary)
from .pricing_policy import is_main_equipment
from .promo_policy import is_promo_offer, promo_active
from .telegram import send_telegram


def verified_quotes(snapshot):
    items = snapshot.get("items", [])
    counts = Counter(str(x.get("offer_id") or "").strip() for x in items)
    result = {}
    for item in items:
        sku = str(item.get("offer_id") or "").strip()
        seller = positive(item.get("current_price"))
        buyer = positive(item.get("customer_price"))
        if sku and counts[sku] == 1 and seller and buyer and item.get("customer_price_verified") and item.get("eligibility") == "ELIGIBLE":
            result[sku] = {"seller": seller, "buyer": buyer}
    return result


def eligible_rows(snapshot, rrps):
    quotes = verified_quotes(snapshot)
    # Use the same effective-RRP/alias/exception resolution as the main alert.
    _, _, stats = collect_violations(snapshot, rrps)
    above = {x["offer_id"]: x for x in stats["above_target"]}
    rows = []
    for item in snapshot.get("items", []):
        sku = str(item.get("offer_id") or "").strip()
        quote = quotes.get(sku)
        if not quote or not is_main_equipment(sku, item.get("name")):
            continue
        if promo_active() and is_promo_offer(sku):
            continue
        # Do not silently replace a manually configured minimum or change
        # a seller-funded promo. Existing auto-managed minimum equals seller.
        minimum = positive(item.get("ozon_min_price"))
        marketing = positive(item.get("marketing_price"))
        if minimum is None or abs(minimum - quote["seller"]) > 0.01:
            continue
        if marketing is not None and abs(marketing - quote["seller"]) > 0.01:
            continue
        violation = above.get(sku)
        if violation:
            rows.append({"sku": sku, **quote, "rrp": float(violation["rrp"])})
    return rows, quotes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", default="artifacts/ozon_catalog.json")
    parser.add_argument("--increases", default="artifacts/auto_fix_yellow.json")
    parser.add_argument("--output", default="artifacts/ozon-price-balance.json")
    parser.add_argument("--history", default=".state/ozon-price-balance.json")
    args = parser.parse_args()
    if os.getenv("GITHUB_EVENT_NAME") not in ("schedule", "workflow_dispatch"):
        return 0
    snapshot_path, output, history_path = map(Path, (args.snapshot, args.output, args.history))
    snapshot = json.loads(snapshot_path.read_text("utf-8"))
    increases = json.loads(Path(args.increases).read_text("utf-8"))
    excluded = {str(x.get("offer_id") or "") for x in increases}
    try:
        saved = json.loads(history_path.read_text("utf-8"))
        history = saved.get("observations") or {}
        blocked = set(saved.get("blocked") or [])
    except (OSError, ValueError):
        history = {}
        blocked = set()
    now = time.time()
    rows, quotes = eligible_rows(snapshot, load_rrp_map())
    plans = build_plans("ozon", rows, history, now, excluded | blocked)
    # Always collect verified paired quotes, including in-band SKUs; do not
    # learn from same-cycle price mutations or unconfirmed promo/stock rows.
    history = add_observations(history, [(sku, q["seller"], q["buyer"])
        for sku, q in quotes.items() if sku not in excluded], now)
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps({"observations": history, "blocked": sorted(blocked)}, ensure_ascii=False), "utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)

    def save(data):
        output.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")

    save(plans)
    if os.getenv("OZON_PRICE_WRITES_ENABLED") != "YES":
        for row in plans:
            if row["reason"] == "READY":
                row["reason"] = "WRITES_DISABLED"
        save(plans)
    from ozon_export.client import OzonClient

    def write(batch):
        results = apply_updates(OzonClient(), batch)
        if any(not x.get("api_updated") for x in results):
            raise RuntimeError("One or more Ozon writes unconfirmed")

    def refresh():
        time.sleep(120)
        fresh = snapshot_path.with_name("ozon_catalog_balance_refresh.json")
        subprocess.run([sys.executable, "-m", "ozon_agent.live_snapshot",
                        "--output", str(fresh)], check=True)
        data = json.loads(fresh.read_text("utf-8"))
        fresh.replace(snapshot_path)
        return verified_quotes(data)

    ok = execute_decreases(plans, write, refresh, save)
    for row in plans:
        if row.get("outcome") in ("ROLLBACK_UNCONFIRMED", "CONFLICT", "ROLLED_BACK_RRP_UNSAFE"):
            blocked.add(row["sku"])
    history_path.write_text(json.dumps({"observations": history, "blocked": sorted(blocked)}, ensure_ascii=False), "utf-8")
    lines = report_summary(plans)
    if blocked:
        lines.append("Снижение заблокировано до ручной проверки: " + ", ".join(sorted(blocked)))
    print("\n".join(lines))
    if plans or blocked:
        send_telegram("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
