"""The unknown-opponent match step never proposes a GotSport id for a team already playing this
season under another one, and gives an id one answer across its rows.

``match_row`` is driven through its own candidate fetch and the guard's own reads; ``main`` is
driven end to end, because the one-answer pass works on the report rows ``main`` builds and the
steps after it read nothing else.
"""

import csv
import sys
from datetime import date

import httpx
import pytest
from postgrest.exceptions import APIError

from scripts import auto_match_unknown_opponents as amu
from scripts.export_unknown_opponents import AGGREGATE_FIELDNAMES
from tests.unit.test_second_squad_guard import _DB, GOTSPORT, TGS, game
from tests.unit.test_second_squad_guard import _Query as _GuardQuery

# Not the day the suite runs on, so a decision read from the wall clock shows.
TODAY = date(2026, 11, 20)
OWN, INCOMING = "440001", "770001"
PROVIDERS = [
    {"id": GOTSPORT, "code": "gotsport", "name": "GotSport"},
    {"id": TGS, "code": "tgs", "name": "TGS"},
]
BLOCKED, CHECK_FAILED, SAME_RUN = "second_squad", "second_squad_check_failed", "second_squad_same_run"


class _Query(_GuardQuery):
    """The guard double plus what the match step's candidate fetch and its --execute path call.
    A write is recorded with its payload and filters at execute(); limit() needs no order here
    because the candidate fetch sends none. As in postgrest-py, the builder an update() returns
    has no select(), and an update answers with the rows it matched."""

    def select(self, columns):
        if self._op == "update":
            raise AttributeError("'SyncFilterRequestBuilder' object has no attribute 'select'")
        return super().select(columns)

    def __init__(self, db, table):
        super().__init__(db, table)
        self._op, self._payload, self._limit, self._described = "select", None, None, []

    def eq(self, column, value):
        self._described.append(("eq", column, value))
        return super().eq(column, value)

    def is_(self, column, value):
        self._described.append(("is", column, value))
        return super().is_(column, value)

    def ilike(self, column, pattern):
        return self._add(column, lambda row: str(row[column] or "").lower() == pattern.lower())

    def or_(self, expression):
        clauses = [clause.split(".", 2) for clause in expression.split(",")]
        assert all(op == "eq" for _, op, _ in clauses), f"or_ clause this double does not model: {expression}"
        for column, _, _ in clauses:
            self._known(column)
        self._tests.append(lambda row: any(str(row[column]) == value for column, _, value in clauses))
        return self

    def limit(self, count):
        self._limit = count
        return self

    def upsert(self, payload, on_conflict=None):
        self._op, self._payload = "upsert", payload
        self._described.append(("on_conflict", on_conflict))
        return self

    def update(self, payload):
        self._op, self._payload = "update", payload
        return self

    def execute(self):
        if self._op == "select":
            answer = super().execute()
            answer.data = answer.data[: self._limit] if self._limit is not None else answer.data
            return answer
        self._db.executed.append(self._table)
        self._db.writes.append((self._table, self._op, self._payload, self._described))
        matched = [row for row in self._db.tables[self._table] if all(test(row) for test in self._tests)]
        return type("Answer", (), {"data": matched if self._op == "update" else []})()


class _MatchDB(_DB):
    def __init__(self, teams, games=(), merges=(), providers=PROVIDERS, aliases=()):
        super().__init__(games=games, merges=merges, providers=providers, teams=teams, team_alias_map=aliases)
        self.writes = []

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Query(self, name)


def team(team_id, name="Club 2014 Navy", club="Club", state="OH"):
    return {
        "team_id_master": team_id,
        "team_name": name,
        "club_name": club,
        "age_group": "u13",
        "gender": "Male",
        "state_code": state,
        "is_deprecated": False,
        "provider_id": GOTSPORT,
        "provider_team_id": f"own-{team_id}",
    }


def played(team_id, **kwargs):
    return game(team=team_id, pid=OWN, **kwargs)


def export_row(
    pid=INCOMING, name="Club 2014 Navy", club="Club", *, side="away", state="OH", provider_id=GOTSPORT, code="gotsport"
):
    """An export row for an id GotSport named but gave no state, so the state is the known opponent's."""
    row = dict.fromkeys(AGGREGATE_FIELDNAMES, "")
    row.update(
        provider_code=code,
        provider_id=provider_id,
        unknown_provider_team_id=pid,
        missing_side=side,
        games_count="3",
        unknown_team_name=name,
        unknown_club_name=club,
        unknown_age="U13",
        unknown_gender="Male",
        top_known_team_state=state,
    )
    return row


def decide(db, row=None, *, guard=GOTSPORT, day=TODAY):
    row = row or export_row()
    guarded = {"provider_id": row["provider_id"], "guard_provider_id": guard, "decision_day": day}
    result = amu.match_row(row, db, None, False, 160, 0.95, 0.90, {}, **guarded)
    best = result["best_match"]
    return result["action"], result["block_reason"], best["team_id_master"] if best else None


# --------------------------------------------------------------------------- #
# match_row
# --------------------------------------------------------------------------- #


def test_a_team_playing_under_another_id_this_season_is_not_proposed():
    """The second candidate scores lower and would still link if the block fell through to it."""
    db = _MatchDB([team("busy"), team("quiet", "Club 2014 Navy (7v7)")], games=[played("busy")])

    assert decide(db) == ("no_match", BLOCKED, "busy")


def test_the_same_team_with_no_game_this_season_is_proposed():
    db = _MatchDB([team("busy")], games=[played("busy", day="2026-07-31")])

    assert decide(db) == ("auto_link", "", "busy")
    assert "games" in db.executed


def test_a_scored_game_dated_after_the_decision_day_does_not_block():
    db = _MatchDB([team("busy")], games=[played("busy", day="2026-11-21")])

    assert decide(db) == ("auto_link", "", "busy")


@pytest.mark.parametrize(
    "error",
    [
        APIError({"message": "canceling statement due to statement timeout", "code": "57014"}),
        httpx.ReadTimeout("timed out"),
    ],
    ids=["statement-timeout", "read-timeout"],
)
def test_a_check_that_cannot_run_holds_the_row_for_review(capsys, error):
    """The errors the real client raises: postgrest's APIError and httpx's transport errors."""
    db = _MatchDB([team("busy")], games=[played("busy")])
    db.error = error
    db.failures["games"] = 1

    assert decide(db) == ("review", CHECK_FAILED, "busy")
    assert INCOMING not in capsys.readouterr().out


def test_a_guarded_row_without_a_decision_day_is_held_not_read_against_the_clock():
    db = _MatchDB([team("busy")], games=[played("busy", day="2026-11-21")])

    assert decide(db, day=None) == ("review", CHECK_FAILED, "busy")


def test_the_guard_s_reads_are_retried_like_the_script_s_own(monkeypatch):
    monkeypatch.setattr(amu.time, "sleep", lambda _seconds: None)
    db = _MatchDB([team("busy")], games=[played("busy")])
    db.error = RuntimeError("Server connection closed")
    db.failures = {"team_merge_map": 1, "games": 1}

    assert decide(db) == ("no_match", BLOCKED, "busy")


@pytest.mark.parametrize(
    "row,guard",
    [
        (export_row(provider_id=TGS, code="tgs"), GOTSPORT),
        (export_row(), None),
        (export_row(pid=""), GOTSPORT),
        (export_row(pid="None"), GOTSPORT),
    ],
    ids=["another-provider", "guard-off", "blank-id", "placeholder-id"],
)
def test_the_guard_reads_nothing_for_a_row_it_does_not_cover(row, guard):
    db = _MatchDB([team("busy")], games=[played("busy")])

    assert decide(db, row, guard=guard) == ("auto_link", "", "busy")
    assert db.executed == ["teams"]


@pytest.mark.parametrize(
    "unknown,club,candidate,action",
    [
        ("Club 2014 Navy", "Club", "Club 2014 Navy Tigers", "no_match"),
        ("25 Spring Lakers 2014 Green", "Lakers FC", "Lakers 2014 Green", "review"),
    ],
)
def test_the_guard_reads_nothing_for_a_row_that_is_not_an_automatic_link(unknown, club, candidate, action):
    db = _MatchDB([team("busy", candidate, club)], games=[played("busy")])

    assert decide(db, export_row(name=unknown, club=club)) == (action, "", "busy" if action == "review" else None)
    assert db.executed == ["teams"]


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #


class _Today(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture
def run_main(tmp_path, monkeypatch, capsys):
    def run(db, rows, *argv, clock=_Today):
        export, report = tmp_path / "aggregate.csv", tmp_path / "report.csv"
        with export.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=AGGREGATE_FIELDNAMES)
            writer.writeheader()
            writer.writerows(rows)
        monkeypatch.setattr(amu, "load_env", lambda: None)
        monkeypatch.setattr(amu, "get_supabase", lambda: db)
        monkeypatch.setattr(amu, "date", clock)
        monkeypatch.setattr(sys, "argv", ["amu", "--input", str(export), "--output", str(report), *argv])
        amu.main()
        with report.open(encoding="utf-8") as f:
            return list(csv.DictReader(f)), capsys.readouterr().out

    return run


def outcomes(report):
    return [(r["unknown_provider_team_id"], r["missing_side"], r["action"], r["block_reason"]) for r in report]


# The same id on both sides of its games: GotSport gave it no state, so each row borrows its own
# known opponent's and reaches a different team of the same name.
HOME_ROW = export_row(side="home", state="OH")
AWAY_ROW = export_row(side="away", state="IN")
CONTROL_ROW = export_row("770009", "Solo 2014 Gold", "Solo")
CONTROL_TEAM = team("solo", "Solo 2014 Gold", "Solo")
CONTROL = ("770009", "away", "auto_link", "")


def test_a_row_with_no_provider_id_column_value_is_still_checked(run_main):
    db = _MatchDB([team("busy")], games=[played("busy")])

    report, _ = run_main(db, [export_row(provider_id="")])

    assert outcomes(report) == [(INCOMING, "away", "no_match", BLOCKED)]
    assert report[0]["provider_id"] == GOTSPORT


def test_the_run_decides_every_row_as_of_the_day_it_started(run_main):
    """The game is dated the day after the run starts, and the clock passes it before the row is
    decided: read once, the day leaves the game unplayed."""

    class _PastMidnight(date):
        reads = 0

        @classmethod
        def today(cls):
            cls.reads += 1
            return TODAY if cls.reads == 1 else date(2026, 11, 22)

    db = _MatchDB(
        [team("busy-oh", state="OH"), team("busy-in", state="IN")],
        games=[played("busy-oh", day="2026-11-21"), played("busy-in", day="2026-11-21")],
    )

    report, _ = run_main(db, [export_row("770001", state="OH"), export_row("770002", state="IN")], clock=_PastMidnight)

    assert outcomes(report) == [("770001", "away", "auto_link", ""), ("770002", "away", "auto_link", "")]


def test_the_run_stops_when_the_gotsport_provider_cannot_be_found(run_main):
    db = _MatchDB([team("busy")], providers=[PROVIDERS[1]])

    with pytest.raises(ValueError, match="gotsport"):
        run_main(db, [export_row()])


@pytest.mark.parametrize("rows", [[HOME_ROW, AWAY_ROW], [AWAY_ROW, HOME_ROW]], ids=["blocked-first", "blocked-last"])
def test_an_id_blocked_on_one_row_is_not_linked_through_its_other_row(run_main, rows):
    db = _MatchDB([team("busy", state="OH"), team("quiet", state="IN"), CONTROL_TEAM], games=[played("busy")])

    report, _ = run_main(db, [*rows, CONTROL_ROW])

    assert sorted(outcomes(report)) == sorted(
        [(INCOMING, "home", "no_match", BLOCKED), (INCOMING, "away", "no_match", BLOCKED), CONTROL]
    )


@pytest.mark.parametrize("rows", [[HOME_ROW, AWAY_ROW], [AWAY_ROW, HOME_ROW]], ids=["failed-first", "failed-last"])
def test_an_id_whose_check_failed_gets_neither_a_link_nor_a_team(run_main, rows):
    """Only the home row finds a candidate, so only its check runs, and fails; the away row is a
    plain no-match, which discovery would turn into a team."""
    db = _MatchDB([team("busy", state="OH"), CONTROL_TEAM], games=[played("busy")])
    db.failures["team_merge_map"] = 1

    report, out = run_main(db, [*rows, CONTROL_ROW])

    assert sorted(outcomes(report)) == sorted(
        [(INCOMING, "home", "review", CHECK_FAILED), (INCOMING, "away", "review", CHECK_FAILED), CONTROL]
    )
    assert "Review bucket: 2\n" in out
    assert out.splitlines()[-2:] == ["SECOND_SQUAD_BLOCKED=0", "SECOND_SQUAD_CHECK_FAILED=1"]


@pytest.mark.parametrize("rows", [[HOME_ROW, AWAY_ROW], [AWAY_ROW, HOME_ROW]], ids=["home-first", "away-first"])
def test_a_failed_check_outranks_a_block_on_the_id_s_other_row(run_main, rows):
    """Both teams are playing under another id; the first check fails and the second blocks."""
    db = _MatchDB(
        [team("busy-oh", state="OH"), team("busy-in", state="IN")], games=[played("busy-oh"), played("busy-in")]
    )
    db.failures["team_merge_map"] = 1

    report, _ = run_main(db, rows)

    assert {r["action"] for r in report} == {"review"}
    assert {r["block_reason"] for r in report} == {CHECK_FAILED}


def report_row(pid, side, action, reason, team_id="busy"):
    return {
        "provider_id": GOTSPORT,
        "unknown_provider_team_id": pid,
        "missing_side": side,
        "action": action,
        "block_reason": reason,
        "matched_team_id_master": team_id,
    }


@pytest.mark.parametrize("failed_first", [True, False], ids=["failed-first", "blocked-first"])
def test_the_pass_holds_an_id_whose_check_failed_on_any_of_its_rows(failed_first):
    rows = [
        report_row(INCOMING, "home", "review", CHECK_FAILED, "busy-oh"),
        report_row(INCOMING, "away", "no_match", BLOCKED, "busy-in"),
    ]
    rows = rows if failed_first else rows[::-1]

    amu.settle_second_squads(rows, GOTSPORT)

    assert sorted((r["missing_side"], r["action"], r["block_reason"]) for r in rows) == [
        ("away", "review", CHECK_FAILED),
        ("home", "review", CHECK_FAILED),
    ]


def test_two_ids_proposed_for_one_team_in_one_run_each_get_their_own(run_main):
    db = _MatchDB([team("quiet"), CONTROL_TEAM])

    report, out = run_main(db, [export_row("770001"), export_row("770002"), CONTROL_ROW])

    assert outcomes(report) == [
        ("770001", "away", "no_match", SAME_RUN),
        ("770002", "away", "no_match", SAME_RUN),
        CONTROL,
    ]
    assert out.splitlines()[-2:] == ["SECOND_SQUAD_BLOCKED=2", "SECOND_SQUAD_CHECK_FAILED=0"]


def test_two_ids_on_different_sides_of_their_games_count_as_one_team_s_proposals(run_main):
    """The third id scores 0.95, which a 0.96 bar leaves in review: held, not given a team."""
    db = _MatchDB([team("quiet")])
    rows = [export_row("770001", side="home"), export_row("770002"), export_row("770003", "Club United 2014 Navy")]

    report, _ = run_main(db, rows, "--auto-threshold", "0.96")

    assert outcomes(report) == [
        ("770001", "home", "no_match", SAME_RUN),
        ("770002", "away", "no_match", SAME_RUN),
        ("770003", "away", "review", ""),
    ]


def test_an_id_refused_for_one_team_in_the_same_run_is_not_linked_to_another(run_main):
    """770001's home row and 770002 both propose quiet-oh; 770001's away row proposes quiet-in."""
    db = _MatchDB([team("quiet-oh", state="OH"), team("quiet-in", state="IN")])
    rows = [
        export_row("770001", side="home", state="OH"),
        export_row("770002", state="OH"),
        export_row("770001", state="IN"),
    ]

    report, _ = run_main(db, rows)

    assert outcomes(report) == [
        ("770001", "home", "no_match", SAME_RUN),
        ("770002", "away", "no_match", SAME_RUN),
        ("770001", "away", "no_match", SAME_RUN),
    ]


def test_a_proposal_whose_check_failed_still_counts_toward_two_ids_for_one_team(run_main):
    """770001's check fails, so it is held; 770002 must not link to the team alone."""
    db = _MatchDB([team("quiet")])
    db.failures["team_merge_map"] = 1

    report, out = run_main(db, [export_row("770001"), export_row("770002")])

    assert outcomes(report) == [
        ("770001", "away", "review", CHECK_FAILED),
        ("770002", "away", "no_match", SAME_RUN),
    ]
    assert out.splitlines()[-2:] == ["SECOND_SQUAD_BLOCKED=1", "SECOND_SQUAD_CHECK_FAILED=1"]


def test_one_id_proposed_for_one_team_on_both_its_rows_still_links(run_main):
    db = _MatchDB([team("quiet")])

    report, _ = run_main(db, [export_row(side="home"), export_row(side="away")])

    assert [r["action"] for r in report] == ["auto_link", "auto_link"]


def test_a_row_of_another_provider_is_left_out_of_the_pass(run_main):
    """Two TGS ids proposed for one team are not this guard's to refuse."""
    tgs = {"provider_id": TGS, "code": "tgs"}
    db = _MatchDB([team("quiet")])

    report, _ = run_main(db, [export_row("t-1", **tgs), export_row("t-2", **tgs)])

    assert [(r["action"], r["block_reason"]) for r in report] == [("auto_link", ""), ("auto_link", "")]


def test_a_row_that_links_keeps_its_own_identity_in_the_report(run_main):
    db = _MatchDB([team("busy"), CONTROL_TEAM], games=[played("busy")])

    report, _ = run_main(db, [export_row(), CONTROL_ROW])

    kept = {k: report[1][k] for k in ("provider_code", "provider_id", "unknown_provider_team_id", "missing_side")}
    assert kept == {
        "provider_code": "gotsport",
        "provider_id": GOTSPORT,
        "unknown_provider_team_id": "770009",
        "missing_side": "away",
    }
    assert (report[1]["matched_team_id_master"], report[1]["matched_team_name"]) == ("solo", "Solo 2014 Gold")
    assert list(report[0])[-1] == "block_reason"


def test_the_printed_counts_match_the_report_and_end_with_the_guard_s_own(run_main):
    db = _MatchDB([team("busy", state="OH"), team("quiet", state="IN"), CONTROL_TEAM], games=[played("busy")])

    rows = [
        AWAY_ROW,
        HOME_ROW,
        CONTROL_ROW,
        export_row("770005", "Nobody 2014 Red", "Nobody"),
        export_row("770007", "Club 2014 HD", "Club"),
    ]

    report, out = run_main(db, rows)

    assert [r["action"] for r in report].count("no_match") == 3
    assert (report[-1]["action"], report[-1]["block_reason"]) == ("skip_protected_division", "")
    assert "Auto-link candidates: 1\n" in out
    assert "Review bucket: 0\n" in out
    assert "No match: 3\n" in out
    assert "Skipped (protected division): 1\n" in out
    assert out.splitlines()[-2:] == ["SECOND_SQUAD_BLOCKED=1", "SECOND_SQUAD_CHECK_FAILED=0"]


def test_a_run_with_nothing_to_refuse_still_prints_both_counts(run_main):
    _, out = run_main(_MatchDB([CONTROL_TEAM]), [CONTROL_ROW])

    assert out.splitlines()[-2:] == ["SECOND_SQUAD_BLOCKED=0", "SECOND_SQUAD_CHECK_FAILED=0"]


def test_under_execute_each_row_is_acted_on_as_decided(run_main):
    """The blocked row writes nothing; the id's other row links, since nothing is left to settle
    once a row has been written; and the control row's alias and side update are recorded whole,
    the update counting the unfiled side it fills."""
    unfiled = game(side="away", team=None, pid="770009")
    db = _MatchDB([team("busy", state="OH"), team("quiet", state="IN"), CONTROL_TEAM], games=[played("busy"), unfiled])

    report, _ = run_main(db, [HOME_ROW, AWAY_ROW, CONTROL_ROW], "--execute")

    assert outcomes(report) == [
        (INCOMING, "home", "no_match", BLOCKED),
        (INCOMING, "away", "auto_link", ""),
        CONTROL,
    ]
    assert [r["execute_status"] for r in report] == ["dry_run", "linked", "linked"]
    assert report[2]["games_backfilled"] == "1"
    assert db.writes[2:] == [
        (
            "team_alias_map",
            "upsert",
            {
                "provider_id": GOTSPORT,
                "provider_team_id": "770009",
                "team_id_master": "solo",
                "match_method": "fuzzy_auto",
                "match_confidence": 1.0,
                "review_status": "approved",
            },
            [("on_conflict", "provider_id,provider_team_id")],
        ),
        (
            "games",
            "update",
            {"away_team_master_id": "solo"},
            [
                ("eq", "provider_id", GOTSPORT),
                ("eq", "away_provider_id", "770009"),
                ("is", "away_team_master_id", "null"),
            ],
        ),
    ]
    assert [(table, payload.get("team_id_master")) for table, _, payload, _ in db.writes[:2]] == [
        ("team_alias_map", "quiet"),
        ("games", None),
    ]
