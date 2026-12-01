"""Whole-market KR factor table — the chat agent's `screen` and the peer
percentiles both read it.

Built once a day from the gateway, after it has the day's rows (cron, 19:10
KST): every listed stock's valuation as the gateway computes it, with its
market, sector and trading value. One parquet per trading day under
data/market/kr_factors/ (the pykrx tables of before sit in screener/KR/ with
other columns, and are not read). Building it is ~3 minutes of reads (the gateway
computes valuation one symbol at a time), so a reader never builds — it takes
the newest table.

Columns: name, market (KOSPI | KOSDAQ | KONEX), sector, per, pbr, psr, eps,
div (배당수익률 %), mcap_eok (시가총액 억원), value_eok (거래대금 억원).
Index = 6-digit code. PER and EPS stay empty until the gateway's disclosure
collector carries net income.
"""
from __future__ import annotations

import json
import logging
import sys

import pandas as pd

from ..core.paths import MARKET_DIR
from .source import stockinfo_source
from . import sector


SCREENER_DIR = MARKET_DIR / "kr_factors"
COLUMNS = ["name", "market", "sector", "per", "pbr", "psr", "eps", "div",
           "mcap_eok", "value_eok"]


def build(day: str | None = None) -> tuple[str, pd.DataFrame]:
    """The table for `day` (default: the gateway's newest session), written
    to its parquet. Raises when the gateway has no rows for the day."""
    si = stockinfo_source.client()
    day = day or si.kr_latest_day()
    rows = si.kr_market(day, "stock") if day else []
    if not rows:
        raise RuntimeError(f"the gateway has no KR stock rows for {day}")
    sectors = sector.kr_labels()
    out = []
    for r in rows:
        v = si.kr_valuation(f"KR:{r['code']}", day) or {}
        ni = (v.get("inputs") or {}).get("net_income_ttm")
        shares = r.get("shares")
        out.append({
            "code": r["code"], "name": r.get("name"),
            "market": stockinfo_source.KR_MARKET.get(r.get("market") or "", r.get("market")),
            "sector": sectors.get(r["code"]),
            "per": v.get("per"), "pbr": v.get("pbr"), "psr": v.get("psr"),
            "eps": ni / shares if ni is not None and shares else None,
            "div": v.get("div_yield"),
            "mcap_eok": round(r["mktcap"] / 1e8) if r.get("mktcap") else None,
            "value_eok": round(r["value"] / 1e8, 1) if r.get("value") is not None else None,
        })
    df = pd.DataFrame(out).set_index("code")[COLUMNS]
    df = df.astype({c: "float64" for c in COLUMNS[3:]})
    SCREENER_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SCREENER_DIR / f".{day}.parquet.tmp"
    df.to_parquet(tmp)
    tmp.replace(SCREENER_DIR / f"{day}.parquet")
    return day, df


def load() -> tuple[str, pd.DataFrame]:
    """The newest table: (YYYY-MM-DD, frame). Raises when none was built."""
    files = sorted(SCREENER_DIR.glob("*.parquet")) if SCREENER_DIR.exists() else []
    if not files:
        raise RuntimeError("no KR screener table yet — the nightly job "
                           "(python -m src.market.screener) has not run")
    return files[-1].stem, pd.read_parquet(files[-1])


def newest_day() -> str | None:
    files = sorted(SCREENER_DIR.glob("*.parquet")) if SCREENER_DIR.exists() else []
    return files[-1].stem if files else None


def main() -> int:
    """Cron entry: one JSON line, like every other job, so the sources page
    reads it."""
    logging.basicConfig(level=logging.INFO)
    try:
        day, df = build()
        print(json.dumps({"date": day, "tickers": len(df),
                          "with_pbr": int(df["pbr"].notna().sum()),
                          "with_per": int(df["per"].notna().sum()), "error": None}))
        return 0
    except Exception as e:  # noqa: BLE001 — cron convention: non-zero + message
        print(json.dumps({"date": None, "tickers": 0, "error": str(e)[:300]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
