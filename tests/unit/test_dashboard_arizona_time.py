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
LIFTED = {
    "format_az",
    "_load_daily_summary",
    "_imports_per_run",
    "_load_queue_run_imports",
    "fetch_upcoming_game_dates",
    "execute_with_retry",
    "fetch_all_rows",
}


class _Query:
    def __init__(self, db, table):
        self._db = db
        self._table = table
        self._filters = []
        self._count = None
        self._columns = []
        self._order = None
        self._limit = None

    def select(self, *columns, count=None, head=False):
        self._count = count
        self._columns = [c.strip() for c in ",".join(columns).split(",")]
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
        self._filters.append(("order", column, desc))
        self._order = (column, desc)
        return self

    def limit(self, size):
        assert self._order, "a limit with no order returns arbitrary rows"
        self._filters.append(("limit", size))
        self._limit = size
        return self

    def range(self, start, end):
        return self

    def execute(self):
        self._db.executed.append((self._table, tuple(self._filters)))
        count = 11 * len(self._db.executed) if self._count == "exact" else None
        rows = [row for row in self._db.rows if all(_matches(row, f) for f in self._filters)]
        if self._order:
            column, desc = self._order
            rows.sort(key=lambda row: row[column], reverse=desc)
        rows = rows[: self._limit]
        return SimpleNamespace(count=count, data=[{c: row[c] for c in self._columns} for row in rows])


def _matches(row, query_filter):
    op, column, *value = query_filter
    if op not in {"eq", "gte", "lt", "lte"}:
        return True
    if "->>" in column:
        column, key = column.split("->>")
        stored = (row[column] or {}).get(key)
    else:
        stored = row[column]
    if op == "eq":
        return stored == value[0]
    stored, bound = datetime.fromisoformat(stored), datetime.fromisoformat(value[0])
    return {"gte": stored >= bound, "lt": stored < bound, "lte": stored <= bound}[op]


class _Database:
    def __init__(self):
        self.executed = []
        self.rows = []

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
        ("build_logs", (("order", "started_at", True), ("limit", 10))),
    ]
    assert summary == {"today": 11, "yesterday": 22, "month": 33, "recent_builds": []}


@pytest.mark.parametrize(
    ("moment", "today_start"),
    [
        (datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc), "2026-12-01T00:00:00-07:00"),
        (datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc), "2026-12-02T00:00:00-07:00"),
    ],
    ids=["10:30 PM Arizona, already the next day in UTC", "10 AM Arizona"],
)
def test_todays_process_missing_games_runs_start_at_arizona_midnight(moment, today_start):
    namespace, db = _lift(moment)

    namespace["_load_queue_run_imports"]()

    assert db.executed == [
        (
            "build_logs",
            (
                ("eq", "stage", "game_import"),
                ("eq", "parameters->>github_workflow", "clear-queue.yml"),
                ("order", "started_at", True),
                ("limit", 50),
            ),
        ),
        (
            "build_logs",
            (
                ("eq", "stage", "game_import"),
                ("eq", "parameters->>github_workflow", "process-missing-games.yml"),
                ("gte", "started_at", today_start),
                ("order", "started_at", True),
            ),
        ),
    ]


def _import_row(started_at, new_games, workflow, run_id):
    return {
        "started_at": started_at,
        "stage": "game_import",
        "records_succeeded": new_games,
        "parameters": {"github_workflow": workflow, "github_run_id": run_id},
    }


def test_new_games_are_summed_per_run_and_help_clear_queue_keeps_the_last_five():
    namespace, db = _lift(datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc))
    clear_queue, missing_games = "clear-queue.yml", "process-missing-games.yml"
    db.rows = [
        _import_row("2026-11-28T20:00:00+00:00", 9, clear_queue, "203"),
        _import_row("2026-12-02T16:10:00+00:00", 0, missing_games, "306"),
        _import_row("2026-12-02T16:35:00+00:00", 3, clear_queue, "207"),
        _import_row("2026-11-26T20:00:00+00:00", 6, clear_queue, "201"),
        _import_row("2026-12-02T06:55:00+00:00", 11, missing_games, "300"),
        _import_row("2026-12-01T20:00:00+00:00", None, clear_queue, "206"),
        _import_row("2026-12-02T15:55:00+00:00", 7, missing_games, "305"),
        _import_row("2026-11-30T20:00:00+00:00", 12, clear_queue, "205"),
        _import_row("2026-12-02T16:00:00+00:00", 30, None, None),
        _import_row("2026-12-02T16:40:00+00:00", 5, clear_queue, "207"),
        _import_row("2026-12-02T16:25:00+00:00", 4, missing_games, "307"),
        _import_row("2026-11-27T20:00:00+00:00", 2, clear_queue, "202"),
        _import_row("2026-12-02T15:56:00+00:00", 1, missing_games, "305"),
        _import_row("2026-11-29T20:00:00+00:00", 4, clear_queue, "204"),
    ]

    runs = namespace["_load_queue_run_imports"]()

    assert runs == {
        "clear_queue": [
            {"imported_at": "2026-12-02T16:40:00+00:00", "new_games": 8},
            {"imported_at": "2026-12-01T20:00:00+00:00", "new_games": 0},
            {"imported_at": "2026-11-30T20:00:00+00:00", "new_games": 12},
            {"imported_at": "2026-11-29T20:00:00+00:00", "new_games": 4},
            {"imported_at": "2026-11-28T20:00:00+00:00", "new_games": 9},
        ],
        "missing_games": [
            {"imported_at": "2026-12-02T16:25:00+00:00", "new_games": 4},
            {"imported_at": "2026-12-02T16:10:00+00:00", "new_games": 0},
            {"imported_at": "2026-12-02T15:56:00+00:00", "new_games": 8},
        ],
    }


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
        (
            "games",
            (
                ("eq", "is_excluded", False),
                ("gte", "game_date", first_day),
                ("lte", "game_date", last_day),
                ("order", "game_date", False),
            ),
        ),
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
