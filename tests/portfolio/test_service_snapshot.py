"""A day's snapshot is never a partial sum (인계 §4 #8): a held position
without a price left the asset curve with a fall that never happened."""
import time

from src.core import kst
from src.market.store.quote_store import Quote
from src.market.store import quote_store
from src.portfolio import service
from src.portfolio.store import account_store, holding_store, snapshot_store


def _quote(sid, price):
    quote_store.set_quote(Quote(symbol_id=sid, price=price, prev_close=price, ts=time.time()))


def test_a_currency_with_a_priceless_position_is_not_snapshotted(monkeypatch):
    monkeypatch.setattr(service.uni_search, "get", lambda sid: {"currency": "KRW"})
    monkeypatch.setattr(quote_store, "_cache", {})
    account_store.create("alice", "alice", "GENERAL")
    holding_store.upsert("alice", "KR:000001", qty=1, avg_cost=100)
    holding_store.upsert("alice", "KR:000002", qty=1, avg_cost=100)
    _quote("KR:000001", 110)
    r = service.aggregate("alice")
    assert r["totals"]["KRW"]["n_missing"] == 1
    assert not snapshot_store.has_for(kst.today(), "alice")
    _quote("KR:000002", 90)
    service.aggregate("alice")
    assert snapshot_store.has_for(kst.today(), "alice")


def _rows(aid):
    return {r["date"]: r["total_assets"] for r in snapshot_store.read(aid, "KRW", 3)}


def _one_holding(monkeypatch, price):
    monkeypatch.setattr(service.uni_search, "get", lambda sid: {"currency": "KRW"})
    monkeypatch.setattr(quote_store, "_cache", {})
    account_store.create("bob", "bob", "GENERAL")
    holding_store.upsert("bob", "KR:000001", qty=10, avg_cost=100)
    _quote("KR:000001", price)


def test_a_view_writes_the_day_once_and_never_moves_it(monkeypatch):
    """The scheduled closes are the day's record; a page view only fills a
    day they have not written (it used to rewrite the row on every read)."""
    _one_holding(monkeypatch, 110)
    service.aggregate("bob")
    assert _rows("bob") == {kst.today(): 1100}
    _quote("KR:000001", 130)
    r = service.aggregate("bob")
    assert r["totals"]["KRW"]["eval"] == 1300            # the page shows the new price
    assert _rows("bob") == {kst.today(): 1100}           # the record does not move


def _close(sid, price):
    return {sid: Quote(symbol_id=sid, price=price, prev_close=price, ts=0)}


def test_the_scheduled_close_overwrites_the_day(monkeypatch):
    _one_holding(monkeypatch, 110)
    service.aggregate("bob")
    assert service.record_snapshot("bob", _close("KR:000001", 130)) == {"written": ["KRW"], "missing": []}
    assert _rows("bob") == {kst.today(): 1300}


def test_the_scheduled_close_values_at_the_close_not_the_live_quote(monkeypatch):
    """After 15:30 the broker's KR price follows the after-hours sessions."""
    _one_holding(monkeypatch, 131)                        # live quote
    service.record_snapshot("bob", _close("KR:000001", 130))
    assert _rows("bob") == {kst.today(): 1300}


def test_the_scheduled_close_skips_a_currency_without_every_price(monkeypatch):
    monkeypatch.setattr(service.uni_search, "get",
                        lambda sid: {"currency": "USD" if sid.startswith("US:") else "KRW"})
    account_store.create("bob", "bob", "GENERAL")
    holding_store.upsert("bob", "KR:000001", qty=10, avg_cost=100)
    holding_store.upsert("bob", "US:AAA", qty=1, avg_cost=10)
    assert service.record_snapshot("bob", _close("KR:000001", 110)) == {"written": ["KRW"], "missing": ["USD"]}
    assert snapshot_store.read("bob", "USD", 3) == []


def _sessions(monkeypatch, kr, us):
    from src.market import calendar
    monkeypatch.setattr(calendar, "state", lambda m, now=None: {"last_session": kr if m == "KR" else us})


def test_closing_prices_take_the_latest_sessions_bar_only(monkeypatch, gateway):
    from tests.fake_gateway import kr_bar, us_bar
    _sessions(monkeypatch, "2026-11-30", "2026-11-27")
    gateway.kr_bars["KR:000001"] = [kr_bar("2026-11-27", 100), kr_bar("2026-11-30", 110)]
    gateway.kr_bars["KR:000002"] = [kr_bar("2026-11-27", 50)]            # the web row not in yet
    gateway.us_bars["US:AAA"] = [us_bar("2026-11-26", 9), us_bar("2026-11-27", 10)]
    monkeypatch.setattr(service.bars, "start_for", lambda days: "2026-11-01")
    prices, missing = service.closing_prices(["KR:000001", "KR:000002", "US:AAA"])
    assert (prices["KR:000001"].price, prices["KR:000001"].prev_close) == (110, 100)
    assert (prices["US:AAA"].price, prices["US:AAA"].prev_close) == (10, 9)
    assert list(missing) == ["KR:000002"] and "2026-11-30" in missing["KR:000002"]


def test_the_job_records_every_account_and_names_symbols_without_a_close(monkeypatch, capsys, gateway):
    import json
    from src.portfolio import snapshot_job
    from tests.fake_gateway import kr_bar
    _sessions(monkeypatch, "2026-11-30", "2026-11-27")
    monkeypatch.setattr(service.bars, "start_for", lambda days: "2026-11-01")
    _one_holding(monkeypatch, 110)
    service.aggregate("bob")                              # a view wrote 1,100 first
    holding_store.upsert("bob", "KR:000002", qty=1, avg_cost=1)
    gateway.kr_bars["KR:000001"] = [kr_bar("2026-11-30", 130)]
    assert snapshot_job.main() == 1                       # no account fully priced
    out = json.loads(capsys.readouterr().out)
    assert out["accounts_without_snapshot"] == ["bob"]
    assert out["closes_missing"] == ["KR:000002: no 2026-11-30 bar (newest none)"]
    assert _rows("bob") == {kst.today(): 1100}            # a partial sum is not written

    holding_store.remove("bob", "KR:000002")
    assert snapshot_job.main() == 0
    assert json.loads(capsys.readouterr().out)["accounts_ok"] == ["bob"]
    assert _rows("bob") == {kst.today(): 1300}            # the close replaces the view's row
