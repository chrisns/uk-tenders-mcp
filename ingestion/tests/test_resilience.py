"""Retries, nightly resume and gap detection: the three ways days went missing unnoticed."""

from datetime import UTC, date, datetime, timedelta

import pytest
import requests

from uk_tenders_ingest.__main__ import _default_nightly_window
from uk_tenders_ingest.adapters.fts import FTSAdapter
from uk_tenders_ingest.compile import _num
from uk_tenders_ingest.config import Settings
from uk_tenders_ingest.gaps import confirm, find_gaps, suspect_days
from uk_tenders_ingest.http_client import get_json
from uk_tenders_ingest.scrape_ingest import _persist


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


class Portal:
    """Serves releases a, b, c, but its second page links to itself at any limit in `broken`."""

    def __init__(self, broken):
        self.broken = broken

    def get(self, url, **_k):
        limit = int(url.split("limit=")[1].split("&")[0])
        if "cursor" not in url:
            return Resp({"releases": [{"id": "a"}], "links": {"next": f"u?limit={limit}&cursor=2"}})
        if limit in self.broken:
            return Resp({"releases": [{"id": "b"}], "links": {"next": url}})
        return Resp({"releases": [{"id": "b"}, {"id": "c"}]})


def test_self_linking_page_restarts_smaller_without_duplicates():
    got = FTSAdapter(session=Portal({100, 50})).iter_releases("f", "t")
    assert [r["id"] for r in got] == ["a", "b", "c"]


def test_window_that_always_loops_fails():
    with pytest.raises(RuntimeError, match="loops"):
        list(FTSAdapter(session=Portal({100, 50, 25, 12})).iter_releases("f", "t"))


class Loader:
    def merge_event_log(self, rows):
        self.events = rows

    def fts_ocids(self, ocids):
        return {"shared"} & set(ocids)

    def replace_compiled(self, rows):
        self.compiled = rows


def test_scraped_rows_yield_to_fts_and_keep_only_the_newest_notice():
    loader = Loader()
    _persist(loader, "sell2wales", [
        {"ocid": "shared", "title": "copy", "published_date": "2026-06-01"},
        {"ocid": "own", "title": "award", "published_date": "2026-06-09"},
        {"ocid": "own", "title": "tender", "published_date": "2026-06-01"},
    ], "run", "2026-06-10", "nightly")
    assert [(r["ocid"], r["title"]) for r in loader.compiled] == [("own", "award")]
    assert len(loader.events) == 3
