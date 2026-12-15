"""Which folders the age review loads database credentials from."""

import csv
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import fix_band_cohorts as fbc

SCRIPT = Path(__file__).resolve().parents[2] / ".claude/skills/correcting-team-age-groups/scripts/review_age_labels.py"
_spec = importlib.util.spec_from_file_location("review_age_labels", SCRIPT)
ral = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ral)


def test_a_worktree_pointed_at_a_checkout_s_exports_also_reads_that_checkout_s_credentials(tmp_path):
    checkout = tmp_path / "PitchRank"
    (checkout / ".git").mkdir(parents=True)
    exports = checkout / "data" / "exports"
    exports.mkdir(parents=True)

    assert ral.credential_roots(exports) == [ral.REPO, checkout]


def test_a_run_store_outside_any_checkout_adds_no_credentials(tmp_path):
    home = tmp_path / "home"
    exports = home / "pitchrank-cleanup-runs" / "exports"
    exports.mkdir(parents=True)
    (home / ".env.local").write_text("SUPABASE_URL=http://elsewhere.invalid\n", encoding="utf-8")

    assert ral.credential_roots(exports) == [ral.REPO]


def test_a_data_exports_folder_that_is_not_in_a_checkout_adds_no_credentials(tmp_path):
    exports = tmp_path / "somewhere" / "data" / "exports"
    exports.mkdir(parents=True)

    assert ral.credential_roots(exports) == [ral.REPO]


# --------------------------------------------------------------------------- what chose the cohort

YEAR = ["u12", "u13"]


def _witness(answer, asked):
    def witness(a, b):
        asked.append((a, b))
        return answer

    return witness


@pytest.mark.parametrize(
    ("div", "opps", "answer", "gotsport", "expected"),
    [
        ("u12", "", (0, 0, "thin"), "u13", ("u12", "division")),
        ("", "u13", (0, 0, "thin"), "u12", ("u13", "opponents")),
        ("u12", "u12", (0, 0, "thin"), "u13", ("u12", "division")),
        ("", "", (3, 0, "A"), "u13", ("u12", "year_witness")),
        ("", "", (0, 3, "B"), "u12", ("u13", "year_witness")),
        ("u14", "", (0, 0, "thin"), "u13", ("u13", "gotsport")),
        ("", "", (1, 1, "mixed"), "u14", ("", "")),
    ],
    ids=["division", "opponents", "both agree", "witness A", "witness B", "a vote outside the year", "nothing"],
)
def test_pick_year_takes_each_source_in_turn(div, opps, answer, gotsport, expected):
    asked = []

    proposed, source, witnessed = ral.pick_year(YEAR, div, opps, _witness(answer, asked), gotsport)

    assert (proposed, source) == expected
    assert witnessed == (answer if asked else None)
    assert asked == ([] if div in YEAR or opps in YEAR else [("u12", "u13")])


def test_two_conflicting_votes_propose_nothing_even_where_gotsport_s_age_fits():
    asked = []

    assert ral.pick_year(YEAR, "u12", "u13", _witness((3, 0, "A"), asked), "u12") == ("", "", None)
    assert asked == []


def test_a_year_fitting_one_cohort_asks_no_witness():
    asked = []

    assert ral.pick_year(["u19"], "", "", _witness((3, 0, "A"), asked), "u19") == ("u19", "gotsport", None)
    assert asked == []


@pytest.mark.parametrize(
    ("cat", "year_source", "expected"),
    [
        ("band_older_by_1", "", "own_name"),
        ("band_younger", "", "own_name"),
        ("band_off_2plus", "", "own_name"),
        ("band_aged_out", "", "own_name"),
        ("ulabel_confirmed", "", "own_name"),
        ("ulabel_plays_up", "", "gotsport"),
        ("year_outside", "division", "division"),
        ("year_outside", "gotsport", "gotsport"),
        ("ulabel_stale_name", "", ""),
        ("year_outside_no_value", "", ""),
    ],
)
def test_picked_by_names_what_chose_each_category(cat, year_source, expected):
    assert ral.picked_by(cat, year_source) == expected


def _review(path, picks, with_column=True):
    fields = ral.REVIEW_FIELDS if with_column else [f for f in ral.REVIEW_FIELDS if f != "picked_by"]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for n, pick in enumerate(picks):
            row = dict.fromkeys(fields, "")
            row.update(group="4", cat="year_outside", team_id=f"0000000{n}-0000-4000-8000-000000000000", state="AZ",
                       name="Club 2014 Blue", club="Club", gender="Male", stored="u14", proposed="u13", kind="year",
                       key_age="u12/u13", gotsport_name="Club 2013/14 Blue", gotsport_registration="9001",
                       gotsport_club="Independent FC", picked_by=pick)
            writer.writerow(row)
    return path


def _plan(tmp_path, picks, with_column=True):
    review = _review(tmp_path / "review.csv", picks, with_column)
    out = tmp_path / "plan.csv"
    ral.write_plan(SimpleNamespace(review=str(review), groups="4", out=str(out)))
    return list(csv.DictReader(out.open(encoding="utf-8")))


def test_write_plan_takes_the_evidence_source_from_what_chose_the_cohort(tmp_path):
    picks = ["gotsport", "own_name", "division", "opponents", "year_witness", "the moon"]

    plan = _plan(tmp_path, picks)

    assert [r["evidence_source"] for r in plan] == ["gotsport", "own_name", "own_name", "own_name", "own_name", ""]
    assert {(r["gotsport_registration"], r["gotsport_club_name"]) for r in plan} == {("9001", "Independent FC")}


def test_a_review_written_before_picked_by_gives_no_source(tmp_path):
    assert [r["evidence_source"] for r in _plan(tmp_path, ["gotsport"], with_column=False)] == [""]


def test_every_source_the_review_writes_is_one_the_applier_knows():
    assert set(ral.EVIDENCE_BY_PICK.values()) <= fbc.EVIDENCE_SOURCES


def test_the_review_records_what_chose_each_cohort_and_the_registration_read():
    assert {"picked_by", "gotsport_registration", "gotsport_club"} <= set(ral.REVIEW_FIELDS)


class _NoMerges:
    """The owner-decision loader's merge-map reads, answered empty."""

    def table(self, name):
        assert name == "team_merge_map", name
        return self

    def select(self, columns):
        return self

    def in_(self, column, values):
        return self

    def execute(self):
        return SimpleNamespace(data=[])


def test_a_row_with_an_unknown_source_reaches_the_applier_as_held_no_provenance(tmp_path):
    plan = tmp_path / "unknown"
    plan.mkdir()
    _plan(plan, ["the moon"])

    fbc.apply_plan(_NoMerges(), plan / "plan.csv", True, None, False, False, False, exports_dir=tmp_path / "logs")

    [log] = (tmp_path / "logs").glob("fix_band_cohorts_apply_*.csv")
    assert [r["result"] for r in fbc.read_our_csv(log)] == ["held_no_provenance"]


def test_the_review_s_plan_copies_the_applier_s_columns():
    assert ral.PLAN_FIELDS == fbc.PLAN_FIELDS


# --------------------------------------------------------------------------- the review, wired through


class _Table:
    """One read against ``_Client``'s rows, applying each builder method as PostgREST does, a page
    cut from the ordered rows; a range or limit with no order is refused, since unordered pages can
    skip or repeat rows."""

    def __init__(self, rows):
        self.rows, self.tests = rows, []
        self.ordered = self.window = self.cap = None

    def select(self, columns):
        self.columns = [c.strip() for c in columns.split(",")]
        return self

    def eq(self, column, value):
        self.tests.append(lambda row: row[column] == value)
        return self

    def in_(self, column, values):
        values = set(values)
        self.tests.append(lambda row: row[column] in values)
        return self

    def gt(self, column, value):
        self.tests.append(lambda row: row[column] > value)
        return self

    def gte(self, column, value):
        self.tests.append(lambda row: row[column] >= value)
        return self

    def order(self, column):
        self.ordered = column
        return self

    def limit(self, n):
        self.cap = n
        return self

    def range(self, start, end):
        self.window = (start, end)
        return self

    def execute(self):
        assert self.ordered or (self.window is None and self.cap is None), "a page without order()"
        rows = [row for row in self.rows if all(test(row) for test in self.tests)]
        if self.ordered:
            rows.sort(key=lambda row: row[self.ordered])
        if self.window:
            rows = rows[self.window[0] : self.window[1] + 1]
        if self.cap is not None:
            rows = rows[: self.cap]
        return SimpleNamespace(data=[{c: row[c] for c in self.columns} for row in rows])


class _Client:
    def __init__(self, **tables):
        self.tables = tables

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Table(self.tables[name])


def _team_row(team_id, name, age="u14"):
    return {"team_id_master": team_id, "team_name": name, "club_name": "Club", "age_group": age, "gender": "Male",
            "provider_id": "gs", "state_code": "AZ", "is_deprecated": False}


def test_the_review_marks_a_cohort_gotsport_chose_as_gotsport_and_one_the_division_chose_as_own_name(
    tmp_path, monkeypatch
):
    """Both names state only 2014, which fits u12 and u13. Nothing but GotSport decides the first; the
    second's league division says u12."""
    from src.utils import team_utils

    monkeypatch.setattr(team_utils, "_soccer_season_year", lambda: ral.CHART_SEASON)
    teams = [_team_row("a", "Club 2014 Blue"), _team_row("b", "Club 2014 Red"), _team_row("r", "Rival FC", "u12")]
    games = [
        {"home_team_master_id": "b", "away_team_master_id": "r", "division_name": "U12 Boys",
         "game_date": f"{ral.CHART_SEASON}-09-0{n}", "id": n}
        for n in (1, 2)
    ]
    client = _Client(
        teams=teams, games=games, providers=[{"id": "gs", "code": "gotsport"}],
        team_merge_map=[], rankings_full=[], team_ranking_exclusions=[],
    )
    urls = []
    monkeypatch.setattr("supabase.create_client", lambda url, key: urls.append(url) or client)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setenv("SUPABASE_URL", "https://offline.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "offline")
    exports = tmp_path / "exports"
    exports.mkdir()
    with (exports / "reconcile_teams_with_gotsport_20261201_000000.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["run_mode", "team_id_master", "provider_team_id", "gotsport_team_name",
                                               "gotsport_age_group", "gotsport_club_name"])
        writer.writeheader()
        writer.writerow({"run_mode": "execute", "team_id_master": "a", "provider_team_id": "9001",
                         "gotsport_team_name": "Club 2014 Blue GS", "gotsport_age_group": "u13",
                         "gotsport_club_name": "Independent FC"})
        writer.writerow({"run_mode": "execute", "team_id_master": "b", "provider_team_id": "9002",
                         "gotsport_team_name": "Club 2014 Red GS", "gotsport_age_group": "u13",
                         "gotsport_club_name": "Independent FC"})
    review, plan = tmp_path / "review.csv", tmp_path / "plan.csv"

    ral.review(SimpleNamespace(state=None, exports_dir=str(exports), out=str(review)))
    ral.write_plan(SimpleNamespace(review=str(review), groups="4", out=str(plan)))

    written = {r["team_id_master"]: r for r in csv.DictReader(plan.open(encoding="utf-8"))}
    assert {
        t: (r["new_age_group"], r["evidence_source"], r["gotsport_registration"], r["gotsport_team_name"])
        for t, r in written.items()
    } == {
        "a": ("u13", "gotsport", "9001", "Club 2014 Blue GS"),
        "b": ("u12", "own_name", "9002", "Club 2014 Red GS"),
    }
    assert written["a"]["gotsport_club_name"] == "Independent FC"
    assert urls == ["https://offline.invalid"], "the review read a checkout's credentials"
