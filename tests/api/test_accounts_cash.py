"""Auto-adjust 예수금 (cash balance) on recorded buy/sell trades.

Covers:
  - POST /api/accounts/{id}/trades → cash deducted (buy) / credited (sell),
    currency resolved from symbol_id, overdraft allowed
  - POST /holdings (plain add / direct edit) and DELETE /holdings never touch
    cash — money moves through POST /trades only

The SQLite DB is redirected to a tmp file so tests never touch data/.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import accounts
from src.portfolio import service
from src.portfolio.store import account_store, balance_store, holding_store, db as pdb
from src.api.accounts import require_account


@pytest.fixture
def client(tmp_path, monkeypatch):
    # isolated DB
    monkeypatch.setattr(pdb, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(pdb, "_initialized", False)

    # universe lookup: KR symbol settles KRW, US settles USD
    def fake_get(sid):
        ccy = "USD" if sid.startswith("US:") else "KRW"
        return {"currency": ccy, "market": sid.split(":")[0]}
    monkeypatch.setattr(accounts.uni_search, "get", fake_get)

    # the new-holding follow-up (gateway tracking, theme tagging) stays out
    monkeypatch.setattr(service, "after_new_holding", lambda sid: None)

    app = FastAPI()
    app.include_router(accounts.router)
    # bypass PIN auth
    app.dependency_overrides[require_account] = lambda: "acc1"

    account_store.create("acc1", "Test", "GENERAL", base_currency="KRW")
    return TestClient(app)


def _trade(client, **kw):
    body = {"symbol_id": "KR:005930", "side": "buy", "qty": 10, "price": 70000}
    body.update(kw)
    return client.post("/api/accounts/acc1/trades", json=body)


# ── buy deducts cash ─────────────────────────────────────────────────

def test_buy_deducts_cash(client):
    balance_store.set_many("acc1", {"KRW": 1_000_000})
    r = _trade(client)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["cash_currency"] == "KRW"
    assert d["cash_balance"] == 1_000_000 - 700_000
    assert balance_store.get_all("acc1")["KRW"] == 300_000


def test_buy_overdraft_allowed(client):
    r = _trade(client)
    assert r.status_code == 200, r.text
    assert balance_store.get_all("acc1")["KRW"] == -700_000


# ── sell credits cash ────────────────────────────────────────────────

def test_sell_credits_cash(client):
    balance_store.set_many("acc1", {"KRW": 300_000})
    holding_store.upsert("acc1", "KR:005930", avg_cost=70000, qty=10)
    r = _trade(client, side="sell", qty=4, price=80000)
    assert r.status_code == 200, r.text
    assert r.json()["cash_balance"] == 300_000 + 320_000
    assert balance_store.get_all("acc1")["KRW"] == 620_000


# ── US symbol settles in USD ─────────────────────────────────────────

def test_us_trade_uses_usd(client):
    balance_store.set_many("acc1", {"USD": 5000})
    r = _trade(client, symbol_id="US:AAPL", qty=5, price=200)
    d = r.json()
    assert d["cash_currency"] == "USD"
    assert d["cash_balance"] == 5000 - 1000
    # KRW untouched
    assert "KRW" not in balance_store.get_all("acc1")


# ── holdings routes never touch cash (plain add / edit / delete) ─────

def test_plain_add_does_not_touch_cash(client):
    balance_store.set_many("acc1", {"KRW": 500_000})
    r = client.post("/api/accounts/acc1/holdings", json={
        "symbol_id": "KR:005930", "avg_cost": 70000, "qty": 10,
    })
    assert r.status_code == 200, r.text
    assert "cash_balance" not in r.json()
    assert balance_store.get_all("acc1")["KRW"] == 500_000


def test_watch_add_without_qty_works_on_fresh_book(client):
    r = client.post("/api/accounts/acc1/holdings", json={"symbol_id": "KR:005930"})
    assert r.status_code == 200, r.text
    assert holding_store.list_by_account("acc1")[0]["qty"] == 0


def test_edit_mode_does_not_touch_cash(client):
    balance_store.set_many("acc1", {"KRW": 500_000})
    holding_store.upsert("acc1", "KR:005930", avg_cost=70000, qty=10)
    r = client.post("/api/accounts/acc1/holdings", json={
        "symbol_id": "KR:005930", "avg_cost": 65000, "qty": 12,
    })
    assert r.status_code == 200, r.text
    assert balance_store.get_all("acc1")["KRW"] == 500_000


def test_full_sellout_removes_in_the_same_request(client):
    balance_store.set_many("acc1", {"KRW": 100_000})
    holding_store.upsert("acc1", "KR:005930", avg_cost=70000, qty=5)
    r = _trade(client, side="sell", qty=5, price=80000)
    assert r.status_code == 200, r.text
    assert r.json()["cash_balance"] == 100_000 + 400_000
    assert r.json()["holding"] == {"qty": 0, "avg_cost": None, "removed": True}
    assert balance_store.get_all("acc1")["KRW"] == 500_000
    assert holding_store.list_by_account("acc1") == []


def test_delete_keeps_cash(client):
    balance_store.set_many("acc1", {"KRW": 100_000})
    holding_store.upsert("acc1", "KR:005930", avg_cost=70000, qty=5)
    r = client.delete("/api/accounts/acc1/holdings/KR:005930"
                      "?sell_price=80000&sell_qty=5")   # ignored: delete only deletes
    assert r.json()["deleted"] == 1
    assert balance_store.get_all("acc1")["KRW"] == 100_000
