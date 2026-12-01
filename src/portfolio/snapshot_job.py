"""Daily snapshot job — the record of each account's assets for the day.

The scheduled closes write the day's snapshot; a page view only fills a day
they have not written yet (service.aggregate → write_if_absent). This job
values every account at each held symbol's close on its market's latest
finished session (service.closing_prices, from the gateway's daily bars) and
records it (service.record_snapshot), replacing whatever a view or the earlier
close wrote — so the day's row is the latest close, not the last visit. It
also refreshes the quote cache once, which doubles as a daily check that the
gateway's quote path answers.

Runs after the gateway has the close on file (deploy/portfolio.cron): 07:00
KST after the US close (its bars land from about 06:20 KST), and 19:00 and
20:00 KST after the KR close — the exchange's same-day rows land at 18:30, and
the gateway asks again an hour later when that answer is late or empty.
Exits 0 on partial success (at least one account recorded), non-zero only if
every account failed — same convention as the other jobs.

Usage:
  python -m src.portfolio.snapshot_job
"""
from __future__ import annotations

import json
import sys

from ..market import quotes
from . import service
from .store import account_store, holding_store

_QUOTE_MAX_AGE_S = 600  # cron context: anything from the last 10min is fine


def main() -> int:
    accounts = account_store.list_all()
    held = sorted(holding_store.all_symbol_ids())
    # A symbol without a close is named, not swallowed: its currency is not
    # written (a sum missing a holding is not that day's assets).
    closes, no_close = service.closing_prices(held)
    stale: dict = {}
    warmed = quotes.warm(held, _QUOTE_MAX_AGE_S, failed=stale)

    ok, failed, partial = [], [], []
    for acc in accounts:
        aid = acc["account_id"]
        try:
            res = service.record_snapshot(aid, closes)
            if res["missing"]:
                partial.append(aid)  # a priceless holding: that currency is not written
            else:
                ok.append(aid)       # every currency written (or an empty account)
        except Exception as e:
            failed.append({"account_id": aid, "error": str(e)})

    print(json.dumps({
        "accounts_ok": ok, "accounts_failed": failed,
        "accounts_without_snapshot": partial,
        "symbols": len(held),
        "closes": len(closes),
        "closes_missing": [f"{sid}: {why}" for sid, why in sorted(no_close.items())],
        "quotes_fresh": sum(1 for q in warmed.values() if q is not None),
        "quotes_stale": [f"{sid}: {why}" for sid, why in sorted(stale.items())],
    }, ensure_ascii=False))
    return 0 if ok or not accounts else 1


if __name__ == "__main__":
    sys.exit(main())
