"""Retries, nightly resume and gap detection: the three ways days went missing unnoticed."""

from datetime import UTC, date, datetime, timedelta

import pytest
import requests

from uk_tenders_ingest.__main__ import _default_nightly_window
from uk_tenders_ingest.compile import _num
from uk_tenders_ingest.config import Settings
from uk_tenders_ingest.gaps import confirm, find_gaps, suspect_days
from uk_tenders_ingest.http_client import get_json


class Resp:
    status_code = 200
    text = ""

    def __init__(self, body):
        self.body = body
        self.headers = {}

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


class Session:
    def __init__(self, *steps):
        self.steps = list(steps)

    def get(self, *_a, **_k):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_timeout_and_broken_json_are_retried():
    s = Session(requests.ReadTimeout("slow"), Resp(ValueError("Expecting ','")), Resp({"ok": 1}))
    assert get_json("u", session=s, sleep=lambda _: None) == {"ok": 1}


def test_retries_are_bounded():
    s = Session(*[requests.ReadTimeout("slow")] * 3)
    with pytest.raises(requests.ReadTimeout):
        get_json("u", session=s, sleep=lambda _: None, max_retries=2)


def test_nightly_resumes_from_last_success():
    settings = Settings.from_env()
    last = datetime.now(UTC) - timedelta(days=4)
    frm, _ = _default_nightly_window(settings, last)
    assert frm == (last - timedelta(minutes=settings.nightly_lookback_minutes)).strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    recent, _ = _default_nightly_window(settings, datetime.now(UTC) - timedelta(hours=1))
    assert recent[:16] == _default_nightly_window(settings)[0][:16]


def test_amounts_fit_bigquery_numeric():
    assert _num(2969215.9800000004) == 2969215.98
    assert _num("12.5") == 12.5
    assert _num("nan") is None and _num("inf") is None and _num(None) is None


START, END = date(2026, 6, 1), date(2026, 6, 15)
COUNTS = {START + timedelta(days=i): 400 for i in range(14)} | {
    date(2026, 6, 6): 1, date(2026, 6, 7): 1, date(2026, 6, 13): 3, date(2026, 6, 14): 3,
}


def test_missing_weekday_is_suspect_but_weekends_are_not():
    counts = {d: n for d, n in COUNTS.items() if d != date(2026, 6, 10)}
    assert suspect_days(counts, START, END) == [date(2026, 6, 10)]
    assert suspect_days(COUNTS, START, END) == []


def test_long_hole_does_not_lower_the_baseline():
    counts = {date(2026, 6, 1): 400}
    assert len(suspect_days(counts, START, END)) == 9


class Upstream:
    def __init__(self, n):
        self.n = n

    def iter_releases(self, *_):
        return iter([{}] * self.n)


def test_bank_holiday_is_not_a_gap_when_source_agrees():
    day = date(2026, 6, 10)
    assert not confirm(day, 14, Upstream(14))
    assert confirm(day, 1, Upstream(463))
    assert find_gaps(COUNTS | {day: 1}, START, END, Upstream(1)) == []
