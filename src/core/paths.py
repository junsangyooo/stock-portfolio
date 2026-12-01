"""Filesystem layout for stock-portfolio.

  data/portfolio.db                                 — SQLite (ledger: accounts, holdings, trades, cash, snapshots + chat_sessions)
  data/market.db                                    — SQLite (financials, US sector, chart_facts, symbol_themes)
  data/news.db                                      — SQLite (signals, signal_themes, theme_daily/weekly/monthly)
  data/market/quote/last.json                       — last-known quote snapshot
  data/market/kr_factors/{YYYY-MM-DD}.parquet       — whole-market KR factor table (nightly)
  data/universe/us.json                             — the last US listing built here (news names only)
  data/universe/edgar_ciks.json                     — SEC ticker → CIK map (weekly)
  data/analysis/{MARKET}_{CODE}/{YYYYMMDD}.json          — comprehensive analysis results

Bars, quotes, the KR symbol master, ETF facts, KR sectors and KR valuation are
not here: they are read from the stock-information gateway (market/source/stockinfo_source.py).
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

DB_PATH = DATA / "portfolio.db"

# The symbol book: what this app keeps about a symbol regardless of who owns
# it — statements, US sector tags, chart readings and theme membership. The
# account book reads it and does not own it. See src/market/store/db.py.
MARKET_DB_PATH = DATA / "market.db"

# The outside world: collected articles, their theme membership, and the
# daily/weekly/monthly summaries built on top of them. The only book that is
# not about what we own. See src/research/news/db.py.
NEWS_DB_PATH = DATA / "news.db"

UNIVERSE_DIR = DATA / "universe"

MARKET_DIR = DATA / "market"
QUOTE_DIR = MARKET_DIR / "quote"   # last.json only — the rest is market.db

ANALYSIS_DIR = DATA / "analysis"

LOGS_DIR = DATA / "logs"

# Working directory of the chat agent's CLI: kept empty, because the CLI lets
# its built-in read-only commands (head, cat, ls) read anything under the
# working directory. See core/llm.py, tool lockdown.
CHAT_CWD = DATA / "chat_sandbox"
BACKUP_DIR = DATA / "backup"


def ensure_dirs() -> None:
    for d in (DATA, UNIVERSE_DIR, MARKET_DIR, QUOTE_DIR,
              ANALYSIS_DIR, LOGS_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def analysis_dir(symbol_id: str) -> Path:
    """One symbol's stored analyses: data/analysis/{MARKET}_{CODE}/."""
    return ANALYSIS_DIR / symbol_id.replace(":", "_")


def analysis_path(symbol_id: str, yyyymmdd: str) -> Path:
    return analysis_dir(symbol_id) / f"{yyyymmdd}.json"


def split_symbol(symbol_id: str) -> tuple[str, str]:
    """'KR:005930' → ('KR', '005930'). New convention: market = KR | US."""
    market, code = symbol_id.split(":", 1)
    return market.upper(), code
