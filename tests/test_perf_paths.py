"""The hot read paths do not touch the disk twice for the same bytes.

  - analyze.summary() parses a stored result once per (path, mtime)
  - the page shell (html + theme + fragments) is read once per mtime
  - one flush and one gateway call for a batch of quotes; one bars read per
    holding for an account's sparklines, none while recording a snapshot
"""
from __future__ import annotations

import os
import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.core.paths as paths
from src.api import market as market_api
from src.dashboard_web import server
from src.market import bars
from src.market.store import quote_store
from src.market.store.quote_store import Quote
from src.portfolio import service
from src.research import analyze
from src.research.analyze import read as aread


@pytest.fixture
def read_text_calls(monkeypatch):
    calls = []
    real = pathlib.Path.read_text

    def counting(self, *a, **k):
        calls.append(str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "read_text", counting)
    return calls


# ── analyze.summary ─────────────────────────────────────────────────────────

def _store(tmp_path, sid, stem, label):
    d = tmp_path / "analysis" / sid.replace(":", "_")
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stem}.json"
    p.write_text('{"label": "%s", "score": 0.3}' % label, encoding="utf-8")
    return p


def test_summary_reads_each_body_once(tmp_path, monkeypatch, read_text_calls):
    monkeypatch.setattr(paths, "ANALYSIS_DIR", tmp_path / "analysis")
    aread._read_at.cache_clear()
    p = _store(tmp_path, "KR:005930", "20260901", "buy")
    ids = ["KR:005930", "KR:000660"]          # the second was never analyzed

    first = analyze.summary(ids)
    n = len(read_text_calls)
    assert first["KR:005930"]["label"] == "buy"
    assert first["KR:000660"]["date"] is None
    assert n == 1

    assert analyze.summary(ids) == first
    assert len(read_text_calls) == n, "second call re-read the body"

    # A rewrite (new mtime) is a miss: edits show without a restart.
    p.write_text('{"label": "sell"}', encoding="utf-8")
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 1_000_000))
    assert analyze.summary(ids)["KR:005930"]["label"] == "sell"
    assert len(read_text_calls) == n + 1


def test_latest_hands_out_a_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "ANALYSIS_DIR", tmp_path / "analysis")
    aread._read_at.cache_clear()
    _store(tmp_path, "US:AAPL", "20260901", "buy")
    analyze.latest("US:AAPL")["label"] = "mutated"
    assert analyze.latest("US:AAPL")["label"] == "buy"


# ── page shell ──────────────────────────────────────────────────────────────

def test_second_page_request_reads_nothing(read_text_calls):
    c = TestClient(server.app)
    assert c.get("/").status_code == 200
    n = len(read_text_calls)
    r = c.get("/")
    assert r.status_code == 200
    assert len(read_text_calls) == n, read_text_calls[n:]
    assert 'id="theme-vars"' in r.text and 'id="shared-js"' in r.text


def test_nonce_is_still_per_response():
    c = TestClient(server.app)
    a = c.get("/").headers["content-security-policy"]
    b = c.get("/").headers["content-security-policy"]
    assert a != b


def test_read_follows_the_mtime(tmp_path):
    p = tmp_path / "f.txt"
    p.write_text("one")
    assert server._read(p) == "one"
    p.write_text("two")
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 1_000_000))
    assert server._read(p) == "two"


# ── quotes ──────────────────────────────────────────────────────────────────

@pytest.fixture
def quote_flushes(tmp_path, monkeypatch):
    monkeypatch.setattr(quote_store, "_FILE", tmp_path / "last.json")
    monkeypatch.setattr(quote_store, "_cache", {})
    monkeypatch.setattr(quote_store, "_loaded", True)
    flushes = []
    real = quote_store._flush_locked
    monkeypatch.setattr(quote_store, "_flush_locked",
                        lambda: flushes.append(1) or real())
    return flushes


def test_set_many_flushes_once(quote_flushes):
    quote_store.set_many([Quote(f"KR:{i}", 1.0, 1.0, 0) for i in range(3)])
    assert len(quote_flushes) == 1
    assert quote_store.get("KR:2") is not None
    quote_store.set_many([])
    assert len(quote_flushes) == 1


def test_quotes_route_stores_a_batch_with_one_flush(quote_flushes, gateway):
    gateway.quote_rows = {s: {"price": 10.0, "prev_close": 9.0, "ts": 1_900_000_000}
                          for s in ("KR:1", "KR:2", "US:A")}
    app = FastAPI()
    app.include_router(market_api.router)
    body = TestClient(app).get(
        "/api/market/quotes?symbols=KR:1,KR:2,US:A").json()["quotes"]
    assert len(quote_flushes) == 1
    assert [c[0] for c in gateway.calls] == ["quotes"]       # one call for the batch
    assert all(not v["stale"] for v in body.values()) and len(body) == 3


# ── sparklines ──────────────────────────────────────────────────────────────

def test_closes_reads_a_window_not_the_history(gateway):
    from tests.fake_gateway import kr_bar
    gateway.kr_bars["KR:A"] = [kr_bar(bars.start_for(5 - d), 100 + d) for d in range(1, 6)]
    out = bars.closes(["KR:A", "KR:A", "KR:NONE"], 3)
    assert out == {"KR:A": [103.0, 104.0, 105.0]}
    starts = {c[2] for c in gateway.calls if c[0] == "kr_daily"}
    assert len(starts) == 1 and None not in starts          # a bounded window
    assert len([c for c in gateway.calls if c[1] == "KR:A"]) == 1   # deduped


def _account(monkeypatch, sids):
    monkeypatch.setattr(service.account_store, "get",
                        lambda aid: {"account_id": aid, "base_currency": "KRW"})
    monkeypatch.setattr(service.holding_store, "list_by_account",
                        lambda aid: [{"symbol_id": s, "qty": 1, "avg_cost": 1}
                                     for s in sids])
    monkeypatch.setattr(service.balance_store, "get_all", lambda aid: {})
    monkeypatch.setattr(service.snapshot_store, "write_if_absent",
                        lambda *a, **k: None)
    monkeypatch.setattr(service.uni_search, "get", lambda sid: {})
    monkeypatch.setattr(service.quote_store, "get", lambda sid, **kw: None)


def test_aggregate_draws_sparklines_from_one_batch(monkeypatch):
    sids = ["KR:A", "KR:B"]
    _account(monkeypatch, sids)
    asked = []
    monkeypatch.setattr(service.bars, "closes",
                        lambda ids, n: asked.append(list(ids)) or {"KR:A": [1.0, 2.0]})
    out = service.aggregate("acc")
    assert asked == [sids]
    assert [h["spark"] for h in out["holdings"]] == [[1.0, 2.0], []]


def test_a_snapshot_reads_no_sparklines(monkeypatch):
    _account(monkeypatch, ["KR:A"])
    monkeypatch.setattr(service.bars, "closes", lambda *a: pytest.fail("sparklines read"))
    service.aggregate("acc", spark_n=0, snapshot=False, prices={})
