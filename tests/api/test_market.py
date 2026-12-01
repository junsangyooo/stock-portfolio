"""/api/market/ohlcv and the chat agent's screen — both read the gateway."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import market as market_api
from src.market import bars, screener
from tests.fake_gateway import kr_bar, krx_row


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


def test_minute_bars_come_from_the_gateway_stamped_at_their_start(client, gateway):
    gateway.minute_bars["US:NVDA"] = {
        "symbol": "US:NVDA", "interval": 5, "tz": "America/New_York", "src": "kis",
        "bars": [{"date": "2026-11-30", "time": f"09:{30 + 5 * i}", "open": 1, "high": 1, "low": 1,
                  "close": float(i), "volume": 1} for i in range(5)]}
    r = client.get("/api/market/ohlcv/US/NVDA?period=5m&n=2").json()
    assert [b["close"] for b in r["bars"]] == [3.0, 4.0]
    # 09:45 in New York (EST) is 14:45 UTC
    assert datetime.fromtimestamp(r["bars"][0]["ts"], timezone.utc).isoformat() == "2026-11-30T14:45:00+00:00"
    assert ("intraday", "US:NVDA", 2, 5) in gateway.calls          # two bars: one session, plus today
    client.get("/api/market/ohlcv/US/NVDA?period=5m")               # 240 bars: the whole five days
    assert ("intraday", "US:NVDA", 5, 5) in gateway.calls
    client.get("/api/market/ohlcv/US/NVDA?period=1m&n=390")         # one session of one-minute bars
    assert ("intraday", "US:NVDA", 2, 1) in gateway.calls


def test_no_minute_bars_from_the_gateway_is_a_502_and_an_unknown_interval_a_400(client, gateway):
    assert client.get("/api/market/ohlcv/KR/005930?period=5m").status_code == 502
    # some bars and an error (today's request failed): not drawn as a quiet session
    gateway.minute_bars["KR:005930"] = {"symbol": "KR:005930", "interval": 5, "tz": "Asia/Seoul", "error": "timeout",
                                        "bars": [{"date": "2026-11-30", "time": "09:00", "open": 1, "high": 1,
                                                  "low": 1, "close": 1, "volume": 1}]}
    assert client.get("/api/market/ohlcv/KR/005930?period=5m").status_code == 502
    assert client.get("/api/market/ohlcv/KR/005930?period=2m").status_code == 400


# ── the chat agent's KR screen reads the nightly table ─────────────────────

def _table(gateway):
    day = "2026-11-27"
    gateway.latest_day = day
    gateway.market[(day, "stock")] = [
        {"code": "000001", "name": "가", "market": "STK", "mktcap": 5 * 10**12, "value": 10**10, "shares": 10},
        {"code": "000002", "name": "나", "market": "KSQ", "mktcap": 10**12, "value": 10**9, "shares": 10},
        {"code": "000003", "name": "다", "market": "STK", "mktcap": 3 * 10**12, "value": 10**9, "shares": 10},
    ]
    gateway.krx_rows = [krx_row("000001", day, pbr=0.8, div_yield=3.0),
                        krx_row("000002", day, pbr=0.5),
                        krx_row("000003", day, pbr=-1.0, div_yield=1.0, per=8.0, eps=100.0)]
    gateway.valuations = {"KR:000001": {"psr": 1.0}, "KR:000002": {"psr": 2.0}, "KR:000003": {"psr": 0.5}}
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
    assert [r["symbol_id"] for r in _screen(capsys, "per_max=10")["results"]] == ["KR:000003"]


def test_screen_without_a_table_says_so(capsys):
    assert "has not run" in _screen(capsys, "pbr_max=1")["error"]


def test_us_screen_goes_through_the_gateway(capsys, gateway):
    gateway.us_screen_rows = [{"symb": "AAA", "name": "A", "last": "1", "per": "9"}]
    out = _screen(capsys, "market=NASD", "per_max=10")
    assert out["exchange"] == "NAS" and out["results"][0]["symbol_id"] == "US:AAA"


def test_a_huge_n_is_clamped_not_a_500(client, gateway):
    assert client.get("/api/market/ohlcv/KR/005930?period=year&n=10000").status_code == 200
