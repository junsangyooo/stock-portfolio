"""Where a symbol's numbers sit among its peers.

PER 12 is not cheap or expensive on its own — it is one or the other relative
to the companies it competes with. Without that comparison every valuation
judgment is made against remembered absolutes ("PER under 15 is cheap"),
which is how a Korean utility and a US software company end up judged by the
same yardstick.

Peers = the same sector in the whole-market KR table (market/screener.py: every
listed stock, one day, the exchange's valuation and the gateway's PSR). Falls back to the whole
market when the sector is unknown or too thin to mean anything — and says so,
because a percentile computed against 4 companies is noise wearing a number.

US symbols have no peer table: there is no whole-market US table (the
gateway's US statements cover the symbols apps registered).
"""
from __future__ import annotations

import pandas as pd

from ..core.paths import split_symbol
from . import screener

# Below this a percentile is not worth reporting: with 12 peers each one moves
# the rank by 8 points.
_MIN_PEERS = 12

# metric → (table column, scale to the unit the pages show)
_METRICS = {"per": ("per", 1), "pbr": ("pbr", 1), "psr": ("psr", 1),
            "div_yield": ("div", 1), "market_cap": ("mcap_eok", 1e8)}

# For these, a LOW value is the cheap end; the percentile is reported as-is and
# the caller is told which direction "high" means.
_LOWER_IS_CHEAPER = {"per", "pbr", "psr"}


def percentiles(symbol_id: str) -> dict:
    """This symbol's valuation percentile within its peer group.

    Returns {metric: {value, percentile, median, n}} plus how the peer group
    was chosen. A metric the symbol has no value for is omitted rather than
    reported as zero.
    """
    market, code = split_symbol(symbol_id)
    if market != "KR":
        return {"error": "동종 비교 자료가 없어요(미국 종목)"}
    day, df = screener.load()
    if code not in df.index:
        return {"error": "no valuation for this symbol"}
    mine = df.loc[code]
    sector = mine["sector"] if isinstance(mine["sector"], str) and mine["sector"] else None
    peers, basis = (df[df["sector"] == sector], f"KR · {sector}") if sector else (df, "KR 전체")
    if len(peers) < _MIN_PEERS and sector:
        peers, basis = df, "KR 전체"

    out: dict = {}
    for m, (col, scale) in _METRICS.items():
        value = mine[col]
        if pd.isna(value):                         # the symbol has none
            continue
        # A negative ratio (a loss-making PER) is not "cheap" — those are
        # dropped rather than ranked at the bottom.
        vals = peers[col].dropna()
        if m in _LOWER_IS_CHEAPER:
            vals = vals[vals > 0]
        vals = sorted(vals.tolist())
        if len(vals) < _MIN_PEERS:
            continue
        below = sum(1 for v in vals if v < value)
        out[m] = {
            "value": round(float(value) * scale, 4),
            "percentile": round(100.0 * below / len(vals), 1),
            "median": round(vals[len(vals) // 2] * scale, 4),
            "n": len(vals),
        }

    return {
        "symbol_id": symbol_id,
        "basis": basis,
        "asof": day,
        "metrics": out,
        "note_ko": ("percentile 은 낮을수록 동종 대비 값이 작다는 뜻. "
                    "per·pbr·psr 은 낮은 쪽이 저평가, div_yield·market_cap 은 "
                    "높은 쪽이 크다. 적자(음수 비율) 종목은 순위에서 제외했다. "
                    "비교 대상은 같은 날 상장 종목 전체의 밸류에이션이다."),
    }
