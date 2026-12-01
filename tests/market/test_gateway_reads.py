"""What this app reads from the gateway: bars, ETF facts, the KR factor table,
peers, the US screen, and when DART is asked at all."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from src.market import bars, etf, peer, screener, us_screen
from src.market.pipeline import fundamental_backfill
from src.market.source.base import FinancialRow
from src.market.store import financials_store
from tests.fake_gateway import kr_bar, us_bar


# ── bars ────────────────────────────────────────────────────────────────────

def test_a_bar_is_stamped_at_utc_midnight_of_its_own_date(gateway):
    """Korean midnight read as the previous day in UTC, which put the first
    session of every month into the month before."""
    gateway.kr_bars["KR:005930"] = [kr_bar("2026-12-01", 100.0)]
    df = bars.frame("KR:005930")
    assert datetime.fromtimestamp(int(df["ts"].iloc[0]), timezone.utc).strftime("%Y-%m-%d") == "2026-12-01"
    assert list(df.columns) == bars.COLS and str(df["ts"].dtype) == "int64"


def test_monthly_bars_keep_the_first_session_in_its_month(gateway):
    from src.market import resample
    gateway.kr_bars["KR:005930"] = [kr_bar("2026-11-30", 100.0), kr_bar("2026-12-01", 200.0)]
    m = resample.resample(bars.frame("KR:005930"), "month")
    assert list(m["close"]) == [100.0, 200.0]


def test_a_missing_open_is_drawn_as_the_close_and_volume_defaults(gateway):
    gateway.us_bars["US:AAA"] = [us_bar("2026-11-27", 10.0, open=None, high=None, low=None, volume=None)]
    r = bars.frame("US:AAA").iloc[0]
    assert (r.open, r.high, r.low, r.close, r.volume) == (10.0, 10.0, 10.0, 10.0, 0.0)


def test_today_is_asked_only_when_wanted(gateway):
    gateway.kr_bars["KR:005930"] = [kr_bar("2026-11-30", 100.0)]
    gateway.today_bar["KR:005930"] = {"date": "2026-12-01", "open": 1, "high": 1, "low": 1,
                                      "close": 101.0, "volume": 5, "provisional": True}
    assert len(bars.frame("KR:005930")) == 1
    assert list(bars.frame("KR:005930", today=True)["close"]) == [100.0, 101.0]


def test_no_bars_is_an_empty_frame_with_the_columns(gateway):
    df = bars.frame("KR:999999")
    assert df.empty and list(df.columns) == bars.COLS
    assert bars.frame("XX:1").empty


# ── ETF facts ──────────────────────────────────────────────────────────────

def _etf(date, close, nav, netasset, **kw):
    return kr_bar(date, close, kind="etf", nav=nav, netasset=netasset,
                  index_name="S&P 500", value=12_300_000_000, **kw)


def test_etf_facts_come_from_the_newest_official_row(gateway, monkeypatch):
    monkeypatch.setattr(bars, "start_for", lambda days: "2026-01-01")
    gateway.kr_bars["KR:360750"] = [
        _etf("2026-08-28", 80.0, 80.0, 10**12),
        _etf("2026-11-27", 101.0, 100.0, 2 * 10**12),
        # the evening web row: estimated NAV, no net assets
        _etf("2026-11-30", 103.0, 104.0, 0, src="krx_web"),
    ]
    f = etf.facts("KR:360750")
    assert f["date"] == "2026-11-27" and f["premium_pct"] == 1.0
    assert f["aum_eokwon"] == 20000.0 and f["value_eok"] == 123.0
    assert f["return_3m_pct"] == round((101 / 80 - 1) * 100, 2)
    assert f["index_name"] == "S&P 500"


def test_a_stock_or_an_etf_without_an_official_row_has_no_facts(gateway):
    gateway.kr_bars["KR:005930"] = [kr_bar(bars.start_for(1), 100.0)]
    assert etf.facts("KR:005930") is None
    gateway.kr_bars["KR:0190C0"] = [_etf(bars.start_for(1), 6.0, 6.0, 0)]
    assert etf.facts("KR:0190C0") is None


# ── the KR factor table and peers ───────────────────────────────────────────

def _market(gateway, n=20):
    day = "2026-11-27"
    gateway.latest_day = day
    gateway.market[(day, "stock")] = [
        {"code": f"{i:06d}", "name": f"회사{i}", "market": "STK" if i % 2 else "KSQ",
         "mktcap": (i + 1) * 10**11, "value": i * 10**9, "shares": 1000}
        for i in range(n)]
    gateway.sectors = {f"{i:06d}": {"sector": "전기,전자" if i < 14 else "", "industry": "반도체 제조업"}
                       for i in range(n)}
    for i in range(n):
        gateway.valuations[f"KR:{i:06d}"] = {
            "per": None, "pbr": 0.5 + i * 0.1, "psr": 1.0, "div_yield": 2.0, "mktcap": (i + 1) * 10**11,
            "inputs": {"net_income_ttm": None, "equity": 1.0, "dps": 1.0}}
    return day


def test_the_table_is_built_from_the_gateway_and_read_back(gateway):
    day = _market(gateway)
    built_day, df = screener.build()
    assert built_day == day and len(df) == 20
    r = df.loc["000003"]
    assert (r["market"], r["sector"], r["mcap_eok"], r["value_eok"]) == ("KOSPI", "전기,전자", 4000.0, 30.0)
    assert pd.isna(r["per"]) and pd.isna(r["eps"])       # no net income in the gateway yet
    assert df.loc["000015", "sector"] == "반도체 제조업"   # KOSDAQ: the industry stands in
    assert screener.load()[0] == day and screener.newest_day() == day


def test_a_reader_never_builds(gateway):
    with pytest.raises(RuntimeError, match="has not run"):
        screener.load()
    assert screener.newest_day() is None
    assert not [c for c in gateway.calls if c[0] == "kr_valuation"]


def test_a_day_without_rows_is_a_failure(gateway):
    gateway.latest_day = "2026-11-27"
    with pytest.raises(RuntimeError, match="no KR stock rows"):
        screener.build()


def test_peers_are_the_same_sector_else_the_market(gateway):
    _market(gateway)
    screener.build()
    p = peer.percentiles("KR:000003")
    assert p["basis"] == "KR · 전기,전자" and p["metrics"]["pbr"]["n"] == 14
    assert p["metrics"]["pbr"]["percentile"] == round(100 * 3 / 14, 1)
    assert p["metrics"]["market_cap"]["value"] == 4000.0 * 1e8
    assert "per" not in p["metrics"]                      # the symbol has none
    thin = peer.percentiles("KR:000015")                  # 6 in its group → the market
    assert thin["basis"] == "KR 전체" and thin["metrics"]["pbr"]["n"] == 20
    assert "error" in peer.percentiles("KR:999999")
    assert "error" in peer.percentiles("US:AAPL")


# ── US screen ──────────────────────────────────────────────────────────────

def test_us_screen_sends_broker_fields_and_reads_its_rows(gateway):
    gateway.us_screen_rows = [{"symb": "NVDA", "name": "NVIDIA", "last": "150.1", "rate": "1.2",
                               "tvol": "100", "valx": "3600000000", "per": "30", "eps": "5", "rank": "1"},
                              {"symb": "", "rsym": ""}]
    out = us_screen.screen("NASDAQ", {"per_max": 15, "mcap_musd_min": 2000}, limit=5)
    _, excd, cond = gateway.calls[-1]
    assert excd == "NAS"
    assert cond == {"CO_YN_VALX": "1", "CO_ST_VALX": "2000000", "CO_EN_VALX": str(999999999 * 1000),
                    "CO_YN_PER": "1", "CO_ST_PER": "0", "CO_EN_PER": "15"}
    assert out["matched"] == 1 and out["results"][0]["symbol_id"] == "US:NVDA"
    assert out["results"][0]["mcap_musd"] == 3600000.0
    assert "error" in us_screen.screen("TSE", {})


# ── DART only on a new periodic report ──────────────────────────────────────

def test_dart_is_asked_only_when_a_new_report_was_filed(gateway, monkeypatch):
    asked = []
    monkeypatch.setattr(fundamental_backfill, "_dart_source",
                        lambda: type("D", (), {"get_financials": lambda self, sid, years: asked.append(sid) or []})())
    assert fundamental_backfill.new_periodic_report("KR:005930")       # nothing stored yet
    financials_store.write("KR:005930", [FinancialRow(period="2026Q3", source="dart", revenue=1,
                                                      filed_at="2026-11-14")])
    gateway.filing_rows["KR:005930"] = [
        {"rcept_dt": "2026-11-14", "report_nm": "분기보고서 (2026.09)"},   # the one we have
        {"rcept_dt": "2026-11-20", "report_nm": "임원ㆍ주요주주특정증권등소유상황보고서"},
    ]
    assert fundamental_backfill.financials("KR:005930") == 0 and asked == []
    gateway.filing_rows["KR:005930"].append({"rcept_dt": "2026-11-28", "report_nm": "[기재정정]분기보고서 (2026.09)"})
    fundamental_backfill.financials("KR:005930")
    assert asked == ["KR:005930"]
    assert ("filings", "KR:005930", "2026-11-15") in gateway.calls


# ── reading never registers a US symbol; tracking does ─────────────────────

def test_reads_do_not_register_and_track_does(gateway):
    bars.frame("US:NEW")
    bars.closes(["US:NEW"], 5)
    bars.last("US:NEW")
    assert {c[3] for c in gateway.calls if c[0] == "us_daily"} == {False}
    bars.track("US:NEW")
    bars.track("KR:005930")                                    # nothing to register
    assert [c for c in gateway.calls if c[0] == "us_daily"][-1][3] is True
    assert len([c for c in gateway.calls if c[0] == "us_daily" and c[3]]) == 1


def test_an_etf_without_facts_says_so_on_the_page(gateway):
    from src.research.fundamental.assemble import assemble_page
    gateway.securities = [{"kind": "etf", "code": "0190C0", "name": "새 ETF", "market": "ETF",
                           "last_date": bars.start_for(1)}]
    gateway.kr_bars["KR:0190C0"] = [_etf(bars.start_for(1), 6.0, 6.0, 0)]   # no official row yet
    page = assemble_page("KR:0190C0")
    assert page["is_etf"] and page["etf"] is None
    assert page["data_available"]["etf_snapshot"] is False
