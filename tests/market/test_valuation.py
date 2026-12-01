"""market/valuation.py — KR is the exchange's (through the gateway); US is the
gateway's EDGAR statements × its closes."""
from src.market import bars, valuation as mv
from tests.fake_gateway import krx_row, us_bar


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


def test_kr_is_the_exchanges_with_the_gateways_psr(gateway):
    old, day = bars.start_for(400), bars.start_for(1)
    gateway.krx_rows = [
        krx_row("005930", old, per=8.0, pbr=1.0, eps=600.0, mktcap=900.0),
        krx_row("005930", day, per=10.0, pbr=2.0, eps=600.0, bps=3000.0, dps=60.0, div_yield=1.0, mktcap=1000.0),
        krx_row("000001", day, mktcap=10.0),        # a market cap and nothing else: no valuation
    ]
    gateway.valuations["KR:005930"] = {"date": day, "per": None, "pbr": 9.9, "psr": 1.5}
    assert mv.latest("KR:005930") == {"date": day, "per": 10.0, "pbr": 2.0, "psr": 1.5, "eps": 600.0,
                                      "bps": 3000.0, "dps": 60.0, "div_yield": 1.0, "market_cap": 1000.0}
    hist = mv.history("KR:005930")
    assert [h["per"] for h in hist] == [8.0, 10.0]          # the own-history band's series
    assert mv.latest("KR:005930", hist)["psr"] == 1.5       # one read serves both
    assert mv.latest("KR:000001") == {} and mv.latest("KR:000000") == {}
    gateway.valuations["KR:005930"]["flags"] = ["no_recent_reports"]
    assert mv.latest("KR:005930")["psr"] is None                # the gateway's flags doubt it
    assert mv.kr_psr({"psr": 2.0, "flags": ["dividend_stale"]}) == 2.0   # a mark about something else


def test_a_value_older_than_a_month_is_no_latest_value(gateway):
    gateway.krx_rows = [krx_row("005930", bars.start_for(60), pbr=1.0)]
    assert mv.latest("KR:005930") == {}
    assert mv.latest("KR:005930", mv.history("KR:005930")) == {}


def _us_statements(gateway, sym, eps=1.0, ni=100.0, equity=400.0):
    gateway.us_facts[sym] = [
        {"item": "eps_basic", "rank": 0, "unit": "USD/shares", "start_date": "2025-01-01", "end_date": "2025-12-31",
         "value": eps, "form": "10-K", "filed": "2026-02-10", "known_at": "2026-02-11T12:59:59+09:00"},
        {"item": "net_income", "rank": 0, "unit": "USD", "start_date": "2025-01-01", "end_date": "2025-12-31",
         "value": ni, "form": "10-K", "filed": "2026-02-10", "known_at": "2026-02-11T12:59:59+09:00"}]
    gateway.us_quarters[(sym, "equity")] = [
        {"start_date": "", "end_date": "2025-12-31", "fq": None, "value": equity, "derived": False,
         "known_at": "2026-02-11T12:59:59+09:00"}]


def test_us_is_statements_times_the_gateways_closes(gateway):
    _us_statements(gateway, "AAA")
    day = bars.start_for(1)
    gateway.us_bars["US:AAA"] = [us_bar(day, 20.0)]
    v = mv.latest("US:AAA")
    assert (v["per"], v["pbr"], v["market_cap"]) == (20.0, 5.0, 2000.0)
    assert [p["date"] for p in mv.history("US:AAA")] == [day]
    assert mv.latest("US:BBB") == {}
