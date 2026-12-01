"""SQLite for the symbol book — data/market.db.

The second book. portfolio.db holds one person's accounts, and this holds
what this app keeps about a *symbol* regardless of who owns it: statements,
US sector tags, chart readings and theme membership. The account book reads
it and does not own it.

Not here, because the stock-information gateway already keeps them
(market/source/stockinfo_source.py): bars, quotes, the symbol master, ETF facts, KR sectors
and KR valuation. Tables this app used to fill with copies of those (ohlcv,
valuation, etf) are no longer created; an existing file keeps them until
they are dropped on purpose.

Why one file and not kr.db + us.db: `symbol_id` is market-agnostic
(`KR:` | `US:`) and the queries that matter cross markets. Splitting by market
would push a market branch back into every read path for no gain.

The other books are WAL and so is this one — cron pipelines write it while
the dashboard reads.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from ...core import paths

SCHEMA = """
-- One row per reporting period. A re-fetch of the same period overwrites
-- (restatements). filed_at is the disclosure receipt date — the column the
-- event-driven refresh keys off, so "is our copy older than the filing?" is
-- answerable without calling DART/EDGAR.
CREATE TABLE IF NOT EXISTS financials (
  symbol_id         TEXT NOT NULL,
  period            TEXT NOT NULL,      -- '2024Q3' | '2024FY'
  fs_div            TEXT,               -- CFS | OFS
  report_date       TEXT,
  source            TEXT,               -- dart | edgar (older rows: dart-multi | yfinance)
  filed_at          TEXT,               -- ISO date of the disclosure itself
  revenue REAL, gross_profit REAL, operating_income REAL, net_income REAL,
  eps REAL, total_assets REAL, total_liabilities REAL, total_equity REAL,
  current_assets REAL, current_liabilities REAL,
  operating_cf REAL, investing_cf REAL, financing_cf REAL,
  PRIMARY KEY (symbol_id, period)
);

CREATE TABLE IF NOT EXISTS sector (
  symbol_id   TEXT PRIMARY KEY,
  sector      TEXT,
  industry    TEXT,
  source      TEXT,
  updated_at  TEXT NOT NULL
);

-- Deterministic chart readings for one symbol on one trading day: every
-- indicator's state and value across daily/weekly/monthly, plus the structure
-- detections. No score, no label, no LLM — judgment reads this, it does not
-- live here.
--
-- `date` is the last CLOSED daily bar, not the day we computed it. Run the
-- analysis three times on a Saturday and it is one row, which is what makes
-- "same day overwrites" mean anything.
--
-- `facts` is JSON rather than 90 columns (15 indicators x 3 timeframes x
-- state/value, plus 9 structure blocks): adding an indicator would otherwise
-- be a migration. Query it with json_extract, and add an expression index on
-- the specific path if a cross-sectional screen ever proves slow.
CREATE TABLE IF NOT EXISTS chart_facts (
  symbol_id       TEXT NOT NULL,
  date            TEXT NOT NULL,          -- 'YYYY-MM-DD', last closed bar
  facts           TEXT NOT NULL,          -- JSON {timeframes, structure}
  engine_version  TEXT NOT NULL,
  built_at        TEXT NOT NULL,
  PRIMARY KEY (symbol_id, date)
);
CREATE INDEX IF NOT EXISTS idx_chart_facts_date ON chart_facts(date);

-- Theme membership is a property of the symbol, not of an account. It lived
-- in portfolio.db as `holding_themes`; here a reader gets it without opening
-- an account book.
CREATE TABLE IF NOT EXISTS symbol_themes (
  symbol_id   TEXT NOT NULL,
  theme_id    TEXT NOT NULL,
  relation    TEXT NOT NULL,            -- 'primary' | 'related'
  weight      REAL NOT NULL DEFAULT 1.0,
  source      TEXT NOT NULL DEFAULT 'auto',
  updated_at  TEXT NOT NULL,
  PRIMARY KEY (symbol_id, theme_id)
);
CREATE INDEX IF NOT EXISTS idx_symbol_themes_theme ON symbol_themes(theme_id);
"""

# Keyed by path, not a bare bool: tests point MARKET_DB_PATH at a tmp file and
# a process-wide flag would leave the new file schemaless.
_initialized: set = set()


def _init_once(conn: sqlite3.Connection, path) -> None:
    if path in _initialized:
        return
    conn.executescript(SCHEMA)
    conn.commit()
    _initialized.add(path)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    # Read the path at call time — `paths` is import-light, so a test can
    # redirect it without dragging in the whole market package.
    path = paths.MARKET_DB_PATH
    paths.ensure_dirs()
    conn = sqlite3.connect(path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        _init_once(conn, path)
        yield conn
    finally:
        conn.close()
