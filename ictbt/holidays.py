"""US holidays on which CME equity-index futures stop trading around midday ET.

The halt is about 13:00-13:15 ET, so the usual 15:55 exit bar never prints. CME publishes exact times only a
couple of weeks ahead, so this lists the dates and Config.early_flat_time exits safely before either halt time.
Full closures (Good Friday, Christmas, New Year's Day) have no session to manage.
"""
from datetime import date, timedelta
from functools import lru_cache


def _nth(year, month, weekday, n):
    d = date(year, month, 1)
    return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))


def _observed(d):
    return d + timedelta(days={5: -1, 6: 1}.get(d.weekday(), 0))       # Saturday -> Friday, Sunday -> Monday


@lru_cache(maxsize=None)
def early_closes(year: int) -> frozenset:
    may31 = date(year, 5, 31)
    thanksgiving = _nth(year, 11, 3, 4)
    days = {
        _nth(year, 1, 0, 3),                                # Martin Luther King Jr. Day
        _nth(year, 2, 0, 3),                                # Presidents' Day
        may31 - timedelta(days=may31.weekday()),            # Memorial Day
        _observed(date(year, 6, 19)),                       # Juneteenth
        date(year, 7, 3), _observed(date(year, 7, 4)),      # Independence Day and the day before
        _nth(year, 9, 0, 1),                                # Labor Day
        thanksgiving, thanksgiving + timedelta(days=1),
        date(year, 12, 24),                                 # Christmas Eve
    }
    return frozenset(d for d in days if d.weekday() < 5)


def is_early_close(ts) -> bool:
    return date(ts.year, ts.month, ts.day) in early_closes(ts.year)
