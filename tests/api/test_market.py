"""/api/market/ohlcv and the chat agent's screen — both read the gateway."""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import market as market_api
from src.market import bars, screener
from src.market.source import yahoo_source
from src.market.source.base import OHLCVBar, SourceError
from tests.fake_gateway import kr_bar


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(market_api.router)
    return TestClient(app)


def test_daily_bars_ask_a_window_sized_to_n_with_todays_bar(client, gateway):
    gateway.kr_bars["KR:005930"] = [kr_bar(bars.start_for(i), 100.0 + i) for i in range(5, 0, -1)]
    gateway.today_bar["KR:005930"] = {"date": bars.start_for(0), "open": 1, "high": 2, "low": 1,
                                      "close": 99.0, "volume": 1}
    r = client.get("/api/market/ohlcv/kr/005930?period=day&n=3").json()
    assert r["symbol_id"] == "KR:005930" and r["n"] == 3
    assert [b["close"] for b in r["bars"]] == [102.0, 101.0, 99.0]
    _, _, start, today = [c for c in gateway.calls if c[0] == "kr_daily"][-1]
    assert today is True and start == bars.start_for(int(4 * 1.6) + 14)


def test_weekly_bars_are_resampled(client, gateway):
    gateway.kr_bars["KR:005930"] = [kr_bar(d, c) for d, c in
                                    (("2026-11-23", 1.0), ("2026-11-27", 2.0), ("2026-11-30", 3.0))]
    r = client.get("/api/market/ohlcv/KR/005930?period=week&n=0").json()
    assert [b["close"] for b in r["bars"]] == [2.0, 3.0]


def test_an_unknown_period_is_a_400(client):
    assert client.get("/api/market/ohlcv/KR/005930?period=decade").status_code == 400


def test_intraday_is_yahoos_and_a_failure_is_a_502(client, monkeypatch):
    monkeypatch.setattr(yahoo_source, "intraday", lambda sid, interval, period: [
        OHLCVBar(ts=i, open=1, high=1, low=1, close=float(i), volume=1) for i in range(5)])
    r = client.get("/api/market/ohlcv/US/NVDA?period=5m&n=2").json()
    assert [b["close"] for b in r["bars"]] == [3.0, 4.0]
    monkeypatch.setattr(yahoo_source, "intraday", lambda *a, **k: (_ for _ in ()).throw(SourceError("429")))
    assert client.get("/api/market/ohlcv/US/NVDA?period=5m").status_code == 502


# ── the chat agent's KR screen reads the nightly table ─────────────────────

def _table(gateway):
    day = "2026-11-27"
    gateway.latest_day = day
    gateway.market[(day, "stock")] = [
        {"code": "000001", "name": "가", "market": "STK", "mktcap": 5 * 10**12, "value": 10**10, "shares": 10},
        {"code": "000002", "name": "나", "market": "KSQ", "mktcap": 10**12, "value": 10**9, "shares": 10},
        {"code": "000003", "name": "다", "market": "STK", "mktcap": 3 * 10**12, "value": 10**9, "shares": 10},
    ]
    gateway.valuations = {
        "KR:000001": {"pbr": 0.8, "psr": 1.0, "div_yield": 3.0, "inputs": {}},
        "KR:000002": {"pbr": 0.5, "psr": 2.0, "div_yield": None, "inputs": {}},
        "KR:000003": {"pbr": -1.0, "psr": 0.5, "div_yield": 1.0, "inputs": {}},
    }
    screener.build()


def _screen(capsys, *args):
    from src.portfolio.chat import tools
    tools.main(["screen", *args])
    return json.loads(capsys.readouterr().out)


def test_screen_filters_sorts_and_answers_null_for_missing(capsys, gateway):
    _table(gateway)
    out = _screen(capsys, "pbr_max=1", "sort=pbr")
    assert [r["symbol_id"] for r in out["results"]] == ["KR:000002", "KR:000001"]   # a negative PBR is out
    assert out["matched"] == 2 and out["date"] == "2026-11-27"
    assert out["results"][0]["div"] is None and out["results"][0]["per"] is None
    kospi = _screen(capsys, "market=kospi")
    assert [r["symbol_id"] for r in kospi["results"]] == ["KR:000001", "KR:000003"]   # by market cap
    assert _screen(capsys, "per_max=10")["matched"] == 0                              # no PER yet


def test_screen_without_a_table_says_so(capsys):
    assert "has not run" in _screen(capsys, "pbr_max=1")["error"]


def test_us_screen_goes_through_the_gateway(capsys, gateway):
    gateway.us_screen_rows = [{"symb": "AAA", "name": "A", "last": "1", "per": "9"}]
    out = _screen(capsys, "market=NASD", "per_max=10")
    assert out["exchange"] == "NAS" and out["results"][0]["symbol_id"] == "US:AAA"


def test_a_huge_n_is_clamped_not_a_500(client, gateway):
    assert client.get("/api/market/ohlcv/KR/005930?period=year&n=10000").status_code == 200
