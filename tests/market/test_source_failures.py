"""A source that fails says so (ops notes §11 소스 실패): no [] or None for an error."""
from __future__ import annotations

import pytest

from src.market import quotes
from src.market.source import edgar_source, yahoo_source
from src.market.source.base import SourceError
from src.market.store import quote_store


def _boom(*a, **k):
    raise ConnectionError("rate limited")


def test_yahoo_failures_raise(monkeypatch):
    class T:
        def __init__(self, *a):
            pass

        def history(self, **k):
            raise ConnectionError("rate limited")
        info = property(lambda self: _boom())
    monkeypatch.setattr(yahoo_source.yf, "Ticker", T)
    with pytest.raises(SourceError):
        yahoo_source.intraday("US:AAPL")
    with pytest.raises(SourceError):
        yahoo_source.sector("US:AAPL")


def test_a_failed_edgar_request_raises_and_no_filer_is_empty(monkeypatch):
    monkeypatch.setattr(edgar_source, "cik_for", lambda sid: None)
    assert edgar_source.get_financials("US:ZZZZ") == []
    monkeypatch.setattr(edgar_source, "cik_for", lambda sid: 320193)

    def down(*a, **k):
        raise edgar_source.requests.ConnectionError("SEC down")
    monkeypatch.setattr(edgar_source.requests, "get", down)
    with pytest.raises(SourceError, match="SEC down"):
        edgar_source.get_financials("US:AAPL")


def test_a_dead_gateway_names_every_symbol_and_keeps_the_cache(monkeypatch, gateway):
    """The previous quote stays in the cache; the batch has to say so, or it
    shows up as a plausible number rather than a missing one."""
    def down(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(gateway, "quotes", down)
    failed: dict = {}
    out = quotes.warm(["KR:000001", "US:AAA"], 30, failed=failed)
    assert out == {"KR:000001": None, "US:AAA": None}
    assert set(failed) == {"KR:000001", "US:AAA"} and "refused" in failed["KR:000001"]


def test_a_stale_gateway_quote_is_not_a_price(gateway):
    gateway.quote_rows = {"KR:000001": {"price": 100, "prev_close": 99, "ts": 1, "stale": True},
                          "KR:000002": {"price": 200, "prev_close": 190, "ts": 2_000_000_000}}
    failed: dict = {}
    out = quotes.warm(["KR:000001", "KR:000002"], 30, failed=failed)
    assert out["KR:000001"] is None and failed == {"KR:000001": "stale"}
    assert out["KR:000002"].price == 200 and quote_store.get("KR:000002").prev_close == 190


def test_fresh_cache_is_not_asked_again(gateway):
    import time
    quote_store.set_many([quote_store.Quote("KR:000001", 1.0, 1.0, int(time.time()))])
    quotes.warm(["KR:000001"], 60)
    assert not [c for c in gateway.calls if c[0] == "quotes"]


def test_refresh_names_no_symbol(gateway):
    from src.portfolio import service
    from src.portfolio.store import account_store, holding_store
    account_store.create("a", "a", "GENERAL")
    holding_store.upsert("a", "KR:000001", qty=1, avg_cost=1)
    out = service.refresh_held()
    assert out == {"ok": True, "symbols": 1, "quotes_fresh": 0, "failed": 1}


def test_adding_a_holding_survives_a_dead_gateway(monkeypatch, gateway):
    """The holding is the person's record; the tracking can come later."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api import accounts
    from src.portfolio import service
    from src.portfolio import security
    from src.portfolio.store import account_store, holding_store
    account_store.create("a", "a", "GENERAL")
    account_store.set_pin_hash("a", security.hash_pin("a", "123456"))
    monkeypatch.setattr(accounts, "_universe_meta", lambda sid: {"currency": "USD"})
    monkeypatch.setattr(gateway, "us_daily", _boom)
    monkeypatch.setattr(service, "ensure_theme_mapping", lambda sid: None)
    app = FastAPI(); app.include_router(accounts.router)
    c = TestClient(app)
    c.cookies.set(security.COOKIE_PREFIX + "a", security.make_session_token("a"))
    r = c.post("/api/accounts/a/holdings", json={"symbol_id": "US:AAA", "qty": 1, "avg_cost": 1})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert [h["symbol_id"] for h in holding_store.list_by_account("a")] == ["US:AAA"]


def test_rows_without_account_id_do_not_take_the_combined_total():
    from src.market.source.dart_source import match_accounts
    rows = [{"sj_div": "BS", "account_nm": "자산총계", "thstrm_amount": "100"},
            {"sj_div": "BS", "account_nm": "자본과부채총계", "thstrm_amount": "100"},
            {"sj_div": "BS", "account_nm": "부채총계", "thstrm_amount": "60"}]
    assert match_accounts(rows)["total_liabilities"] == 60


def test_arxiv_html_error_page_is_a_failure(monkeypatch):
    import io
    from src.research.news.fetch import arxiv, rss
    monkeypatch.setattr(arxiv.urllib.request, "urlopen",
                        lambda *a, **k: type("R", (), {
                            "__enter__": lambda self: io.BytesIO(b"<html><body>error</body></html>"),
                            "__exit__": lambda self, *x: None})())
    with pytest.raises(rss.NotAFeed):
        arxiv.fetch_arxiv("cat:cs.AI", "arxiv_ai")


def test_a_failed_sector_fetch_keeps_the_stored_tag_and_is_named(monkeypatch):
    """It used to come back as {sector: None} and the job wrote that over the
    stored tag — a dead source read as a symbol without a sector."""
    from src.market.pipeline import fundamental_backfill, fundamental_job
    from src.market.store import sector_store
    sector_store.write("US:AAA", "Technology", "Semiconductors")
    monkeypatch.setattr(sector_store, "is_fresh", lambda sid, max_age_days=30: False)
    monkeypatch.setattr(fundamental_backfill, "fill_one",
                        lambda sid, years=4: {"symbol_id": sid})

    class Down:
        def Ticker(self, t):
            raise ConnectionError("yahoo down")
    monkeypatch.setattr(yahoo_source, "yf", Down())
    out = fundamental_job.run(["US:AAA"])
    assert out["sector_failed"] == ["US:AAA"] and out["ok"] == 1
    assert out["results"][0]["sector"] == "Technology"
    assert sector_store.read("US:AAA")["sector"] == "Technology"


def test_kr_symbols_take_no_yahoo_sector(monkeypatch):
    """KR sectors are the gateway's; the job must not ask yahoo for them."""
    from src.market.pipeline import fundamental_backfill, fundamental_job
    monkeypatch.setattr(fundamental_backfill, "fill_one",
                        lambda sid, years=4: {"symbol_id": sid})
    monkeypatch.setattr(yahoo_source, "sector", _boom)
    out = fundamental_job.run(["KR:005930"])
    assert out["ok"] == 1 and out["sector_failed"] == [] and "sector" not in out["results"][0]
