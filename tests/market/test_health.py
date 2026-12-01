"""market.health — counts over the symbols it is handed, and the gateway's state."""
from __future__ import annotations

import time
from datetime import timedelta

from src.core import kst
from src.market import health
from src.market.store import quote_store
from src.market.store.quote_store import Quote
from tests.fake_gateway import kr_bar


def _day(back: int) -> str:
    return (kst.now().date() - timedelta(days=back)).isoformat()


def test_bars_and_quotes_counted_late_and_missing(gateway):
    gateway.kr_bars["KR:000001"] = [kr_bar(_day(1), 1)]
    gateway.kr_bars["KR:000002"] = [kr_bar(_day(10), 1)]
    quote_store.set_many([Quote("KR:000001", 1.0, 1.0, int(time.time()))])
    h = health.symbols(["KR:000001", "KR:000002", "KR:000003"])
    assert h["bars"] == {"n": 3, "missing": 1, "late": 1, "oldest": 10}
    assert h["quotes"]["missing"] == 2 and h["quotes"]["n"] == 3


def test_an_etf_is_counted_for_its_facts_not_for_statements(gateway):
    gateway.securities = [{"kind": "etf", "code": "360750", "name": "TIGER", "market": "ETF"}]
    gateway.kr_bars["KR:360750"] = [kr_bar(_day(2), 100, kind="etf", nav=99.0, netasset=10**12)]
    h = health.symbols(["KR:360750"])
    assert h["etf"] == {"n": 1, "missing": 0, "late": 0, "oldest": 2}
    assert h["filings"]["n"] == 0 and h["valuation"]["n"] == 0


def test_no_symbols_is_empty_not_an_error():
    h = health.symbols([])
    assert h["bars"]["n"] == 0 and h["filings"]["newest"] is None


def test_the_gateways_own_problems_are_passed_on(gateway):
    gateway.status_doc = {"problems": ["krx_api 막힘"], "updated_at": "t"}
    assert health.gateway_state() == {"up": True, "problems": ["krx_api 막힘"], "updated_at": "t"}
    gateway.up = False
    assert health.gateway_state()["up"] is False


def test_a_gateway_that_cannot_be_read_is_down(monkeypatch, gateway):
    monkeypatch.setattr(gateway, "status", lambda: (_ for _ in ()).throw(OSError("no file")))
    s = health.gateway_state()
    assert s["up"] is False and "no file" in s["problems"][0]
