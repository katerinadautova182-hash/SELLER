"""Read-only realized unit counts for Oct/Nov 2026 across Ozon, WB, and Yandex Market.
Only unit counts are written to artifacts; raw API payloads and monetary fields are not saved.
"""
import calendar
import csv
import io
import json
import os
import pathlib
import sys
import time
import zipfile

import requests

OUT = pathlib.Path("artifacts/realized_units_oct_nov_2026")
OUT.mkdir(parents=True, exist_ok=True)
MONTHS = [(2026, 10), (2026, 11)]
SESSION = requests.Session()
STATUS = {}
TOTALS = {}


def call(method, url, **kwargs):
    for attempt in range(5):
        response = SESSION.request(method, url, timeout=120, **kwargs)
        if response.status_code in (429, 500, 502, 503, 504):
            time.sleep(min(60, 3 * (2 ** attempt)))
            continue
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:350]}")
        return response
    raise RuntimeError("API retries exhausted")


def set_total(month, platform, sold, returned, rows):
    TOTALS[(month, platform)] = (int(sold), int(returned), int(rows))


def ozon(year, month):
    headers = {
        "Client-Id": os.environ["OZON_CLIENT_ID"],
        "Api-Key": os.environ["OZON_API_KEY"],
    }
    obj = call(
        "POST",
        "https://api-seller.ozon.ru/v2/finance/realization",
        headers=headers,
        json={"year": year, "month": month},
    ).json()
    rows = (obj.get("result") or {}).get("rows") or []
    sold = sum(int(((row.get("delivery_commission") or {}).get("quantity")) or 0) for row in rows)
    returned = sum(int(((row.get("return_commission") or {}).get("quantity")) or 0) for row in rows)
    set_total(f"{year}-{month:02d}", "Ozon", sold, returned, len(rows))


def wildberries(year, month):
    token = os.getenv("WB_FINANCE_API_KEY") or os.getenv("WB_API_KEY")
    if not token:
        raise RuntimeError("No WB finance token configured")
    last_day = calendar.monthrange(year, month)[1]
    payload = {
        "dateFrom": f"{year}-{month:02d}-01",
        "dateTo": f"{year}-{month:02d}-{last_day:02d}",
        "period": "weekly",
        "limit": 100000,
        "rrdId": 0,
    }
    rows = []
    for _ in range(12):
        response = call(
            "POST",
            "https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed",
            headers={"Authorization": token},
            json=payload,
        )
        if response.status_code == 204:
            break
        chunk = response.json()
        if not isinstance(chunk, list):
            raise RuntimeError("Unexpected WB report payload")
        if not chunk:
            break
        rows.extend(chunk)
        if len(chunk) < payload["limit"]:
            break
        payload["rrdId"] = int(chunk[-1]["rrdId"])
        time.sleep(62)
    sold = sum(int(row.get("quantity") or 1) for row in rows if row.get("sellerOperName") == "Продажа")
    returned = sum(int(row.get("quantity") or 1) for row in rows if row.get("sellerOperName") == "Возврат")
    set_total(f"{year}-{month:02d}", "Wildberries", sold, returned, len(rows))


def yandex(year, month):
    headers = {"Api-Key": os.environ["YANDEX_MARKET_API_KEY"]}
    campaigns_obj = call(
        "GET", "https://api.partner.market.yandex.ru/v2/campaigns", headers=headers
    ).json()
    campaigns = campaigns_obj.get("campaigns") or (campaigns_obj.get("result") or {}).get("campaigns") or []
    if not campaigns:
        raise RuntimeError("No Yandex Market campaigns returned")
    sold = returned = rows_count = 0
    campaign_errors = []
    last_generation_time = None
    for campaign in campaigns:
        campaign_id = campaign.get("id")
        if not campaign_id:
            continue
        if last_generation_time is not None:
            wait_seconds = max(0, 125 - (time.monotonic() - last_generation_time))
            if wait_seconds:
                time.sleep(wait_seconds)
        generated = call(
            "POST",
            "https://api.partner.market.yandex.ru/v2/reports/goods-realization/generate",
            headers=headers,
            params={"format": "JSON"},
            json={"campaignId": campaign_id, "year": year, "month": month},
        ).json()
        last_generation_time = time.monotonic()
        report_id = (generated.get("result") or {}).get("reportId") or generated.get("reportId")
        if not report_id:
            campaign_errors.append(f"campaign {campaign_id}: reportId missing")
            continue
        report_info = None
        for _ in range(20):
            report_info = call(
                "GET",
                f"https://api.partner.market.yandex.ru/v2/reports/info/{report_id}",
                headers=headers,
            ).json()
            result = report_info.get("result") or {}
            if result.get("status") == "DONE":
                break
            if result.get("status") in ("FAILED", "CANCELLED"):
                break
            time.sleep(12)
        result = (report_info or {}).get("result") or {}
        if result.get("status") != "DONE":
            campaign_errors.append(f"campaign {campaign_id}: report status {result.get('status') or 'unknown'}")
            continue
        link = result.get("file") or result.get("url")
        if not link:
            campaign_errors.append(f"campaign {campaign_id}: report file missing")
            continue
        archive = call("GET", link).content
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            delivered = json.loads(bundle.read("delivered.json"))
            returned_rows = json.loads(bundle.read("returned.json"))
        for item in delivered.get("rows") or []:
            sold += int(item.get("deliveredCount") or 0)
            rows_count += 1
        for item in returned_rows.get("rows") or []:
            returned += int(item.get("returnedCount") or 0)
            rows_count += 1
    if campaign_errors:
        raise RuntimeError("; ".join(campaign_errors))
    set_total(f"{year}-{month:02d}", "Yandex Market", sold, returned, rows_count)


for year, month in MONTHS:
    label = f"{year}-{month:02d}"
    for platform, function in (
        ("Ozon", ozon),
        ("Wildberries", wildberries),
        ("Yandex Market", yandex),
    ):
        try:
            function(year, month)
            STATUS[f"{label} / {platform}"] = {"ok": True}
        except Exception as exc:
            STATUS[f"{label} / {platform}"] = {"ok": False, "error": str(exc)}

with (OUT / "summary.csv").open("w", newline="", encoding="utf-8-sig") as file:
    writer = csv.writer(file, delimiter=";")
    writer.writerow(["Площадка", "Октябрь: реализовано, шт.", "Октябрь: возвраты, шт.", "Ноябрь: реализовано, шт.", "Ноябрь: возвраты, шт.", "Изменение реализовано, шт.", "Изменение, %"])
    platforms = ("Ozon", "Wildberries", "Yandex Market")
    for platform in platforms:
        oct_data = TOTALS.get(("2026-10", platform))
        nov_data = TOTALS.get(("2026-11", platform))
        oct_sold, oct_returned = oct_data[:2] if oct_data else ("", "")
        nov_sold, nov_returned = nov_data[:2] if nov_data else ("", "")
        diff = nov_sold - oct_sold if isinstance(oct_sold, int) and isinstance(nov_sold, int) else ""
        percent = round(diff / oct_sold * 100, 1) if isinstance(diff, int) and oct_sold else ""
        writer.writerow([platform, oct_sold, oct_returned, nov_sold, nov_returned, diff, percent])
    def grand(month, index):
        values = [TOTALS.get((month, platform)) for platform in platforms]
        if all(values):
            return sum(value[index] for value in values)
        return ""
    o_sold, n_sold = grand("2026-10", 0), grand("2026-11", 0)
    diff = n_sold - o_sold if isinstance(o_sold, int) and isinstance(n_sold, int) else ""
    percent = round(diff / o_sold * 100, 1) if isinstance(diff, int) and o_sold else ""
    writer.writerow(["ИТОГО", o_sold, grand("2026-10", 1), n_sold, grand("2026-11", 1), diff, percent])

(OUT / "status.json").write_text(json.dumps(STATUS, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(STATUS, ensure_ascii=False, indent=2))
if not all(entry.get("ok") for entry in STATUS.values()):
    sys.exit(1)
