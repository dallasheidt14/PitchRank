"""The weekly age-group re-check derives its population fresh and writes nothing.

Two claims are load-bearing and neither is visible in the run's own output. The
population is rebuilt from the reconcile logs on every run rather than kept by hand, so
each exclusion is tested on a row violating that exclusion alone. And the whole pass is
read-only: it reports what *would* qualify, and applying is a separate approved step.
A double that recorded nothing at ``execute()`` could not tell the two apart.
"""

import csv
import json
import re

import pytest

from scripts import fix_band_cohorts as fbc
from scripts import weekly_age_recheck as war

RECONCILE_ROW = {
    "run_mode": "execute",
    "team_id_master": "22222222-2222-4222-8222-222222222222",
    "stored_age_group": "u14",
    "gotsport_age_group": "u13",
    "gotsport_team_name": "Queen City 2013/2014 B",
}


def _reconcile_row(**overrides):
    return {**RECONCILE_ROW, **overrides}


def _live(row, **overrides):
    team = {
        "team_id_master": row["team_id_master"],
        "team_name": "Queen City 2013/14 Boys",
        "club_name": "Queen City FC",
        "gender": "Male",
        "state_code": "NC",
        "age_group": row["stored_age_group"],
        "is_deprecated": False,
    }
    team.update(overrides)
    return team


class _Db:
    """Records every executed call, so a write is visible even when it changes nothing."""

    def __init__(self):
        self.executed = []

    def table(self, name):
        self.executed.append(("table", name))
        raise AssertionError(f"the weekly re-check queried {name!r}; it is meant to be read-only here")

    @property
    def writes(self):
        return [call for call in self.executed if call[0] in ("update", "insert")]


@pytest.fixture
def exports(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    exports_dir = root / "data" / "exports"
    exports_dir.mkdir(parents=True)
    monkeypatch.setattr(fbc, "ROOT", root)
    monkeypatch.setattr(war, "EXPORTS", exports_dir)
    _decisions(monkeypatch, tmp_path, [])
    return exports_dir


def _decisions(monkeypatch, tmp_path, team_ids):
    path = tmp_path / "owner_decisions.json"
    body = {"left_held": {"decided": "2026-09-19", "teams": [{"team_id": t} for t in team_ids]}}
    path.write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr(fbc, "OWNER_DECISIONS", path)


def _write_reconcile(exports_dir, rows, name="reconcile_teams_with_gotsport_20260915.csv"):
    path = exports_dir / name
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def _population(monkeypatch, exports_dir, reconcile_rows, live_rows):
    _write_reconcile(exports_dir, reconcile_rows)
    monkeypatch.setattr(fbc, "fetch_live", lambda sb, ids: {t["team_id_master"]: t for t in live_rows})
    rows, _ = war.pending_population(_Db(), exports_dir, {})
    return rows


def test_a_team_gotsport_files_younger_is_pending(exports, monkeypatch):
    row = _reconcile_row()

    pending = _population(monkeypatch, exports, [row], [_live(row)])

    assert [p["team_id_master"] for p in pending] == [row["team_id_master"]]
    assert pending[0]["old_age_group"] == "u14"
    assert pending[0]["new_age_group"] == "u13"


def test_a_pending_row_names_gotsport_and_the_registration_and_club_the_reconcile_read(exports, monkeypatch):
    row = _reconcile_row(provider_team_id="9001", gotsport_club_name="Independent FC")

    [pending] = _population(monkeypatch, exports, [row], [_live(row)])

    assert (pending["evidence_source"], pending["gotsport_registration"], pending["gotsport_club_name"]) == (
        "gotsport",
        "9001",
        "Independent FC",
    )


def test_a_team_gotsport_files_older_is_not_pending(exports, monkeypatch):
    """Violates the younger-than-stored rule alone.

    The live row sits a group *above* the reconcile row, so the later
    still-disagrees rule would admit this team. Only the audit filter excludes it,
    which is what makes this fixture a test of that filter rather than of both.
    """
    row = _reconcile_row(stored_age_group="u13", gotsport_age_group="u14")

    assert _population(monkeypatch, exports, [row], [_live(row, age_group="u15")]) == []


def test_a_deprecated_team_is_not_pending(exports, monkeypatch):
    """Violates the deprecation rule alone; GotSport still files it younger."""
    row = _reconcile_row()

    assert _population(monkeypatch, exports, [row], [_live(row, is_deprecated=True)]) == []


def test_a_team_already_moved_to_the_target_is_not_pending(exports, monkeypatch):
    """The correction already landed, so nothing is left to decide.

    The rule reads ``current == target or age_num(target) >= age_num(current)``, and
    the first disjunct cannot be isolated: equal cohorts satisfy the second as well.
    It survives as a short-circuit that keeps a malformed cohort away from age_num,
    so no fixture kills it on its own.
    """
    row = _reconcile_row()

    assert _population(monkeypatch, exports, [row], [_live(row, age_group="u13")]) == []


def test_a_team_the_live_table_no_longer_holds_is_not_pending(exports, monkeypatch):
    row = _reconcile_row()

    assert _population(monkeypatch, exports, [row], []) == []


def test_only_execute_mode_reconcile_rows_are_read(exports, monkeypatch):
    """A dry-run audit row describes a run that wrote nothing, so it names no candidate."""
    row = _reconcile_row(run_mode="dry-run")

    assert _population(monkeypatch, exports, [row], [_live(row)]) == []


def test_the_latest_reconcile_row_per_team_wins(exports, monkeypatch):
    """Later logs supersede earlier ones, so a team corrected since stops qualifying."""
    row = _reconcile_row()
    _write_reconcile(exports, [row], "reconcile_teams_with_gotsport_20260901.csv")
    later = _reconcile_row(stored_age_group="u13", gotsport_age_group="u14")
    _write_reconcile(exports, [later], "reconcile_teams_with_gotsport_20260916.csv")
    monkeypatch.setattr(fbc, "fetch_live", lambda sb, ids: {row["team_id_master"]: _live(row)})

    assert war.pending_population(_Db(), exports, {}) == ([], 0)


def test_the_run_writes_no_database_rows(exports, monkeypatch, capsys):
    """The whole pass is read-only; applying is a separate, approved step."""
    row = _reconcile_row()
    _write_reconcile(exports, [row])
    db = _Db()

    monkeypatch.setattr(fbc, "load_env", lambda: None)
    monkeypatch.setattr(fbc, "get_supabase", lambda: db)
    monkeypatch.setattr(fbc, "fetch_live", lambda sb, ids: {row["team_id_master"]: _live(row)})
    monkeypatch.setattr(fbc, "fetch_all_live_teams", lambda sb: [])

    def _evidence(sb, rows):
        for r in rows:
            r["fixture_verdict"] = "backs_move"
            r["opp_games_proposed"] = 6
            r["opp_games_current"] = 0

    monkeypatch.setattr(fbc, "attach_fixture_evidence", _evidence)

    war.main()

    assert db.writes == []
    assert db.executed == []
    assert "Nothing was written to the database" in capsys.readouterr().out


def test_a_team_without_enough_opponent_games_does_not_qualify(exports, monkeypatch):
    """``MIN_GAMES`` is its own conjunct: the verdict can back the move and still be thin."""
    row = _reconcile_row()
    _write_reconcile(exports, [row])
    db = _Db()

    monkeypatch.setattr(fbc, "load_env", lambda: None)
    monkeypatch.setattr(fbc, "get_supabase", lambda: db)
    monkeypatch.setattr(fbc, "fetch_live", lambda sb, ids: {row["team_id_master"]: _live(row)})
    monkeypatch.setattr(fbc, "fetch_all_live_teams", lambda sb: [])

    def _thin(sb, rows):
        for r in rows:
            r["fixture_verdict"] = "backs_move"
            r["opp_games_proposed"] = war.MIN_GAMES - 1
            r["opp_games_current"] = 0

    monkeypatch.setattr(fbc, "attach_fixture_evidence", _thin)

    war.main()

    plans = sorted(exports.glob("weekly_age_recheck_plan_*.csv"))
    assert plans, "no plan written"
    with plans[-1].open(encoding="utf-8-sig", newline="") as f:
        assert list(csv.DictReader(f)) == []


def test_a_name_whose_birth_year_misses_the_new_group_is_held(exports, monkeypatch):
    """ "14B" is a 2014 birth year (U13 this season), so a move to U15 is held though opponents back it."""
    row = _reconcile_row(stored_age_group="u16", gotsport_age_group="u15")
    _write_reconcile(exports, [row])
    monkeypatch.setattr(fbc, "_soccer_season_year", lambda: 2026)
    monkeypatch.setattr(fbc, "load_env", lambda: None)
    monkeypatch.setattr(fbc, "get_supabase", lambda: _Db())
    monkeypatch.setattr(
        fbc, "fetch_live", lambda sb, ids: {row["team_id_master"]: _live(row, team_name="Club 14B Blue")}
    )
    monkeypatch.setattr(fbc, "fetch_all_live_teams", lambda sb: [])

    def _backed(sb, rows):
        for r in rows:
            r.update(fixture_verdict="backs_move", opp_games_proposed=6, opp_games_current=0)

    monkeypatch.setattr(fbc, "attach_fixture_evidence", _backed)

    war.main()

    report = sorted(exports.glob("weekly_age_recheck_2*.md"))[-1].read_text(encoding="utf-8")
    assert "**0 teams now qualify**" in report
    assert "| Held — our name states a different age | 1 |" in report
def _qualifies(monkeypatch, db):
    monkeypatch.setattr(fbc, "load_env", lambda: None)
    monkeypatch.setattr(fbc, "get_supabase", lambda: db)
    monkeypatch.setattr(fbc, "fetch_all_live_teams", lambda sb: [])

    def _evidence(sb, rows):
        for r in rows:
            r.update(fixture_verdict="backs_move", opp_games_proposed=6, opp_games_current=0)

    monkeypatch.setattr(fbc, "attach_fixture_evidence", _evidence)


class _MergeDb(_Db):
    """Answers the decisions loader's merge-map read and refuses every other table."""

    def table(self, name):
        if name != "team_merge_map":
            return super().table(name)
        db = self

        class _Q:
            def select(self, columns):
                return self

            def in_(self, column, values):
                return self

            def execute(self):
                db.executed.append(("select", name))
                return type("R", (), {"data": []})()

        return _Q()


def test_a_team_the_owner_decided_is_left_out_before_the_live_read_and_counted(exports, tmp_path, monkeypatch, capsys):
    decided_id = "55555555-5555-4555-8555-555555555555"
    decided, free = _reconcile_row(team_id_master=decided_id), _reconcile_row()
    _write_reconcile(exports, [decided, free])
    _decisions(monkeypatch, tmp_path, [decided_id])
    read = []
    monkeypatch.setattr(fbc, "fetch_live", lambda sb, ids: read.extend(ids) or {free["team_id_master"]: _live(free)})
    db = _MergeDb()
    _qualifies(monkeypatch, db)

    war.main(exports)

    assert read == [free["team_id_master"]]
    assert db.writes == []
    report = sorted(exports.glob("weekly_age_recheck_2*.md"))[-1].read_text(encoding="utf-8")
    assert "| Left out — the owner decided to leave their age | 1 |" in report
    assert "**1 teams now qualify**" in report


def test_the_exports_dir_given_is_read_and_written_and_the_default_gets_nothing(exports, tmp_path, monkeypatch):
    store = tmp_path / "store with space" / "exports"
    store.mkdir(parents=True)
    row = _reconcile_row()
    _write_reconcile(store, [row])
    monkeypatch.setattr(fbc, "fetch_live", lambda sb, ids: {row["team_id_master"]: _live(row)})
    _qualifies(monkeypatch, _Db())

    war.cli(["--exports-dir", str(store)])

    written = sorted(re.sub(r"_[0-9]{8}(?=\.)", "", p.name) for p in store.iterdir())
    assert written == [
        "reconcile_teams_with_gotsport.csv",
        "weekly_age_recheck.md",
        "weekly_age_recheck_history.csv",
        "weekly_age_recheck_last_run.log",
        "weekly_age_recheck_plan.csv",
    ]
    assert list(exports.iterdir()) == []
    report = sorted(store.glob("weekly_age_recheck_2*.md"))[-1].read_text(encoding="utf-8")
    assert "**1 teams now qualify**" in report
    assert f'--exports-dir "{store}" --execute' in report


def test_a_run_that_fails_in_a_fresh_exports_dir_still_records_why(exports, tmp_path, monkeypatch):
    store = tmp_path / "new store" / "exports"
    monkeypatch.setattr(fbc, "load_env", lambda: None)

    def _no_database():
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(fbc, "get_supabase", _no_database)

    with pytest.raises(RuntimeError):
        war.cli(["--exports-dir", str(store)])

    log = (store / "weekly_age_recheck_last_run.log").read_text(encoding="utf-8")
    assert " FAILED\n" in log and "database unreachable" in log
