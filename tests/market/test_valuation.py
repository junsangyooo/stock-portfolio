"""market/valuation.py — KR is the gateway's; US is statements × the gateway's closes."""
from src.market import valuation as mv
from src.market.source.base import FinancialRow
from src.market.store import financials_store
from tests.fake_gateway import us_bar


def test_build_from_fy():
    rows = [{"period": "2024FY", "net_income": 1000.0, "eps": 10.0,
             "total_equity": 8000.0}]
    pts = mv.build(rows, [("d1", 50.0), ("d2", 100.0)])
    assert len(pts) == 2
    # shares = 1000/10 = 100; bps = 8000/100 = 80
    assert (pts[0]["per"], pts[1]["per"]) == (5.0, 10.0)
    assert (pts[0]["pbr"], pts[1]["pbr"]) == (0.625, 1.25)
    assert (pts[0]["market_cap"], pts[1]["market_cap"]) == (5000.0, 10000.0)
    assert pts[0]["eps"] == 10.0 and pts[0]["date"] == "d1"


def test_quarterly_eps_annualized_estimate():
    rows = [{"period": "2024Q3", "net_income": 250.0, "eps": 2.5,
             "total_equity": 8000.0}]
    pts = mv.build(rows, [("d", 50.0)])
    # shares = 250/2.5 = 100; annual_eps = 2.5*4 = 10; bps = 80
    assert (pts[0]["per"], pts[0]["pbr"], pts[0]["eps"]) == (5.0, 0.625, 10.0)


def test_prefers_fy_eps_over_quarterly():
    rows = [
        {"period": "2024Q3", "net_income": 250.0, "eps": 2.5, "total_equity": 8000.0},
        {"period": "2024FY", "net_income": 1000.0, "eps": 9.0, "total_equity": 8000.0},
    ]
    assert mv.build(rows, [("d", 90.0)])[0]["per"] == 10.0   # 90 / 9, not 2.5*4


def test_missing_data_guards():
    assert mv.build([], [("d", 50.0)]) == []
    assert mv.build([{"period": "2024FY"}], []) == []
    # no EPS → no shares → no PER and no book value per share: nothing to value by
    assert mv.build([{"period": "2024FY", "total_equity": 8000.0}], [("d", 50.0)]) == []
    # a loss keeps PER empty but the book value still values the close
    pts = mv.build([{"period": "2024FY", "net_income": -10.0, "eps": -1.0,
                     "total_equity": 100.0}], [("d", 5.0)])
    assert pts[0]["per"] is None and pts[0]["pbr"] == 0.5


def test_zero_close_skipped():
    rows = [{"period": "2024FY", "net_income": 1000.0, "eps": 10.0, "total_equity": 8000.0}]
    pts = mv.build(rows, [("d1", 0.0), ("d2", 50.0)])
    assert [p["date"] for p in pts] == ["d2"]


def test_kr_is_the_gateways(gateway):
    gateway.valuations["KR:005930"] = {
        "symbol": "005930", "date": "2026-11-27", "close": 100.0, "mktcap": 1000.0,
        "per": 10.0, "pbr": 2.0, "psr": 1.5, "div_yield": 1.0,
        "inputs": {"net_income_ttm": 100.0, "revenue_ttm": 666.0, "equity": 500.0, "dps": 1.0}}
    v = mv.latest("KR:005930")
    # shares = mktcap / close = 10
    assert v == {"date": "2026-11-27", "per": 10.0, "pbr": 2.0, "psr": 1.5, "eps": 10.0,
                 "bps": 50.0, "dps": 1.0, "div_yield": 1.0, "market_cap": 1000.0}
    assert mv.history("KR:005930") is None
    assert mv.latest("KR:000000") == {}
    # a bar and a market cap, but no statements: no valuation (the page says so)
    gateway.valuations["KR:000001"] = {"date": "2026-11-27", "close": 1.0, "mktcap": 10.0,
                                       "per": None, "pbr": None, "psr": None, "div_yield": None,
                                       "inputs": {"net_income_ttm": None, "equity": None, "dps": None}}
    assert mv.latest("KR:000001") == {}


def test_us_is_statements_times_the_gateways_closes(gateway):
    from src.market import bars
    financials_store.write("US:AAA", [FinancialRow(period="2025FY", source="edgar",
                                                   net_income=100.0, eps=1.0, total_equity=400.0)])
    day = bars.start_for(1)
    gateway.us_bars["US:AAA"] = [us_bar(day, 20.0)]
    v = mv.latest("US:AAA")
    assert (v["per"], v["pbr"], v["market_cap"]) == (20.0, 5.0, 2000.0)
    assert [p["date"] for p in mv.history("US:AAA")] == [day]
    assert mv.latest("US:BBB") == {}
