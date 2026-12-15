"""The reused-id measurement replays the rule on rebuilt hand fixes and live cases, and counts the
ranking crossings, without writing anything.

Most of these drive ``scan`` and ``main`` through a strict double: every row is read through the
script's own queries, so a case fails in what gets fetched as well as in how it is judged.

The world: GotSport id 111 sits on team-t ("Club FC Blue", u14, band 2013) beside its own id 222.
GotSport now names 111 "Club FC 2013/14 Red". 111's opponents' names sat at 2012/13 last October
and at 2013/14 this September; target-1 is the club's "Club FC 2013/14 Red" row, which played
only in the spring.
"""

import csv
import itertools
import json
import re
import sys
from dataclasses import replace
from datetime import date, datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from scripts import audit_reused_provider_ids as audit
from scripts import fix_band_cohorts as fbc
from src.utils import reused_id_hold as hold
from tests.unit.test_fix_band_cohorts import _decisions, _log_rows
from tests.unit.test_second_squad_guard import _DB as _GuardDB
from tests.unit.test_second_squad_guard import _Query as _GuardQuery

TODAY = date(2026, 12, 10)
GS, TGS = "prov-gotsport", "prov-tgs"
T, TARGET = "team-t", "target-1"
MOVING, OWN, TARGET_ID = "111", "222", "333"
ROW_CAP = 12  # above a ten-game case, below every table the scan pages

COLUMNS = {
    "providers": {"id", "code"},
    "teams": {
        "id",
        "team_id_master",
        "team_name",
        "team_name_original",
        "club_name",
        "age_group",
        "gender",
        "state_code",
        "provider_id",
        "provider_team_id",
        "is_deprecated",
        "created_at",
    },
    "games": {
        "id",
        "game_uid",
        "provider_id",
        "game_date",
        "home_team_master_id",
        "away_team_master_id",
        "home_provider_id",
        "away_provider_id",
        "home_score",
        "away_score",
        "is_excluded",
        "event_name",
        "competition",
        "source_url",
        "created_at",
        "scraped_at",
    },
    "team_alias_map": {"id", "team_id_master", "provider_id", "provider_team_id", "review_status"},
    "team_merge_map": {"id", "deprecated_team_id", "canonical_team_id", "merged_at", "merged_by"},
    "team_merge_audit": {
        "id",
        "deprecated_team_id",
        "canonical_team_id",
        "action",
        "performed_by",
        "performed_at",
        "reverted_at",
    },
    "team_cleanup_changes": {"id", "team_id_master", "stage", "actor", "log_file", "applied_at"},
    "team_ranking_exclusions": {"team_id_master"},
    "rankings_full": {"team_id", "rank_in_cohort_final"},
}


class _Query(_GuardQuery):
    """The guard's strict query, widened to this script's tables, keyset paging and writes."""

    def __init__(self, db, table):
        super().__init__(db, table)
        self._desc, self._limit, self._write = False, None, None

    def _known(self, column):
        assert column in COLUMNS[self._table], f"{self._table}: unknown column {column!r}"

    def gt(self, column, value):
        assert isinstance(value, str), "PostgREST compares the string it is sent"
        return self._add(column, lambda row: row[column] is not None and row[column] > value)

    def lt(self, column, value):
        assert isinstance(value, str), "PostgREST compares the string it is sent"
        return self._add(column, lambda row: row[column] is not None and row[column] < value)

    def order(self, column, desc=False):
        self._known(column)
        self._order, self._desc = column, desc
        return self

    def limit(self, n):
        self._limit = n
        return self

    def _writes(self, kind, payload=None):
        self._write = (kind, payload)
        return self

    def insert(self, payload):
        return self._writes("insert", payload)

    def update(self, payload):
        return self._writes("update", payload)

    def upsert(self, payload):
        return self._writes("upsert", payload)

    def delete(self):
        return self._writes("delete")

    def execute(self):
        if self._write:
            self._db.writes.append((self._table, *self._write))
            raise AssertionError(f"the measurement wrote to {self._table}: {self._write}")
        assert self._order or (self._window is None and self._limit is None), "a page without order()"
        self._db.executed.append(self._table)
        if self._db.failures.get(self._table, 0) > 0:
            self._db.failures[self._table] -= 1
            raise self._db.error
        rows = [row for row in self._db.tables[self._table] if all(test(row) for test in self._tests)]
        if self._order:
            rows.sort(key=lambda row: row[self._order], reverse=self._desc)
        if self._window:
            rows = rows[self._window[0] : self._window[1] + 1]
        if self._limit is not None:
            rows = rows[: self._limit]
        return SimpleNamespace(data=[{c: row[c] for c in self._columns} for row in rows[:ROW_CAP]])


class _DB(_GuardDB):
    def __init__(self, **tables):
        for name in COLUMNS:
            tables.setdefault(name, [])
        for name, rows in tables.items():
            for row in rows:
                assert set(row) == COLUMNS[name], (
                    f"{name} fixture row has the wrong columns: {set(row) ^ COLUMNS[name]}"
                )
        self.tables = {name: list(reversed(rows)) for name, rows in tables.items()}
        self.executed, self.writes, self.failures = [], [], {}
        self.error = RuntimeError("connection reset")

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Query(self, name)

    def rpc(self, name, params):
        def execute():
            self.writes.append(("rpc", name, params))
            raise AssertionError(f"the measurement called rpc {name}")

        return SimpleNamespace(execute=execute)


_ids = itertools.count(1)


def team(
    team_id,
    name,
    age,
    *,
    state="GA",
    club="Club FC",
    gender="Female",
    pid="",
    provider=GS,
    created="2025-11-03T00:00:00+00:00",
):
    return {
        "id": f"row-{team_id}",
        "team_id_master": team_id,
        "team_name": name,
        "team_name_original": None,
        "club_name": club,
        "age_group": age,
        "gender": gender,
        "state_code": state,
        "provider_id": provider,
        "provider_team_id": pid,
        "is_deprecated": False,
        "created_at": created,
    }


def game(day, team_id, pid, opponent, *, score=(2, 1), provider=GS):
    n = next(_ids)
    return {
        "id": f"g-{n:04d}",
        "game_uid": f"gotsport:{day}:{pid}:9{n:05d}",
        "provider_id": provider,
        "game_date": day,
        "home_team_master_id": team_id,
        "away_team_master_id": opponent,
        "home_provider_id": pid,
        "away_provider_id": f"9{n:05d}",
        "home_score": score[0],
        "away_score": score[1],
        "is_excluded": False,
        "event_name": None,
        "competition": f"League {n}",
        "source_url": None,
        "created_at": "2026-09-01T00:00:00+00:00",
        "scraped_at": "2026-09-01T00:00:00+00:00",
    }


def alias(pid, team_id, provider=GS):
    return {
        "id": f"a-{pid}",
        "team_id_master": team_id,
        "provider_id": provider,
        "provider_team_id": pid,
        "review_status": "approved",
    }


@pytest.fixture
def world():
    """team-t, target-1 and their opponents, before any fix, with each team's eligible ranking games."""
    teams = [
        team(T, "Club FC Blue", "u14", pid=OWN),
        team(TARGET, "Club FC 2013/14 Red", "u13", pid=TARGET_ID),
        team("opp-blank", "Rival Blank 2013/14", None, state="AL", club="Rival Blank"),
    ]
    games, eligible = [], {T: 0, TARGET: 0}

    def opponent(team_id, name, age="u13"):
        teams.append(team(team_id, name, age, state="AL", club=f"Rival {team_id}"))
        return team_id

    for i, day in enumerate(["2025-10-04", "2025-10-11", "2025-10-18"]):
        games.append(game(day, T, MOVING, opponent(f"opp-t{i}", f"Rival T{i} 2012/13", "u14")))
    games.append(game("2026-09-05", T, MOVING, opponent("opp-p1", "Rival P1 2013/14")))
    games.append(game("2026-09-12", T, MOVING, "opp-blank"))
    eligible[T] += 1
    eligible["opp-p1"] = 1
    for i in range(9):
        games.append(game(f"2026-10-{i + 1:02d}", T, OWN, opponent(f"opp-x{i}", f"Rival X{i}", "u14")))
        games.append(game(f"2026-03-{i + 1:02d}", TARGET, TARGET_ID, opponent(f"opp-y{i}", f"Rival Y{i}")))
        eligible[T] += 1
        eligible[TARGET] += 1
        eligible[f"opp-x{i}"] = eligible[f"opp-y{i}"] = 1
    return SimpleNamespace(
        teams=teams,
        games=games,
        aliases=[alias(MOVING, T), alias(OWN, T), alias(TARGET_ID, TARGET)],
        eligible=eligible,
        moving_games=[g for g in games if g["home_provider_id"] == MOVING and g["game_date"] >= "2026-08-01"],
    )


def build(world, **tables):
    return _DB(
        providers=[{"id": GS, "code": "gotsport"}, {"id": TGS, "code": "tgs"}],
        teams=world.teams,
        games=world.games,
        team_alias_map=world.aliases,
        **tables,
    )


class _Resolver:
    """GotSportResolver's surface: resolve() answers, failed ids land in .failed."""

    def __init__(self, answers, failing=()):
        self.answers, self.failed, self.failing, self.asked = answers, set(), set(failing), []

    def resolve(self, pid):
        self.asked.append(pid)
        if pid in self.failing:
            self.failed.add(pid)
            return {}
        return self.answers.get(pid, {})


RED = {"name": "Club FC 2013/14 Red", "club_name": "Club FC", "age": "u13", "gender": "Female", "state": "GA"}


def tgs_reader(offline=False, get_json=None, get_flight=None):
    return audit.TgsStatements(
        get_json or (lambda url: {"data": {}}), get_flight or (lambda e, f: []), "tgs", offline=offline
    )


def run_scan(db, tmp_path, *, loader, answers=None, limit=10, failing=()):
    resolver = _Resolver(answers if answers is not None else {MOVING: RED}, failing)
    report = audit.scan(
        db,
        TODAY,
        input_root=tmp_path,
        cleanup_root=None,
        gotsport=audit.GotSportStatements(limit, resolver=resolver),
        tgs=tgs_reader(),
        loader=loader,
    )
    return report, resolver


def reconcile_log(tmp_path, name="Club FC 2013/14 Red", extra=()):
    """GotSport's logged name for 111 on team-t, then any `extra` rows in the same column order."""
    path = tmp_path / "reconcile_teams_with_gotsport_20261201_000000.csv"
    fields = [
        "team_id_master",
        "provider_team_id",
        "stored_team_name",
        "gotsport_team_name",
        "stored_club_name",
        "gotsport_club_name",
        "stored_age_group",
        "gotsport_age_group",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerow(dict(zip(fields, [T, MOVING, "Club FC Blue", name, "Club FC", "Club FC", "u14", "u13"])))
        for row in extra:
            writer.writerow(dict(zip(fields, row)))


def apply_log(tmp_path, stamp, rows):
    with (tmp_path / f"fix_band_cohorts_apply_{stamp}.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["team_id_master", "result", "old_age_group", "new_age_group"])
        writer.writeheader()
        writer.writerows({"result": "updated", **row} for row in rows)


def plan_log(tmp_path, fields, rows):
    with (tmp_path / "fix_band_cohorts_plan_20261201_000000.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run_main(monkeypatch, db, tmp_path, eligible):
    """main() offline over `db`, its reports in tmp_path/out."""
    out = tmp_path / "out"
    monkeypatch.setattr(audit, "get_client", lambda: db)
    monkeypatch.setattr(audit, "today_utc", lambda: TODAY)
    monkeypatch.setattr(audit, "ranking_loader", lambda sb, today: dict(eligible))
    argv = ["audit", "--offline", "--input-root", str(tmp_path), "--cleanup-root", str(tmp_path / "none")]
    monkeypatch.setattr(sys, "argv", [*argv, "--out-dir", str(out)])
    assert audit.main() == 0
    return out


def read_report(out, name):
    with (out / name).open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# --------------------------------------------------------------------------- #
# A live case, and the ranking crossings it would cause
# --------------------------------------------------------------------------- #


def test_a_live_reused_id_settles_on_the_club_s_matching_row(world, tmp_path):
    reconcile_log(tmp_path)
    db = build(world)

    report, resolver = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["source"], case["verdict"], case["path"], case["target"]) == (
        "reconcile log",
        "settled",
        audit.rule.NAME_AND_BAND,
        TARGET,
    )
    assert case["games_to_move"] == 2
    assert resolver.asked == [MOVING]
    assert db.writes == []


def test_moving_one_ranked_game_crosses_the_threshold_both_ways(world, tmp_path):
    """The 09-12 game's opponent has no age, so the loader never counted it: one counted game
    moves, team-t going 10 -> 9 and target-1 9 -> 10."""
    reconcile_log(tmp_path)
    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert sorted(
        (r["team_id_master"], r["games_before"], r["games_after"], r["direction"]) for r in report.crossings
    ) == [
        (TARGET, 9, 10, "gains a rank"),
        (T, 10, 9, "loses its rank"),
    ]


def test_a_team_on_no_public_board_gains_no_published_rank(world, tmp_path, monkeypatch):
    """target-1's u13 taken off the boards: its 9 -> 10 is no published rank, team-t's loss still is."""
    reconcile_log(tmp_path)
    monkeypatch.setattr(audit, "AGE_GROUPS", {"u14": {}})

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [(r["team_id_master"], r["direction"]) for r in report.crossings] == [(T, "loses its rank")]


def test_the_recount_drops_a_game_two_merged_rows_played_against_each_other():
    games = [
        {"id": "g1", "home_team_master_id": "a", "away_team_master_id": "a-old", "home_score": 1, "away_score": 0},
        {"id": "g2", "home_team_master_id": "a", "away_team_master_id": "c", "home_score": 1, "away_score": 0},
    ]
    meta = {"a": (True, False), "a-old": (True, True), "c": (True, False)}

    assert audit.eligible_counts(games, meta, {"a-old": "a"}, set()) == {"a": 1, "c": 1}


def test_a_recount_disagreeing_with_the_ranking_loader_fails_loudly(world, tmp_path):
    reconcile_log(tmp_path)

    with pytest.raises(RuntimeError, match="disagrees with the ranking loader for 1 teams"):
        run_scan(build(world), tmp_path, loader=lambda sb, today: {**world.eligible, T: 11})


def test_a_disagreement_from_a_game_saved_during_the_run_is_explained(world, tmp_path):
    reconcile_log(tmp_path)
    late = game("2026-12-09", T, OWN, "opp-x0")
    late["created_at"] = "2099-01-01T00:00:00+00:00"
    world.games.append(late)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert report.saved_during_run == 2


def test_a_difference_larger_than_the_games_saved_during_the_run_fails_loudly(world, tmp_path):
    reconcile_log(tmp_path)
    late = game("2026-12-09", T, OWN, "opp-x0")
    late["created_at"] = "2099-01-01T00:00:00+00:00"
    world.games.append(late)

    with pytest.raises(RuntimeError, match="disagrees with the ranking loader for 1 teams \\(team-t\\)"):
        run_scan(build(world), tmp_path, loader=lambda sb, today: {**world.eligible, T: world.eligible[T] - 2})


def test_a_game_saved_and_scored_during_the_run_explains_one_game_not_two(world, tmp_path):
    reconcile_log(tmp_path)
    late = game("2026-12-09", T, OWN, "opp-x0")
    late["created_at"] = late["scraped_at"] = "2099-01-01T00:00:00+00:00"
    world.games.append(late)

    with pytest.raises(RuntimeError, match="disagrees with the ranking loader for 1 teams \\(team-t\\)"):
        run_scan(build(world), tmp_path, loader=lambda sb, today: {**world.eligible, T: world.eligible[T] - 1})


def test_the_ranking_loader_is_asked_for_the_run_s_own_day(monkeypatch):
    import pandas as pd

    from src.rankings import data_adapter

    asked = {}

    async def fetch(sb, **kw):
        asked.update(kw)
        return pd.DataFrame({"team_id": ["a"], "id": ["g1"]})

    monkeypatch.setattr(data_adapter, "fetch_games_for_rankings", fetch)
    monkeypatch.setattr("src.utils.merge_resolver.MergeResolver", lambda sb: "resolver")

    assert audit.ranking_loader("sb", date(2026, 12, 10)) == {"a": 1}
    assert (asked["today"], asked["merge_resolver"]) == (pd.Timestamp("2026-12-10"), "resolver")


@pytest.mark.parametrize(
    "error",
    [httpx.RemoteProtocolError("ConnectionTerminated"), httpx.WriteError("write failed"), httpx.PoolTimeout("pool")],
    ids=["closed-connection", "write-error", "pool-timeout"],
)
def test_a_read_cut_off_by_a_closed_connection_is_repeated(world, tmp_path, monkeypatch, error):
    reconcile_log(tmp_path)
    db = build(world)
    db.failures, db.error = {"games": 2}, error
    monkeypatch.setattr(audit.time, "sleep", lambda seconds: None)

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [r["verdict"] for r in report.cases if r["provider_team_id"] == MOVING] == ["settled"]


def test_a_read_failing_for_another_reason_is_not_repeated(world, tmp_path):
    reconcile_log(tmp_path)
    db = build(world)
    db.failures = {"games": 1}

    with pytest.raises(RuntimeError, match="connection reset"):
        run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))


def test_an_id_left_unread_past_the_limit_is_unevaluated_and_listed(world, tmp_path):
    reconcile_log(tmp_path)
    report, resolver = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible), limit=0)

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["reasons"]) == ("unevaluated", audit.UNREAD)
    assert report.unread == [("reconcile log", "gotsport", MOVING, T)]
    assert resolver.asked == []
    assert report.crossings == []


def test_a_failed_gotsport_read_is_unevaluated(world, tmp_path):
    reconcile_log(tmp_path)
    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible), failing={MOVING})

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["reasons"]) == ("unevaluated", "the provider read failed")


def test_a_log_row_whose_id_has_since_moved_off_the_team_is_not_judged(world, tmp_path):
    reconcile_log(tmp_path)
    for a in world.aliases:
        if a["provider_team_id"] == MOVING:
            a["team_id_master"] = "another-team"

    report, resolver = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [r for r in report.cases if r["source"] == "reconcile log"] == []
    assert resolver.asked == []


def test_a_provider_club_spelled_differently_but_the_same_club_is_no_reason(world, tmp_path):
    reconcile_log(tmp_path)
    report, _ = run_scan(
        build(world),
        tmp_path,
        loader=lambda sb, today: dict(world.eligible),
        answers={MOVING: {**RED, "club_name": "Club FC Soccer Club"}},
    )

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["target"]) == ("settled", TARGET)


def test_a_placeholder_provider_club_is_no_club_rather_than_a_different_one(world, tmp_path):
    reconcile_log(tmp_path)
    report, _ = run_scan(
        build(world),
        tmp_path,
        loader=lambda sb, today: dict(world.eligible),
        answers={MOVING: {**RED, "club_name": "NO CLUB SELECTION"}},
    )

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["target"]) == ("settled", TARGET)


def triage_file(tmp_path, rows):
    path = tmp_path / "reconcile_triage_20261123_114340.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        fields = ["class", "team_id_master", "provider_team_id", "gotsport_team_name", "stored_age_group"]
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows({"stored_age_group": "u14", **row} for row in rows)


def triage_row(cls, pid, name="Club FC Blue", **extra):
    return {"class": cls, "team_id_master": T, "provider_team_id": pid, "gotsport_team_name": name, **extra}


def test_triage_rows_are_judged_only_while_the_team_is_as_the_triage_saw_it(world, tmp_path):
    triage_file(
        tmp_path,
        [
            triage_row("reused_id", MOVING, "Club FC 2013/14 Red"),
            triage_row("relabel", "999999"),
            triage_row("relabel", OWN, stored_age_group="u15"),
            triage_row("hold", OWN),
        ],
    )

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [(r["triage_class"], r["status"], r["verdict"], r["agrees"]) for r in report.triage] == [
        ("reused_id", "judged", "settled", True),
        ("relabel", "id moved off the team", "", ""),
        ("relabel", "relabelled since the triage", "", ""),
    ]


def test_a_log_row_naming_the_same_squad_is_never_read(world, tmp_path):
    reconcile_log(tmp_path, name="Club FC 2013/14 Blue")
    report, resolver = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [r for r in report.cases if r["provider_team_id"] == MOVING] == []
    assert resolver.asked == []


# --------------------------------------------------------------------------- #
# The hand fixes, rebuilt from their logs
# --------------------------------------------------------------------------- #


def after_the_fix(world):
    """The live tables once 111's alias and its games since Aug 1 moved to target-1."""
    for a in world.aliases:
        if a["provider_team_id"] == MOVING:
            a["team_id_master"] = TARGET
    for g in world.moving_games:
        g["home_team_master_id"] = TARGET
    world.eligible[T] -= 1
    world.eligible[TARGET] += 1
    return world


def write_receipts(tmp_path, world, *, name_move_log=True, write_move_log=True):
    """The split tool logs its destination as `new_team` whether it created the row or not."""
    folder = tmp_path / "fused_rows_2026-12-09"
    (folder / "logs").mkdir(parents=True)
    split = {
        "at": "2026-12-09T21:00:00+00:00",
        "new_team": TARGET,
        "aliases": [
            {"provider_id": GS, "provider_team_id": MOVING, "from": T, "to": TARGET, "prior_method": "direct_id"}
        ],
    }
    (folder / "logs" / "split_111.json").write_text(json.dumps(split), encoding="utf-8")
    move_log = "move_game_sides_20261209_210353.json"
    progress = {MOVING: {"row": T, "group": "A", "target": TARGET, "status": "done"}}
    if name_move_log:
        progress[MOVING]["move_logs"] = [f"C:\\PitchRank\\data\\exports\\{move_log}"]
    (folder / "progress.json").write_text(json.dumps(progress), encoding="utf-8")
    if write_move_log:
        moves = [
            {"game_id": g["id"], "side": "home", "from": T, "to": TARGET, "result": "moved"} for g in world.moving_games
        ]
        (tmp_path / move_log).write_text(json.dumps(moves), encoding="utf-8")
    (folder / "gotsport_details.json").write_text(json.dumps({MOVING: {**RED, "club": "Club FC"}}), encoding="utf-8")


def case_rows(report):
    """The hand-fix rows of ids, without the rows naming hand-fix folders the test never wrote."""
    return [r for r in report.hand if r["provider_team_id"]]


def test_a_hand_fix_is_rebuilt_from_its_logs_and_matched(world, tmp_path):
    after_the_fix(world)
    write_receipts(tmp_path, world)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [row] = case_rows(report)
    assert (row["provider_team_id"], row["fixed_target"], row["moved_since_aug_1"]) == (MOVING, TARGET, 2)
    assert (row["outcome"], row["verdict"], row["rule_target"], row["rule_games"]) == ("matched", "settled", TARGET, 2)


def test_the_rebuild_puts_the_moved_alias_back_on_its_old_team(world, tmp_path):
    after_the_fix(world)
    write_receipts(tmp_path, world)
    reader = audit.Reader(build(world), TODAY)
    view = audit.View(reader, audit.overlay_from(audit.inventory(tmp_path, reader.provider_codes)))

    assert {a["provider_team_id"] for a in view.aliases_on(view.family(T))} == {MOVING, OWN}
    assert {a["provider_team_id"] for a in view.aliases_on(view.family(TARGET))} == {TARGET_ID}


def test_a_hand_fix_whose_move_log_is_missing_is_unrebuildable(world, tmp_path):
    after_the_fix(world)
    write_receipts(tmp_path, world, write_move_log=False)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [row] = case_rows(report)
    assert (row["outcome"], row["detail"]) == ("unrebuildable", "missing: move_game_sides_20261209_210353.json")


def test_a_hand_fix_whose_games_the_logs_do_not_reach_is_a_miss(world, tmp_path):
    """No receipt names the move log, so the games stay on target-1 in the rebuild: 111 has no
    game on team-t since Aug 1, and the rule raises nothing."""
    after_the_fix(world)
    write_receipts(tmp_path, world, name_move_log=False, write_move_log=False)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [row] = case_rows(report)
    assert (row["outcome"], row["verdict"], row["detail"]) == ("miss", "none", "none: ")


def test_a_split_onto_a_team_that_already_existed_is_scored_against_that_team(world, tmp_path):
    after_the_fix(world)
    write_receipts(tmp_path, world)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [row] = case_rows(report)
    assert (row["target_was_new"], row["outcome"]) == (False, "matched")


def test_a_split_onto_a_team_the_fix_created_wants_a_new_team(world, tmp_path):
    for t in world.teams:
        if t["team_id_master"] == TARGET:
            t["created_at"] = "2026-12-09T20:59:59+00:00"
    after_the_fix(world)
    write_receipts(tmp_path, world)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [row] = case_rows(report)
    assert (row["target_was_new"], row["outcome"], row["rule_new_team"]) == (True, "matched", "Club FC 2013/14 Red")


def test_a_hand_fix_whose_receipt_cannot_be_read_is_unrebuildable(world, tmp_path):
    after_the_fix(world)
    write_receipts(tmp_path, world)
    (tmp_path / "fused_rows_2026-12-09" / "logs" / "move_truncated.json").write_text('[{"game_id": ', encoding="utf-8")

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [row] = case_rows(report)
    assert (row["outcome"], row["detail"]) == ("unrebuildable", "missing: unreadable move_truncated.json")


def test_revert_hide_and_rename_receipts_are_rebuilt_into_the_state_before_the_fix(tmp_path):
    folder = tmp_path / "fused_rows_2026-12-09"
    (folder / "logs").mkdir(parents=True)
    merge_row = {"id": "map-1", "deprecated_team_id": "old-row", "canonical_team_id": T}
    revert = {
        "executed": True,
        "written_at": "2026-12-09T22:00:00+00:00",
        "merge_row": merge_row,
        "aliases_predicted_to_move": [{"provider_id": GS, "provider_team_id": "777"}],
    }
    (folder / "logs" / "revert_old_row.json").write_text(json.dumps(revert), encoding="utf-8")
    snapshot = {"canonical_team_id": T, "merged_at": "2025-03-01T00:00:00+00:00"}
    progress = {"888": {"status": "done", "deprecated": "mid-row", "merge_snapshot": snapshot}}
    (folder / "progress.json").write_text(json.dumps(progress), encoding="utf-8")
    listed = [{"id": "g-hide-1", "provider_team_id": "777", "row": T, "at": "2026-12-09T22:01:00+00:00"}]
    (folder / "logs" / "hidden_list.json").write_text(json.dumps(listed), encoding="utf-8")
    keyed = {"row": T, "provider_team_id": "777", "hidden": [{"id": "g-hide-2", "game_date": "2026-10-02"}]}
    (folder / "logs" / "unscored_hidden.json").write_text(json.dumps(keyed), encoding="utf-8")
    with (folder / "apply_team_fields_20261209_220500.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["team_id_master", "field", "old_value", "new_value", "result"])
        writer.writeheader()
        writer.writerow(
            {
                "team_id_master": T,
                "field": "team_name",
                "old_value": "Club FC Blue",
                "new_value": "X",
                "result": "updated",
            }
        )

    receipts = audit.inventory(tmp_path, {GS: "gotsport"})
    overlay = audit.overlay_from(receipts)

    assert sorted((c.pid, c.team, c.target, c.revert) for c in receipts.cases.values()) == [
        ("777", T, "old-row", True),
        ("888", T, "mid-row", True),
    ]
    assert receipts.reverts == [merge_row, {**snapshot, "deprecated_team_id": "mid-row"}]
    assert (overlay.unhidden, overlay.names) == ({"g-hide-1", "g-hide-2"}, {T: "Club FC Blue"})
    assert overlay.merges_added == {"old-row": T, "mid-row": T}


def test_the_rebuild_reads_older_and_same_day_games_as_they_were_before_the_fix(world):
    """A fix moved a game of March 2025, before the window, from team-t to target-1 and hid it."""
    old = game("2025-03-01", TARGET, MOVING, "opp-t0")
    old["is_excluded"] = True
    world.games.append(old)
    overlay = audit.Overlay(sides={(old["id"], "home"): T}, touched={T, TARGET}, unhidden={old["id"]})
    view = audit.View(audit.Reader(build(world), TODAY), overlay)

    [before] = [g for g in view.games_before(view.family(T), GS) if g["id"] == old["id"]]
    [same_day] = view.same_day_games("2025-03-01", (T, "opp-t0"))

    assert (before["home_team_master_id"], before["is_excluded"]) == (T, False)
    assert (same_day["id"], same_day["home_team_master_id"]) == (old["id"], T)


def test_a_provider_name_in_the_hand_fix_report_cannot_run_as_a_formula(world, tmp_path, monkeypatch):
    for t in world.teams:
        if t["team_id_master"] == TARGET:
            t["created_at"] = "2026-12-09T20:59:59+00:00"
    after_the_fix(world)
    write_receipts(tmp_path, world)
    details = tmp_path / "fused_rows_2026-12-09" / "gotsport_details.json"
    details.write_text(
        json.dumps({MOVING: {**RED, "name": "=Club FC 2013/14 Red", "club": "Club FC"}}), encoding="utf-8"
    )

    out = run_main(monkeypatch, build(world), tmp_path, world.eligible)

    [row] = [r for r in read_report(out, "hand_fixes.csv") if r["provider_team_id"]]
    assert (row["outcome"], row["rule_new_team"]) == ("matched", "'=Club FC 2013/14 Red")


def test_a_triage_provider_id_cannot_run_as_a_formula(world, tmp_path, monkeypatch):
    triage_file(tmp_path, [triage_row("reused_id", "=1+2")])
    (tmp_path / "fused_rows_2026-12-09").mkdir()
    (tmp_path / "fused_rows_2026-12-09" / "gotsport_details.json").write_text("{}", encoding="utf-8")

    out = run_main(monkeypatch, build(world), tmp_path, world.eligible)

    [row] = read_report(out, "triage_agreement.csv")
    assert (row["status"], row["provider_team_id"]) == (audit.NOT_LINKED, "'=1+2")


def test_a_hand_fix_folder_that_is_missing_is_reported_as_unrebuildable(world, tmp_path):
    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    missing = sorted(r["folder"] for r in report.hand if r["outcome"] == "unrebuildable")
    assert missing == sorted(audit.HAND_FIX_FOLDERS)


def test_a_target_s_games_of_last_season_are_offered_for_the_copy_check(world):
    reader = audit.Reader(build(world), TODAY)
    view = audit.View(reader)
    built = audit.build_case(view, "gotsport", MOVING, T, TODAY, {})

    [target] = audit.candidates_for(view, built, 2014, None)

    assert sorted({f.day[:7] for f in target.fixtures}) == ["2026-03"]


def test_a_merge_map_row_with_no_merge_record_is_never_a_job_s_merge(world):
    db = build(
        world,
        team_merge_map=[
            {
                "id": "m1",
                "deprecated_team_id": "old-row",
                "canonical_team_id": T,
                "merged_at": "2025-03-01T00:00:00+00:00",
                "merged_by": "pitchrank-bot",
            }
        ],
    )

    [edge] = audit.Reader(db, TODAY).edges()

    assert (edge.actor, audit.rule.is_job(edge)) == ("pitchrank-bot (no merge record)", False)


def test_a_head_to_head_game_moves_the_moving_id_s_side():
    home = audit.rule.Fixture("g-1", "2026-09-05", "home", T, MOVING, T, T)
    away = audit.rule.Fixture("g-1", "2026-09-05", "away", T, OWN, T, T)
    built = SimpleNamespace(
        case=SimpleNamespace(fixtures_of=lambda pid: [f for f in (home, away) if f.provider_team_id == pid])
    )
    o = audit.Outcome(
        "clash pair",
        built,
        audit.rule.Decision(audit.rule.SETTLED, moving_id=MOVING),
        audit.rule.Proposal(moving_id=MOVING, target=TARGET, games=("g-1",)),
        "gotsport",
        MOVING,
        T,
    )

    assert audit.changes_from([o]).sides == {("g-1", "home"): TARGET}


def test_a_reverted_merge_takes_away_the_exclusion_it_carried(world):
    """Only old-row is listed; while it is merged into team-t the listing excludes team-t too."""
    old_row = team("old-row", "Club FC Old", "u14")
    old_row["is_deprecated"] = True
    world.teams.append(old_row)
    merge = {
        "id": "m1",
        "deprecated_team_id": "old-row",
        "canonical_team_id": T,
        "merged_at": "2025-03-01T00:00:00+00:00",
        "merged_by": "x",
    }
    counted = [g for g in world.games if g["home_team_master_id"] == T and g["game_date"] >= "2025-12-10"]
    loaded = {**world.eligible, T: 0, **{g["away_team_master_id"]: 0 for g in counted}}
    changes = audit.Changes(unmerged={"old-row"})

    rows, _, _ = audit.crossings(
        build(world, team_merge_map=[merge]), TODAY, lambda sb, today: loaded, lambda sb: {"old-row"}, changes
    )

    assert [(r["team_id_master"], r["games_before"], r["games_after"]) for r in rows] == [(T, 0, 10)]


def test_a_row_a_revert_brings_back_below_the_boards_gains_no_published_rank(world):
    """old-row, a U8 squad merged into team-t, played ten counted games; undone, team-t keeps its
    own ten and old-row's ten put it on no board."""
    old_row = team("old-row", "Club FC U8", "u8")
    old_row["is_deprecated"] = True
    world.teams.append(old_row)
    loaded = {**world.eligible, T: world.eligible[T] + 10}
    for i in range(10):
        world.teams.append(team(f"opp-r{i}", f"Rival R{i}", "u8", state="AL", club=f"Rival r{i}"))
        world.games.append(game(f"2026-11-{i + 1:02d}", "old-row", "888", f"opp-r{i}"))
        loaded[f"opp-r{i}"] = 1
    merge = {
        "id": "m1",
        "deprecated_team_id": "old-row",
        "canonical_team_id": T,
        "merged_at": "2025-03-01T00:00:00+00:00",
        "merged_by": "x",
    }
    changes = audit.Changes(unmerged={"old-row"})

    rows, _, _ = audit.crossings(
        build(world, team_merge_map=[merge]), TODAY, lambda sb, today: loaded, lambda sb: set(), changes
    )

    assert rows == []


def test_a_younger_relabel_a_later_relabel_reversed_is_not_kept(tmp_path):
    apply_log(tmp_path, "20261001_000000", [{"team_id_master": T, "old_age_group": "u14", "new_age_group": "u13"}])
    apply_log(tmp_path, "20261101_000000", [{"team_id_master": T, "old_age_group": "u13", "new_age_group": "u14"}])
    reader = SimpleNamespace(season_start=date(2026, 8, 1))

    assert audit.relabelled_teams([tmp_path], reader) == {}


def test_a_merged_row_s_younger_relabel_is_reversed_by_its_survivor_s_later_one(tmp_path):
    apply_log(
        tmp_path, "20261001_000000", [{"team_id_master": "old-row", "old_age_group": "u14", "new_age_group": "u13"}]
    )
    apply_log(tmp_path, "20261101_000000", [{"team_id_master": T, "old_age_group": "u13", "new_age_group": "u14"}])
    reader = SimpleNamespace(season_start=date(2026, 8, 1))

    assert audit.relabelled_teams([tmp_path], reader, lambda team_id: {"old-row": T}.get(team_id, team_id)) == {}


def scored(proposal, *, hand_revert=False, target=TARGET, new=False, moved=("g-1", "g-2")):
    hand = audit.HandCase("fused_rows_2026-12-09", GS, MOVING, T, target, "2026-12-09T21:00:00+00:00")
    hand.target_was_new, hand.revert = new, hand_revert
    outcome = audit.Outcome(
        "hand fix",
        SimpleNamespace(case=SimpleNamespace(as_of=TODAY)),
        audit.rule.Decision(audit.rule.SETTLED, moving_id=proposal.moving_id),
        proposal,
        "gotsport",
        MOVING,
        T,
    )
    return audit.score_hand_fix(hand, outcome, dict.fromkeys(moved, "2026-09-05"), [])


MATCHING = audit.rule.Proposal(moving_id=MOVING, target=TARGET, games=("g-1", "g-2"))


@pytest.mark.parametrize(
    "change,kw,detail",
    [
        ({"moving_id": OWN}, {}, "moves 222, not 111"),
        ({"target": "target-2"}, {}, "picks target-2 where the fix used target-1"),
        ({"games": ("g-1", "g-3")}, {}, "moves 1 game(s) the fix did not and misses 1"),
        ({}, {"new": True}, "picks existing target-1 where the fix made a new team"),
    ],
    ids=["moving-id", "target", "games", "new-team"],
)
def test_a_settled_case_unlike_the_fix_is_a_miss(change, kw, detail):
    row = scored(replace(MATCHING, **change), **kw)

    assert (row["outcome"], row["detail"]) == ("miss", detail)


def test_a_settled_case_like_the_fix_is_matched():
    assert (scored(MATCHING)["outcome"], scored(MATCHING)["detail"]) == ("matched", "")


def test_a_revert_fix_is_matched_by_a_proposal_to_revert_the_same_merge():
    edge = audit.rule.MergeEdge("old-row", T, "2026-01-05T10:00:00+00:00", "pitchrank-bot")
    revert = audit.rule.Proposal(moving_id=MOVING, path=audit.rule.MergePath(revert=edge))

    assert scored(revert, hand_revert=True, target="old-row")["outcome"] == "matched"
    assert (
        scored(MATCHING, hand_revert=True, target="old-row")["detail"] == "splits the id where the fix restored old-row"
    )
    assert scored(revert)["detail"] == "reverts the merge of old-row where the fix split the id"
    assert (
        scored(revert, hand_revert=True, target="mid-row")["detail"]
        == "restores old-row where the fix restored mid-row"
    )


def moved_to_a_new_team(world, age_group):
    """Every game team-t played since Aug 1 moved to a new team: ten of them the loader counts."""
    new = "new:gotsport:111"
    changes = audit.Changes(
        sides={
            (g["id"], "home"): new
            for g in world.games
            if g["home_team_master_id"] == T and g["game_date"] >= "2026-08-01"
        },
        new_teams={new: audit.rule.NewTeam("Club FC 2013/14 Red", age_group, "Female", "Club FC", "GA")},
    )
    rows, _, _ = audit.crossings(build(world), TODAY, lambda sb, today: dict(world.eligible), lambda sb: set(), changes)
    return sorted((r["team_id_master"], r["games_before"], r["games_after"], r["direction"]) for r in rows)


def test_a_new_team_on_a_public_board_gains_a_published_rank(world):
    assert moved_to_a_new_team(world, "u13") == [
        ("new:gotsport:111", 0, 10, "gains a rank"),
        (T, 10, 0, "loses its rank"),
    ]


def test_a_new_team_below_the_boards_gains_no_published_rank(world):
    assert moved_to_a_new_team(world, "u8") == [(T, 10, 0, "loses its rank")]


def clash_on_two_days(world):
    """222 played other games on the two days 111 played since Aug 1."""
    for i, day in enumerate(["2026-09-05", "2026-09-12"]):
        world.teams.append(team(f"opp-c{i}", f"Rival C{i} 2012/13", "u14", state="AL", club=f"Rival c{i}"))
        world.games.append(game(day, T, OWN, f"opp-c{i}", score=(0, 3)))
        world.eligible[T] += 1
        world.eligible[f"opp-c{i}"] = 1
    return world


def test_a_clash_pair_raises_the_id_that_is_not_the_team_s_own(world, tmp_path):
    clash_on_two_days(world)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [(r["source"], r["provider_team_id"]) for r in report.cases] == [("clash pair", MOVING)]


def test_a_clash_that_needs_the_other_registration_reads_it_before_deciding(world, tmp_path):
    """GotSport names 111 with team-t's own squad word, so its name and band cannot settle it; the
    clash with 222 decides, and that needs 222's registration read."""
    clash_on_two_days(world)
    blue = {**RED, "name": "Club FC 2013/14 Blue"}
    navy = {**RED, "name": "Club FC 2012/13 Navy", "age": "u14"}

    report, resolver = run_scan(
        build(world), tmp_path, loader=lambda sb, today: dict(world.eligible), answers={MOVING: blue, OWN: navy}
    )

    [case] = report.cases
    assert resolver.asked == [MOVING, OWN]
    assert (case["verdict"], case["reasons"].split("; ")[0]) == (
        "unsettled",
        "222 has too few band-named fixtures in one season to place it",
    )


def move_alias(world, pid, team_id):
    for a in world.aliases:
        if a["provider_team_id"] == pid:
            a["team_id_master"] = team_id


def test_the_team_s_own_id_is_judged_when_its_clash_partner_has_moved_off_the_team(world, tmp_path):
    clash_on_two_days(world)
    move_alias(world, MOVING, TARGET)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert [(r["source"], r["provider_team_id"]) for r in report.cases] == [("clash pair", OWN)]


def test_an_id_chosen_to_move_that_no_longer_links_to_the_team_is_held(world, tmp_path):
    """222 played 2012/13 sides in both seasons and 111 stepped to 2013/14, so the clash picks 111,
    whose link has since moved to target-1."""
    clash_on_two_days(world)
    for i, day in enumerate(["2025-11-01", "2025-11-08"]):
        world.teams.append(team(f"opp-o{i}", f"Rival O{i} 2012/13", "u14", state="AL", club=f"Rival o{i}"))
        world.games.append(game(day, T, OWN, f"opp-o{i}"))
    move_alias(world, MOVING, TARGET)
    blue = {**RED, "name": "Club FC 2013/14 Blue"}
    navy = {**RED, "name": "Club FC 2012/13 Navy", "age": "u14"}

    report, _ = run_scan(
        build(world), tmp_path, loader=lambda sb, today: dict(world.eligible), answers={MOVING: blue, OWN: navy}
    )

    [case] = report.cases
    assert (case["provider_team_id"], case["path"], case["moving_id"], case["verdict"], case["reasons"]) == (
        OWN,
        audit.rule.CLASH,
        MOVING,
        "unsettled",
        "111: the id no longer links to the team",
    )


class _CountedStatements(audit.GotSportStatements):
    def get(self, pid):
        self.calls = getattr(self, "calls", 0) + 1
        assert self.calls < 20, "the read loop asked again for an answer it already holds"
        return super().get(pid)


def test_a_clash_whose_other_registration_cannot_be_read_stops_unevaluated(world, tmp_path):
    clash_on_two_days(world)
    resolver = _Resolver({MOVING: {**RED, "name": "Club FC 2013/14 Blue"}}, failing={OWN})

    report = audit.scan(
        build(world),
        TODAY,
        input_root=tmp_path,
        cleanup_root=None,
        gotsport=_CountedStatements(10, resolver=resolver),
        tgs=tgs_reader(),
        loader=lambda sb, today: dict(world.eligible),
    )

    [case] = report.cases
    assert (case["verdict"], case["reasons"]) == ("unevaluated", "the provider read of 222 failed or never ran")
    assert resolver.asked == [MOVING, OWN]


def tgs_clash(world, first, second):
    """Two TGS ids played different games on team-t on two October days."""
    for i, day in enumerate(["2026-10-17", "2026-10-24"]):
        for pid, score in ((first, (2, 1)), (second, (0, 3))):
            opp = f"opp-{pid}-{i}"
            world.teams.append(team(opp, f"Rival {opp}", "u14", state="AL", club=f"Rival {opp}"))
            world.games.append(game(day, T, pid, opp, score=score, provider=TGS))
            world.eligible[T] += 1
            world.eligible[opp] = 1


def tgs_cases(report):
    return sorted((r["source"], r["provider"], r["provider_team_id"]) for r in report.cases if r["provider"] == "tgs")


def test_a_tgs_clash_pair_is_judged_against_tgs_links(world, tmp_path):
    world.aliases += [alias("t-1", T, provider=TGS), alias("t-2", T, provider=TGS)]
    tgs_clash(world, "t-1", "t-2")

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert tgs_cases(report) == [("clash pair", "tgs", "t-1"), ("clash pair", "tgs", "t-2")]


def test_a_tgs_id_unlinked_from_the_team_is_not_judged_for_a_gotsport_link_of_the_same_number(world, tmp_path):
    """GotSport's 111 is linked and in a clash pair of its own; TGS's 111 has no link to team-t."""
    clash_on_two_days(world)
    world.aliases.append(alias("t-2", T, provider=TGS))
    tgs_clash(world, MOVING, "t-2")

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    assert tgs_cases(report) == [("clash pair", "tgs", "t-2")]


def test_a_team_relabelled_younger_is_judged_at_its_old_age_by_every_source(world, tmp_path):
    """The reconcile log reaches 111 before the relabelled source; team-t now stores u13, and only
    its old u14 puts the provider's 2013/14 squad in another band."""
    for t in world.teams:
        if t["team_id_master"] == T:
            t["age_group"] = "u13"
    reconcile_log(tmp_path)
    apply_log(tmp_path, "20261001_000000", [{"team_id_master": T, "old_age_group": "u14", "new_age_group": "u13"}])

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["source"], case["verdict"]) == ("reconcile log", "settled")


def merged_into_team_t(world, *, merged, actor, side="home"):
    """old-row held 111 in February 2025 and was merged into team-t on `merged` by `actor`; every
    later game of 111 is filed under team-t."""
    old_row = team("old-row", "Club FC Blue", "u14")
    old_row["is_deprecated"] = True
    world.teams.append(old_row)
    old = game("2025-02-01", "old-row", MOVING, "opp-t0")
    if side == "away":
        old.update(
            home_team_master_id="opp-t0",
            away_team_master_id="old-row",
            home_provider_id=old["away_provider_id"],
            away_provider_id=MOVING,
        )
    world.games.append(old)
    return build(
        world,
        team_merge_map=[
            {"id": "m1", "deprecated_team_id": "old-row", "canonical_team_id": T, "merged_at": merged, "merged_by": "x"}
        ],
        team_merge_audit=[
            {
                "id": "a1",
                "deprecated_team_id": "old-row",
                "canonical_team_id": T,
                "action": "merge",
                "performed_by": actor,
                "performed_at": merged,
                "reverted_at": None,
            }
        ],
    )


@pytest.mark.parametrize("side", ["home", "away"])
def test_a_link_that_looks_direct_is_traced_through_a_merge_older_than_the_games_read(world, tmp_path, side):
    """A person merged old-row into team-t in March 2025, before the window the reader fetches;
    only 111's older games on old-row show that row held the id first."""
    db = merged_into_team_t(world, merged="2025-03-01T00:00:00+00:00", actor="someone@example.com", side=side)
    reconcile_log(tmp_path)

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["reasons"]) == (
        "unsettled",
        "merge by someone@example.com on 2025-03-01 is in the id's path",
    )


def test_a_merge_inside_the_window_made_before_the_id_played_there_is_traced(world, tmp_path):
    db = merged_into_team_t(world, merged="2025-09-01T00:00:00+00:00", actor="someone@example.com")
    reconcile_log(tmp_path)

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["reasons"]) == (
        "unsettled",
        "merge by someone@example.com on 2025-09-01 is in the id's path",
    )


def test_a_merge_whose_season_shows_two_squads_is_found_for_revert_in_older_games(world, tmp_path):
    """On 2025-02-01, before the job merged old-row into team-t, 111 played on old-row while 222
    played another game on team-t: two squads, so the merge is undone rather than the id split."""
    world.teams.append(team("opp-q", "Rival Q 2013/14", "u13", state="AL", club="Rival q"))
    world.games.append(game("2025-02-01", T, OWN, "opp-q", score=(0, 3)))
    db = merged_into_team_t(world, merged="2025-03-01T00:00:00+00:00", actor="pitchrank-bot")
    reconcile_log(tmp_path)

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["revert_merge"], case["target"], case["new_team_name"]) == (
        "settled",
        "old-row->team-t",
        "",
        "",
    )


def test_a_job_s_merge_traced_through_older_games_moves_each_game_once(world, tmp_path):
    db = merged_into_team_t(world, merged="2025-03-01T00:00:00+00:00", actor="pitchrank-bot")
    reconcile_log(tmp_path)

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["target"], case["games_to_move"]) == ("settled", TARGET, 2)


def freed_target_world(world, tmp_path):
    """333 holds target-1 and played on 09-05, a day 111 played a different game, so target-1 cannot
    take 111's squad; GotSport names 333 the club's 2014/15 Gold, a squad its 2013/14 games of last
    autumn and 2014/15 games this season show it was handed to."""
    for i, (day, band, age) in enumerate([("2025-10-04", "2013/14", "u13"), ("2025-10-11", "2013/14", "u13")]):
        world.teams.append(team(f"opp-w{i}", f"Rival W{i} {band}", age, state="AL", club=f"Rival w{i}"))
        world.games.append(game(day, TARGET, TARGET_ID, f"opp-w{i}"))
    for i, day in enumerate(["2026-09-05", "2026-09-20"]):
        world.teams.append(team(f"opp-z{i}", f"Rival Z{i} 2014/15", "u12", state="AL", club=f"Rival z{i}"))
        world.games.append(game(day, TARGET, TARGET_ID, f"opp-z{i}", score=(1, 1)))
        world.eligible[TARGET] += 1
        world.eligible[f"opp-z{i}"] = 1
    gold_row = [TARGET, TARGET_ID, "Club FC 2013/14 Red", "Club FC 2014/15 Gold", "Club FC", "Club FC", "u13", "u12"]
    reconcile_log(tmp_path, extra=[gold_row])
    return {MOVING: RED, TARGET_ID: {**RED, "name": "Club FC 2014/15 Gold", "age": "u12"}}


def test_a_case_picked_again_reads_its_older_games_once(world, tmp_path, monkeypatch):
    answers = freed_target_world(world, tmp_path)
    db = merged_into_team_t(world, merged="2025-03-01T00:00:00+00:00", actor="pitchrank-bot")
    reads, real = [], audit.View.games_before

    def counted(self, team_ids, provider_id):
        reads.append(frozenset(team_ids))
        return real(self, team_ids, provider_id)

    monkeypatch.setattr(audit.View, "games_before", counted)

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible), answers=answers)

    [case] = [r for r in report.cases if r["provider_team_id"] == MOVING]
    assert (case["verdict"], case["target"]) == ("settled", TARGET)
    assert reads == [frozenset({T, "old-row"})]


def test_a_team_freed_by_a_settled_move_takes_the_incoming_squad(world, tmp_path):
    answers = freed_target_world(world, tmp_path)

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible), answers=answers)

    rows = {r["provider_team_id"]: r for r in report.cases}
    assert (rows[TARGET_ID]["verdict"], rows[TARGET_ID]["new_team_name"]) == ("settled", "Club FC 2014/15 Gold")
    assert (rows[MOVING]["verdict"], rows[MOVING]["target"], rows[MOVING]["new_team_name"]) == (
        "settled",
        TARGET,
        "",
    )


def outcome(pid, team_id, proposal=None, verdict=audit.rule.SETTLED, candidates=()):
    built = SimpleNamespace(
        case=SimpleNamespace(team=SimpleNamespace(team_id=team_id)), candidates=list(candidates), older_read=False
    )
    return audit.Outcome(
        "reconcile log",
        built,
        audit.rule.Decision(verdict, moving_id=pid),
        proposal or audit.rule.Proposal(moving_id=pid),
        "gotsport",
        pid,
        team_id,
    )


class _Repicker:
    """Each re-pick takes target-c, freed by the moves it was handed."""

    def __init__(self):
        self.calls = []

    def repick(self, view, o, moving_this_week):
        self.calls.append((o.pid, moving_this_week))
        proposal = audit.rule.Proposal(moving_id=o.pid, target="target-c", freed_by=frozenset({"x"}) & moving_this_week)
        return replace(o, decision=audit.rule.Decision(audit.rule.SETTLED, moving_id=o.pid), proposal=proposal)


def settled_after_claims(*others, target=None):
    freed = audit.rule.Candidate(
        team_id="target-c",
        provider="gotsport",
        club_key="club fc",
        gender="Female",
        state="GA",
        age_group="u13",
        name="Club FC 2013/14 Red",
        club="Club FC",
        played_aliases=frozenset({"x"}),
    )
    a = outcome("111", T, audit.rule.Proposal(moving_id="111", target=target), candidates=[freed])
    outcomes = {"a": a, "b": outcome("x", "target-c"), **dict(others)}
    evaluator = _Repicker()
    audit.settle_claims(outcomes, evaluator, view=None)
    return outcomes, evaluator


def test_a_case_whose_freed_target_stays_freed_stays_settled():
    outcomes, evaluator = settled_after_claims()

    assert evaluator.calls == [("111", frozenset({"x"}))]
    assert (outcomes["a"].decision.verdict, outcomes["a"].proposal.target) == ("settled", "target-c")


def test_a_case_that_has_a_target_is_picked_again_when_a_freed_team_could_fit_too():
    _, evaluator = settled_after_claims(target="target-old")

    assert evaluator.calls == [("111", frozenset({"x"}))]


def test_a_case_whose_freed_target_depends_on_a_move_left_unsettled_is_unsettled():
    """y also settles on target-c's team, so x and y both qualify there and neither moves."""
    outcomes, _ = settled_after_claims(("c", outcome("y", "target-c")))

    assert [outcomes[k].decision.verdict for k in "abc"] == ["unsettled"] * 3
    assert outcomes["a"].decision.reasons == (audit.FREED_ONLY_IF,)


def test_the_rebuild_reads_only_and_main_writes_its_reports(world, tmp_path, monkeypatch, capsys):
    after_the_fix(world)
    write_receipts(tmp_path, world)
    db = build(world)

    out = run_main(monkeypatch, db, tmp_path, world.eligible)

    assert [r["outcome"] for r in read_report(out, "hand_fixes.csv") if r["provider_team_id"]] == ["matched"]
    assert {p.name for p in out.iterdir()} == {
        "hand_fixes.csv",
        "triage_agreement.csv",
        "cases.csv",
        "age_lanes.csv",
        "crossings.csv",
        "unread.csv",
    }
    printed = capsys.readouterr().out
    assert re.search(r"matched +1\n", printed)
    assert "Offline: every TGS case is unevaluated" in printed
    assert db.writes == []


# --------------------------------------------------------------------------- #
# Age lanes
# --------------------------------------------------------------------------- #


LANE_ROW = {
    "team_id_master": T,
    "action": "would_update",
    "team_name": "Club FC Blue",
    "old_age_group": "u14",
    "new_age_group": "u13",
    "evidence_source": "gotsport",
    "gotsport_registration": OWN,
    "gotsport_team_name": "Club FC 2013/14 Blue",
    "gotsport_club_name": "Club FC",
}


def lane_of(world, tmp_path, rows, aliases=(), games=(), merges=(), teams=()):
    """The bulk lane's counts for a plan of `rows`, each a change to LANE_ROW."""
    plan = [{**LANE_ROW, **row} for row in rows]
    plan_log(tmp_path, list(plan[0]), plan)
    world.aliases += list(aliases)
    world.games += list(games)
    world.teams += list(teams)
    report, _ = run_scan(
        build(world, team_merge_map=list(merges)), tmp_path, loader=lambda sb, today: dict(world.eligible)
    )
    [lane] = report.lanes
    return {k: v for k, v in lane.items() if k not in ("lane", "plan") and v}


def test_a_plan_row_naming_an_unknown_source_is_missing_provenance(world, tmp_path):
    assert lane_of(world, tmp_path, [{"evidence_source": "games"}]) == {
        "rows_to_write": 1,
        "missing provenance": 1,
    }


def excluded(game_row):
    return {**game_row, "is_excluded": True}


@pytest.mark.parametrize(
    ("change", "aliases", "games", "bucket"),
    [
        ({}, (), (), "would_pass"),
        ({"evidence_source": "own_name"}, (), (), "own_name_unaffected"),
        ({"gotsport_registration": "999"}, (), (), "changed link"),
        (
            {"gotsport_registration": "444", "gotsport_team_name": "Club FC 2013/14 Red"},
            [alias("444", T)],
            (),
            "dormant id, other squad's name",
        ),
        (
            {"gotsport_registration": "555", "gotsport_team_name": "Club FC 2013/14 Red"},
            [alias("555", T)],
            [excluded(game("2026-10-20", T, "555", "opp-blank"))],
            "dormant id, other squad's name",
        ),
        ({"gotsport_registration": MOVING, "gotsport_team_name": "Club FC 2013/14 Red"}, (), (), "raised case"),
        ({"gotsport_team_name": ""}, (), (), "failed read"),
        ({"gotsport_registration": ""}, (), (), "missing provenance"),
        ({"team_name": "Club FC 2010 Blue"}, (), (), "name contradicts"),
        ({"team_id_master": "team-gone"}, (), (), "team gone"),
        ({"team_id_master": "team-gone", "team_name": "Club FC 2010 Blue"}, (), (), "name contradicts"),
        ({"team_id_master": T.upper()}, (), (), "would_pass"),
    ],
    ids=[
        "same squad playing",
        "own name",
        "unlinked",
        "dormant",
        "only game excluded",
        "another squad playing",
        "no GotSport name",
        "no registration",
        "name states another year",
        "team no longer live",
        "team gone, its name stating another year",
        "plan id in upper case",
    ],
)
def test_each_lane_row_lands_in_the_bucket_the_applier_would_give_it(world, tmp_path, change, aliases, games, bucket):
    assert lane_of(world, tmp_path, [change], aliases, games) == {"rows_to_write": 1, bucket: 1}


def merge_row(old, survivor):
    return {
        "id": f"m-{old}",
        "deprecated_team_id": old,
        "canonical_team_id": survivor,
        "merged_at": "2026-09-01T00:00:00+00:00",
        "merged_by": "test",
    }


def decided_team():
    sections = json.loads(fbc.OWNER_DECISIONS.read_text(encoding="utf-8-sig"))
    return next(team["team_id"].lower() for body in sections.values() for team in body["teams"])


# team-t's own id 222 played opp-x0 in "League n" on 2026-10-01, 2-1.
APPLIER_CASES = {
    "another provider's game that day": dict(
        games=[game("2026-10-01", T, "777", "opp-q", score=(0, 5), provider=TGS)], bucket="would_pass"
    ),
    "one opponent filed under two rows": dict(
        games=[game("2026-10-01", T, "666", "opp-x0-old", score=(1, 1))],
        merges=[merge_row("opp-x0-old", "opp-x0")],
        bucket="would_pass",
    ),
    "a clash filed under a row merged into the team": dict(
        games=[game("2026-10-01", "t-old", "555", "opp-q", score=(0, 4))],
        merges=[merge_row("t-old", T)],
        bucket="raised case",
    ),
    "a plan row merged away since the plan": dict(
        change={"team_id_master": "t-dep"},
        teams=[{**team("t-dep", "Club FC Blue", "u14"), "is_deprecated": True}],
        merges=[merge_row("t-dep", T)],
        bucket="team gone",
    ),
    "a live plan row whose merge entry took its registration away": dict(
        change={"team_id_master": "t-live", "gotsport_registration": "777"},
        teams=[team("t-live", "Club FC Blue", "u14"), team("t-surv", "Club FC Blue", "u14")],
        aliases=[alias("777", "t-surv")],
        games=[game("2026-10-12", "t-surv", "777", "opp-x0")],
        eligible={"t-surv": 1, "opp-x0": 2},
        merges=[merge_row("t-live", "t-surv")],
        bucket="changed link",
    ),
}


@pytest.mark.parametrize("case", APPLIER_CASES.values(), ids=APPLIER_CASES.keys())
def test_the_audit_and_the_applier_hold_the_same_rows(world, tmp_path, case):
    """The audit's bucket against the applier's own reused-id decision over the same tables."""
    row = {**LANE_ROW, **case.get("change", {})}
    bucket = case["bucket"]
    merges = case.get("merges", ())
    world.games += case.get("games", [])
    world.teams += case.get("teams", [])
    world.aliases += case.get("aliases", [])
    world.eligible.update(case.get("eligible", {}))

    held = hold.reused_id_holds(build(world, team_merge_map=list(merges)), [row], today=TODAY)
    counts = lane_of(world, tmp_path, [case.get("change", {})], merges=merges)

    assert counts == {"rows_to_write": 1, bucket: 1}
    assert [audit.LANE_CODES[code] for code, _ in held.values()] == (
        [bucket] if bucket in audit.LANE_CODES.values() else []
    )


class _WritingQuery(_Query):
    """The audit's query, letting the applier's guarded update land on the rows its filters match."""

    def execute(self):
        if not self._write:
            return super().execute()
        kind, payload = self._write
        assert kind == "update", f"the applier only updates, not {kind}"
        matched = [row for row in self._db.tables[self._table] if all(test(row) for test in self._tests)]
        for row in matched:
            row.update(payload)
        self._db.writes.append((self._table, kind, payload))
        return SimpleNamespace(data=[dict(row) for row in matched])


class _WritingDB(_DB):
    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _WritingQuery(self, name)


def test_the_audit_counts_what_an_executed_apply_writes(world, tmp_path, monkeypatch):
    """One plan of several rows, through the audit and then through apply_plan --execute over the same
    tables: a row stale since the plan, one already applied, one with a blank deprecation flag, a
    stored u20 the update matches as written, a team with no stored age, rows failing a hold and the
    write's guard at once, and a live row carrying a merge entry into another planned row, whose own
    clash still holds it."""
    world.teams += [
        team("t-moved", "Club FC White", "u15"),
        team("t-done", "Club FC Black", "u13"),
        {**team("t-null", "Club FC Grey", "u14"), "is_deprecated": None},
        team("t-a", "Club FC Green", "u14"),
        team("t-b", "Club FC Gold", "u14"),
        team("t-u20", "Club FC Navy", "u20"),
        team("t-noage", "Club FC Olive", None),
        team("t-moved-name", "Club FC 2010 Grey", "u15"),
        team("t-moved-unlinked", "Club FC Teal", "u15"),
        {**team("t-null-unlinked", "Club FC Plum", "u14"), "is_deprecated": None},
    ]
    world.aliases += [alias("881", "t-a"), alias("883", "t-b")]
    world.games += [
        game("2026-10-20", "t-a", "881", "opp-x0", score=(2, 1)),
        game("2026-10-20", "t-a", "882", "opp-x1", score=(0, 3)),
        game("2026-10-21", "t-b", "883", "opp-x2"),
    ]
    world.eligible.update({"t-b": 3, "opp-x0": 2, "opp-x1": 2, "opp-x2": 2})
    own_name = {"evidence_source": "own_name", "gotsport_registration": "", "gotsport_team_name": ""}
    plan = [
        LANE_ROW,
        {**LANE_ROW, **own_name, "team_id_master": "t-moved", "team_name": "Club FC White"},
        {**LANE_ROW, **own_name, "team_id_master": "t-done", "team_name": "Club FC Black"},
        {**LANE_ROW, **own_name, "team_id_master": "t-null", "team_name": "Club FC Grey"},
        {**LANE_ROW, "team_id_master": "t-a", "team_name": "Club FC Green", "gotsport_registration": "881",
         "gotsport_team_name": "Club FC 2013/14 Green"},
        {**LANE_ROW, "team_id_master": "t-b", "team_name": "Club FC Gold", "gotsport_registration": "883",
         "gotsport_team_name": "Club FC 2013/14 Gold"},
        {**LANE_ROW, **own_name, "team_id_master": "t-u20", "team_name": "Club FC Navy", "old_age_group": "u20",
         "new_age_group": "u19"},
        {**LANE_ROW, **own_name, "team_id_master": "t-noage", "team_name": "Club FC Olive", "old_age_group": ""},
        {**LANE_ROW, **own_name, "team_id_master": "t-moved-name", "team_name": "Club FC 2010 Grey"},
        {**LANE_ROW, "team_id_master": "t-moved-unlinked", "team_name": "Club FC Teal", "gotsport_registration": "999",
         "gotsport_team_name": "Club FC 2013/14 Teal"},
        {**LANE_ROW, "team_id_master": "t-null-unlinked", "team_name": "Club FC Plum", "gotsport_registration": "998",
         "gotsport_team_name": "Club FC 2013/14 Plum"},
    ]
    plan_log(tmp_path, list(LANE_ROW), plan)
    db = _WritingDB(
        providers=[{"id": GS, "code": "gotsport"}, {"id": TGS, "code": "tgs"}],
        teams=world.teams,
        games=world.games,
        team_alias_map=world.aliases,
        team_merge_map=[merge_row("t-a", "t-b")],
    )

    report, _ = run_scan(db, tmp_path, loader=lambda sb, today: dict(world.eligible))
    exports = tmp_path / "repo" / "data" / "exports"
    exports.mkdir(parents=True)
    monkeypatch.setattr(fbc, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(fbc, "EXPORTS", exports)
    monkeypatch.setattr(fbc, "__file__", str(tmp_path / "repo" / "scripts" / "fix_band_cohorts.py"))
    _decisions(monkeypatch, tmp_path, {})
    monkeypatch.setattr(fbc, "date", type("_Today", (date,), {"today": classmethod(lambda cls: TODAY)}))
    fbc.apply_plan(
        db,
        tmp_path / "fix_band_cohorts_plan_20261201_000000.csv",
        execute=True,
        limit=None,
        include_collisions=False,
        strong_only=False,
        boarded_only=False,
        skip_name_contradictions=True,
    )

    [lane] = report.lanes
    assert {k: v for k, v in lane.items() if k not in ("lane", "plan") and v} == {
        "rows_to_write": 11,
        "would_pass": 2,
        "own_name_unaffected": 1,
        "raised case": 1,
        "changed link": 2,
        "name contradicts": 1,
        "moved since the plan": 2,
        "already applied": 1,
        "team gone": 1,
    }
    results = {r["team_id_master"]: r["result"] for r in _log_rows(exports)[1]}
    assert results == {
        T: "updated",
        "t-b": "updated",
        "t-u20": "updated",
        "t-a": "held_reused_id",
        "t-moved-unlinked": "held_reused_id",
        "t-null-unlinked": "held_reused_id",
        "t-moved-name": "held_name_contradicts",
        "t-moved": "skipped_moved",
        "t-noage": "skipped_moved",
        "t-done": "already_applied",
        "t-null": "skipped_deprecated",
    }
    ages = {t["team_id_master"]: t["age_group"] for t in db.tables["teams"] if t["team_id_master"] in results}
    assert ages == {
        T: "u13",
        "t-b": "u13",
        "t-u20": "u19",
        "t-a": "u14",
        "t-moved-unlinked": "u15",
        "t-null-unlinked": "u14",
        "t-moved-name": "u15",
        "t-moved": "u15",
        "t-noage": None,
        "t-done": "u13",
        "t-null": "u14",
    }


def test_a_uuid_plan_id_spelled_compact_is_counted_as_the_database_answers_it(world, tmp_path):
    team_id = "0f6a3c2e-1b2d-4c5e-8f90-123456789abc"
    change = {"team_id_master": team_id.replace("-", "").upper(), "evidence_source": "own_name"}

    assert lane_of(world, tmp_path, [change], teams=[team(team_id, "Club FC Blue", "u14")]) == {
        "rows_to_write": 1,
        "own_name_unaffected": 1,
    }


@pytest.mark.parametrize(
    ("change", "bucket"),
    [
        ({"team_id_master": "decided"}, "owner decision"),
        ({"evidence_source": "own_name", "team_name": "Club FC 2010 Blue"}, "name contradicts"),
    ],
    ids=["a team the owner decided", "own name stating another year"],
)
def test_the_applier_s_other_holds_come_first_or_still_apply(world, tmp_path, change, bucket):
    if change.get("team_id_master") == "decided":
        change = {"team_id_master": decided_team()}

    assert lane_of(world, tmp_path, [change]) == {"rows_to_write": 1, bucket: 1}


def test_a_collision_row_is_counted_apart_from_the_rows_to_write(world, tmp_path):
    rows = [{}, {"action": "would_update_collision"}, {"action": "skipped_owner_decision"}]

    assert lane_of(world, tmp_path, rows) == {"rows_to_write": 1, "collisions": 1, "would_pass": 1}


def test_main_reports_a_lane_plan(world, tmp_path, monkeypatch, capsys):
    """The summary prints after age_lanes.csv is written, so a lane row it cannot read ends the run."""
    plan_log(tmp_path, list(LANE_ROW), [LANE_ROW])
    saved = tmp_path / audit.SAVED_GOTSPORT
    saved.parent.mkdir(parents=True)
    saved.write_text("{}", encoding="utf-8")

    out = run_main(monkeypatch, build(world), tmp_path, world.eligible)

    [lane] = read_report(out, "age_lanes.csv")
    assert (lane["rows_to_write"], lane["would_pass"]) == ("1", "1")
    assert "own name, unaffected 0; would pass 1;" in capsys.readouterr().out


def test_a_legacy_plan_row_is_held_for_missing_provenance(world, tmp_path):
    plan_log(
        tmp_path,
        ["team_id_master", "action", "new_age_group", "old_age_group"],
        [
            {"team_id_master": T, "action": "would_update", "new_age_group": "u13", "old_age_group": "u14"},
            {"team_id_master": TARGET, "action": "skipped_owner_decision"},
        ],
    )

    report, _ = run_scan(build(world), tmp_path, loader=lambda sb, today: dict(world.eligible))

    [lane] = report.lanes
    assert (lane["lane"], lane["rows_to_write"], lane["missing provenance"], lane["would_pass"]) == (
        "bulk lane",
        1,
        1,
        0,
    )


# --------------------------------------------------------------------------- #
# Reading TGS
# --------------------------------------------------------------------------- #


def structure(*flights):
    lists = {"girlsDivAndFlightList": [], "boysDivAndFlightList": []}
    for flight_id, key in flights:
        lists[key].append({"divisionName": "U13", "flightList": [{"flightID": flight_id, "hasActiveSchedule": True}]})
    return {"data": lists}


def flight_game(day, home, away, home_name="Home", away_name="Away"):
    return {
        "gameDate": f"{day}T10:00:00",
        "hometeamID": home,
        "awayteamID": away,
        "homeTeam": home_name,
        "awayTeam": away_name,
        "homeTeamClub": "Club FC",
        "awayTeamClub": "Rival",
    }


def test_a_tgs_name_takes_its_gender_from_the_list_its_flight_sits_in():
    flights = {
        1: [flight_game("2026-09-05", "500", "501", home_name="Club FC G2013/14 Red")],
        2: [flight_game("2026-09-06", "600", "601", home_name="Club FC B2013/14")],
    }
    reader = tgs_reader(
        get_json=lambda url: structure((1, "girlsDivAndFlightList"), (2, "boysDivAndFlightList")),
        get_flight=lambda event, flight: flights[flight],
    )

    assert reader.get("500", ["9"]) == {
        "read_ok": True,
        "age": "",
        "state": "",
        "name": "Club FC G2013/14 Red",
        "club": "Club FC",
        "gender": "Female",
        "dated": "2026-09-05",
    }
    assert reader.get("600", ["9"])["gender"] == "Male"


def test_an_empty_active_flight_leaves_an_id_it_could_hold_unread():
    flights = {1: [flight_game("2026-09-05", "500", "501")], 2: []}
    reader = tgs_reader(
        get_json=lambda url: structure((1, "girlsDivAndFlightList"), (2, "girlsDivAndFlightList")),
        get_flight=lambda event, flight: flights[flight],
    )

    assert reader.get("777", ["9"])["read_ok"] is False
    assert reader.get("500", ["9"])["read_ok"] is True


def test_an_event_with_an_empty_active_flight_is_reported_as_not_read_in_full(world):
    tgs_game = game("2026-12-06", T, "500", "opp-x0", provider=TGS)
    tgs_game.update(
        source_url="https://example.test/public/event/77", created_at=datetime.now(timezone.utc).isoformat()
    )
    world.games.append(tgs_game)
    flights = {1: [flight_game("2026-12-06", "500", "501", home_name="Club FC G2013/14 Red")], 2: []}
    reader = tgs_reader(
        get_json=lambda url: structure((1, "girlsDivAndFlightList"), (2, "girlsDivAndFlightList")),
        get_flight=lambda event, flight: flights[flight],
    )

    _, failed = audit.tgs_flight_ids(audit.Reader(build(world), TODAY), reader)

    assert failed == ["77"]


def test_a_failed_schedule_read_is_a_failed_read():
    def failing(url):
        raise audit.LiveFetchError(url)

    assert tgs_reader(get_json=failing).get("500", ["9"])["read_ok"] is False


def test_an_unexpected_reader_error_is_not_swallowed():
    def broken(event, flight):
        raise RuntimeError("bug in the reader")

    reader = tgs_reader(get_json=lambda url: structure((1, "girlsDivAndFlightList")), get_flight=broken)

    with pytest.raises(RuntimeError, match="bug in the reader"):
        reader.get("500", ["9"])


def test_offline_reads_no_tgs_at_all():
    with pytest.raises(audit.Unread):
        tgs_reader(offline=True).get("500", ["9"])
