"""The symbol master, read from the gateway (universe/search.py)."""
from __future__ import annotations

from src.universe import search as uni


def _kr(gateway):
    day = "2026-11-30"
    gateway.securities = [
        {"kind": "stock", "code": "005930", "name": "삼성전자", "market": "STK", "last_date": day},
        {"kind": "stock", "code": "005935", "name": "삼성전자우", "market": "STK", "last_date": day},
        {"kind": "stock", "code": "247540", "name": "에코프로비엠", "market": "KSQ", "last_date": day},
        # its evening row came after the stocks': a day behind is still listed
        {"kind": "etf", "code": "360750", "name": "TIGER 미국S&P500", "market": "ETF", "last_date": "2026-11-27"},
        {"kind": "stock", "code": "000002", "name": "삼성거래정지", "market": "STK", "last_date": "2026-11-10",
         "active": False},                                    # suspended three weeks
        {"kind": "stock", "code": "000001", "name": "삼성상장폐지", "market": "STK", "last_date": "2019-04-01",
         "active": False},
    ]
    gateway.sectors = {"005930": {"sector": "전기,전자", "industry": "통신 장비"},
                       "247540": {"sector": "", "industry": "축전지 제조업"}}


def test_kr_items_carry_market_names_sector_and_etf_flag(gateway):
    _kr(gateway)
    assert uni.get("KR:005930") == {"symbol_id": "KR:005930", "market": "KOSPI", "code": "005930",
                                    "name_kr": "삼성전자", "name_en": None, "sector": "전기,전자",
                                    "currency": "KRW", "is_etf": False}
    assert uni.get("KR:247540")["market"] == "KOSDAQ"
    assert uni.get("KR:247540")["sector"] == "축전지 제조업"
    assert uni.get("KR:360750")["is_etf"] and uni.get("KR:360750")["sector"] is None
    assert uni.is_etf("KR:360750") and not uni.is_etf("KR:005930") and not uni.is_etf("KR:999999")
    # a held stock that stopped trading, or long gone, is still the same symbol…
    assert uni.get("KR:000002")["name_kr"] == "삼성거래정지"
    assert uni.get("KR:000001")["name_kr"] == "삼성상장폐지"
    # …but search and the news matcher offer only what traded this month
    assert [i["code"] for i in uni.search("삼성", region="KR")] == ["000002", "005930", "005935"]
    assert "KR:000001" not in {s for s, *_ in uni.names()}
    assert uni.stats()["total"] == 5


def test_kr_search_exact_code_then_prefix_then_anywhere(gateway):
    _kr(gateway)
    assert [i["code"] for i in uni.search("005930")] == ["005930"]
    assert [i["code"] for i in uni.search("005930")] == ["005930"]
    assert [i["code"] for i in uni.search("삼성전", region="KR")] == ["005930", "005935"]
    assert [i["code"] for i in uni.search("S&P", region="KR")] == ["360750"]


def test_a_failed_reload_keeps_the_last_good_list(gateway, monkeypatch):
    _kr(gateway)
    assert uni.get("KR:005930")
    monkeypatch.setattr(uni, "_loaded_at", 0.0)              # expired
    monkeypatch.setattr(gateway, "kr_securities", lambda **k: [])
    assert uni.get("KR:005930")["name_kr"] == "삼성전자"


def test_us_is_looked_up_in_the_gateways_master(gateway, monkeypatch):
    gateway.us_master = {"NVDA": {"symbol": "NVDA", "name": "NVIDIA CORP", "exchange": "NAS",
                                  "kind": "stock", "currency": "USD", "industry": "반도체 및 반도체장비"},
                         "SPY": {"symbol": "SPY", "name": "SPDR S&P 500", "exchange": "AMS",
                                 "kind": "etf", "currency": "USD"}}
    nv = uni.get("US:NVDA")
    assert (nv["market"], nv["name_en"], nv["is_etf"], nv["currency"]) == ("NASDAQ", "NVIDIA CORP", False, "USD")
    assert nv["sector"] == "반도체 및 반도체장비"
    assert uni.get("US:SPY")["is_etf"] and uni.get("US:SPY")["sector"] is None
    assert uni.get("US:NONE") is None
    monkeypatch.setattr(gateway, "us_security", lambda s: (_ for _ in ()).throw(AssertionError("asked twice")))
    assert uni.get("US:NVDA")["code"] == "NVDA"              # cached
    assert [i["symbol_id"] for i in uni.search("NVDA", region="US")] == ["US:NVDA"]
    assert uni.currency_of("US:ZZZ", {}) == "USD" and uni.currency_of("KR:1", {}) == "KRW"


def test_names_are_kr_and_us_from_the_gateway_with_sec_names(gateway):
    _kr(gateway)
    gateway.us_master = {
        "AVGO": {"symbol": "AVGO", "kind": "stock", "name": "BROADCOM INC", "sec_name": "Broadcom Inc."},
        "ZETA": {"symbol": "ZETA", "kind": "stock", "name": "ZETA GLOBAL HOLDINGS CORP", "sec_name": None},
        "NATO": {"symbol": "NATO", "kind": "etf", "name": "THEMES TRANSATLANTIC DEFENSE ETF"},   # a fund
        "DTE": {"symbol": "DTE", "kind": "stock", "cik": "936340", "name": "DTE ENERGY CO", "sec_name": "DTE ENERGY CO"},
        "DTB": {"symbol": "DTB", "kind": "stock", "cik": "936340", "sec_name": "DTE ENERGY CO",
                "name": "DTE ENERGY CO 2020 SERIES G 4.375% JR SUB DEB"},                       # its note
        "OLD": {"symbol": "OLD", "kind": "stock", "name": "GONE CORP", "active": False},
    }
    names = uni.names()
    assert ("KR:005930", "삼성전자", None) in names
    assert ("US:AVGO", None, "Broadcom Inc.") in names
    assert ("US:ZETA", None, "ZETA GLOBAL HOLDINGS CORP") in names          # no SEC name: the broker's
    assert not {"US:NATO", "US:OLD"} & {s for s, *_ in names}
    assert ("US:DTE", None, "DTE ENERGY CO") in names
    assert ("US:DTB", None, "DTE ENERGY CO 2020 SERIES G 4.375% JR SUB DEB") in names


def test_a_failed_first_read_is_retried_after_a_pause_not_on_every_lookup(gateway, monkeypatch):
    reads = []
    monkeypatch.setattr(gateway, "kr_securities", lambda **k: reads.append(1) or [])
    assert uni.get("KR:005930") is None and uni.get("KR:005930") is None
    assert len(reads) == 1


def test_the_us_listing_is_read_once_and_a_failed_read_keeps_the_last(gateway, monkeypatch):
    gateway.us_master = {"AVGO": {"symbol": "AVGO", "kind": "stock", "name": "BROADCOM INC",
                                  "sec_name": "Broadcom Inc."}}
    uni.names()
    monkeypatch.setattr(gateway, "us_securities", lambda **k: (_ for _ in ()).throw(AssertionError("read again")))
    assert ("US:AVGO", None, "Broadcom Inc.") in uni.names()
    monkeypatch.setattr(uni, "_us_names", (0.0, uni._us_names[1]))            # expired
    monkeypatch.setattr(gateway, "us_securities", lambda **k: (_ for _ in ()).throw(OSError("down")))
    assert ("US:AVGO", None, "Broadcom Inc.") in uni.names()
    monkeypatch.setattr(gateway, "us_securities", lambda **k: (_ for _ in ()).throw(AssertionError("asked at once")))
    assert ("US:AVGO", None, "Broadcom Inc.") in uni.names()                 # retried after a pause, not now


def test_stocks_come_before_the_funds_named_after_them(gateway):
    gateway.securities = [
        {"kind": "etf", "code": "0162Z0", "name": "KODEX SK하이닉스커버드콜", "market": "ETF", "last_date": "2026-11-30"},
        {"kind": "stock", "code": "000660", "name": "SK하이닉스", "market": "STK", "last_date": "2026-11-30"},
        {"kind": "stock", "code": "900001", "name": "코스닥하이닉스", "market": "KSQ", "last_date": "2026-11-30"},
    ]
    assert [i["code"] for i in uni.search("하이닉스")] == ["000660", "900001", "0162Z0"]
