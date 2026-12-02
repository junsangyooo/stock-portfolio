"""Exchange sessions from the gateway's calendar — a weekday holiday is not '장중'."""
import sqlite3
from datetime import datetime

from src.core.kst import KST
from src.market import calendar
from tests.fake_gateway import cal_day


def test_weekday_holidays_are_closed_all_day(gateway):
    gateway.calendar_rows["KR"] = [cal_day("2026-10-08", "09:00", "15:30"), cal_day("2026-10-09")]   # 한글날
    s = calendar.state("KR", datetime(2026, 10, 9, 10, 0, tzinfo=KST))
    assert s["phase"] == "closed" and s["last_session"] == "2026-10-08"
    assert (s["open"], s["close"]) == (None, None) and s["holidays"] == ["2026-10-09"]
    gateway.calendar_rows["US"] = [cal_day("2026-11-26", market="US")]                            # Thanksgiving
    assert calendar.state("US", datetime(2026, 11, 27, 0, 0, tzinfo=KST))["phase"] == "closed"


def test_phases_and_the_session_a_label_names(gateway):
    s = calendar.state("KR", datetime(2026, 10, 14, 8, 10, tzinfo=KST))
    assert s["phase"] == "pre" and s["last_session"] == "2026-10-13"   # before the open: yesterday
    assert calendar.state("KR", datetime(2026, 10, 14, 15, 40, tzinfo=KST))["last_session"] == "2026-10-14"
    us = calendar.state("US", datetime(2026, 10, 14, 23, 0, tzinfo=KST))   # 10:00 New York
    assert us["phase"] == "open" and us["last_session"] == "2026-10-14"


def test_the_last_session_steps_back_over_a_long_holiday(gateway):
    gateway.calendar_rows["KR"] = [cal_day(d) for d in ("2026-09-24", "2026-09-25")]   # 추석
    s = calendar.state("KR", datetime(2026, 9, 28, 8, 0, tzinfo=KST))                  # Monday before the open
    assert s["last_session"] == "2026-09-23" and s["holidays"] == ["2026-09-24", "2026-09-25"]


def test_late_open_and_early_close_move_the_phase(gateway):
    gateway.calendar_rows["KR"] = [cal_day("2026-11-19", "10:00", "16:30")]   # 수능
    s = calendar.state("KR", datetime(2026, 11, 19, 9, 30, tzinfo=KST))
    assert s["phase"] == "pre" and (s["open"], s["close"]) == ("10:00", "16:30")
    assert s["last_session"] == "2026-11-18"
    assert calendar.state("KR", datetime(2026, 11, 19, 16, 0, tzinfo=KST))["phase"] == "open"
    gateway.calendar_rows["US"] = [cal_day("2026-11-27", "09:30", "13:00", market="US")]
    s = calendar.state("US", datetime(2026, 11, 28, 3, 30, tzinfo=KST))     # 27th 13:30 New York
    assert s["phase"] == "post" and s["close"] == "13:00"


def test_a_day_the_calendar_lacks_is_a_weekday_session_at_the_regular_hours(gateway):
    s = calendar.state("KR", datetime(2026, 10, 9, 10, 0, tzinfo=KST))     # 한글날, but no row
    assert s["phase"] == "open" and (s["open"], s["close"]) == ("09:00", "15:30")
    assert calendar.state("KR", datetime(2026, 10, 11, 10, 0, tzinfo=KST))["phase"] == "closed"   # Sunday


def test_an_unreadable_calendar_falls_back_instead_of_failing(gateway, monkeypatch):
    def broken(*a, **k):
        raise sqlite3.DatabaseError("file is not a database")
    monkeypatch.setattr(gateway, "market_calendar", broken)
    s = calendar.state("KR", datetime(2026, 10, 14, 15, 40, tzinfo=KST))
    assert s["phase"] == "post" and s["last_session"] == "2026-10-14" and s["holidays"] == []
