# stock-portfolio

A self-hosted stock research and portfolio tracking app I build and run for my own investing.

It follows several of my own brokerage accounts across Korean and US markets, keeps a daily record
of holdings, P&L and trades, and puts market data, financial statements, chart structure and news
next to each holding. On top of that, LLM calls turn the collected data into a per-symbol analysis,
daily news briefings by theme, and a chat assistant that can look things up in the account and the
market on its own.

It is a personal project, not a product: every account in it is one of mine, each is PIN-locked,
and the code is shaped around one person's workflow.

---

## What it does

- **Portfolio book** — holdings, cash, trade history and daily asset snapshots per account, in KRW
  and USD, with P&L against live quotes.
- **Market data** — daily OHLCV, quotes, financial statements, valuation, sector tags and ETF facts
  for Korean and US symbols, with a symbol master covering KOSPI, KOSDAQ, KONEX, KR ETFs, NASDAQ,
  NYSE and AMEX — read from a shared market-data gateway on the same host.
- **Chart engine** — 15 technical indicators across trend, momentum, volatility and volume, plus
  structure detection (swing extrema, support/resistance levels, trendlines, divergences,
  patterns) on daily, weekly and monthly bars, with a guard against reading unfinished bars.
- **Fundamentals** — standardized statements, derived trend series, quality scores
  (Piotroski F, Altman Z, Sloan accruals, earnings quality), valuation bands and peer percentiles
  within the same sector.
- **News pipeline** — collects articles from a curated set of feeds, tags them to themes, and
  compresses them into daily, weekly and monthly summaries per theme.
- **Comprehensive analysis** — one LLM call per symbol that reads chart, fundamentals and news
  together and returns a verdict, target and invalidation levels, and a counter-case.
- **Chat** — a per-account assistant that answers questions by calling a small, read-only
  lookup CLI (holdings, trades, quotes, charts, fundamentals, news, screeners).

## Architecture

```
                         ┌───────────────────────────────────────────┐
  Browser  ── HTTPS ──▶  │  Cloudflare  ──▶  nginx  ──▶  FastAPI     │   Oracle Cloud VM (ARM)
                         │                              (uvicorn)    │
                         └──────────────────────────────────┬────────┘
                                                            │
        ┌───────────────────────────────────────────────────┼──────────────────┐
        │  app layer                                        ▼                  │
        │    portfolio   accounts · holdings · trades · snapshots · chat       │
        │    api         routing only                                          │
        │    dashboard_web  server-rendered pages + shared CSS/JS              │
        └───────────────────────────────┬──────────────────────────────────────┘
                                        │ reads (never the other way)
        ┌───────────────────────────────▼──────────────────────────────────────┐
        │  shared layer                                                        │
        │    universe   symbol master (KR + US, from the gateway)              │
        │    market     gateway reads · statements · stores · pipelines       │
        │    research   chart · fundamental · news · analyze                   │
        │    core       paths · secrets · LLM backends · jobs · backup · usage │
        └───────────────┬───────────────────────────────┬──────────────────────┘
                        │                               │
              SQLite books (WAL)                   LLM backends
          portfolio.db · market.db · news.db    claude -p  ·  local llama.cpp
```

**Dependencies point one way.** The app layer may read the shared layer; the shared layer never
reads an account. Market data, research and analysis take a list of symbols and know nothing
about who holds them, so one stored analysis serves every account. `tests/test_layering.py`
walks the AST of every module and fails the build if an import goes the wrong way
(`core ← universe · market · research ← portfolio ← api ← dashboard_web`).

**Three databases, each with one owner.** `portfolio.db` is the account book and belongs to the
app. `market.db` and `news.db` are shared facts any layer can read. All three are SQLite in WAL
mode, backed up nightly with `VACUUM INTO` and an integrity check before the copy replaces the
previous one.

**One gateway for market data.** Bars, intraday bars, quotes, the trading calendar, the symbol
master, ETF facts, sectors, valuation and US statements come from stock-information, a separate
service on the same host that owns every exchange, broker, SEC and FX connection with its keys and
rate limits. The app reads its files read-only through its client
(`src/market/source/stockinfo_source.py` is the only module that imports it), the last price it
received included, and asks its local address only for live quotes, minute bars and US symbols it
has not seen yet; nothing is copied into this app's databases. The one source the app
still calls itself is OpenDART, for the full KR statements of the symbols it holds, and only when
the gateway's disclosure list shows a new periodic report.

**Scheduled jobs do the collecting; the web process only reads.** Cron runs the news cycle,
statements, closing snapshots once each market's close is on file, the nightly KR factor table
and the evening analysis batch. The schedule lives in `deploy/portfolio.cron` and is installed
between markers so it can share a crontab with other apps.

## AI layer

| Task | Engine | Notes |
|---|---|---|
| Comprehensive analysis | Claude via `claude -p` (Sonnet 5.5) | One call sees chart, fundamentals and news at once |
| Article enrichment | Claude via `claude -p` (Haiku 5.5); local Qwen on KST weekends | Summary, importance, novelty and themes in one batched call |
| Daily theme briefing | Local Qwen on llama.cpp, Haiku fallback | Reads already-compressed one-line summaries |
| Weekly / monthly roll-ups | Local Qwen on llama.cpp, Haiku fallback | One call per theme over the layer below |
| Symbol → theme tagging | Claude via `claude -p` (Sonnet 5.5) | ETFs are mapped by a deterministic name rule instead |
| Account chat | Claude via `claude -p` (Opus 5.5) | Multi-turn, resumable sessions, tool use through a lookup CLI |

Design choices that shape the AI layer:

- **CLI, not a paid API.** Judgment calls run through the `claude -p` subprocess on a
  subscription; mechanical summarization runs on an open-weight model served by llama.cpp on the
  same host. Every call's token usage is appended to a JSONL log, so spend can be traced by stage.
- **One call over all domains.** The analysis is deliberately not split into chart, fundamental
  and news calls merged afterwards: evidence has to meet before the judgment, not after.
- **Deterministic inputs, shallow validation.** Indicators, structure, fundamentals and peer
  percentiles are computed in Python and handed to the model as `{id, reference, data, status}`
  envelopes. Output enums are coerced and numbers clamped, but a missing level stays missing;
  nothing is invented to fill a gap.
- **Re-analyze only on change.** A symbol is re-analyzed when price crosses a stored level, a new
  filing lands, high-importance news names the company, the price moves enough, or the result
  ages out — not every symbol every day.
- **Scored afterwards.** `research/analyze/score.py` checks stored analyses against what the price
  did over 5, 10 and 20 trading days, so prompt changes can be compared by numbers.
- **Compression flows one way.** Articles → daily → weekly → monthly. Upper layers never re-read
  the layer two below, which keeps long-term memory a fixed size.
- **Long calls run in the background.** Analysis and chat turns run on in-process background jobs;
  the browser polls a job id instead of holding a request open past proxy limits.
- **The chat is sandboxed to one account.** The assistant may run exactly one command family, from
  an empty working directory, and its account binding is signed by the server. No command takes an
  account id, credential-shaped environment variables are stripped from the subprocess, and the
  CLI session transcripts are wiped nightly.

## Data and APIs

| Data | Source |
|---|---|
| KR daily bars (adjusted), symbol master, ETF NAV, net assets and class, sectors, valuation | The gateway (KRX official API and web data, DART disclosures) |
| Live quotes, intraday bars, US daily bars, US symbol master and industry, US conditional screener | The gateway (Korea Investment & Securities Open API) |
| Trading calendar (holidays, late opens, early closes) | The gateway (the broker's KR holiday query, NYSE rules) |
| US financial statements (XBRL facts) | The gateway (SEC EDGAR `companyfacts`) |
| KR financial statements (full) | OpenDART API |
| News and research | A curated set of feeds across 23 themes |
| Alerts | Discord webhook |

A source that fails raises instead of returning an empty frame, so a dead source never looks like
a symbol with no data, and a gateway that cannot be reached shows on the sources page. KR
valuation is what the exchange publishes (PER, PBR, EPS, dividend yield; the PSR is the gateway's
own), read through the gateway; US valuation is computed here from the gateway's EDGAR statements
and closes.

## Stack

- **Backend:** Python 3, FastAPI, Uvicorn, Pydantic, pandas, NumPy, SciPy, PyArrow (parquet caches),
  SQLite
- **Data clients:** the gateway's standard-library client, requests, httpx
- **AI:** Claude Code CLI (`claude -p`, Haiku / Sonnet / Opus 5.5), llama.cpp in Docker serving Qwen
- **Frontend:** server-rendered HTML with vanilla JS and CSS, hand-drawn SVG charts, design tokens
  exported from Figma into `theme.json`, Pretendard variable font, Lucide icons — no build step
- **Infra:** Oracle Cloud ARM VM, systemd, nginx, Cloudflare (proxy + TLS), cron, logrotate
- **Tests:** pytest

## Security

- Every account requires a 6-digit PIN at creation; an account without one is closed. PINs are
  hashed with a server-side secret, sessions are signed cookies scoped to one account, and every
  authorization failure is a plain 403.
- Opening a new account also takes the owner's creation key, typed once in the add dialog; after
  that the account's own PIN is all it needs. The key is set on the server with
  `python -m src.portfolio.security set-create-key` and kept as a secret-salted hash. Until it is
  set, no account can be created from the site, and five wrong keys close creation for 15 minutes.
- nginx only accepts traffic that arrives through Cloudflare; the app listens on localhost only.
- Each response carries a strict Content-Security-Policy with a per-request nonce; pages have no
  inline `style` or `on*` handlers and no static file mount.
- The systemd unit unsets credentials the web process does not need and hides the secrets folder
  with `InaccessiblePaths=`.
- Tests block real network calls, webhooks and model calls by default.

## Repository layout

```
stock-portfolio/
├── deploy/            deploy.sh · systemd unit · nginx config · crontab block · logrotate · icon builder
├── src/
│   ├── core/          paths · KST time · secrets · LLM backends · jobs · usage · backup
│   ├── universe/      symbol master search (the gateway's)
│   ├── market/        gateway reads · DART · stores · statements job · factor table · peers
│   ├── research/
│   │   ├── chart/        indicators/ · structure/ · multi-timeframe engine
│   │   ├── fundamental/  statement assembly and quality metrics
│   │   ├── news/         fetch/ · enrich · mapping · daily · roll-ups · reverse lookup
│   │   └── analyze/      inputs · prompt · engine · due · score
│   ├── portfolio/     store/ · service · security · chat/ · supply and snapshot jobs
│   ├── api/           routers: universe · accounts · market · analysis · chat
│   └── dashboard_web/ server.py · static/ (news, account, sources pages and fragments)
└── tests/             mirrors src/, plus layering, deploy and UI invariant tests
```

## Pages

| Page | Path | Content |
|---|---|---|
| News | `/` | Mood by theme, today's key points, news flow |
| Account | `/a/{account_id}` | Holdings with verdict badges, per-symbol analysis, trade history, chat |
| Sources | `/sources` | Health of each data source and scheduled job |

The server injects theme tokens, `shared.css` and `shared.js` into each page and inlines its
fragments through `<!--#include …-->`. UI tests enforce the rules mechanically: no color or font
size literals outside the tokens, mobile-first breakpoints, a fixed set of button styles.

## API

```
/api/universe/*     symbol search
/api/accounts/*     holdings · trades · cash · snapshots · chat     (account cookie)
/api/market/*       OHLCV · quotes
/api/analysis/*     comprehensive analysis · chart · fundamentals · news
```

## Running locally

```bash
uv venv .venv && source .venv/bin/activate
uv pip install -r requirements.lock.txt
set -a && source ~/.claude/secrets/.env && set +a     # DART and Discord keys

python -m src.dashboard_web.server --port 8888
```

Market data needs the gateway: its client is imported from `STOCKINFO_APP`
(default `/home/ubuntu/stock-information/app`), and its files are read from the folder next to it.
Without it the pages open but show no bars or quotes.

Tests run from the same environment in another shell; they replace the gateway with an
in-memory fake (`tests/fake_gateway.py`) and need neither it nor the network:

```bash
pytest tests/
```

The analysis and chat features need the `claude` CLI signed in; the daily and roll-up summaries
need a llama.cpp server on `LOCAL_LLM_URL` (default `http://127.0.0.1:8080`).

## Deploying

The laptop is the source of truth and the server only pulls.

```bash
./deploy/deploy.sh               # push → server pull → DB backup
./deploy/deploy.sh dashboard     # + restart the service and health-check
./deploy/deploy.sh rollback      # back to the commit before the last deploy
```
