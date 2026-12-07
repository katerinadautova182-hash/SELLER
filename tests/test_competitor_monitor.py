from pathlib import Path
from competitor_monitor.reference_rrp import validate_rrp_reference, REFERENCE_SKUS
from bs4 import BeautifulSoup
from competitor_monitor.monitor import (
    clean_code, load_rrp, match_sku, current_prices, candidate, extract, format_report
)

RRP = {
    clean_code("2020C"): {"sku":"2020C","rrp":14070},
    clean_code("2020C-B"): {"sku":"2020C-B","rrp":18760},
    clean_code("2020C-B-W"): {"sku":"2020C-B-W","rrp":18760},
    clean_code("2020T"): {"sku":"2020T","rrp":10230},
    clean_code("2025CB"): {"sku":"2025CB","rrp":21344},
    clean_code("3000CW-T"): {"sku":"3000CW-T","rrp":17370},
    clean_code("GH2024-1"): {"sku":"GH2024-1","rrp":28530},
}

def test_jrl_rrp_csv_is_complete_and_verified():
    assert Path("competitor_monitor/rrp_jrl.csv").exists()
    prices = load_rrp()
    assert len(prices) == 261 == len(REFERENCE_SKUS)
    assert prices["2025CB"]["rrp"] == 21344
    assert prices["2025CY"]["rrp"] == 21344
    assert prices["2025TB"]["rrp"] == 15427
    assert prices["2025TH"]["rrp"] == 15427
    assert prices["GH20241"]["rrp"] == 28530
    assert prices["SH2301"]["rrp"] == 9569
    assert prices["SH2301W"]["rrp"] == 9043
    assert prices["BF05"]["rrp"] == 4850
    assert prices["3000CGF"]["rrp"] == 39990
    assert prices["2020CB"]["rrp"] == 18760
    validate_rrp_reference(prices)

def test_match_full_codes_and_cyrillic_letters():
    assert match_sku("JRL Fresh Fade 2020C",RRP)["sku"]=="2020C"
    assert match_sku("JRL Fresh Fade 2020C-B",RRP)["sku"]=="2020C-B"
    assert match_sku("JRL Fresh Fade 2020C-B-W",RRP)["sku"]=="2020C-B-W"
    assert match_sku("JRL FF2020C-B",RRP)["sku"]=="2020C-B"
    assert match_sku("JRL FreshFade FF2020С-В-W",RRP)["sku"]=="2020C-B-W"

def test_color_aliases():
    assert match_sku("JRL Diamante 2025C Black",RRP)["sku"]=="2025CB"
    assert match_sku("JRL 3000C White",RRP)["sku"]=="3000CW-T"

def test_bundle_not_single_machine():
    assert match_sku("JRL FreshFade 2020C + зарядная база",RRP) is None
    assert match_sku("JRL 2020C X1",RRP) is None
    assert match_sku("JRL Onyx Ghost Collection GH2024-1",RRP)["sku"]=="GH2024-1"

def test_exclude_struck_out_prices():
    soup=BeautifulSoup('<div><h3>JRL 2020C-B</h3><span>15 990 ₽</span><s>18 760 ₽</s><span class="price-old">20 000 ₽</span></div>',"html.parser")
    assert current_prices(soup.div)==[15990.0]

def test_thousands_with_dot_and_decimal_rubles():
    soup=BeautifulSoup("<div>8.990₽ <span>13990.00р.</span></div>","html.parser")
    assert current_prices(soup.div)==[8990.0,13990.0]

def test_no_stock_not_flagged():
    soup=BeautifulSoup("<div><h3>JRL FreshFade 2020C</h3><span>11 990 ₽</span>Нет в наличии</div>","html.parser")
    assert candidate(soup.div,"https://barberkit.ru/mashinki/",RRP,"card")["status"]=="OUT_OF_STOCK"

def test_discount_and_link():
    soup=BeautifulSoup('<div class="product-item"><a href="/item">JRL FreshFade 2020C-B</a><span>15 990 ₽</span><del>18 760 ₽</del></div>',"html.parser")
    found,urls=extract(soup,"https://barberkit.ru/mashinki/",RRP)
    assert any(r["status"]=="MATCHED" and r["price"]==15990 for r in found)
    assert "https://barberkit.ru/item" in urls

def test_variant_ambiguous():
    soup=BeautifulSoup('<div class="product-item"><h3>JRL Diamante 2025CB Black</h3><span>18 990 ₽</span><span>19 990 ₽</span></div>',"html.parser")
    assert candidate(soup.div,"https://jrl-pro.ru/",RRP,"card")["status"]=="MULTIPLE_PRICES"

def test_blocked_site_no_false_all_clear():
    x={"site":"Example","url":"https://example.ru/","items":[],"violations":[],
       "unresolved":[],"pages_ok":0,"pages_attempted":2,"errors":["403"]}
    assert "не подтверждён" in format_report(x)


def test_accessory_code_reference_cannot_become_main_equipment():
    assert match_sku("Зарядная подставка JRL для машинок 2020C и триммера 2020T", RRP) is None
    assert match_sku("Ножевой блок Fade Blade JRL 2020C", RRP) is None
    assert match_sku("Набор двойных магнитных насадок для машинок JRL 2020C", RRP) is None
    assert match_sku("Набор магнитных насадок для машинок 2020C/2020T", RRP) is None
    assert match_sku("Ножевой блок для триммера JRL 2025T", RRP) is None


def test_accessory_detail_cannot_attribute_other_card_price_to_clipper():
    soup = BeautifulSoup(
        '<h1>Зарядная подставка JRL для машинок 2020C, 2020T</h1>'
        '<div class="product-card"><a href="/clipper">JRL FF2020C</a><span>2 200 ₽</span></div>',
        "html.parser",
    )
    found, _ = extract(soup, "https://jrlrus.ru/aksessuari/zaryadnaya-podstavka", RRP)
    assert not any(row["sku"] == "2020C" and row["status"] == "MATCHED" for row in found)


def test_main_clippers_remain_matchable():
    assert match_sku("Машинка JRL Fresh Fade 2020C", RRP)["sku"] == "2020C"
    assert match_sku("Машинка для стрижки JRL FF2020C-B", RRP)["sku"] == "2020C-B"


def test_accessory_detail_slug_cannot_impersonate_clipper():
    from competitor_monitor.monitor import url_compatible
    assert not url_compatible(
        "https://jrl-pro.ru/product/nabor-dvojnyh-magnitnyh-nasadok-dlya-mashinok-jrl.html",
        "2020C",
    )
    assert not url_compatible(
        "https://jrlrus.ru/aksessuari/prochie-aksessuari/zaryadnaya-podstavka-jrl-2020c",
        "2020C",
    )
    assert url_compatible("https://jrl-pro.ru/product/onyx-2020c-b.html", "2020C-B")
    assert url_compatible(
        "https://jrl-pro.ru/product/nozhevoj-blok-dlya-trimmera-jrl-2025t-jrl-sf11.html",
        "SF11",
    )


def test_accessory_page_no_false_device_even_without_h1():
    soup = BeautifulSoup(
        '<div class="product-card"><a href="/product/nabor-dvojnyh-magnitnyh-nasadok-dlya-mashinok-jrl.html">'
        'JRL FF2020C</a><span>2 090 ₽</span></div>', "html.parser")
    rows, _ = extract(soup, "https://jrl-pro.ru/", RRP)
    assert not any(r["sku"] == "2020C" and r["status"] == "MATCHED" for r in rows)

def test_report_starts_with_site_and_legal_entity():
    data = {"site": "BarberKit", "url": "https://barberkit.ru/",
            "legal_entity": "ИП Хайбуллин Альберт Артурович",
            "verified": True, "items": [], "violations": [],
            "unresolved": [{"sku": "", "status": "UNMATCHED_SKU"}],
            "pages_ok": 1, "pages_attempted": 1, "errors": []}
    body = format_report(data)
    assert body.splitlines()[0] == "barberkit.ru — ИП Хайбуллин Альберт Артурович"
    assert "ТЕСТОВАЯ ПРОВЕРКА" not in body
    assert "Без надёжного сопоставления" not in body

def test_site_count_and_legal_data_saved():
    import json
    sites = json.loads(Path("competitor_monitor/sites.json").read_text(encoding="utf-8"))["sites"]
    assert len(sites) == 8
    assert len({site["url"] for site in sites}) == 8
    assert all(site.get("legal_entity") and site.get("inn") for site in sites)


def test_forwardable_report_lists_product_price_and_rrp():
    row = {"sku": "2020C-B", "name": "Машинка JRL ONYX 2020C-B",
           "price": 17990, "rrp": 18760,
           "url": "https://barberkit.ru/onyx", "price_conflict": False}
    ok = {"sku": "2020C", "name": "Машинка JRL Fresh Fade 2020C",
          "price": 15000, "rrp": 14070,
          "url": "https://barberkit.ru/fade", "price_conflict": False}
    report = {"site": "BarberKit", "url": "https://barberkit.ru/",
              "legal_entity": "ИП Хайбуллин Альберт Артурович",
              "verified": True, "items": [row, ok], "violations": [row],
              "pages_ok": 12, "pages_attempted": 12,
              "errors": [], "unresolved": [{"status": "UNMATCHED_SKU"}]}
    msg = format_report(report)
    assert msg.startswith("barberkit.ru — ИП Хайбуллин Альберт Артурович")
    assert "Машинка JRL ONYX 2020C-B" in msg
    assert "Цена на сайте: 17 990 ₽" in msg
    assert "РРЦ: 18 760 ₽" in msg
    assert "Ниже РРЦ на 770 ₽" in msg
    assert "https://barberkit.ru/onyx" in msg
    assert "Машинка JRL Fresh Fade" not in msg
    assert "БЕЗ НАДЁЖНОГО" not in msg.upper()
    assert "БЕЗ НАДЕЖНОГО" not in msg.upper()
    assert "ТЕСТОВ" not in msg.upper()
    assert "GitHub Actions" not in msg

    full = format_report(report, max_chars=None, only_violations=False)
    assert "Машинка JRL Fresh Fade" in full


def test_forwardable_telegram_report_never_cuts_mid_product():
    row = {"sku": "2020C-B", "name": "Машинка JRL ONYX 2020C-B",
           "price": 17990, "rrp": 18760,
           "url": "https://example.ru/onyx", "price_conflict": False}
    items = [{**row, "sku": f"SKU{i}"} for i in range(300)]
    report = {"site": "Shop", "url": "https://example.ru/",
              "legal_entity": "ООО «Магазин»", "verified": True,
              "items": items, "violations": items, "unresolved": [],
              "pages_ok": 3, "pages_attempted": 3, "errors": []}
    msg = format_report(report)
    assert len(msg) <= 3850
    assert "Остальные позиции:" in msg
    assert msg.count("Цена на сайте:") == msg.count("\nРРЦ: ")


def test_only_main_equipment_skus_are_monitored():
    from competitor_monitor.monitor import is_equipment_code, match_sku
    assert is_equipment_code("FP2401-W")
    assert is_equipment_code("2020T-B")
    assert is_equipment_code("JPA066-32MM")
    for sku in ("BF 03", "SF11", "BR1-32MM", "J302-RED", "jRL-C2"):
        assert not is_equipment_code(sku)
    actual = load_rrp()
    assert match_sku("Ножевой блок JRL BF 03 для машинки 2020C", actual) is None
    assert match_sku("Лезвие Fade Precision FF2020C", actual) is None
    assert match_sku("ПОДОЙДЕТ ДЛЯ МОДЕЛЕЙ: JRL FF 2020C", actual) is None
    assert match_sku("Шейвер JRL SH2301", actual)["sku"] == "SH2301"
    assert match_sku("Шейвер JRL SH2301-W", actual)["sku"] == "SH2301-W"
    assert match_sku("Машинка JRL FreshFade 2020C", actual)["sku"] == "2020C"
    assert match_sku("Фен JRL Vortice белый", actual)["sku"] == "CY2025LW"
    assert match_sku("Фен JRL Vortice желтый", actual) is None


def test_barberkit_forte_pro_with_bundled_brushes_maps_to_approved_rrp():
    from competitor_monitor.monitor import candidate
    rrps = load_rrp()
    samples = [
        ("jRL FORTE PRO Professional + термобрашинг + расческа", "FP2401B"),
        ("jRL FORTE PRO Professional белый + термобрашинг + расческа", "FP2401-W"),
        ("jRL FORTE PRO Professional синий + 2 термобрашинга", "FP2401HD"),
    ]
    for name, sku in samples:
        node = BeautifulSoup(
            f'<div class="product-card"><h3>{name}</h3><span>14 990 ₽</span></div>',
            "html.parser",
        ).div
        row = candidate(node, "https://barberkit.ru/hair_dryers/", rrps, "card")
        assert row is not None
        assert row["status"] == "MATCHED"
        assert row["sku"] == sku
        assert row["price"] == 14990
        assert row["rrp"] == 19800


def test_barberkit_category_cards_do_not_require_accessory_only_urls():
    from competitor_monitor.monitor import extract
    actual = load_rrp()
    html = """
    <section>
      <article class="product-card"><h3>jRL FORTE PRO Professional белый + термобрашинг + расческа</h3>
        <a href="/jrl_forte_white/">ПОДРОБНЕЕ</a><span>14 990 ₽</span></article>
      <article class="product-card"><h3>Лезвие Fade Precision FF2020C</h3>
        <a href="/fade_2020c">ПОДРОБНЕЕ</a><span>3 470 ₽</span></article>
      <article class="product-card"><h3>JRL Vortice черный</h3>
        <a href="/vortice_black">ПОДРОБНЕЕ</a><span>12 990 ₽</span><del>13 400 ₽</del></article>
    </section>
    """
    rows, urls = extract(BeautifulSoup(html, "html.parser"), "https://barberkit.ru/hair_dryers/", actual)
    matched = {(r["sku"], r["price"]) for r in rows if r["status"] == "MATCHED"}
    assert ("FP2401-W", 14990.0) in matched
    assert ("CY2025LB", 12990.0) in matched
    assert not any(r["sku"] == "2020C" for r in rows)
    assert "https://barberkit.ru/jrl_forte_white" in urls
    assert "https://barberkit.ru/fade_2020c" not in urls


def test_report_not_marked_incomplete_due_to_included_accessories():
    report = {"site": "BarberKit", "url": "https://barberkit.ru/",
              "legal_entity": "ИП Хайбуллин Альберт Артурович", "items": [],
              "errors": ["Some blocked request"]}
    text = format_report(report)
    assert "НЕ завершена" not in text
    assert "не подтверждён" in text


def test_sku_label_is_not_a_product_offer():
    from competitor_monitor.monitor import candidate
    data = load_rrp()
    assert candidate(
        BeautifulSoup("<div><span>АРТИКУЛ: FF2020T</span><span>990 ₽</span></div>", "html.parser").div,
        "https://barberkit.ru/2020t", data, "detail"
    ) is None

def test_shavers_are_included_but_replacement_parts_are_not():
    from competitor_monitor.monitor import (
        candidate, extract, is_equipment_code, is_equipment_title, match_sku
    )
    actual = load_rrp()
    assert is_equipment_code("SH2301")
    assert is_equipment_code("SH2301-W")
    assert is_equipment_title("Профессиональный шейвер JRL Onyx SH2301")
    assert is_equipment_title("Электробритва JRL Shaver Onyx SH2301-W")
    assert match_sku("JRL ONYX Shaver SH2301W", actual)["sku"] == "SH2301-W"
    for title in (
        "Сменная сетка для шейвера JRL SH2301",
        "Ножевой блок для шейвера JRL SH2301",
        "Бритвенная головка JRL SH2301-W",
        "Кассета для шейвера JRL SH2301",
    ):
        assert match_sku(title, actual) is None
    cases = [
        ("Шейвер JRL ONYX SH2301", "SH2301"),
        ("Шейвер JRL ONYX SH2301-W", "SH2301-W"),
    ]
    for title, sku in cases:
        node = BeautifulSoup(
            f'<div class="product-card"><a href="/shaver/{sku}">{title}</a>'
            '<span>8 290 ₽</span></div>', "html.parser"
        ).div
        result = candidate(node, "https://jrlstore.ru/trimery", actual, "card")
        assert result["sku"] == sku
        assert result["rrp"] == (9569 if sku == "SH2301" else 9043)
        assert result["price"] == 8290
        assert result["status"] == "MATCHED"
    listing = BeautifulSoup(
        '<div class="product-card"><a href="/shaver/sh2301">Шейвер JRL SH2301</a>'
        '<span>8 290 ₽</span></div>'
        '<div class="product-card"><a href="/shaver/grid">Сменная сетка для шейвера JRL SH2301</a>'
        '<span>1 490 ₽</span></div>', "html.parser"
    )
    rows, urls = extract(listing, "https://jrlstore.ru/trimery", actual)
    assert any(r.get("sku") == "SH2301" and r.get("status") == "MATCHED" for r in rows)
    assert not any(r.get("name", "").startswith("Сменная сетка") for r in rows)
    assert "https://jrlstore.ru/shaver/sh2301" in urls
    assert "https://jrlstore.ru/shaver/grid" not in urls


def test_shaver_categories_are_scanned_with_other_tools():
    import json
    sites = json.loads(Path("competitor_monitor/sites.json").read_text(encoding="utf-8"))["sites"]
    by_domain = {s["url"].replace("https://", "").strip("/"): s for s in sites}
    assert "/shaver/" in by_domain["barberkit.ru"]["categories"]
    assert "/shejveri/" in by_domain["jrlrus.ru"]["categories"]
    assert "/britvy-sheyvery/jrl/" in by_domain["mwrussia.ru"]["categories"]
    # At JRL Store the shavers are already in the "Триммеры" section.
    assert "/trimery" in by_domain["jrlstore.ru"]["categories"]


def test_jrl_pro_onyx_trimmer_blade_is_not_reported_as_trimmer():
    from competitor_monitor.monitor import url_compatible, extract, load_rrp
    blade_url = "https://jrl-pro.ru/product/nozh-dlya-trimmera-jrl-onyx.html"
    assert not url_compatible(blade_url, "2020T")
    assert not url_compatible(blade_url, "2020T-B")
    html = BeautifulSoup(
        '<h1>JRL ONYX EZ-GAP 2020T</h1>'
        '<div class="product-card">'
        '<a href="/product/nozh-dlya-trimmera-jrl-onyx.html">'
        'JRL ONYX EZ-GAP 2020T</a>'
        '<span>2 890 ₽</span></div>', "html.parser"
    )
    rows, _ = extract(html, blade_url, load_rrp())
    assert not any(r.get("status") == "MATCHED" and r.get("sku") == "2020T" for r in rows)
    assert url_compatible("https://jrl-pro.ru/product/trimmer-jrl-freshfade-2020t-b.html", "2020T-B")


def test_di2025_all_colour_kits_share_owner_rrp():
    actual = load_rrp()
    assert actual["DI2025B"]["rrp"] == actual["DI2025Y"]["rrp"] == 35080
    for sku in ("DI2025B", "DI2025Y", "DI2025H", "DI2025B-1"):
        row = match_sku(f"Комплект машинка и триммер JRL Diamante {sku}", actual)
        assert row and row["rrp"] == 35080
    assert match_sku("Ножевой блок для машинки JRL DI2025B", actual) is None
