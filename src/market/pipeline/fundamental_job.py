"""Fundamental collection for a given set of symbols: the KR statements the
gateway does not serve (DART, when a new periodic report was filed). A US
symbol's statements and sector, and every KR sector, are the gateway's.

Statements change only on quarterly disclosure, so once a day is plenty; this
runs at 06:10 KST. It only collects (DART → market.db); judgment is the
comprehensive analysis (src/research/analyze), which reads what is stored.

Usage:
  python -m src.market.pipeline.fundamental_job --symbols KR:005930,US:NVDA [--years 4]

Designed for cron — exits 0 on partial success, non-zero only if every symbol
failed.
"""
from __future__ import annotations

import argparse
import json
import sys

from ...core import kst
from . import fundamental_backfill


def run(symbols, years: int = 4) -> dict:
    """Statements for each symbol.

    `symbols` is required. This module belongs to the shared market layer and
    does not get to ask an account book what it holds — whoever schedules the
    job supplies the list (src/portfolio/supply_job.py for the human accounts).
    """
    symbols = list(symbols)
    results, ok = [], 0
    for sid in symbols:
        try:
            results.append(fundamental_backfill.fill_one(sid, years=years))
            ok += 1
        except Exception as e:  # noqa: BLE001 — keep going, report per-symbol
            results.append({"symbol_id": sid, "fatal": str(e)[:200]})
    return {"date": kst.today(), "total": len(symbols), "ok": ok,
            "failed": [r["symbol_id"] for r in results if "fatal" in r],
            "results": results}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", required=True,
                    help="comma-separated symbol_ids")
    ap.add_argument("--years", type=int, default=4, help="years of financials to fetch")
    args = ap.parse_args()

    symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    summary = run(symbols, years=args.years)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    # non-zero only if there were symbols and none succeeded
    return 0 if (summary["total"] == 0 or summary["ok"] > 0) else 1


if __name__ == "__main__":
    sys.exit(main())
