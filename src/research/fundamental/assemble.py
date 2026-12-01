"""Fundamental facts — per-symbol 재무 assembly, no LLM.

Reads the symbol's statements (market/statements.py: KR as the 06:10 KST
job collected them from DART, US from the gateway) and its valuation, sector
and ETF facts (read from the gateway, or for US valuation computed on read —
see market/valuation.py), and shapes them for two readers:

  assemble_inputs      — enriched L1/L2/L3 snapshot + trend series + quality
                         metrics (QoE/Sloan/Altman Z/Piotroski F) + valuation
                         band + sector tag. The fundamental domain of
                         src/research/analyze, which reads it next to chart
                         and news with fundamental_rules.md as the dictionary.
  assemble_etf_inputs  — the ETF shape of the same (NAV, premium, net assets).
  assemble_display     — the 재무 tab's statements and metrics.
  assemble_page        — assemble_display + the stock page's tiles (peer
                         percentiles, the ETF facts); what
                         GET /api/analysis/fundamental/{m}/{c}/facts returns.

Judgment does not happen here: a domain judged alone hardens a one-dimensional
conclusion the later merge cannot undo.
"""
from __future__ import annotations

import logging
from typing import Optional

from ...market import etf, fundamental_metrics, peer, sector, statements, valuation as market_valuation

log = logging.getLogger(__name__)


def _valuation_band(hist: Optional[list], valuation: dict) -> dict:
    """The symbol's own PER/PBR band position (value axis).

    Percentile of the latest PER/PBR within its own trailing history (three
    years) — answers "cheap vs my own past?". `window_n` says how many days
    the history holds: the exchange's KR series of a held symbol starts on
    2026-08-13 (market/valuation.py)."""
    if not hist:
        return {"available": False}

    def _clean(col):
        return [r[col] for r in hist if r.get(col) is not None]

    per_hist, pbr_hist = _clean("per"), _clean("pbr")
    per_now, pbr_now = valuation.get("per"), valuation.get("pbr")
    out = {
        "available": True,
        "window_n": len(hist),
        "per_pctile": fundamental_metrics.percentile_rank(per_hist, per_now),
        "pbr_pctile": fundamental_metrics.percentile_rank(pbr_hist, pbr_now),
    }
    if per_hist:
        out["per_min"], out["per_max"] = round(min(per_hist), 2), round(max(per_hist), 2)
    if pbr_hist:
        out["pbr_min"], out["pbr_max"] = round(min(pbr_hist), 2), round(max(pbr_hist), 2)
    return out


def assemble_etf_inputs(symbol_id: str) -> dict:
    """ETF-specific input snapshot: NAV / 괴리율 / 3M return / net assets /
    underlying index, from the exchange's official row (market/etf.py). No
    statements, no per-share valuation — those don't apply to ETFs."""
    snap = etf.facts(symbol_id) or {}
    return {
        "is_etf": True,
        "etf": snap or None,             # the page says "no facts" for None, not for {}
        "sector": {"sector": None, "industry": None},
        "data_available": {
            "etf_snapshot": bool(snap),
            "nav": snap.get("nav") is not None,
            "aum": snap.get("aum_eokwon") is not None,
        },
    }


def assemble_inputs(symbol_id: str, rows: Optional[list] = None) -> dict:
    """Gather the enriched L1/L2/L3 snapshot.

    Does NOT fetch statements from DART — collection is the daily job's;
    this reads only what is stored or served. Valuation and sector are read
    from the gateway. `rows` passes the statement rows a caller already read.

    Enriched so the dictionary's trend / F-Score / band / sector entries have
    numbers to point at:
      - derived_series : last 8 periods of margins/ROE/debt/YoY (trends)
      - quality        : QoE, Sloan accrual, Altman Z, partial Piotroski F
      - valuation_band : PER/PBR percentile vs the symbol's own history
      - sector         : sector/industry tag (for §E correction) — KR the
                         exchange's index / standard classification, US the
                         broker's industry
    """
    if rows is None:
        rows = statements.rows(symbol_id)
    hist = market_valuation.history(symbol_id, rows)   # one read serves both
    latest_v = market_valuation.latest(symbol_id, hist)
    valuation = {k: v for k, v in latest_v.items() if k != "date"}
    latest = rows[-1] if rows else {}
    prior = fundamental_metrics.find_prior_year(rows, latest.get("period", "")) if latest else None
    derived = fundamental_metrics.compute(latest, prior_year=prior, valuation=valuation)

    quality = {
        "qoe": fundamental_metrics.quality_of_earnings(
            latest.get("operating_cf"), latest.get("net_income")),
        "sloan_accrual": fundamental_metrics.sloan_accrual(
            latest.get("net_income"), latest.get("operating_cf"),
            latest.get("investing_cf"), latest.get("total_assets")),
        "altman_z": fundamental_metrics.altman_z(latest, valuation.get("market_cap")),
        "piotroski_f": fundamental_metrics.piotroski_f(latest, prior),
    } if latest else {}

    tag = sector.read(symbol_id)
    return {
        "valuation": valuation,
        "valuation_date": latest_v.get("date"),   # the close it is computed at
        "financials_latest": latest,
        "latest_period": latest.get("period"),
        "n_periods": len(rows),
        "derived": derived,
        "derived_series": fundamental_metrics.derived_series(rows, last_n=8),
        "quality": quality,
        "valuation_band": _valuation_band(hist, valuation),
        "sector": tag,
        "data_available": {
            "valuation": bool(valuation),
            "financials": bool(latest),
            "sector": bool(tag["sector"]),
        },
    }


def assemble_display(symbol_id: str, name: Optional[str] = None,
                     n_periods_table: int = 8) -> dict:
    """Read-only facts for the UI's DEFAULT fundamental view (no LLM call).

    Mirrors the chart tab's live facts: assemble_inputs() + the raw L2
    statement series so the panel can show a 재무제표 table + metrics + trend
    (and export CSV) the moment the tab opens, before any AI interpretation.
    """
    head = {"symbol_id": symbol_id, "name": name or symbol_id,
            "kind": "fundamental_facts"}
    from ...universe import search as uni_search
    if uni_search.is_etf(symbol_id):
        # ETFs have no statements
        return {**head, "financials_series": [], **assemble_etf_inputs(symbol_id)}
    # One read serves both: the table is the newest `n_periods_table` rows.
    rows = statements.rows(symbol_id)
    series = rows[-n_periods_table:] if n_periods_table > 0 else rows
    return {**head, "financials_series": series, **assemble_inputs(symbol_id, rows)}


def assemble_page(symbol_id: str, name: Optional[str] = None) -> dict:
    """The stock page's 재무 facts (no LLM): assemble_display (an ETF's facts
    included) plus where the symbol sits among its peers. Never raises — a
    failed read or tile comes back as `error` beside what could be read, so
    the tab still opens."""
    try:
        facts = assemble_display(symbol_id, name=name)
    except Exception as e:  # noqa: BLE001 — a missing store must not 500 the tab
        log.warning("fundamental facts %s failed: %s", symbol_id, e)
        return {"kind": "fundamental_facts", "symbol_id": symbol_id, "error": str(e)[:300]}
    try:
        facts["peer"] = peer.percentiles(symbol_id)
    except Exception as e:  # noqa: BLE001 — a tile, not the tab
        facts["peer"] = {"error": str(e)[:200]}
    return facts
