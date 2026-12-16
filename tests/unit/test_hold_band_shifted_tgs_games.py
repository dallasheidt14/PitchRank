"""The pre-import step that finds TGS games whose id a club handed to another squad.

The base case: TGS id 501 is linked to team T, stored u14 (band 2013). TGS now names it
"Club FC 2013/14 Boys" (band 2014), and last season its games were against u14 opponents, so it has
switched. Its opponent 601 is linked to team OPP, stored u13, and TGS names it at that band, so it is
not listed. Each test changes one input.
"""

import csv
import json
import logging
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import hold_band_shifted_tgs_games as hold
from tests.unit.test_second_squad_guard import _Query as _GuardQuery

AS_OF = date(2026, 12, 10)
TGS_UUID = "prov-tgs"
GOTSPORT_UUID = "prov-gs"
T, OPP = "team-t", "team-o"
ROW_CAP = 5  # below the tables the step pages, so a read that does not page comes back short
COLUMNS = {
    "providers": {"id", "code"},
    "team_alias_map": {"id", "provider_id", "provider_team_id", "team_id_master", "review_status"},
    "team_merge_map": {"deprecated_team_id", "canonical_team_id"},
    "teams": {"team_id_master", "team_name", "age_group", "is_deprecated"},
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
    },
}
CSV_COLUMNS = (
    "provider",
    "event_id",
    "schedule_id",
    "team_id",
    "team_name",
    "opponent_id",
    "opponent_name",
    "game_date",
    "game_time",
    "goals_for",
    "goals_against",
    "home_away",
)


class _Query(_GuardQuery):
    """The guard's strict query, widened to this step's tables, `like`, and writes that raise."""

    def _known(self, column):
        assert column in COLUMNS[self._table], f"{self._table}: unknown column {column!r}"

    def like(self, column, pattern):
        regex = re.compile("^" + re.escape(pattern).replace("%", ".*").replace("_", ".") + "$")
        return self._add(column, lambda row: row[column] is not None and bool(regex.match(str(row[column]))))

    def _writes(self, kind):
        def refuse(*_args, **_kwargs):
            self._db.writes.append((self._table, kind))
            raise AssertionError(f"the hold step wrote to {self._table}")

        return refuse

    insert = property(lambda self: self._writes("insert"))
    update = property(lambda self: self._writes("update"))
    upsert = property(lambda self: self._writes("upsert"))
    delete = property(lambda self: self._writes("delete"))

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
    def __init__(self, **tables):
        for name in COLUMNS:
            tables.setdefault(name, [])
        for name, rows in tables.items():
            for row in rows:
                assert set(row) == COLUMNS[name], f"{name} fixture row has wrong columns: {set(row) ^ COLUMNS[name]}"
        self.tables = {name: list(reversed(rows)) for name, rows in tables.items()}
        self.executed, self.writes, self.failures = [], [], {}
        self.error = RuntimeError("connection reset")

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Query(self, name)


# --------------------------------------------------------------------------- fixtures


def alias(pid, team, *, aid=None, status="approved", provider=TGS_UUID):
    return {
        "id": aid or f"a-{pid}",
        "provider_id": provider,
        "provider_team_id": pid,
        "team_id_master": team,
        "review_status": status,
    }


def team_row(team_id, name, age, *, deprecated=False):
    return {"team_id_master": team_id, "team_name": name, "age_group": age, "is_deprecated": deprecated}


_game_ids = iter(range(1, 10_000))


def game(day, home, away, home_pid, away_pid, *, provider=TGS_UUID, score=(2, 1), excluded=False, gid=None):
    return {
        "id": gid or f"g-{next(_game_ids):05d}",
        "game_date": day,
        "provider_id": provider,
        "home_team_master_id": home,
        "away_team_master_id": away,
        "home_provider_id": home_pid,
        "away_provider_id": away_pid,
        "home_score": score[0],
        "away_score": score[1],
        "is_excluded": excluded,
    }


def last_season(team=T, pid="501", days=("2025-10-04", "2025-10-11"), opponent_band="2012/13", **kw):
    """`pid`'s last-season games on `team`, each against its own opponent named at `opponent_band`."""
    games, teams = [], []
    for n, day in enumerate(days):
        opponent = f"ls-{pid}-{team}-{n}"
        games.append(game(day, team, opponent, pid, f"9{n}{pid}", **kw))
        teams.append(team_row(opponent, f"Rival {n} {opponent_band}", "u14"))
    return games, teams


def db(*, aliases=None, teams=None, games=None, merges=(), extra_teams=()):
    ls_games, ls_teams = last_season()
    return _DB(
        providers=[{"id": TGS_UUID, "code": "tgs"}, {"id": GOTSPORT_UUID, "code": "gotsport"}],
        team_alias_map=[alias("501", T), alias("601", OPP)] if aliases is None else aliases,
        teams=(
            [team_row(T, "Club FC Blue", "u14"), team_row(OPP, "Other SC 2013/14", "u13"), *ls_teams]
            if teams is None
            else teams
        )
        + list(extra_teams),
        games=ls_games if games is None else games,
        team_merge_map=list(merges),
    )


def row(day, team_id, team_name, opponent_id, opponent_name, gf, ga, *, schedule="9001", home_away="H", event="4160"):
    return {
        "provider": "tgs",
        "event_id": event,
        "schedule_id": schedule,
        "team_id": team_id,
        "team_name": team_name,
        "opponent_id": opponent_id,
        "opponent_name": opponent_name,
        "game_date": day,
        "game_time": "10:00:00",
        "goals_for": gf,
        "goals_against": ga,
        "home_away": home_away,
    }


def both(day, a, a_name, b, b_name, ga, gb, **kw):
    """A game's two perspective rows, as the scraper writes it."""
    return [row(day, a, a_name, b, b_name, ga, gb, **kw), row(day, b, b_name, a, a_name, gb, ga, home_away="A", **kw)]


SWITCHED = "Club FC 2013/14 Boys"
OPPONENT = "Other SC 2013/14"


def base_rows():
    return both("2026-09-12", "501", SWITCHED, "601", OPPONENT, "2", "1")


def write_csv(path: Path, rows, columns=CSV_COLUMNS) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)
    return path


def read_csv(path: Path) -> list:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def run(tmp_path, monkeypatch, rows=None, database=None, *args):
    database = database or db()
    monkeypatch.setattr(hold, "get_client", lambda: database)
    tmp_path.mkdir(parents=True, exist_ok=True)
    source = write_csv(tmp_path / "tgs_events_4151_4180.csv", base_rows() if rows is None else rows)
    out = tmp_path / "out"
    summary = tmp_path / "summary.md"
    output = tmp_path / "github-output"
    code = hold.main(
        [
            str(source),
            "--out-dir",
            str(out),
            "--shard",
            "3",
            "--summary-file",
            str(summary),
            "--github-output",
            str(output),
            "--as-of",
            AS_OF.isoformat(),
            *args,
        ]
    )
    assert database.writes == []
    return SimpleNamespace(code=code, source=source, out=out, summary=summary, output=output, db=database)


def report(result):
    return {r["tgs_id"]: r for r in read_csv(result.out / "id_report.csv")}


def shard(result):
    return json.loads((result.out / "shard.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- passing games through


def test_report_mode_hands_the_import_the_scraped_bytes_and_lists_what_it_would_hold(tmp_path, monkeypatch):
    result = run(tmp_path, monkeypatch, None, None, "--mode", "report")

    assert result.code == 0
    assert (result.out / "import.csv").read_bytes() == result.source.read_bytes()
    assert report(result)["501"]["disposition"] == "held"
    held = read_csv(result.out / "held_games.csv")
    assert [
        (r["held_ids"], r["linked_teams"], r["linked_ages"], r["name_bands"], r["votes_for_team"], r["votes_other"])
        for r in held
    ] == [("501", T, "u14", "2014", "2", "0")] * 2
    assert [(r["stored_match"], r["mode"]) for r in held] == [("none", "report")] * 2
    row = report(result)["501"]
    assert (row["name_bands"], row["name_unique"], row["team_bands"], row["distance"], row["held_fixtures"]) == (
        "2014",
        "True",
        "2013",
        "one younger",
        "1",
    )
    assert shard(result) == {
        "mode": "report",
        "shard": "3",
        "fixtures_total": 1,
        "fixtures_in_scope": 1,
        "fixtures_held": 1,
        "fixtures_passed": 1,
    }


def test_the_mode_defaults_to_report(tmp_path, monkeypatch):
    result = run(tmp_path, monkeypatch)

    assert shard(result)["mode"] == "report"
    assert (result.out / "import.csv").read_bytes() == result.source.read_bytes()


def test_main_names_the_file_it_wrote_in_the_github_output(tmp_path, monkeypatch):
    result = run(tmp_path, monkeypatch)

    lines = result.output.read_text(encoding="utf-8").splitlines()
    assert lines == [f"filtered_csv={result.out / 'import.csv'}"]
    assert Path(lines[0].split("=", 1)[1]).is_file()


def test_hold_mode_leaves_out_both_rows_of_a_held_game(tmp_path, monkeypatch):
    rows = base_rows() + both("2026-09-19", "701", "Third FC", "601", OPPONENT, "0", "0")
    result = run(tmp_path, monkeypatch, rows, None, "--mode", "hold")

    kept = read_csv(result.out / "import.csv")
    assert [(r["team_id"], r["opponent_id"]) for r in kept] == [("701", "601"), ("601", "701")]
    assert [r["mode"] for r in read_csv(result.out / "held_games.csv")] == ["hold", "hold"]
    assert shard(result)["fixtures_passed"] == 1


def test_unscored_half_scored_and_pre_season_games_pass_and_every_total_counts_fixtures(tmp_path, monkeypatch):
    rows = (
        base_rows()
        + both("2026-10-03", "501", SWITCHED, "601", OPPONENT, "", "")
        + both("2026-10-10", "501", SWITCHED, "601", OPPONENT, "3", "")
        + both("2026-07-20", "501", SWITCHED, "601", OPPONENT, "1", "0")
    )
    result = run(tmp_path, monkeypatch, rows, None, "--mode", "hold")

    kept = read_csv(result.out / "import.csv")
    assert sorted({r["game_date"] for r in kept}) == ["2026-07-20", "2026-10-03", "2026-10-10"]
    assert shard(result) == {
        "mode": "hold",
        "shard": "3",
        "fixtures_total": 4,
        "fixtures_in_scope": 1,
        "fixtures_held": 1,
        "fixtures_passed": 3,
    }


# --------------------------------------------------------------------------- who is listed


def test_a_play_up_that_keeps_its_own_band_in_its_name_is_not_listed(tmp_path, monkeypatch):
    rows = both("2026-09-12", "501", "Club FC 2012/13 Boys", "601", OPPONENT, "2", "1")
    result = run(tmp_path, monkeypatch, rows)

    assert report(result) == {}
    assert shard(result)["fixtures_held"] == 0


def test_a_mismatch_with_no_history_is_listed_and_not_held(tmp_path, monkeypatch):
    result = run(tmp_path, monkeypatch, None, db(games=[]))

    assert report(result)["501"]["disposition"] == "mismatch, no switch shown"
    assert read_csv(result.out / "held_games.csv") == []


@pytest.mark.parametrize("age", ["", "u20"], ids=["blank", "out-of-range"])
def test_an_unreadable_stored_age_is_listed_whatever_the_name_says(tmp_path, monkeypatch, age):
    rows = both("2026-09-12", "501", "Club FC Blue", "601", OPPONENT, "2", "1")
    teams = [team_row(T, "Club FC Blue", age), team_row(OPP, OPPONENT, "u13")]
    result = run(tmp_path, monkeypatch, rows, db(teams=teams))

    assert report(result)["501"]["disposition"] == "stored age unreadable"
    assert shard(result)["fixtures_held"] == 0


def test_a_compound_alias_member_links_only_without_a_plain_alias(tmp_path, monkeypatch):
    compound = [alias("501;502", T, aid="a-c"), alias("601", OPP)]
    assert report(run(tmp_path, monkeypatch, None, db(aliases=compound)))["501"]["disposition"] == "held"

    shadowed = [alias("501;502", T, aid="a-c"), alias("501", OPP, aid="a-p"), alias("601", OPP)]
    assert report(run(tmp_path / "2", monkeypatch, None, db(aliases=shadowed))) == {}


def test_a_deprecated_linked_team_is_not_evaluated(tmp_path, monkeypatch):
    teams = [team_row(T, "Club FC Blue", "u14", deprecated=True), team_row(OPP, OPPONENT, "u13")]
    assert report(run(tmp_path, monkeypatch, None, db(teams=teams))) == {}


def test_a_link_to_a_merged_away_team_is_judged_on_its_survivor(tmp_path, monkeypatch):
    aliases = [alias("501", "old-t"), alias("601", OPP)]
    merges = [{"deprecated_team_id": "old-t", "canonical_team_id": T}]
    result = run(tmp_path, monkeypatch, None, db(aliases=aliases, merges=merges))

    assert report(result)["501"]["team_id_master"] == T


def test_a_gotsport_game_carrying_the_same_number_casts_no_vote(tmp_path, monkeypatch):
    games, teams = last_season(provider=GOTSPORT_UUID)
    result = run(tmp_path, monkeypatch, None, db(games=games, extra_teams=teams))

    assert report(result)["501"]["disposition"] == "mismatch, no switch shown"


def test_games_on_a_row_merged_into_the_team_vote(tmp_path, monkeypatch):
    games, teams = last_season(team="old-t")
    merges = [{"deprecated_team_id": "old-t", "canonical_team_id": T}]
    result = run(tmp_path, monkeypatch, None, db(games=games, extra_teams=teams, merges=merges))

    assert (report(result)["501"]["disposition"], report(result)["501"]["votes_for_team"]) == ("held", "2")


def test_a_deciding_vote_and_a_stored_copy_past_the_row_cap_are_still_found(tmp_path, monkeypatch):
    filler, filler_teams = last_season(pid="777", days=[f"2025-11-{d:02d}" for d in range(1, 8)])
    deciding, deciding_teams = last_season(days=("2026-03-01", "2026-03-08"))
    stored = [game(f"2026-09-{d:02d}", T, OPP, "501", "601", score=(0, 0)) for d in range(1, 8)]
    stored.append(game("2026-09-12", T, OPP, "501", "601", score=(2, 1)))
    database = db(games=filler + deciding + stored, extra_teams=filler_teams + deciding_teams)
    result = run(tmp_path, monkeypatch, None, database)

    assert report(result)["501"]["disposition"] == "held"
    assert {r["stored_match"] for r in read_csv(result.out / "held_games.csv")} == {"exact"}


def test_an_opponent_s_name_comes_from_its_team_row_not_the_shard(tmp_path, monkeypatch):
    games, teams = last_season()
    renamed = [dict(t, team_name="Rival Blue") for t in teams]
    result = run(tmp_path, monkeypatch, None, db(games=games, teams=[team_row(T, "Club FC Blue", "u14"), *renamed]))

    assert report(result)["501"]["disposition"] == "mismatch, no switch shown"


# --------------------------------------------------------------------------- stored copies and fixtures


@pytest.mark.parametrize(
    "stored,expected",
    [
        (game("2026-09-12", T, OPP, "501", "601", score=(2, 1)), "exact"),
        (game("2026-09-12", OPP, T, "601", "501", score=(1, 2)), "exact"),
        (game("2026-09-12", T, OPP, "501", "601", score=(3, 1)), "other_score"),
        (game("2026-09-12", T, OPP, "501", "601", score=(None, None)), "unscored"),
        (game("2026-09-13", T, OPP, "501", "601", score=(2, 1)), "none"),
    ],
    ids=["exact", "exact-other-way-round", "other-score", "unscored", "other-day"],
)
def test_the_stored_match_reads_each_kind_of_stored_copy(tmp_path, monkeypatch, stored, expected):
    games, teams = last_season()
    result = run(tmp_path, monkeypatch, None, db(games=[*games, stored], extra_teams=teams))

    assert {r["stored_match"] for r in read_csv(result.out / "held_games.csv")} == {expected}


def test_a_game_held_on_both_sides_counts_once(tmp_path, monkeypatch):
    rows = both("2026-09-12", "501", SWITCHED, "502", "Club FC 2013/14 White", "2", "1")
    games_a, teams_a = last_season()
    games_b, teams_b = last_season(team="team-t2", pid="502")
    database = db(
        aliases=[alias("501", T), alias("502", "team-t2")],
        teams=[team_row(T, "Club FC Blue", "u14"), team_row("team-t2", "Club FC White", "u14"), *teams_a, *teams_b],
        games=games_a + games_b,
    )
    result = run(tmp_path, monkeypatch, rows, database)

    assert shard(result)["fixtures_held"] == 1
    assert (report(result)["501"]["held_fixtures"], report(result)["502"]["held_fixtures"]) == ("1", "1")
    assert [r["held_ids"] for r in read_csv(result.out / "held_games.csv")] == ["501;502", "502;501"]


def test_two_unidentified_opponents_on_one_day_stay_two_fixtures_and_neither_is_stored(tmp_path, monkeypatch):
    rows = [
        row("2026-09-12", "501", SWITCHED, "", "Mystery A", "1", "0"),
        row("2026-09-12", "501", SWITCHED, "", "Mystery B", "1", "0"),
    ]
    result = run(tmp_path, monkeypatch, rows)

    assert shard(result)["fixtures_held"] == 2
    assert {r["stored_match"] for r in read_csv(result.out / "held_games.csv")} == {"none"}


# --------------------------------------------------------------------------- names


def test_a_u_age_in_a_flight_that_began_before_aug_1_gives_no_band(tmp_path, monkeypatch):
    rows = both("2026-09-12", "501", "Club FC U13 Boys", "601", OPPONENT, "2", "1", schedule="8000") + [
        row("2026-07-25", "801", "Early FC", "802", "Late FC", "1", "1", schedule="8000")
    ]
    assert report(run(tmp_path, monkeypatch, rows)) == {}

    current = both("2026-09-12", "501", "Club FC U13 Boys", "601", OPPONENT, "2", "1", schedule="8001")
    assert report(run(tmp_path / "2", monkeypatch, current))["501"]["disposition"] == "held"


def test_the_newest_name_does_not_depend_on_the_order_flights_were_written(tmp_path, monkeypatch):
    first = row("2026-09-12", "501", SWITCHED, "601", OPPONENT, "2", "1", schedule="9001")
    second = row("2026-09-12", "501", "Club FC 2012/13 Boys", "601", OPPONENT, "0", "0", schedule="9002")

    forward = report(run(tmp_path, monkeypatch, [first, second]))
    backward = report(run(tmp_path / "2", monkeypatch, [second, first]))

    assert forward == backward == {}


# --------------------------------------------------------------------------- re-offered games


def test_the_same_game_passes_once_its_alias_points_at_a_team_of_its_band(tmp_path, monkeypatch):
    database = db(aliases=[alias("501", OPP), alias("601", OPP)])
    assert report(run(tmp_path, monkeypatch, None, database)) == {}


def test_the_same_game_passes_once_the_team_s_stored_age_matches_the_name(tmp_path, monkeypatch):
    database = db(teams=[team_row(T, "Club FC Blue", "u13"), team_row(OPP, OPPONENT, "u13")])
    assert report(run(tmp_path, monkeypatch, None, database)) == {}


def test_after_the_next_aug_1_the_game_belongs_to_last_season_and_passes(tmp_path, monkeypatch):
    result = run(tmp_path, monkeypatch, None, None, "--as-of", "2027-08-02")

    assert result.code == 0
    assert read_csv(result.out / "held_games.csv") == []


@pytest.mark.parametrize("as_of,noted", [("2027-07-05", True), ("2027-06-30", False)], ids=["july", "june"])
def test_from_july_1_the_summary_warns_that_held_games_import_at_aug_1(tmp_path, monkeypatch, as_of, noted):
    result = run(tmp_path, monkeypatch, None, None, "--as-of", as_of)

    assert result.code == 0
    assert ("import onto the linked team at the next Aug 1" in result.summary.read_text(encoding="utf-8")) is noted


# --------------------------------------------------------------------------- privacy and failure


def test_no_tgs_id_reaches_the_log_or_the_summary_but_the_files_carry_them(tmp_path, monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    result = run(tmp_path, monkeypatch)
    captured = capsys.readouterr()

    for text in (captured.out, captured.err, caplog.text, result.summary.read_text(encoding="utf-8")):
        assert "501" not in text
    assert "Club FC 2013/14 Boys" in result.summary.read_text(encoding="utf-8")
    assert "501" in report(result)
    assert logging.getLogger("httpx").level >= logging.WARNING


def test_importing_the_step_quiets_the_http_client_s_request_log():
    """In a real run the root logger is at INFO, so httpx would print every request URL and its TGS
    ids. Other scripts quiet httpx too, so read this module's effect in a fresh interpreter."""
    root = Path(__file__).resolve().parents[2]
    probe = subprocess.run(
        [sys.executable, "-c", f"import logging, {hold.__name__}; print(logging.getLogger('httpx').level)"],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip().splitlines()[-1] == str(logging.WARNING)


@pytest.mark.parametrize("table", ["providers", "team_alias_map", "teams", "games"])
def test_a_failed_read_stops_the_step_naming_only_the_table_and_the_error(tmp_path, monkeypatch, capsys, table):
    database = db()
    database.failures[table] = 99
    database.error = RuntimeError("GET /rest/v1/x?provider_team_id=in.(501,601)")
    result = run(tmp_path, monkeypatch, None, database)
    captured = capsys.readouterr()

    assert result.code == 1
    assert captured.err.strip() == f"failed reading {table}: RuntimeError"
    assert "501" not in captured.out + captured.err
    assert not result.out.exists()


def test_a_merge_map_that_fails_once_is_read_again(tmp_path, monkeypatch):
    database = db()
    database.failures["team_merge_map"] = 1
    assert run(tmp_path, monkeypatch, None, database).code == 0


def test_a_merge_map_that_keeps_failing_stops_the_step(tmp_path, monkeypatch, capsys):
    database = db()
    database.failures["team_merge_map"] = 3
    result = run(tmp_path, monkeypatch, None, database)

    assert result.code == 1
    assert capsys.readouterr().err.strip() == "failed reading team_merge_map: the merge map did not load"
    assert not result.out.exists()


# --------------------------------------------------------------------------- linking, distance and output


@pytest.mark.parametrize(
    "stray",
    [alias("501", T, aid="a-x", status="pending"), alias("501", T, aid="a-x", provider=GOTSPORT_UUID)],
    ids=["pending-tgs-alias", "approved-gotsport-alias"],
)
def test_only_an_approved_tgs_alias_links_an_id(tmp_path, monkeypatch, stray):
    result = run(tmp_path, monkeypatch, None, db(aliases=[stray, alias("601", OPP)]))

    assert report(result) == {}


@pytest.mark.parametrize("stray_status", ["pending", "rejected"])
def test_only_an_approved_compound_alias_links_its_members(tmp_path, monkeypatch, stray_status):
    aliases = [alias("501;502", T, aid="a-c", status=stray_status), alias("601", OPP)]

    assert report(run(tmp_path, monkeypatch, None, db(aliases=aliases))) == {}


@pytest.mark.parametrize(
    "bands,team_bands,expected",
    [
        ({2014}, {2013}, "one younger"),
        ({2016}, {2013}, "two or more younger"),
        ({2011}, {2013}, "older"),
        ({2010}, {2008, 2009}, "one younger"),
        ({2015, 2016}, {2013}, "two or more younger"),
        ({2010, 2011}, {2013}, "older"),
        ({2014, 2015}, {2013}, "uncertain"),
    ],
    ids=["one", "three", "older", "u19-nearest", "single-year-both-far", "single-year-both-older", "single-year-split"],
)
def test_distance_measures_from_the_nearest_team_band_and_doubts_only_a_split_reading(bands, team_bands, expected):
    reading = hold.rule.NameReading(frozenset(bands), len(bands) == 1)

    assert hold.distance(reading, frozenset(team_bands)) == expected


def test_a_scrape_missing_a_required_column_stops_the_step(tmp_path, monkeypatch, capsys):
    database = db()
    monkeypatch.setattr(hold, "get_client", lambda: database)
    columns = [c for c in CSV_COLUMNS if c != "goals_for"]
    source = write_csv(tmp_path / "s.csv", [{c: r[c] for c in columns} for r in base_rows()], columns)

    assert hold.main([str(source), "--out-dir", str(tmp_path / "out"), "--as-of", AS_OF.isoformat()]) == 1
    assert capsys.readouterr().err.strip() == "the scrape CSV lacks columns: goals_for"
    assert not (tmp_path / "out").exists()


def test_an_id_with_only_unscored_games_since_aug_1_is_not_listed(tmp_path, monkeypatch):
    rows = both("2026-10-03", "501", SWITCHED, "601", OPPONENT, "", "")

    assert report(run(tmp_path, monkeypatch, rows)) == {}


def test_games_on_a_row_merged_into_another_team_do_not_vote(tmp_path, monkeypatch):
    games, teams = last_season(team="old-x")
    merges = [{"deprecated_team_id": "old-x", "canonical_team_id": "team-elsewhere"}]
    result = run(tmp_path, monkeypatch, None, db(games=games, extra_teams=teams, merges=merges))

    assert report(result)["501"]["disposition"] == "mismatch, no switch shown"


def test_the_strongest_stored_copy_decides_whatever_order_the_rows_come_in(tmp_path, monkeypatch):
    games, teams = last_season()
    copies = [
        game("2026-09-12", T, OPP, "501", "601", score=(2, 1), gid="g-a"),
        game("2026-09-12", T, OPP, "501", "601", score=(None, None), gid="g-b"),
    ]
    for order in (copies, copies[::-1]):
        result = run(tmp_path / order[0]["id"], monkeypatch, None, db(games=[*games, *order], extra_teams=teams))
        assert {r["stored_match"] for r in read_csv(result.out / "held_games.csv")} == {"exact"}


def test_the_summary_table_names_each_held_team_and_its_count(tmp_path, monkeypatch):
    result = run(tmp_path, monkeypatch)
    text = result.summary.read_text(encoding="utf-8")

    assert "### TGS band-shift hold, shard 3 (report mode: would hold)" in text
    assert "| Would hold | 1 |" in text
    assert "| Club FC 2013/14 Boys | Club FC Blue | 1 |" in text
    assert "Mismatch, no switch shown: 0 ids. Stored age unreadable: 0 ids." in text


def test_a_provider_name_cannot_add_markdown_to_the_summary(tmp_path, monkeypatch):
    name = "Club FC 2013/14 [Sign in](https://evil) | fake | 9 |"
    rows = both("2026-09-12", "501", name, "601", OPPONENT, "2", "1")
    text = run(tmp_path, monkeypatch, rows).summary.read_text(encoding="utf-8")

    held_line = next(line for line in text.splitlines() if "Club FC Blue" in line)
    assert held_line == r"| Club FC 2013/14 \[Sign in\](https://evil) \| fake \| 9 \| | Club FC Blue | 1 |"


def test_an_unexpected_error_prints_its_class_only(tmp_path, monkeypatch, capsys):
    def broken():
        raise ValueError("GET /rest/v1/games?home_provider_id=in.(501)")

    monkeypatch.setattr(hold, "get_client", broken)
    source = write_csv(tmp_path / "s.csv", base_rows())

    assert hold.main([str(source), "--out-dir", str(tmp_path / "out")]) == 1
    assert capsys.readouterr().err == "the hold step failed: ValueError\n"
