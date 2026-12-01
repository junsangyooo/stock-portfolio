"""Tests for theme → symbols reverse lookup.

The masking pass is the part worth pinning: without it every mention of
"한화에어로스페이스" also scores "한화", and the discovery agent gets handed a
parent company it was never told about.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from src.core.kst import KST
from src.research.news import reverse
from src.research.news.reverse import _count_masked, _strip_html


def test_longer_name_wins_and_shorter_one_inside_it_is_not_counted():
    entries = [("한화에어로스페이스", "KR:012450"), ("한화", "KR:000880")]
    hits = _count_masked("한화에어로스페이스 수주 확대", entries)
    assert hits == {"KR:012450": 1}


def test_standalone_short_name_still_counts():
    entries = [("한화에어로스페이스", "KR:012450"), ("한화", "KR:000880")]
    corpus = "한화에어로스페이스 수주, 한화 지분 매각"
    hits = _count_masked(corpus, entries)
    assert hits == {"KR:012450": 1, "KR:000880": 1}


def test_repeated_mentions_accumulate():
    entries = [("삼성전자", "KR:005930")]
    hits = _count_masked("삼성전자 실적. 삼성전자 목표주가 상향.", entries)
    assert hits["KR:005930"] == 2


def test_no_match_returns_empty():
    assert _count_masked("반도체 업황 회복", [("삼성전자", "KR:005930")]) == {}


def test_strip_html_flattens_rss_summary():
    raw = '<div class="md"><p>SK하이닉스</p>  <br/>HBM</div>'
    assert _strip_html(raw) == " SK하이닉스 HBM "




def test_hangul_name_inside_a_compound_is_rejected():
    entries = [("디바이스", "KR:187870")]
    assert _count_masked("반도체 사업부인 디바이스솔루션(DS)부문", entries) == {}
    assert _count_masked("DX(디바이스경험) 부문 수익성", entries) == {}


def test_latin_name_inside_a_longer_token_is_rejected():
    entries = [("DGI", "KR:099520")]
    assert _count_masked("월덱스, DGIST와 산학협력 MOU 체결", entries) == {}
    assert _count_masked("DGI, 신규 수주 공시", entries) == {"KR:099520": 1}


def test_korean_particles_still_count_as_a_mention():
    entries = [("삼성전자", "KR:005930")]
    for suffix in ("가", "는", "의", "에서", "와", "만", "측", ""):
        corpus = f"{'삼성전자'}{suffix} 실적 발표"
        assert _count_masked(corpus, entries) == {"KR:005930": 1}, suffix


def test_name_preceded_by_hangul_is_rejected():
    entries = [("디바이스", "KR:187870")]
    assert _count_masked("차세대디바이스 시장", entries) == {}


def test_short_latin_name_in_the_korean_field_is_floored_as_latin(monkeypatch):
    # KR:160550's name_kr is "NEW". Picking the floor by field gave it the
    # 3-char Hangul floor, and it scored on every "NEW" in English prose.
    from src.research.news.reverse import _name_entries
    import src.universe.search as uni

    monkeypatch.setattr(uni, "names", lambda: [("KR:160550", "NEW", None),
                                               ("KR:005930", "삼성전자", None)])
    names = [n for n, _ in _name_entries()]
    assert "NEW" not in names
    assert "삼성전자" in names


def test_us_names_match_without_legal_suffix_and_by_ticker(monkeypatch):
    # Cycle #1: universe says "Broadcom Inc" / "NVIDIA Corporation" but prose
    # says "Broadcom" and "AVGO" — literal match found zero US companies.
    from src.research.news.reverse import _name_entries, _strip_en_suffix
    import src.universe.search as uni

    assert _strip_en_suffix("Broadcom Inc") == "Broadcom"
    assert _strip_en_suffix("Alphabet Inc. Class A") == "Alphabet"
    assert _strip_en_suffix("NVIDIA Corporation") == "NVIDIA"
    assert _strip_en_suffix("Amazon.com Inc") == "Amazon.com"

    monkeypatch.setattr(uni, "names", lambda: [("US:AVGO", None, "Broadcom Inc"),
                                               ("US:F", None, "Ford Motor Company")])
    entries = _name_entries()
    names = {n for n, _ in entries}
    assert {"broadcom inc", "broadcom", "AVGO"} <= names    # US names folded, tickers not
    assert "F" not in names          # 1-letter ticker stays out
    assert "ford motor" in names     # suffix stripped

    corpus = "Broadcom beats estimates; AVGO up 5% after hours"
    hits = _count_masked(corpus, entries)
    assert hits.get("US:AVGO") == 2


def test_a_us_name_ignores_case_and_a_ticker_does_not(monkeypatch):
    """The gateway's US names are SEC's: 'MICROSOFT CORP', 'Tesla, Inc.'."""
    from src.research.news.reverse import _name_entries, _strip_en_suffix
    import src.universe.search as uni

    assert _strip_en_suffix("Tesla, Inc.") == "Tesla"
    assert _strip_en_suffix("NORTHROP GRUMMAN CORP /DE/") == "NORTHROP GRUMMAN"     # SEC's state of incorporation
    assert _strip_en_suffix("Core Scientific, Inc./tx") == "Core Scientific"
    monkeypatch.setattr(uni, "names", lambda: [("US:MSFT", None, "MICROSOFT CORP"),
                                               ("US:TSLA", None, "Tesla, Inc."),
                                               ("US:NOC", None, "NORTHROP GRUMMAN CORP /DE/"),
                                               ("US:TGT", None, "TARGET CORP"),
                                               ("US:COST", None, "COSTCO WHOLESALE CORP /NEW"),
                                               ("KR:000660", "SK하이닉스", None)])
    entries = _name_entries()
    hits = _count_masked("Microsoft·TESLA 급등, Northrop Grumman 수주 — target 가격과 cost 부담, "
                         "SK하이닉스 신고가에 sk하이닉스도", entries)
    # a name must stand capitalised ('target' is no Target), 'cost' is no COST, KR names stay exact
    assert hits == {"US:MSFT": 1, "US:TSLA": 1, "US:NOC": 1, "KR:000660": 1}


# ── "did anything important name this company since?" ─────────────────────

def _signal(title: str, day: str, importance: int) -> None:
    from src.research.news.db import connect
    with connect() as c:
        c.execute(
            "INSERT INTO signals (dedup_key, title, source_id, source_group,"
            " lead_lag, fetched_at, collected_on, importance)"
            " VALUES (?, ?, 's1', 'news', 'lagging', ?, ?, ?)",
            (f"{title}|{day}", title, day + "T09:00:00+09:00", day, importance))
        c.commit()


def _entries(monkeypatch) -> None:
    monkeypatch.setattr(reverse, "_name_entries",
                        lambda: [("삼성전자", "KR:005930"),
                                 ("에스케이하이닉스", "KR:000660")])


def test_only_the_asked_symbols_and_only_important_articles_count(monkeypatch):
    _entries(monkeypatch)
    today = datetime.now(KST).date().isoformat()
    _signal("삼성전자 신규 공장 착공", today, 5)
    _signal("에스케이하이닉스 주가 소폭 상승", today, 2)      # below the floor
    got = reverse.recent_mentions(["KR:005930", "KR:000660"],
                                  days=7, min_importance=4)
    assert got == {"KR:005930": today}


def test_a_symbol_nobody_asked_about_is_not_scanned_for(monkeypatch):
    _entries(monkeypatch)
    today = datetime.now(KST).date().isoformat()
    _signal("삼성전자 신규 공장 착공", today, 5)
    assert reverse.recent_mentions(["KR:000660"], days=7) == {}
    assert reverse.recent_mentions([], days=7) == {}


def test_an_article_older_than_the_window_does_not_count(monkeypatch):
    _entries(monkeypatch)
    old = (datetime.now(KST).date() - timedelta(days=30)).isoformat()
    _signal("삼성전자 사업 재편", old, 5)
    assert reverse.recent_mentions(["KR:005930"], days=7) == {}


def test_the_newest_naming_day_is_the_one_returned(monkeypatch):
    _entries(monkeypatch)
    today = datetime.now(KST).date()
    _signal("삼성전자 수주", (today - timedelta(days=3)).isoformat(), 4)
    _signal("삼성전자 실적", today.isoformat(), 4)
    got = reverse.recent_mentions(["KR:005930"], days=7)
    assert got == {"KR:005930": today.isoformat()}
