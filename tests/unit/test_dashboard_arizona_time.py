"""The dashboard shows and counts days in Arizona time, not UTC.

Arizona midnight is 07:00 UTC, so between 5 PM and midnight Arizona time the UTC date is already a day
ahead, and a split at UTC midnight files that evening's imports under the next day. dashboard.py is a
Streamlit script that cannot be imported, so the helpers and loaders are lifted out of its source and run
against a frozen clock and a database double.
"""

import ast
import functools
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

DASHBOARD = Path(__file__).resolve().parents[2] / "dashboard.py"
LIFTED = {"format_az", "_load_daily_summary", "fetch_upcoming_game_dates", "execute_with_retry", "fetch_all_rows"}


class _Query:
    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._filters = []
        self._count = None

    def select(self, *columns, count=None, head=False):
        self._count = count
        return self

    def eq(self, column, value):
        self._filters.append(("eq", column, value))
        return self

    def gte(self, column, value):
        self._filters.append(("gte", column, value))
        return self

    def lt(self, column, value):
        self._filters.append(("lt", column, value))
        return self

    def lte(self, column, value):
        self._filters.append(("lte", column, value))
        return self

    def order(self, column, desc=False):
        return self

    def limit(self, size):
        return self

    def range(self, start, end):
        return self

    def execute(self):
        self._db.executed.append((self._table, tuple(self._filters)))
        count = 11 * len(self._db.executed) if self._count == "exact" else None
        return SimpleNamespace(count=count, data=[])


class _Database:
    def __init__(self):
        self.executed = []

    def table(self, name):
        return _Query(self, name)


class _Streamlit:
    def cache_data(self, **options):
        return lambda function: function


def _clock(moment):
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        def astimezone(self, tz=None):
            assert self.tzinfo is not None, "a time without an offset was converted as the host's local time"
            return super().astimezone(tz)

    return _Frozen


@functools.cache
def _dashboard_code():
    tree = ast.parse(DASHBOARD.read_text(encoding="utf-8"))
    arizona = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "ARIZONA" for t in node.targets)
    ]
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in LIFTED]
    assert len(arizona) == 1
    assert sorted(f.name for f in functions) == sorted(LIFTED)
    return compile(ast.Module(body=arizona + functions, type_ignores=[]), str(DASHBOARD), "exec")


def _lift(moment):
    db = _Database()
    namespace = {
        "datetime": _clock(moment),
        "timedelta": timedelta,
        "timezone": timezone,
        "time": time,
        "st": _Streamlit(),
        "get_database": lambda: db,
        "db": db,
        "UPCOMING_DAYS": 14,
    }
    exec(_dashboard_code(), namespace)
    return namespace, db


@pytest.mark.parametrize(
    ("moment", "today_start", "yesterday_start", "thirty_days_ago"),
    [
        (
            datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc),
            "2026-12-01T00:00:00-07:00",
            "2026-11-30T00:00:00-07:00",
            "2026-11-02T05:30:00+00:00",
        ),
        (
            datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc),
            "2026-12-02T00:00:00-07:00",
            "2026-12-01T00:00:00-07:00",
            "2026-11-02T17:00:00+00:00",
        ),
    ],
    ids=["10:30 PM Arizona, already the next day in UTC", "10 AM Arizona"],
)
def test_todays_and_yesterdays_imports_split_at_arizona_midnight(
    moment, today_start, yesterday_start, thirty_days_ago
):
    namespace, db = _lift(moment)

    summary = namespace["_load_daily_summary"]()

    assert db.executed == [
        ("games", (("gte", "created_at", today_start),)),
        ("games", (("gte", "created_at", yesterday_start), ("lt", "created_at", today_start))),
        ("games", (("gte", "created_at", thirty_days_ago),)),
        ("build_logs", ()),
    ]
    assert summary == {"today": 11, "yesterday": 22, "month": 33, "recent_builds": []}


@pytest.mark.parametrize(
    ("moment", "first_day", "last_day"),
    [
        (datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc), "2026-12-01", "2026-12-14"),
        (datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc), "2026-12-02", "2026-12-15"),
    ],
    ids=["10:30 PM Arizona, already the next day in UTC", "10 AM Arizona"],
)
def test_upcoming_games_cover_the_charts_fourteen_arizona_days(moment, first_day, last_day):
    namespace, db = _lift(moment)

    namespace["fetch_upcoming_game_dates"]()

    assert db.executed == [
        ("games", (("eq", "is_excluded", False), ("gte", "game_date", first_day), ("lte", "game_date", last_day))),
    ]


@pytest.mark.parametrize(
    ("value", "fmt", "shown"),
    [
        ("2026-12-02T05:30:00.123456+00:00", "%Y-%m-%d %H:%M", "2026-12-01 22:30"),
        ("2026-12-02T05:30:00.123456", "%Y-%m-%d %H:%M", "2026-12-01 22:30"),
        ("2026-12-02T05:30:00+00:00", "%Y-%m-%d", "2026-12-01"),
        (None, "%Y-%m-%d %H:%M", ""),
        ("", "%Y-%m-%d %H:%M", ""),
        ("not a time", "%Y-%m-%d %H:%M", "not a time"),
    ],
    ids=["with offset", "without offset is UTC", "date only", "missing", "blank", "not a timestamp"],
)
def test_stored_timestamps_are_shown_in_arizona_time(value, fmt, shown):
    namespace, _ = _lift(datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc))

    assert namespace["format_az"](value, fmt) == shown
