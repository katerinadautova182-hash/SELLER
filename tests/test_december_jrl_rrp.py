import base64
import json

from ozon_agent.december_jrl_rrp import JRL_RRP_2026_12_02, with_december_jrl_rrp
from ozon_agent.catalog import normalize_sku
from ozon_agent.business_rules import manual_rrp
from ozon_agent.price_alert import load_rrp_map
from yandex_agent.price_check import load_rrp, resolve_rrp


def test_december_values_and_safety():
    assert len(JRL_RRP_2026_12_02) == 177
    assert len({normalize_sku(k) for k in JRL_RRP_2026_12_02}) == 177
    old = {"2025CB": 19889.0, "SH2301": 9043.0, "MS701": 11111.0,
           "FP2020H": 19800.0, "706GRAY": 11900.0}
    new = with_december_jrl_rrp(old)
    assert new["2025CB"] == 21344.0
    assert new["2025CY"] == 21344.0
    assert new["2025TB"] == new["2025TH"] == 15427.0
    assert new["SH2301"] == 9569.0
    assert new["SH2301W"] == 9043.0
    assert new["GH20241"] == 28530.0
    assert new["BF05"] == 4850.0
    assert new["MS701"] == 11111.0
    assert new["FP2020H"] == 19800.0
    assert new["FP2401B"] == 19800.0
    assert old["2025CB"] == 19889.0
    assert with_december_jrl_rrp({}) == {}
    assert manual_rrp("706 GRAY") == manual_rrp("706 MAROON") == 9600.0


def test_both_marketplace_loaders(monkeypatch):
    raw = {"2025CB": 19889, "MS701": 11111, "706 GRAY": 11900}
    monkeypatch.setenv("RRP_MAP_B64", base64.b64encode(json.dumps(raw).encode()).decode())
    for loaded in (load_rrp_map(), load_rrp()):
        assert loaded["2025CB"] == 21344.0
        assert loaded["MS701"] == 11111.0
        assert resolve_rrp("706 GRAY", loaded)[0] == 9600.0
    monkeypatch.delenv("RRP_MAP_B64")
    assert load_rrp_map() == load_rrp() == {}


def test_di2025_colour_family_owner_override():
    for sku in ("DI2025", "DI2025B", "DI2025Y", "DI2025H", "DI2025O", "DI2025B-1"):
        assert manual_rrp(sku) == 35080
        assert resolve_rrp(sku, {normalize_sku(sku): 35700})[0] == 35080
    assert manual_rrp("2025CB") is None
    assert manual_rrp("DI2025B2") is None
    assert JRL_RRP_2026_12_02["DI2025B"] == JRL_RRP_2026_12_02["DI2025Y"] == 35080
