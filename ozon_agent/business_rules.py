"""Business-specific SKU exceptions and manual overrides."""
from __future__ import annotations
import re
from .catalog import normalize_sku

# Confirmed marketplace aliases -> canonical reference SKU.
# Once confirmed, an alias belongs here and must not be rediscovered every run.
SKU_ALIASES = {
    normalize_sku("801з"): "801green",
    normalize_sku("JRL-BR1-32"): "BR1-32MM",
    normalize_sku("JRL-BR1-53"): "BR1-53MM",
    normalize_sku("MS509"): "MS 509",
    normalize_sku("701GREY"): "701C",
    normalize_sku("801GREEN"): "801з",
    normalize_sku("JDJ02-BOX"): "JDJ02",
    normalize_sku("MS9903R+ms101"): "MS9903R-2400",
}

MANUAL_PURCHASE_COSTS = {
    normalize_sku("Ghost2"): 6848.14,
    # Confirmed by the owner; kept separate to prevent legacy alias collisions.
    normalize_sku("304"): 1240.00,
    normalize_sku("J304"): 159.00,
    normalize_sku("203"): 825.00,
}

BOX_MULTIPLIERS = {
    normalize_sku("JDJ02-BOX"): (normalize_sku("JDJ02"), 10),
}

# Marketplace bundle SKU -> component SKUs.
# Bundle purchase cost is the sum of the component purchase costs.
BUNDLE_COMPONENTS = {
    normalize_sku("MS9903R+ms101"): (
        normalize_sku("MS9903R-2400"),
        normalize_sku("MS101"),
    ),
}


def canonical_sku(offer_id: str | None) -> str:
    """Return canonical reference SKU for RRP/purchase lookup."""
    raw = str(offer_id or "").strip()
    if not raw:
        return ""
    return SKU_ALIASES.get(normalize_sku(raw), raw)


def is_clearance_sku(offer_id: str | None) -> bool:
    """Clearance / discounted stock (УЦ) is excluded from RRP correction alerts."""
    if not offer_id:
        return False
    raw = str(offer_id).upper().replace(" ", "")
    return "УЦ" in raw


def manual_purchase_cost(offer_id: str | None) -> float | None:
    return MANUAL_PURCHASE_COSTS.get(normalize_sku(offer_id))


def box_rule(offer_id: str | None):
    return BOX_MULTIPLIERS.get(normalize_sku(offer_id))


def bundle_components(offer_id: str | None):
    return BUNDLE_COMPONENTS.get(normalize_sku(offer_id))


# Confirmed manual RRP values that are not present in the current price list.
MANUAL_RRP_OVERRIDES = {
    # Mark Shmidt retail RRP from the 03 Dec price list, checked 18 Dec.
    normalize_sku("706 GRAY"): 9285.0,
    normalize_sku("706 MAROON"): 9285.0,
    normalize_sku("PET GROOMING KIT"): 18700.0,
    normalize_sku("403"): 4511.0,
    normalize_sku("403 brown"): 4511.0,
    normalize_sku("403black"): 4511.0,
    normalize_sku("404"): 6546.0,
    normalize_sku("801green"): 9824.0,
    normalize_sku("J201 LIGHT GREEN"): 845.0,
    normalize_sku("MS202"): 2088.0,
    normalize_sku("MS509"): 3900.0,
    normalize_sku("PB52"): 174.0,
    normalize_sku("PB71"): 143.0,
    normalize_sku("SF 03"): 1347.0,
    # Changed/new retail values only; no wholesale prices from the source file.
    normalize_sku("Casual"): 2170.0,
    normalize_sku("Universal"): 2842.0,
    normalize_sku("MS 469"): 1918.0,
    normalize_sku("Sharp SH"): 6811.0,
    normalize_sku("GRAND SH"): 6185.0,
    normalize_sku("MS Comb10"): 1904.0,
    normalize_sku("MS6617"): 660.0,
    normalize_sku("GSH10"): 1595.0,
    normalize_sku("MS77"): 2144.0,
    normalize_sku("800"): 4181.0,
    normalize_sku("MS 505 F 23/32"): 1860.0,
    normalize_sku("MS 505 Е 13/25"): 1944.0,
    normalize_sku("MS 515"): 1705.0,
    normalize_sku("MS 705"): 2270.0,
    normalize_sku("402"): 3392.0,
    normalize_sku("401"): 3119.0,
    normalize_sku("301"): 3330.0,
    normalize_sku("304"): 3614.0,
    # Confirmed Yandex article aliases in price_check.py.
    normalize_sku("MS301"): 3330.0,
    normalize_sku("MS304"): 3614.0,
    normalize_sku("MS402"): 3392.0,
    normalize_sku("3500б"): 5173.0,
}


def manual_rrp(offer_id: str | None) -> float | None:
    key = normalize_sku(offer_id)
    # Owner-confirmed: DI2025 kits differ only by their trailing colour letter.
    # B-1 is the verified ordinary black-kit alias, not a separate edition.
    if re.fullmatch(r"DI2025[A-Z]?", key) or key == "DI2025B1":
        return 35080.0
    return MANUAL_RRP_OVERRIDES.get(key)
