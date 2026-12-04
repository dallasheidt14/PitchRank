"""The Kitman import CSV: played games in the season window between linked, same-board squads; two rows each."""

import csv
import re
from datetime import date
from pathlib import Path

import pytest

from scripts import build_mlsnext_kitman_games_csv as build
from src.models import mlsnext_kitman_keys as keys

IMPORTER = Path(__file__).resolve().parents[2] / "scripts" / "import_games_enhanced.py"
SINCE, TODAY = "2026-08-01", "2026-10-14"


def _squad(sid, club, age="u16", division="HD"):
    return {
        "provider_team_id": sid,
        "key": f"{sid}:2026",
        "club_name": club,
        "display_name": f"{club} U{age[1:]} {division}",
        "age_group": age,
        "division": division,
    }


SQUADS = {
    s["provider_team_id"]: s
    for s in [
        _squad("10", "Alpha SC"),
        _squad("11", "Beta FC"),
        _squad("12", "Gamma FC", age="u15"),
        _squad("13", "Delta FC"),
    ]
}
LINKS = {"10:2026": "M1", "11:2026": "M2", "12:2026": "M3"}


def _game(
    home="10", away="11", hs="3", as_="1", status="played", date="2026-09-12",
    division="HD", competition="League", eid="500",
):
    return {
        "event_id": eid,
        "game_date": date,
        "status": status,
        "division": division,
        "competition": competition,
        "age_group": "u16",
        "home_squad_id": home,
        "away_squad_id": away,
        "home_key": f"{home}:2026" if home else "",
        "away_key": f"{away}:2026" if away else "",
        "home_score": hs,
        "away_score": as_,
    }


def _build(games, links=LINKS, squads=SQUADS, moved=frozenset()):
    return build.build_rows(games, squads, links, SINCE, TODAY, set(moved))


def test_a_played_game_between_linked_teams_becomes_two_rows():
    rows, held = _build([_game()])
    assert held == []
    picked = [(r["team_id"], r["opponent_id"], r["home_away"], r["goals_for"], r["goals_against"], r["result"]) for r in rows]
    assert picked == [("10:2026", "11:2026", "H", 3, 1, "W"), ("11:2026", "10:2026", "A", 1, 3, "L")]
    first = rows[0]
    assert first["provider"] == "mlsnext_kitman"
    assert (first["age_group"], first["gender"], first["game_date"]) == ("u16", "Boys", "2026-09-12")
    assert (first["team_name"], first["opponent_name"]) == ("Alpha SC U16 HD", "Beta FC U16 HD")
    assert (first["event_name"], first["competition"], first["division_name"]) == ("MLS NEXT HD - League", "League", "HD")


def test_a_draw_is_d_and_zero_zero_counts():
    rows, _ = _build([_game(hs="0", as_="0")])
    assert [r["result"] for r in rows] == ["D", "D"] and rows[0]["goals_for"] == 0


def test_a_scheduled_game_is_dropped():
    assert _build([_game(hs="", as_="", status="scheduled")]) == ([], [])


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"date": "2026-10-15"}, "completed but dated in the future"),
        ({"date": "2026-07-31"}, "before the season window"),
        ({"away": "13"}, "a team is not linked"),
        ({"away": ""}, "a squad could not be read (see unreadable_squads.csv)"),
        ({"away": "12"}, "the two squads are on different boards"),
    ],
)
def test_a_game_that_cannot_be_imported_is_held_with_its_reason(changes, reason):
    game = _game(**changes)
    rows, held = _build([game])
    assert rows == [] and [(h["event_id"], h["hold_reason"]) for h in held] == [("500", reason)]


def test_the_window_includes_both_edges():
    rows, held = _build([_game(date=SINCE), _game(date=TODAY)])
    assert held == [] and len(rows) == 4


def test_a_game_is_held_when_only_the_away_squad_is_unlinked_and_when_only_the_home_is():
    _, held = _build([_game(home="13", away="11"), _game(home="10", away="13")])
    assert [h["hold_reason"] for h in held] == ["a team is not linked"] * 2


def test_the_future_check_comes_before_the_link_check():
    _, held = _build([_game(date="2026-12-01", away="13")])
    assert held[0]["hold_reason"] == "completed but dated in the future"


def test_a_moved_game_is_held_and_the_rest_still_import():
    rows, held = _build([_game(eid="1"), _game(eid="2", date="2026-09-19")], moved={"1"})
    assert [(h["event_id"], h["hold_reason"]) for h in held] == [("1", "a stored game Kitman moved to this date")]
    assert {r["game_date"] for r in rows} == {"2026-09-19"}


def test_the_moved_check_comes_before_the_future_check():
    _, held = _build([_game(date="2026-12-01")], moved={"500"})
    assert held[0]["hold_reason"] == "a stored game Kitman moved to this date"


def _stored(
    home="10", away="11", hs=3, as_=1, date="2026-09-12", gid=1, provider="prov-kitman", competition="League", **extra
):
    return {
        "id": gid,
        "provider_id": provider,
        "game_date": date,
        "competition": competition,
        "home_provider_id": f"{home}:2026",
        "away_provider_id": f"{away}:2026",
        "home_score": hs,
        "away_score": as_,
        **extra,
    }


@pytest.mark.parametrize(("hs", "as_"), [(3, 1), (0, 0), (1, 0), (0, 2)])
def test_a_played_event_with_a_stored_games_teams_and_score_is_a_moved_game(hs, as_):
    moved = _game(eid="M", date="2026-11-21", hs=str(hs), as_=str(as_))
    assert build.moved_event_ids([moved], [_stored(hs=hs, as_=as_)]) == {"M"}


def test_a_different_score_is_a_new_game():
    moved = _game(eid="M", date="2026-11-21", hs="2", as_="1")
    assert build.moved_event_ids([moved], [_stored()]) == set()


@pytest.mark.parametrize(
    ("hs", "as_"),
    [("1", "1"), ("3", "3")],
    ids=["only the away score matches", "only the home score matches"],
)
def test_one_matching_score_is_not_the_same_result(hs, as_):
    moved = _game(eid="M", date="2026-11-21", hs=hs, as_=as_)
    assert build.moved_event_ids([moved], [_stored()]) == set()


@pytest.mark.parametrize(("hs", "as_"), [("1", "3"), ("3", "1")], ids=["same winner", "other winner"])
def test_a_return_leg_at_the_other_teams_home_is_a_new_game(hs, as_):
    return_leg = _game(home="11", away="10", hs=hs, as_=as_, eid="R", date="2026-11-21")
    assert build.moved_event_ids([return_leg], [_stored()]) == set()


@pytest.mark.parametrize(("home", "away"), [("10", "13"), ("13", "11")], ids=["another away team", "another home team"])
def test_another_pair_with_the_same_score_is_not_the_moved_game(home, away):
    other = _game(home=home, away=away, eid="O", date="2026-11-21")
    assert build.moved_event_ids([other], [_stored()]) == set()


@pytest.mark.parametrize("status", ["played", "scheduled"])
def test_a_stored_game_with_an_event_on_its_date_explains_nothing_else(status):
    on_its_date = _game(eid="A", status=status)
    second_meeting = _game(eid="B", date="2026-10-03")
    assert build.moved_event_ids([on_its_date, second_meeting], [_stored()]) == set()


def test_a_home_and_away_swap_on_the_stored_date_is_still_that_game():
    swapped = _game(home="11", away="10", hs="1", as_="3", eid="A")
    second_meeting = _game(eid="B", date="2026-10-03")
    assert build.moved_event_ids([swapped, second_meeting], [_stored()]) == set()


def test_one_stored_game_accounts_for_one_event_the_earliest():
    later, earlier = _game(eid="L", date="2027-02-07"), _game(eid="E", date="2026-11-21")
    assert build.moved_event_ids([later, earlier], [_stored()]) == {"E"}


def test_a_stored_game_from_a_competition_this_run_did_not_read_is_not_left_behind():
    rematch = _game(eid="R", date="2027-03-14")
    assert build.moved_event_ids([rematch], [_stored(competition="Fest - Showcase")]) == set()
    fest_read = _game(eid="F", competition="Fest - Showcase", status="scheduled", date="2026-12-12")
    assert build.moved_event_ids([rematch, fest_read], [_stored(competition="Fest - Showcase")]) == {"R"}


def test_a_stored_game_from_an_unread_competition_still_counts_as_stored_on_its_date():
    on_its_date = _game(eid="A")
    stored = [_stored(competition="Fest - Showcase"), _stored(gid=2, date="2026-09-19")]
    assert build.moved_event_ids([on_its_date], stored) == set()


def test_two_stored_games_account_for_two_events():
    first, second = _game(eid="1", date="2026-11-21"), _game(eid="2", date="2027-02-07")
    stored = [_stored(), _stored(gid=2, date="2026-09-19")]
    assert build.moved_event_ids([first, second], stored) == {"1", "2"}


def test_an_event_already_stored_on_its_own_date_uses_up_no_stored_game():
    already, moved = _game(eid="A", date="2026-10-03"), _game(eid="M", date="2026-11-21")
    stored = [_stored(), _stored(gid=2, date="2026-10-03")]
    assert build.moved_event_ids([already, moved], stored) == {"M"}


def test_a_game_reopened_as_unplayed_is_held_only_once_it_is_played_with_the_same_score():
    reopened = _game(eid="R", date="2027-06-08", hs="", as_="", status="scheduled")
    assert build.moved_event_ids([reopened], [_stored()]) == set()
    played = _game(eid="R", date="2027-06-08")
    assert build.moved_event_ids([played], [_stored()]) == {"R"}


@pytest.mark.parametrize(("hs", "as_"), [(None, None), (None, 1), (3, None)], ids=["both", "home", "away"])
def test_a_stored_game_missing_a_score_accounts_for_nothing(hs, as_):
    event = _game(eid="E", date="2026-11-21")
    assert build.moved_event_ids([event], [_stored(hs=hs, as_=as_)]) == set()


@pytest.mark.parametrize("score", ["2.0", "TBD", ""])
def test_a_score_that_is_not_a_whole_number_is_passed_over(score):
    odd = _game(eid="O", date="2026-11-21", hs=score)
    assert build.moved_event_ids([odd], [_stored(), _stored(gid=2, date="2026-09-19", hs=None, as_=None)]) == set()


def test_an_unfinished_game_showing_the_stored_score_does_not_use_up_the_stored_game():
    unfinished = _game(eid="U", date="2026-11-14", status="scheduled")
    moved = _game(eid="M", date="2026-11-21")
    assert build.moved_event_ids([unfinished, moved], [_stored()]) == {"M"}


def _whitelist(function_name: str) -> set[str]:
    source = IMPORTER.read_text(encoding="utf-8")
    body = source.split(f"def {function_name}(", 1)[1].split("\ndef ", 1)[0]
    return set(re.findall(r'"(\w+)": row\.get\(', body))


def test_rows_use_only_columns_both_loaders_admit():
    rows, _ = _build([_game()])
    stream, load = _whitelist("stream_games_csv"), _whitelist("load_games_csv")
    assert len(stream) > 20 and len(load) > 20
    assert set(rows[0]) <= stream & load
    assert list(rows[0]) == build.IMPORT_COLUMNS


def test_planned_links_count_a_create_as_new_and_a_keep_as_linked(tmp_path):
    path = tmp_path / "link_plan.csv"
    rows = [
        {"key": "1:2026", "action": "link", "team_id_master": "T1"},
        {"key": "2:2026", "action": "keep", "team_id_master": "T2"},
        {"key": "3:2026", "action": "create", "team_id_master": ""},
        {"key": "4:2026", "action": "hold", "team_id_master": ""},
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["key", "action", "team_id_master"])
        writer.writeheader()
        writer.writerows(rows)
    assert build.planned_links(path) == {"1:2026": "T1", "2:2026": "T2", "3:2026": "new:3:2026"}


class _Teams:
    def __init__(self, rows):
        self.rows = rows

    def table(self, _name):
        return self

    def select(self, *_a):
        return self

    def in_(self, _col, ids):
        self.ids = ids
        return self

    def execute(self):
        class R:
            pass

        result = R()
        result.data = [r for r in self.rows if r["team_id_master"] in self.ids]
        return result


def test_usable_links_keep_only_a_team_on_the_squads_own_board():
    rows = [
        {"team_id_master": "OK", "age_group": "u16", "gender": "Male", "is_deprecated": None},
        {"team_id_master": "AGE", "age_group": "u15", "gender": "Male", "is_deprecated": False},
        {"team_id_master": "SEX", "age_group": "u16", "gender": "Female", "is_deprecated": False},
        {"team_id_master": "DEP", "age_group": "u16", "gender": "Male", "is_deprecated": True},
        {"team_id_master": "UPPER", "age_group": "U16", "gender": "Male", "is_deprecated": False},
    ]
    links = {"1:2026": "OK", "2:2026": "AGE", "3:2026": "SEX", "4:2026": "DEP", "5:2026": "GONE", "6:2026": "UPPER"}
    ages = {key: ("u16",) for key in links}
    assert build.usable_links(_Teams(rows), links, ages) == {"1:2026": "OK", "6:2026": "UPPER"}


def test_a_link_is_judged_against_its_own_squads_age():
    rows = [{"team_id_master": "T", "age_group": "u15", "gender": "Male", "is_deprecated": False}]
    assert build.usable_links(_Teams(rows), {"1:2026": "T"}, {"1:2026": ("u15",)}) == {"1:2026": "T"}
    assert build.usable_links(_Teams(rows), {"1:2026": "T"}, {"1:2026": ("u16",)}) == {}


def test_a_link_is_kept_for_any_age_its_squad_accepts():
    rows = [{"team_id_master": "T", "age_group": "u15", "gender": "Male", "is_deprecated": False}]
    assert build.usable_links(_Teams(rows), {"1:2026": "T"}, {"1:2026": ("u16", "u15")}) == {"1:2026": "T"}
    assert build.usable_links(_Teams(rows), {"1:2026": "T", "2:2026": "T"}, {"1:2026": ("u15",)}) == {"1:2026": "T"}


def _write(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def test_a_planned_run_writes_a_preview_file_not_an_importable_one(tmp_path, monkeypatch, capsys):
    games = [_game(date=date.today().isoformat())]
    _write(tmp_path / "games.csv", list(games[0]), games)
    _write(tmp_path / "squads.csv", list(SQUADS["10"]), list(SQUADS.values()))
    _write(
        tmp_path / "link_plan.csv",
        ["provider_team_id", "key", "action", "team_id_master"],
        [{"provider_team_id": sid, "key": f"{sid}:2026", "action": "create", "team_id_master": ""} for sid in SQUADS],
    )
    monkeypatch.setattr(build, "_new_client", lambda: _live_db([]))
    assert build.main(["--in-dir", str(tmp_path), "--planned"]) == 0
    assert (tmp_path / "import_planned.csv").exists() and not (tmp_path / "import.csv").exists()
    assert (tmp_path / "held_games.csv").exists()
    assert "games_added=1" in capsys.readouterr().out


class _Result:
    def __init__(self, data, count=None):
        self.data, self.count = data, count


class _Query:
    """Applies filters, ordering and windows at execute() and returns only the selected columns."""

    def __init__(self, db, table):
        self.db, self.table = db, table
        self.columns, self.want_count = None, False
        self.checks, self.sort, self.window, self.cap = [], None, None, None

    def select(self, columns="*", count=None):
        self.columns = None if columns == "*" else [c.strip() for c in columns.split(",")]
        self.want_count = count == "exact"
        return self

    def eq(self, column, value):
        self.checks.append(lambda r: r.get(column) == value)
        return self

    def in_(self, column, values):
        assert len(values) <= 100
        self.checks.append(lambda r: r.get(column) in set(values))
        return self

    def gte(self, column, value):
        self.checks.append(lambda r: str(r.get(column)) >= value)
        return self

    def lte(self, column, value):
        self.checks.append(lambda r: str(r.get(column)) <= value)
        return self

    def order(self, column):
        self.sort = column
        return self

    def range(self, start, end):
        assert self.window is None, "a query builder was reused"
        self.window = (start, end)
        return self

    def limit(self, count):
        self.cap = count
        return self

    def execute(self):
        rows = [r for r in self.db.rows[self.table] if all(check(r) for check in self.checks)]
        total = len(rows)
        if self.sort:
            rows = sorted(rows, key=lambda r: r[self.sort])
        if self.window:
            assert self.sort, "a page read without an order can skip or repeat rows"
            rows = rows[self.window[0] : self.window[1] + 1]
        if self.cap is not None:
            rows = rows[: self.cap]
        if self.db.max_rows is not None:
            rows = rows[: self.db.max_rows]
        rows = [{c: r.get(c) for c in self.columns} if self.columns else dict(r) for r in rows]
        return _Result(rows, count=total if self.want_count else None)


class _Db:
    """max_rows plays the server's row cap, which answers a large range with fewer rows than asked."""

    def __init__(self, **tables):
        self.rows = {"providers": [], "team_alias_map": [], "teams": [], "team_merge_map": [], "games": [], **tables}
        self.max_rows = None

    def table(self, name):
        return _Query(self, name)


PROVIDER = "prov-kitman"


def _alias(aid, key, master, status="approved", provider=PROVIDER):
    return {"id": aid, "provider_id": provider, "provider_team_id": key, "team_id_master": master, "review_status": status}


def _live_db(aliases):
    return _Db(
        providers=[{"id": PROVIDER, "code": "mlsnext_kitman"}],
        team_alias_map=aliases,
        teams=[{"team_id_master": m, "age_group": "u16", "gender": "Male", "is_deprecated": None} for m in ("M1", "M2")],
    )


def test_live_links_read_every_page_of_approved_aliases_only(monkeypatch):
    monkeypatch.setattr(build, "PAGE_SIZE", 2)
    aliases = [
        _alias(1, "10:2026", "M1"),
        _alias(2, "11:2026", "M2"),
        _alias(3, "12:2026", "M3"),
        _alias(4, "13:2026", "M4", status="pending"),
        _alias(5, "14:2026", "M5", provider="another-provider"),
        _alias(6, "15:2026", "M6"),
    ]
    assert build.live_links(_live_db(aliases)) == {"10:2026": "M1", "11:2026": "M2", "12:2026": "M3", "15:2026": "M6"}


def test_live_links_refuse_an_id_without_a_season():
    with pytest.raises(SystemExit, match="not season-keyed"):
        build.live_links(_live_db([_alias(1, "10", "M1")]))


def test_live_links_stop_when_the_provider_is_not_seeded():
    with pytest.raises(SystemExit, match="apply migration 20261015120000"):
        build.live_links(_Db())


def test_stored_games_read_every_capped_page_of_this_providers_season_hidden_games_included():
    db = _live_db([])
    db.max_rows = 2
    db.rows["games"] = [
        _stored(gid=6, date="2026-08-01"),
        _stored(gid=3, is_excluded=None),
        _stored(gid=5, date="2026-07-31"),
        _stored(gid=1, is_excluded=False),
        _stored(gid=4, provider="another-provider"),
        _stored(gid=2, is_excluded=True),
    ]
    assert [g["id"] for g in build.stored_games(db, "2026-08-01")] == [1, 2, 3, 6]


def test_no_games_are_stored_before_the_provider_is_seeded():
    assert build.stored_games(_Db(), "2026-08-01") == []


RUN_DAY = "2026-11-09"


class _RunDay(date):
    @classmethod
    def today(cls):
        return cls.fromisoformat(RUN_DAY)


def _live_run(tmp_path, monkeypatch, games, stored, planned=False):
    monkeypatch.setattr(build, "date", _RunDay)
    _write(tmp_path / "games.csv", list(games[0]), games)
    squads = list(SQUADS.values())
    _write(tmp_path / "squads.csv", list(squads[0]), squads)
    db = _live_db([_alias(1, "10:2026", "M1"), _alias(2, "11:2026", "M2")])
    db.rows["games"].extend(stored)
    monkeypatch.setattr(build, "_new_client", lambda: db)
    argv = ["--in-dir", str(tmp_path)]
    if planned:
        plan = [
            {"provider_team_id": sid, "key": f"{sid}:2026", "action": "keep", "team_id_master": f"M{sid}"}
            for sid in SQUADS
        ]
        _write(tmp_path / "link_plan.csv", list(plan[0]), plan)
        argv.append("--planned")
    assert build.main(argv) == 0
    rows = build._read_csv(tmp_path / ("import_planned.csv" if planned else "import.csv"))
    return rows, build._read_csv(tmp_path / "held_games.csv")


@pytest.mark.parametrize("is_excluded", [False, True], ids=["visible", "hidden"])
def test_a_live_run_keeps_a_moved_game_out_of_the_import(tmp_path, monkeypatch, capsys, is_excluded):
    rows, held = _live_run(tmp_path, monkeypatch, [_game(date=RUN_DAY)], [_stored(is_excluded=is_excluded)])
    assert rows == [] and [h["hold_reason"] for h in held] == ["a stored game Kitman moved to this date"]
    out = capsys.readouterr().out
    assert "games_added=0" in out and "moved=1" in out


def test_a_live_run_imports_a_moved_game_with_a_new_score(tmp_path, monkeypatch, capsys):
    rows, _ = _live_run(tmp_path, monkeypatch, [_game(date=RUN_DAY, hs="4", as_="2")], [_stored()])
    assert [(r["team_id"], r["goals_for"]) for r in rows] == [("10:2026", "4"), ("11:2026", "2")]
    assert "games_added=1" in capsys.readouterr().out


def test_a_live_run_imports_a_rematch_while_the_stored_games_event_is_still_on_its_date(tmp_path, monkeypatch):
    still_on_its_date = _game(eid="A", status="scheduled", hs="", as_="")
    rematch = _game(eid="B", date=RUN_DAY)
    rows, held = _live_run(tmp_path, monkeypatch, [still_on_its_date, rematch], [_stored()])
    assert {r["game_date"] for r in rows} == {RUN_DAY} and held == []


def test_a_planned_run_keeps_a_moved_game_out_of_the_preview(tmp_path, monkeypatch, capsys):
    rows, _ = _live_run(tmp_path, monkeypatch, [_game(date=RUN_DAY)], [_stored()], planned=True)
    assert rows == [] and "games_added=0" in capsys.readouterr().out


def test_a_u17_game_against_a_u17b_squad_scraped_from_the_feed_becomes_two_import_rows(tmp_path, monkeypatch):
    from tests.unit.test_scrape_mlsnext_kitman import _event
    from tests.unit.test_scrape_mlsnext_kitman import _run as scrape_run

    league = [_event(1, home=(30, "U17B", 300, "FC Dallas"), away=(31, "U17", 301, "Alpha SC"), scores=(2, 1))]
    academy = [_event(3, home=(20, "U14 AD", 200, "Gamma"), away=(21, "U14 AD", 201, "Delta"))]
    feeds = {"mls-next-league": league, "mls-next-2-academy-division": academy}
    scrape_run(tmp_path, feeds, date(2026, 10, 14), monkeypatch)
    squads = {r["provider_team_id"]: r for r in build._read_csv(tmp_path / "squads.csv")}
    games = [g for g in build._read_csv(tmp_path / "games.csv") if g["event_id"] == "1"]

    rows, held = build.build_rows(games, squads, {"30:2026": "M30", "31:2026": "M31"}, SINCE, TODAY, set())

    assert held == []
    assert [(r["team_id"], r["team_name"], r["age_group"]) for r in rows] == [
        ("30:2026", "FC Dallas U17 HD II", "u17"),
        ("31:2026", "Alpha SC U17 HD", "u17"),
    ]


def test_a_fest_game_between_a_homegrown_and_an_academy_squad_becomes_two_import_rows(tmp_path, monkeypatch):
    from tests.unit.test_scrape_mlsnext_kitman import FEST, _event
    from tests.unit.test_scrape_mlsnext_kitman import _run as scrape_run

    league = [_event(1, home=(10, "U16", 100, "Alpha SC"), away=(11, "U16", 101, "Beta FC"))]
    academy = [_event(3, home=(20, "U16 AD", 200, "Gamma"), away=(21, "U16 AD", 201, "Delta"))]
    fest = [
        _event(7, home=(10, "U16", 100, "Alpha Soccer Club"), away=(20, "U16 AD", 200, "Gamma"), scores=(1, 3),
               competition="Fest - Showcase")
    ]
    feeds = {"mls-next-league": league, "mls-next-2-academy-division": academy, FEST: fest}
    scrape_run(tmp_path, feeds, date(2026, 10, 14), monkeypatch)
    squads = {r["provider_team_id"]: r for r in build._read_csv(tmp_path / "squads.csv")}
    games = [g for g in build._read_csv(tmp_path / "games.csv") if g["event_id"] == "7"]

    rows, held = build.build_rows(games, squads, {"10:2026": "M10", "20:2026": "M20"}, SINCE, TODAY, set())

    assert held == []
    assert [(r["team_id"], r["team_name"], r["goals_for"], r["division_name"], r["event_name"]) for r in rows] == [
        ("10:2026", "Alpha SC U16 HD", 1, "AD/HD", "MLS NEXT AD/HD - Fest - Showcase"),
        ("20:2026", "Gamma U16 AD", 3, "AD/HD", "MLS NEXT AD/HD - Fest - Showcase"),
    ]


def test_a_live_run_imports_games_between_linked_teams_and_holds_the_rest(tmp_path, monkeypatch, capsys):
    today = date.today().isoformat()
    games = [_game(date=today), _game(home="10", away="13", date=today)]
    _write(tmp_path / "games.csv", list(games[0]), games)
    squads = [s for s in SQUADS.values()]
    _write(tmp_path / "squads.csv", list(squads[0]), squads)
    db = _live_db([_alias(1, "10:2026", "M1"), _alias(2, "11:2026", "M2")])
    monkeypatch.setattr(build, "_new_client", lambda: db)
    assert build.main(["--in-dir", str(tmp_path)]) == 0
    imported = list(csv.DictReader((tmp_path / "import.csv").open(encoding="utf-8")))
    assert [(r["team_id"], r["opponent_id"]) for r in imported] == [("10:2026", "11:2026"), ("11:2026", "10:2026")]
    held = list(csv.DictReader((tmp_path / "held_games.csv").open(encoding="utf-8")))
    assert [h["hold_reason"] for h in held] == ["a team is not linked"]
    assert not (tmp_path / "import_planned.csv").exists()
    assert "games_added=1" in capsys.readouterr().out


def test_a_stored_game_with_a_changed_score_still_reaches_the_import_csv(tmp_path, monkeypatch, capsys):
    today = date.today().isoformat()
    games = [_game(date=today, hs="5", as_="1")]
    _write(tmp_path / "games.csv", list(games[0]), games)
    squads = list(SQUADS.values())
    _write(tmp_path / "squads.csv", list(squads[0]), squads)
    db = _live_db([_alias(1, "10:2026", "M1"), _alias(2, "11:2026", "M2")])
    db.rows["games"].append(
        {"id": 1, "game_date": today, "home_team_master_id": "M1", "away_team_master_id": "M2", "home_score": 3, "away_score": 4}
    )
    monkeypatch.setattr(build, "_new_client", lambda: db)
    assert build.main(["--in-dir", str(tmp_path)]) == 0
    imported = list(csv.DictReader((tmp_path / "import.csv").open(encoding="utf-8")))
    assert [(r["team_id"], r["goals_for"], r["goals_against"]) for r in imported] == [
        ("10:2026", "5", "1"),
        ("11:2026", "1", "5"),
    ]
    assert "already_stored=1" in capsys.readouterr().out


def test_a_live_link_to_a_team_on_another_board_holds_that_squads_games(tmp_path, monkeypatch, capsys):
    games = [_game(date=date.today().isoformat())]
    _write(tmp_path / "games.csv", list(games[0]), games)
    squads = list(SQUADS.values())
    _write(tmp_path / "squads.csv", list(squads[0]), squads)
    db = _live_db([_alias(1, "10:2026", "M1"), _alias(2, "11:2026", "M2")])
    db.rows["teams"][1]["age_group"] = "u15"
    monkeypatch.setattr(build, "_new_client", lambda: db)
    assert build.main(["--in-dir", str(tmp_path)]) == 0
    assert "Dropped 1 links" in capsys.readouterr().out
    assert list(csv.DictReader((tmp_path / "import.csv").open(encoding="utf-8"))) == []


def test_a_season_key_survives_the_importers_id_conversion_in_both_loaders(tmp_path):
    from scripts import import_games_enhanced as importer

    rows, _ = _build([_game()])
    _write(tmp_path / "import.csv", build.IMPORT_COLUMNS, rows)
    streamed = [g for batch in importer.stream_games_csv(tmp_path / "import.csv") for g in batch]
    loaded = importer.load_games_csv(tmp_path / "import.csv")
    for games in (streamed, loaded):
        assert [(g["team_id"], g["opponent_id"]) for g in games] == [("10:2026", "11:2026"), ("11:2026", "10:2026")]


@pytest.mark.parametrize(
    ("younger_team", "team_age", "imported"),
    [("M2", "u15", True), ("M2", "u14", False), ("M1", "u15", False)],
    ids=["listed club one board younger", "listed club two boards younger", "the unlisted club one board younger"],
)
def test_only_a_play_up_clubs_squad_imports_through_a_team_one_board_younger(
    tmp_path, monkeypatch, capsys, younger_team, team_age, imported
):
    monkeypatch.setitem(keys.PLAY_UP_CLUBS, "Beta FC", "test")
    monkeypatch.delitem(keys.PLAY_UP_CLUBS, "Alpha SC", raising=False)
    monkeypatch.setattr(build, "date", _RunDay)
    games = [_game(date=RUN_DAY)]
    _write(tmp_path / "games.csv", list(games[0]), games)
    squads = list(SQUADS.values())
    _write(tmp_path / "squads.csv", list(squads[0]), squads)
    db = _live_db([_alias(1, "10:2026", "M1"), _alias(2, "11:2026", "M2")])
    next(t for t in db.rows["teams"] if t["team_id_master"] == younger_team)["age_group"] = team_age
    monkeypatch.setattr(build, "_new_client", lambda: db)
    assert build.main(["--in-dir", str(tmp_path)]) == 0
    rows, held = build._read_csv(tmp_path / "import.csv"), build._read_csv(tmp_path / "held_games.csv")
    out = capsys.readouterr().out
    if imported:
        assert [(r["team_id"], r["opponent_id"], r["age_group"]) for r in rows] == [
            ("10:2026", "11:2026", "u16"),
            ("11:2026", "10:2026", "u16"),
        ]
        assert held == [] and "Dropped" not in out
    else:
        assert rows == [] and [h["hold_reason"] for h in held] == ["a team is not linked"]
        assert "Dropped 1 links" in out
