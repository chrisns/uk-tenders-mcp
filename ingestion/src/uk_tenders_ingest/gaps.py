"""Find days the index is missing, which min/max coverage dates cannot show.

A weekday holding far fewer releases than usual is suspect. Bank holidays look the same, so each
suspect is confirmed against the source before it is reported.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from itertools import islice
from statistics import median

LOOKBACK_DAYS = 35
QUIET_FRACTION = 0.2


def suspect_days(counts: dict[date, int], start: date, end: date) -> list[date]:
    """Weekdays in [start, end) holding under QUIET_FRACTION of the median weekday."""
    span = [start + timedelta(days=i) for i in range((end - start).days)]
    weekdays = [d for d in span if d.weekday() < 5]
    if not weekdays:
        return []
    # Median over days that hold data, so a long hole cannot drag the baseline to zero.
    held = [counts[d] for d in weekdays if counts.get(d)]
    if not held:
        return weekdays
    floor = QUIET_FRACTION * median(held)
    return [d for d in weekdays if counts.get(d, 0) < floor]


def confirm(day: date, held: int, adapter) -> bool:
    """True when the source has clearly more for `day` than the index holds."""
    want = 2 * held + 10
    releases = adapter.iter_releases(f"{day}T00:00:00", f"{day + timedelta(days=1)}T00:00:00")
    return sum(1 for _ in islice(releases, want)) >= want


def find_gaps(
    counts: dict[date, int], start: date, end: date, adapter,
    is_gap: Callable[[date, int, object], bool] = confirm,
) -> list[date]:
    return [d for d in suspect_days(counts, start, end) if is_gap(d, counts.get(d, 0), adapter)]
