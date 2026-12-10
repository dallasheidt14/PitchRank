"""A team already playing under one provider id this season is not given a second.

The guard reads the team's scored games through its merge family and answers with another id
of the same provider that played this season, or nothing. The Supabase double is strict where
the guard's answer depends on it:

  - every table has a fixed column list, checked when a select, filter or order names a column,
  - a range() refuses to run without order(), and a second range() on one builder is refused,
    as postgrest-py appends one,
  - in_() refuses more than 100 values, the URI-length limit the guard batches for,
  - execute() answers at most ROW_CAP rows, fewer than the guard asks for, so a read that
    stops on a short page comes back incomplete; fixture rows are stored in reverse,
  - each query is recorded at execute(), and an unmodelled method is refused.
"""

import itertools
import os
import subprocess
import sys
from datetime import date
from types import SimpleNamespace

import pytest

from src.utils import second_squad_guard as guard
from tests.unit.test_enqueue_opponent_frontier import _IMPORT_UNDER_THE_WORKFLOW_INSTALL

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WORKFLOW = os.path.join(REPO_ROOT, ".github", "workflows", "unknown-opponent-hygiene-weekly.yml")

GOTSPORT, TGS = "prov-gotsport", "prov-tgs"
TEAM = "team-a"
OWN, INCOMING = "440001", "770001"
TODAY = date(2026, 12, 10)
ROW_CAP = 2

COLUMNS = {
    "providers": {"id", "code", "name"},
    "teams": {
        "team_id_master",
        "team_name",
        "club_name",
        "age_group",
        "gender",
        "state_code",
        "is_deprecated",
        "provider_id",
        "provider_team_id",
    },
    "team_alias_map": {
        "id",
        "team_id_master",
        "provider_id",
        "provider_team_id",
        "match_method",
        "match_confidence",
        "review_status",
        "created_at",
    },
    "team_merge_map": {"id", "deprecated_team_id", "canonical_team_id", "merged_at"},
    "games": {
        "id",
        "game_date",
        "provider_id",
        "home_team_master_id",
        "away_team_master_id",
        "home_provider_id",
        "away_provider_id",
        "home_score",
        "away_score",
        "is_excluded",
        "event_name",
        "competition",
    },
}


class _Query:
    def __init__(self, db, table):
        self._db, self._table = db, table
        self._columns, self._tests, self._negate = None, [], False
        self._order, self._window = None, None

    def _known(self, column):
        assert column in COLUMNS[self._table], f"{self._table}: unknown column {column!r}"

    def _add(self, column, test):
        self._known(column)
        negate, self._negate = self._negate, False
        self._tests.append((lambda row: not test(row)) if negate else test)
        return self

    def select(self, columns):
        self._columns = [c.strip() for c in columns.split(",")]
        for column in self._columns:
            self._known(column)
        return self

    def eq(self, column, value):
        return self._add(column, lambda row: row[column] == value)

    def in_(self, column, values):
        values = list(values)
        assert len(values) <= 100, f"in_() with {len(values)} values breaks the URI length limit"
        return self._add(column, lambda row: row[column] in values)

    def gte(self, column, value):
        assert isinstance(value, str), "PostgREST compares the ISO string it is sent"
        return self._add(column, lambda row: row[column] is not None and row[column] >= value)

    def lte(self, column, value):
        assert isinstance(value, str), "PostgREST compares the ISO string it is sent"
        return self._add(column, lambda row: row[column] is not None and row[column] <= value)

    @property
    def not_(self):
        self._negate = True
        return self

    def is_(self, column, value):
        assert value == "null", value
        return self._add(column, lambda row: row[column] is None)

    def order(self, column):
        self._known(column)
        self._order = column
        return self

    def range(self, start, end):
        assert self._window is None, "a second range() on one builder: it was reused across pages"
        self._window = (start, end)
        return self

    def __getattr__(self, name):
        raise AssertionError(f"_Query.{name} is not modelled; model it or the test proves nothing")

    def execute(self):
        assert self._order or self._window is None, "a page without order() reads the table unstably"
        self._db.executed.append(self._table)
        if self._db.failures.get(self._table, 0) > 0:
            self._db.failures[self._table] -= 1
            raise self._db.error
        rows = [row for row in self._db.tables[self._table] if all(test(row) for test in self._tests)]
        if self._order:
            rows.sort(key=lambda row: row[self._order])
        if self._window:
            rows = rows[self._window[0] : self._window[1] + 1]
        return SimpleNamespace(data=[{c: row[c] for c in self._columns} for row in rows[:ROW_CAP]])


class _DB:
    def __init__(self, games=(), merges=(), **tables):
        seeded = {"games": games, "team_merge_map": merges, **tables}
        for name, rows in seeded.items():
            for row in rows:
                assert set(row) == COLUMNS[name], f"{name} fixture row has the wrong columns"
        self.tables = {name: list(reversed(rows)) for name, rows in seeded.items()}
        self.executed = []
        self.failures = {}
        self.error = RuntimeError("connection reset")

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Query(self, name)


_ids = itertools.count(1)


def game(
    *,
    side="home",
    team=TEAM,
    pid=OWN,
    day="2026-10-03",
    home_score=2,
    away_score=1,
    excluded=False,
    provider=GOTSPORT,
    game_id=None,
    opponent="opponent",
    event=None,
):
    """A scored game the team played under `pid`; the opponent's side carries another team and id."""
    other = "away" if side == "home" else "home"
    return {
        "id": game_id or f"g-{next(_ids):04d}",
        "game_date": day,
        "provider_id": provider,
        f"{side}_team_master_id": team,
        f"{other}_team_master_id": opponent,
        f"{side}_provider_id": pid,
        f"{other}_provider_id": "990001",
        "home_score": home_score,
        "away_score": away_score,
        "is_excluded": excluded,
        "event_name": None,
        "competition": event,
    }


def merge(old, canonical, merged_at="2026-09-01T00:00:00+00:00"):
    return {
        "id": f"m-{next(_ids):04d}",
        "deprecated_team_id": old,
        "canonical_team_id": canonical,
        "merged_at": merged_at,
    }


def block(db, team=TEAM, day=TODAY, **kwargs):
    return guard.second_squad_block(db, team, GOTSPORT, INCOMING, day, **kwargs)


# --------------------------------------------------------------------------- #
# What counts as the other id having played this season
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("side", ["home", "away"])
def test_another_id_with_a_scored_game_this_season_blocks(side):
    assert block(_DB(games=[game(side=side)])) == OWN


def test_a_scored_nil_nil_draw_is_a_played_game():
    assert block(_DB(games=[game(home_score=0, away_score=0)])) == OWN


@pytest.mark.parametrize("day", ["2026-08-01", "2026-12-10"])
def test_the_season_s_first_day_and_the_decision_day_both_count(day):
    assert block(_DB(games=[game(day=day)])) == OWN


NOT_ACTIVITY = {
    "played last season": {"day": "2026-07-31"},
    "the incoming id's own game": {"pid": INCOMING},
    "excluded": {"excluded": True},
    "no home score": {"home_score": None},
    "no away score": {"away_score": None},
    "blank id": {"pid": ""},
    "placeholder id": {"pid": "None"},
    "another provider's game": {"provider": TGS},
    "dated after the decision day": {"day": "2026-12-11"},
    "another team's game": {"team": "team-b"},
}


@pytest.mark.parametrize("change", NOT_ACTIVITY.values(), ids=NOT_ACTIVITY.keys())
def test_a_game_failing_one_condition_does_not_block(change):
    db = _DB(games=[game(**change)])

    assert block(db) is None
    assert "games" in db.executed


def test_a_played_game_behind_pages_of_placeholder_ids_is_found():
    """The placeholder rows fill every page before the last, so a read that stops on a short
    page, or caps how far it reads, never reaches the game that decides."""
    games = [game(pid="None", game_id=f"g-{i}") for i in range(1, 6)] + [game(game_id="g-9")]

    assert block(_DB(games=games)) == OWN


def test_a_failed_games_read_raises():
    db = _DB(games=[game()])
    db.failures["games"] = 1

    with pytest.raises(RuntimeError, match="connection reset"):
        block(db)


def test_the_decision_day_is_required():
    with pytest.raises(TypeError):
        guard.other_id_played_this_season(_DB(), {TEAM}, GOTSPORT, INCOMING, date(2026, 8, 1))


# --------------------------------------------------------------------------- #
# Which rows the team's games are filed under
# --------------------------------------------------------------------------- #


def test_a_game_filed_under_a_merged_away_id_blocks():
    db = _DB(games=[game(team="team-a-old")], merges=[merge("team-a-old", TEAM)])

    assert block(db) == OWN


@pytest.mark.parametrize("filed_under", [TEAM, "team-a-old-2"])
def test_a_merged_away_target_is_read_through_its_survivor(filed_under):
    db = _DB(games=[game(team=filed_under)], merges=[merge("team-a-old", TEAM), merge("team-a-old-2", TEAM)])

    assert block(db, team="team-a-old") == OWN


def test_resolve_target_names_the_survivor_and_every_id_merged_into_it():
    """Five merged ids against a two-row cap, so the family is read past its first page."""
    merges = [merge(f"old-{i}", TEAM) for i in range(5)] + [merge("b-old", "team-b")]
    family = {TEAM, *(f"old-{i}" for i in range(5))}

    assert guard.resolve_target(_DB(merges=merges), "old-3") == (TEAM, family)
    assert guard.resolve_target(_DB(merges=merges), TEAM) == (TEAM, family)
    assert guard.resolve_target(_DB(merges=merges), "team-c") == ("team-c", {"team-c"})


@pytest.mark.parametrize("filed_under", ["old-099", "old-100"], ids=["last-of-first-batch", "first-of-second-batch"])
def test_a_family_past_one_hundred_ids_is_read_in_batches(filed_under):
    merges = [merge(f"old-{i:03d}", TEAM) for i in range(101)]
    db = _DB(games=[game(team=filed_under)], merges=merges)

    assert block(db) == OWN


def test_a_failed_merge_read_raises():
    db = _DB(games=[game()])
    db.failures["team_merge_map"] = 1

    with pytest.raises(RuntimeError, match="connection reset"):
        block(db)


# --------------------------------------------------------------------------- #
# The caller's retry wrapper
# --------------------------------------------------------------------------- #


def test_every_read_goes_through_the_caller_s_wrapper():
    db = _DB(games=[game(team="team-a-old")], merges=[merge("team-a-old", TEAM)])
    started = []

    def wrapper(run):
        started.append(len(db.executed))
        return run()

    assert block(db, execute=wrapper) == OWN
    assert started == list(range(len(db.executed)))
    assert len(db.executed) > 2


def test_a_read_the_wrapper_retries_gives_the_same_answer():
    db = _DB(games=[game()])
    db.failures = {"team_merge_map": 1, "games": 1}

    def retrying(run):
        try:
            return run()
        except RuntimeError:
            return run()

    assert block(db, execute=retrying) == OWN


# --------------------------------------------------------------------------- #
# The season, and the job's install
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "day,start",
    [
        (date(2026, 12, 10), date(2026, 8, 1)),
        (date(2026, 8, 1), date(2026, 8, 1)),
        (date(2026, 7, 31), date(2025, 8, 1)),
        (date(2027, 3, 1), date(2026, 8, 1)),
    ],
)
def test_the_season_starts_on_aug_1(day, start):
    assert guard.season_start_for(day) == start


def test_a_spring_decision_reads_back_to_the_previous_august():
    db = _DB(games=[game(day="2026-10-03")])

    assert block(db, day=date(2027, 3, 1)) == OWN


def _workflow_install_packages():
    with open(WORKFLOW, encoding="utf-8") as f:
        for line in f:
            words = line.split()
            if words[:2] == ["pip", "install"] and "--upgrade" not in words:
                return words[2:]
    return []


MATCH_SCRIPT = os.path.join(REPO_ROOT, "scripts", "auto_match_unknown_opponents.py").replace(os.sep, "/")
# The match script imports its sibling scripts by bare name, as `python3 scripts/<x>.py` lets it.
SIBLING_SCRIPTS = sorted(
    name[:-3] for name in os.listdir(os.path.join(REPO_ROOT, "scripts")) if name.endswith(".py") and name != "config.py"
)


@pytest.mark.parametrize(
    "target",
    [
        "import src.utils.second_squad_guard",
        f"import runpy; sys.argv = ['auto_match_unknown_opponents.py', '--help']; runpy.run_path('{MATCH_SCRIPT}')",
    ],
    ids=["guard", "match-script"],
)
def test_the_match_step_runs_with_only_what_the_job_installs(tmp_path, target):
    """An import that reaches numpy would crash the match step every day while this suite, which
    has numpy, stayed green."""
    packages = _workflow_install_packages()
    assert packages == ["supabase", "python-dotenv", "requests"]
    script = _IMPORT_UNDER_THE_WORKFLOW_INSTALL.replace("import scripts.enqueue_opponent_frontier", target).replace(
        'allowed.discard("config")\n',
        'allowed.discard("config")\nallowed |= set(os.environ["SIBLING_SCRIPTS"].split(","))\n',
    )
    assert script.count(target) == 1 and "SIBLING_SCRIPTS" in script

    result = subprocess.run(
        [sys.executable, "-c", script, *packages],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": REPO_ROOT, "SIBLING_SCRIPTS": ",".join(SIBLING_SCRIPTS)},
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
