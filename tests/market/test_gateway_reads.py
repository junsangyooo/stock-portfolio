"""What this app reads from the gateway: bars, ETF facts, the KR factor table,
peers, the US screen, US statements and sectors, and when DART is asked at all."""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from src.market import bars, etf, peer, screener, sector, statements, us_screen
from src.market.pipeline import fundamental_backfill
from src.market.source.base import FinancialRow
from src.market.store import financials_store
from tests.fake_gateway import kr_bar, krx_row, us_bar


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
    gateway.etf_info["360750"] = {"code": "360750", "base_market": "해외", "asset_class": "주식"}
    f = etf.facts("KR:360750")
    assert f["date"] == "2026-11-27" and f["premium_pct"] == 1.0
    assert f["aum_eokwon"] == 20000.0 and f["value_eok"] == 123.0
    assert f["return_3m_pct"] == round((101 / 80 - 1) * 100, 2)
    assert f["index_name"] == "S&P 500" and f["category"] == "해외 · 주식"
    del gateway.etf_info["360750"]                      # the exchange's ETF list has not been read yet
    assert etf.facts("KR:360750")["category"] is None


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
    # the exchange's: a loss (odd codes) has no PER and no EPS
    gateway.krx_rows = [krx_row(f"{i:06d}", day, per=None if i % 2 else 10.0 + i, eps=None if i % 2 else 100.0,
                                pbr=0.5 + i * 0.1, div_yield=2.0) for i in range(n)]
    gateway.valuations = {f"KR:{i:06d}": {"psr": 1.0, "pbr": 9.9} for i in range(n)}   # the gateway's own
    gateway.valuations["KR:000005"]["flags"] = ["revenue_ttm_behind"]                # a lagging revenue
    return day


def test_the_table_is_built_from_the_gateway_and_read_back(gateway):
    day = _market(gateway)
    built_day, df = screener.build()
    assert built_day == day and len(df) == 20
    r = df.loc["000003"]
    assert (r["market"], r["sector"], r["mcap_eok"], r["value_eok"]) == ("KOSPI", "전기,전자", 4000.0, 30.0)
    assert pd.isna(r["per"]) and pd.isna(r["eps"])       # the exchange gives none for a loss
    assert (r["pbr"], r["psr"], r["div"]) == (0.8, 1.0, 2.0)   # PBR the exchange's, PSR the gateway's
    assert (df.loc["000004", "per"], df.loc["000004", "eps"]) == (14.0, 100.0)
    assert pd.isna(df.loc["000005", "psr"])                     # its flags doubt it: left out
    assert df.loc["000015", "sector"] == "반도체 제조업"   # KOSDAQ: the industry stands in
    assert screener.load()[0] == day and screener.newest_day() == day


def test_a_reader_never_builds(gateway):
    with pytest.raises(RuntimeError, match="has not run"):
        screener.load()
    assert screener.newest_day() is None
    assert not [c for c in gateway.calls if c[0].startswith(("kr_valuation", "kr_krx_valuation"))]


def test_a_day_without_rows_is_a_failure(gateway):
    gateway.latest_day = "2026-11-27"
    with pytest.raises(RuntimeError, match="no KR stock rows"):
        screener.build()


def test_a_day_without_the_exchanges_valuation_fails_and_keeps_the_last_table(gateway):
    day = _market(gateway)
    screener.build()
    gateway.latest_day = "2026-11-30"                     # its rows came, the exchange's figures not yet
    gateway.market[("2026-11-30", "stock")] = gateway.market[(day, "stock")]
    with pytest.raises(RuntimeError, match="no exchange valuation"):
        screener.build()
    assert screener.newest_day() == day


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


# ── US statements and sectors are the gateway's ─────────────────────────────

def test_us_statements_are_the_gateways_edgar_facts(gateway):
    k = "2026-02-26T12:59:59+09:00"

    def q(start, end, value, **kw):
        return {"start_date": start, "end_date": end, "fq": None, "value": value, "derived": False,
                "known_at": k, **kw}

    def fy(item, value, form="10-K", rank=0, known_at=k, unit="USD"):
        return {"item": item, "rank": rank, "unit": unit, "start_date": "2025-01-27", "end_date": "2026-01-25",
                "value": value, "form": form, "filed": known_at[:10], "known_at": known_at}
    gateway.us_quarters[("NVDA", "revenue")] = [q("2018-10-29", "2019-01-27", 2.0),       # older than six years
                                                q("2025-07-28", "2025-10-26", 57.0),
                                                q("2025-10-27", "2026-01-25", 68.0, derived=True)]
    gateway.us_quarters[("NVDA", "net_income")] = [q("2025-10-27", "2026-01-25", 40.0, derived=True)]
    gateway.us_quarters[("NVDA", "equity")] = [q("", "2026-01-25", 150.0), q("", "2026-04-26", 160.0)]
    gateway.us_facts["NVDA"] = [fy("revenue", 216.0), fy("revenue", 999.0, rank=1),     # a lower concept loses
                                {**fy("revenue", 888.0, unit="EUR"), "filed": "2026-03-01"},   # a later filing,
                                                                                    # but not the usual unit
                                fy("net_income", 120.0, form="8-K", known_at="2026-03-02T12:59:59+09:00")]
    rows = statements.rows("US:NVDA")
    # a fiscal quarter ending in late January is the calendar's Q1; the year follows its last quarter,
    # and a period with balance-sheet values only is no period
    assert [r["period"] for r in rows] == ["2025Q4", "2026Q1", "2026FY"]
    assert (rows[1]["revenue"], rows[1]["net_income"], rows[1]["total_equity"]) == (68.0, 40.0, 150.0)
    assert (rows[2]["revenue"], rows[2]["net_income"], rows[2]["total_equity"]) == (216.0, None, 150.0)
    assert (rows[0]["report_date"], rows[0]["source"]) == ("2025-10-26", "edgar")
    assert statements.filed_at(["US:NVDA", "US:NONE"]) == {"US:NVDA": "2026-02-26"}   # the 8-K is no report


def test_us_sector_is_the_brokers_industry(gateway):
    gateway.us_master = {"NVDA": {"symbol": "NVDA", "industry": "반도체 및 반도체장비"},
                         "SPY": {"symbol": "SPY", "industry": None, "kind": "etf"}}
    assert sector.read("US:NVDA") == {"sector": "반도체 및 반도체장비", "industry": "반도체 및 반도체장비"}
    assert sector.read("US:SPY") == {"sector": None, "industry": None}
    assert sector.read("US:NONE") == {"sector": None, "industry": None}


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
    # registered even when the gateway already has its bars (it backfills every symbol):
    # a registered one is refreshed first each morning
    assert [c for c in gateway.calls if c[0] == "watch"] == [("watch", ("US:NEW",))]
    gateway.up = False                                         # a failed registration still reads the bars
    bars.track("US:OLD")
    assert [c for c in gateway.calls if c[0] == "us_daily"][-1][1] == "US:OLD"


def test_an_etf_without_facts_says_so_on_the_page(gateway):
    from src.research.fundamental.assemble import assemble_page
    gateway.securities = [{"kind": "etf", "code": "0190C0", "name": "새 ETF", "market": "ETF",
                           "last_date": bars.start_for(1)}]
    gateway.kr_bars["KR:0190C0"] = [_etf(bars.start_for(1), 6.0, 6.0, 0)]   # no official row yet
    page = assemble_page("KR:0190C0")
    assert page["is_etf"] and page["etf"] is None
    assert page["data_available"]["etf_snapshot"] is False
