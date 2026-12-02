"""Nothing stale may pass as current.

Separate paths let a frozen feed look like a live one, and a freeze ran twelve
days before anyone noticed — every job reported `ok` throughout, because each
layer only ever asked "is there data" and never "how old is it".

  [1] a stored quote read with no ceiling handed out prices up to 108 days
      old to the account valuation
  [2] the chart input checked bar COUNT, never bar DATE, so an analysis
      computed on stale bars went out stamped with today and status ok

Each test below fails if one of those comes back.
"""
import time
from datetime import datetime, timedelta

from src.core.kst import KST
from src.market import quotes


# ── [1] a quote old enough to be wrong is not a quote ────────────────────

def _saved(gateway, sid, age_s):
    gateway.saved_quotes[sid] = {"price": 70000.0, "prev_close": 69000.0, "ts": int(time.time()) - age_s}


def test_quote_older_than_the_ceiling_reads_as_no_quote(gateway):
    _saved(gateway, "KR:005930", quotes.STALE_S + 60)
    assert quotes.last(["KR:005930"], max_age_s=None)["KR:005930"] is not None, "no ceiling, no filter"
    assert quotes.last(["KR:005930"], max_age_s=quotes.STALE_S)["KR:005930"] is None


def test_the_ceiling_clears_a_long_holiday(gateway):
    """설·추석 can close KRX for five straight sessions. A real price from
    before one must survive, or the account page empties for a week."""
    _saved(gateway, "KR:005930", 6 * 86400)
    assert quotes.last(["KR:005930"], max_age_s=quotes.STALE_S)["KR:005930"] is not None


def test_the_account_values_no_price_past_the_ceiling(gateway, monkeypatch):
    """Whoever turns a quote into money bounds its age."""
    from src.portfolio import service
    from src.portfolio.store import account_store, holding_store
    monkeypatch.setattr(service.uni_search, "get", lambda sid: {"currency": "KRW"})
    account_store.create("a", "a", "GENERAL")
    holding_store.upsert("a", "KR:005930", qty=1, avg_cost=1)
    _saved(gateway, "KR:005930", quotes.STALE_S + 60)
    out = service.aggregate("a", spark_n=0, snapshot=False)
    assert out["holdings"][0]["price"] is None and out["totals"]["KRW"]["n_missing"] == 1


# ── [2] bar count is not bar date ────────────────────────────────────────

def test_chart_input_flags_bars_that_stopped(monkeypatch):
    from src.research.analyze import inputs

    old = (datetime.now(KST) - timedelta(days=30)).strftime("%Y-%m-%d")
    monkeypatch.setattr("src.research.chart.facts.collect_facts",
                        lambda sid, force=False: {
                            "asof": old,
                            "timeframes": {"1d": {"has_data": True},
                                           "1w": {"has_data": True},
                                           "1M": {"has_data": True}}})
    data, status, note = inputs._chart("KR:000500", force=False)
    assert data is not None, "the facts are still worth showing"
    assert status == "partial", "a 30-day-old bar is not an `ok` chart"
    assert old in note and "30일 전" in note


def test_chart_input_is_ok_on_current_bars(monkeypatch):
    from src.research.analyze import inputs

    today = datetime.now(KST).strftime("%Y-%m-%d")
    monkeypatch.setattr("src.research.chart.facts.collect_facts",
                        lambda sid, force=False: {
                            "asof": today,
                            "timeframes": {"1d": {"has_data": True},
                                           "1w": {"has_data": True},
                                           "1M": {"has_data": True}}})
    _, status, note = inputs._chart("KR:005930", force=False)
    assert status == "ok" and note == ""


def test_chart_input_keeps_saying_when_a_timeframe_is_short(monkeypatch):
    from src.research.analyze import inputs

    today = datetime.now(KST).strftime("%Y-%m-%d")
    monkeypatch.setattr("src.research.chart.facts.collect_facts",
                        lambda sid, force=False: {
                            "asof": today,
                            "timeframes": {"1d": {"has_data": True},
                                           "1M": {"has_data": False}}})
    _, status, note = inputs._chart("KR:005930", force=False)
    assert status == "partial" and "1M" in note
