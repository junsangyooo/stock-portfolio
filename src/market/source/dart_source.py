"""DART (OpenDART) — full KR financial statements (L2) for the symbols this
app keeps statements for.

The gateway's disclosure collector carries only the headline accounts
(revenue, operating income, assets, liabilities, equity — no net income, EPS,
cash flows, current items or gross profit), and the quality metrics need all
of them (Piotroski F, Altman Z, Sloan, QoE). So this one call stays here until
the collector carries the full statement. The company code comes from the
collector's table (market/source/stockinfo_source.py), and the fundamental job asks only
when the collector has seen a new periodic report.

Pipeline:
  1. KR 6-digit stock code → DART 8-digit corp_code (the gateway's table)
  2. fnlttSinglAcntAll(corp_code, year, reprt_code, fs_div='CFS'): status 013
     is "no such report", any other non-000 status is a failure and raises
     (a bad key or the daily limit must not read as "no statements")
  3. map accounts → standardized FinancialRow fields: the IFRS account_id
     first, the Korean name second; the receipt number dates the filing

reprt_code → period label:
  11013 → Q1   (1분기보고서)
  11012 → Q2   (반기보고서)
  11014 → Q3   (3분기보고서)
  11011 → FY   (사업보고서, annual)

Interim-report column semantics (verified against 2025-2026 filings of
005930/035420/005070, 2026-07):
  - IS/CIS: thstrm_amount = 3-month (당분기) figure; thstrm_add_amount = YTD.
    → quarterly rows are quarter-only as parsed, no conversion needed.
  - CF: the statement is only presented cumulatively in interim reports —
    thstrm_amount = YTD, thstrm_add_amount = None.
    → derive_quarter_cf() converts Q2/Q3 CF to quarter-only by differencing
      same-year cumulatives, so CF lines up with the 3-month IS figures.
  - BS: point-in-time, no conversion.

API key: env DART_API_KEY (or DART_PERSONAL_API_KEY); falls back to parsing
~/.claude/secrets/.env for local CLI runs (cron sources it on Oracle).
"""
from __future__ import annotations

from datetime import date
from typing import Dict, Iterable, List, Optional

import requests

from .base import FinancialRow
from . import stockinfo_source
from ...core import secrets
from ...core.paths import split_symbol

# reprt_code → (period suffix, ordered list for "latest N")
REPRT = {"11013": "Q1", "11012": "Q2", "11014": "Q3", "11011": "FY"}
REPRT_ORDER = ["11013", "11012", "11014", "11011"]

# Korean account-name patterns per standardized field (matched within sj_div).
# (sj_div set, field, [substrings — first match wins, in order])
_ACCOUNT_RULES = [
    ({"IS", "CIS"}, "revenue", ["매출액", "영업수익", "수익(매출"]),
    ({"IS", "CIS"}, "gross_profit", ["매출총이익"]),
    ({"IS", "CIS"}, "operating_income", ["영업이익"]),
    # 분기/반기 보고서는 '분기순이익'/'반기순이익', 사업보고서는 '당기순이익'.
    # '지배기업 소유주지분'은 귀속분이라 제외 (전체 순이익을 우선).
    ({"IS", "CIS"}, "net_income", ["분기순이익", "반기순이익", "당기순이익"]),
    # 기본주당이익(손실) → EPS. 희석('희석주당이익')은 제외. KR 밸류에이션 산출용.
    ({"IS"}, "eps", ["기본주당이익"]),
    ({"BS"}, "total_assets", ["자산총계"]),
    ({"BS"}, "total_liabilities", ["부채총계"]),
    ({"BS"}, "total_equity", ["자본총계"]),
    ({"BS"}, "current_assets", ["유동자산"]),
    ({"BS"}, "current_liabilities", ["유동부채"]),
    ({"CF"}, "operating_cf", ["영업활동"]),
    ({"CF"}, "investing_cf", ["투자활동"]),
    ({"CF"}, "financing_cf", ["재무활동"]),
]


# IFRS account ids for the balance-sheet totals. Names alone are ambiguous:
# '자본과부채총계' (equity and liabilities = total assets) contains '부채총계'
# and comes first in the filing, so 383 of 884 per-symbol rows stored total
# assets as total liabilities (found 2026-10-14). The id is exact.
_ACCOUNT_IDS = {
    "ifrs-full_Assets": "total_assets",
    "ifrs-full_Liabilities": "total_liabilities",
    "ifrs-full_Equity": "total_equity",
    "ifrs-full_CurrentAssets": "current_assets",
    "ifrs-full_CurrentLiabilities": "current_liabilities",
}

_FINSTATE_URL = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
_NO_DATA = "013"


class DartError(RuntimeError):
    """DART answered with a status that is not 'no such report' — a bad key,
    the daily call limit, a server fault. Never read as an empty filing."""


def _api_key() -> Optional[str]:
    return secrets.get("DART_API_KEY") or secrets.get("DART_PERSONAL_API_KEY")


def _parse_amount(raw) -> Optional[float]:
    """'1,234,567' → 1234567.0; '-' / '' / None → None."""
    if raw is None:
        return None
    s = str(raw).strip().replace(",", "")
    if s in ("", "-", "nan"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def match_accounts(entries: Iterable) -> Dict[str, float]:
    """Run _ACCOUNT_RULES over one statement's rows (dicts carrying
    sj_div / account_id / account_nm / thstrm_amount) → {field: amount}."""
    entries = list(entries)
    fields: Dict[str, float] = {}
    for r in entries:                       # exact ids first
        field = _ACCOUNT_IDS.get(str(r.get("account_id") or "").strip())
        amount = _parse_amount(r.get("thstrm_amount"))
        if field and amount is not None and str(r.get("sj_div") or "").strip() == "BS":
            fields.setdefault(field, amount)
    for r in entries:
        sj = str(r.get("sj_div") or "").strip()
        name = str(r.get("account_nm") or "").strip()
        amount = _parse_amount(r.get("thstrm_amount"))
        if amount is None:
            continue
        for sj_set, field, subs in _ACCOUNT_RULES:
            if field in fields or sj not in sj_set:
                continue
            # '자본과부채총계' holds '부채총계' — a row may come without account_id
            if any(sub in name for sub in subs) and "자본과부채" not in name:
                fields[field] = amount
    return fields


_CF_FIELDS = ("operating_cf", "investing_cf", "financing_cf")


def derive_quarter_cf(rows: List[FinancialRow]) -> None:
    """Convert interim-report CF from cumulative (as filed) to quarter-only.

    Q2 = H1 − Q1, Q3 = 9M − H1, differencing raw cumulatives of the SAME year
    and SAME fs_div (a CFS/OFS mix must not be differenced). When the prior
    cumulative is unavailable the field becomes None — a cumulative left in a
    quarterly row would silently inflate QoE/Sloan/Piotroski downstream.
    Q1 (cum == quarter) and FY (annual vs annual IS) are untouched.
    Mutates rows in place."""
    by_year: Dict[str, Dict[str, FinancialRow]] = {}
    for r in rows:
        p = r.period or ""
        if len(p) >= 6:
            by_year.setdefault(p[:4], {})[p[4:]] = r
    for periods in by_year.values():
        # raw cumulatives captured before any mutation
        raw = {sfx: {f: getattr(row, f) for f in _CF_FIELDS}
               for sfx, row in periods.items()}
        for sfx, prior_sfx in (("Q2", "Q1"), ("Q3", "Q2")):
            row = periods.get(sfx)
            if row is None:
                continue
            prior = periods.get(prior_sfx)
            same_base = prior is not None and prior.fs_div == row.fs_div
            for f in _CF_FIELDS:
                cum = raw[sfx][f]
                prev = raw[prior_sfx][f] if same_base else None
                setattr(row, f,
                        cum - prev if (cum is not None and prev is not None)
                        else None)


class DartSource:
    @staticmethod
    def corp_code(symbol_id: str) -> Optional[str]:
        return (stockinfo_source.dart_corp(symbol_id) or {}).get("corp_code")

    # ── financials ─────────────────────────────────────────────────
    def get_financials(self, symbol_id: str, years: int = 4) -> List[FinancialRow]:
        """Up to `years` of annual + quarterly statements for a KR symbol."""
        if split_symbol(symbol_id)[0] != "KR":
            return []
        corp = self.corp_code(symbol_id)
        if not corp:
            raise DartError(f"no DART corp_code for {symbol_id}")
        this_year = date.today().year
        rows: List[FinancialRow] = []
        for year in range(this_year, this_year - years - 1, -1):
            for reprt in REPRT_ORDER:
                row = self._fetch_one(corp, year, reprt)
                if row is not None:
                    rows.append(row)
        derive_quarter_cf(rows)   # interim CF is filed cumulatively
        return rows

    def _finstate(self, corp: str, year: int, reprt: str,
                  fs_div: str) -> Optional[List[dict]]:
        """One fnlttSinglAcntAll call: the rows, or None for 'no such report'.
        Raises DartError for any other status, and on a network fault."""
        key = _api_key()
        if not key:
            raise DartError("DART API key not found (env or ~/.claude/secrets/.env)")
        j = requests.get(_FINSTATE_URL, timeout=30, params={
            "crtfc_key": key, "corp_code": corp, "bsns_year": year,
            "reprt_code": reprt, "fs_div": fs_div}).json()
        status = j.get("status")
        if status == "000":
            return j.get("list") or None
        if status == _NO_DATA:
            return None
        raise DartError(f"DART {status}: {j.get('message')}")

    def _fetch_one(self, corp: str, year: int,
                   reprt: str) -> Optional[FinancialRow]:
        """Try consolidated (CFS) first; fall back to separate (OFS).

        Companies with no subsidiaries file ONLY 개별재무제표 (OFS) — for them
        CFS returns empty, so without this fallback they yield no financials.
        """
        for fs in ("CFS", "OFS"):
            rows = self._finstate(corp, year, reprt, fs)
            if rows:
                return self._parse(rows, year, reprt, fs)
        return None

    def _parse(self, rows: List[dict], year: int, reprt: str,
               fs_div: str = "CFS") -> Optional[FinancialRow]:
        """Map one report's rows → one FinancialRow, dated by its receipt
        number (rcept_no starts with the receipt day, YYYYMMDD)."""
        fields = match_accounts(rows)
        if not fields:
            return None
        rcept = str(rows[0].get("rcept_no") or "")
        filed = f"{rcept[:4]}-{rcept[4:6]}-{rcept[6:8]}" if rcept[:8].isdigit() else None
        return FinancialRow(
            period=f"{year}{REPRT[reprt]}", fs_div=fs_div,
            report_date=f"{year}-12-31" if reprt == "11011" else "",
            source="dart", filed_at=filed, **fields,
        )
