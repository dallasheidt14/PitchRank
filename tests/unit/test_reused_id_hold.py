"""The age applier holds a GotSport row whose registration may have passed to another squad.

The base row asks to relabel team-a, whose GotSport registration 440001 is approved on it, plays this
season and carries GotSport's name for the same squad. Each test changes one input.

The Supabase double is the second-squad guard's, made stricter where postgrest-py is: a filter before
select() and a second select() on one builder are refused, as they are by the real builders. Every
query is recorded at execute(), a page holds at most two rows, and a failed read raises.
"""

import itertools
from collections import Counter

import pytest

from src.utils import reused_id_hold as hold
from tests.unit import test_second_squad_guard as guard_double
from tests.unit.test_second_squad_guard import GOTSPORT, TGS, TODAY, game, merge

TEAM, REGISTRATION, OTHER = "team-a", "440001", "440002"
LIVE_NAME, CLUB = "Club FC 2013/14 Blue", "Club FC"

_ids = itertools.count(1)


class _Query(guard_double._Query):
    def execute(self):
        self._db.orders.append((self._table, self._order))
        return super().execute()

    def select(self, columns):
        assert self._columns is None, "a second select() on one builder"
        return super().select(columns)

    def _add(self, column, test):
        assert self._columns is not None, "a filter before select(): a table has no filters"
        return super()._add(column, test)


class _DB(guard_double._DB):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.orders = []

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Query(self, name)


def team(team_id=TEAM, name=LIVE_NAME, club=CLUB, deprecated=False):
    return {
        "team_id_master": team_id,
        "team_name": name,
        "club_name": club,
        "age_group": "u14",
        "gender": "Female",
        "state_code": "GA",
        "is_deprecated": deprecated,
        "provider_id": GOTSPORT,
        "provider_team_id": REGISTRATION,
    }


def alias(team_id=TEAM, pid=REGISTRATION, provider=GOTSPORT, status="approved"):
    return {
        "id": f"a-{next(_ids):04d}",
        "team_id_master": team_id,
        "provider_id": provider,
        "provider_team_id": pid,
        "match_method": "direct_id",
        "match_confidence": 1.0,
        "review_status": status,
        "created_at": "2025-09-01T00:00:00+00:00",
    }


def row(team_id=TEAM, gotsport_name="Club FC 2013/14 Blue", gotsport_club=CLUB, registration=REGISTRATION):
    return {
        "team_id_master": team_id,
        "team_name": LIVE_NAME,
        "evidence_source": "gotsport",
        "gotsport_registration": registration,
        "gotsport_team_name": gotsport_name,
        "gotsport_club_name": gotsport_club,
    }


PROVIDERS = [
    {"id": GOTSPORT, "code": "gotsport", "name": "GotSport"},
    {"id": TGS, "code": "tgs", "name": "TGS"},
]


def db(games=None, teams=None, aliases=None, merges=()):
    return _DB(
        games=[game(pid=REGISTRATION)] if games is None else games,
        merges=merges,
        providers=PROVIDERS,
        teams=[team()] if teams is None else teams,
        team_alias_map=[alias()] if aliases is None else aliases,
    )


def holds(database, *rows):
    return hold.reused_id_holds(database, rows or [row()], today=TODAY)


def code(database, *rows):
    found = holds(database, *rows)
    return found[TEAM][0] if TEAM in found else None


def clash(day="2026-10-03", team_id=TEAM, other_team=TEAM, game_ids=(None, None), side="home"):
    """Two ids on the team playing different games on one day: different opponent, event and score."""
    return [
        game(team=team_id, pid=REGISTRATION, day=day, opponent="opp-a", event="Cup A", game_id=game_ids[0], side=side),
        game(
            side=side,
            team=other_team,
            pid=OTHER,
            day=day,
            opponent="opp-b",
            event="Cup B",
            home_score=0,
            away_score=3,
            game_id=game_ids[1],
        ),
    ]


# --------------------------------------------------------------------------- the rows that pass


def test_a_registration_linked_and_playing_for_the_same_squad_passes():
    assert holds(db()) == {}


def test_a_registration_linked_through_a_row_merged_into_the_team_passes():
    database = db(aliases=[alias(team_id="team-a-old")], merges=[merge("team-a-old", TEAM)])

    assert holds(database) == {}


def test_gotsport_spelling_out_the_club_the_team_abbreviates_passes():
    database = db(teams=[team(name="TSA Sabercats 2013", club="TSA")])
    spelled_out = row(gotsport_name="Tucson Soccer Academy 2013 Boys", gotsport_club="Tucson Soccer Academy")

    assert holds(database, spelled_out) == {}


def test_the_live_name_is_compared_not_the_plan_s_copy():
    """The plan was written while the team was Blue; it has since been renamed to GotSport's squad."""
    database = db(teams=[team(name="Club FC 2013/14 Red")])

    assert holds(database, row(gotsport_name="Club FC 2013/14 Red")) == {}


def test_a_dormant_registration_named_for_the_same_squad_passes():
    assert holds(db(games=[])) == {}


# --------------------------------------------------------------------------- a changed link


@pytest.mark.parametrize(
    "aliases",
    [
        [],
        [alias(team_id="team-b")],
        [alias(provider=TGS)],
        [alias(status="pending")],
    ],
    ids=["unlinked", "linked to another team", "another provider's id", "a pending GotSport alias"],
)
def test_a_registration_no_longer_approved_on_the_team_is_a_changed_link(aliases):
    assert code(db(aliases=aliases)) == hold.CHANGED_LINK


def test_a_changed_link_says_which_registration():
    assert holds(db(aliases=[]))[TEAM][1] == "GotSport registration 440001 no longer links to this team"


# --------------------------------------------------------------------------- a dormant registration


def test_a_dormant_registration_named_for_another_squad_is_held():
    found = holds(db(games=[]), row(gotsport_name="Club FC 2013/14 Red"))

    assert found == {
        TEAM: (
            hold.DORMANT_OTHER_SQUAD,
            "registration 440001 has no game since Aug 1 and GotSport's name for it names another squad",
        )
    }


@pytest.mark.parametrize(
    "only_game",
    [{"excluded": True}, {"home_score": None}, {"day": "2026-07-31"}, {"provider": TGS}],
    ids=["excluded", "unscored", "last season", "another provider's game"],
)
def test_a_registration_whose_only_game_does_not_count_is_dormant(only_game):
    database = db(games=[game(pid=REGISTRATION, **only_game)])

    assert code(database, row(gotsport_name="Club FC 2013/14 Red")) == hold.DORMANT_OTHER_SQUAD


# --------------------------------------------------------------------------- a raised case


def test_a_playing_registration_named_for_another_squad_raises_a_case():
    found = holds(db(), row(gotsport_name="Club FC 2013/14 Red"))

    assert found == {TEAM: (hold.RAISED_CASE, "the reused-id rule raises a case for registration 440001")}


@pytest.mark.parametrize("side", ["home", "away"])
def test_a_clash_with_another_id_on_the_team_raises_a_case(side):
    assert code(db(games=clash(side=side))) == hold.RAISED_CASE


def test_a_side_with_no_provider_id_is_not_a_second_registration():
    blank = clash()
    blank[1]["home_provider_id"] = ""

    assert code(db(games=blank)) is None


def test_opponents_are_compared_through_the_merge_map():
    """One opponent filed under two rows is one opponent: the day shows no second squad."""
    same_opponent = clash()
    same_opponent[1]["away_team_master_id"] = "opp-a-old"

    assert code(db(games=same_opponent, merges=[merge("opp-a-old", "opp-a")])) is None
    assert code(db(games=clash())) == hold.RAISED_CASE


def test_a_clash_filed_under_a_merged_row_raises_a_case():
    database = db(games=clash(other_team="team-a-old"), merges=[merge("team-a-old", TEAM)])

    assert code(database) == hold.RAISED_CASE


# --------------------------------------------------------------------------- the reads


def test_a_row_the_teams_read_does_not_return_gets_no_reason():
    database = db(aliases=[])
    missing = row(team_id="team-gone")

    assert list(holds(database, missing, row())) == [TEAM]


def test_a_plan_row_the_teams_read_returns_deprecated_gets_no_reason():
    assert holds(db(aliases=[], teams=[team(deprecated=True)])) == {}


def test_a_plan_id_in_upper_case_is_judged_as_the_database_answers_it():
    """The database matches a uuid in any case and answers in lower case; the plan keeps its spelling."""
    assert holds(db(aliases=[]), row(team_id=TEAM.upper())) == {
        TEAM.upper(): (hold.CHANGED_LINK, "GotSport registration 440001 no longer links to this team")
    }


def test_a_live_row_carrying_a_merge_entry_is_judged_on_itself():
    """The write lands on the plan's own row, so its evidence decides: the merge moved the alias away."""
    database = db(teams=[team(), team("team-b")], aliases=[alias(team_id="team-b")], merges=[merge(TEAM, "team-b")])

    assert code(database) == hold.CHANGED_LINK


@pytest.mark.parametrize("pair", [("team-a", "team-z"), ("team-z", "team-b")], ids=["merged-first", "merged-last"])
def test_a_row_merged_into_another_planned_row_keeps_its_own_games(pair):
    """The live row with a merge entry sits in its own family and its survivor's: both see its games,
    whichever id sorts first."""
    merged, survivor = pair
    database = db(
        games=clash(team_id=merged, other_team=merged) + [game(team=survivor, pid="440009")],
        teams=[team(merged), team(survivor)],
        aliases=[alias(team_id=merged), alias(team_id=survivor, pid="440009")],
        merges=[merge(merged, survivor)],
    )
    planned = [row(team_id=merged), row(team_id=survivor, registration="440009")]

    assert holds(database, row(team_id=merged))[merged][0] == hold.RAISED_CASE
    assert holds(database, *planned)[merged][0] == hold.RAISED_CASE
    assert holds(database, *reversed(planned))[merged][0] == hold.RAISED_CASE


@pytest.mark.parametrize("pair", [("team-a", "team-z"), ("team-z", "team-b")], ids=["merged-first", "merged-last"])
def test_a_survivor_planned_beside_its_merged_row_still_sees_that_row_s_games(pair):
    merged, survivor = pair
    database = db(
        games=clash(team_id=survivor, other_team=merged),
        teams=[team(merged), team(survivor)],
        aliases=[alias(team_id=survivor), alias(team_id=merged, pid="440009")],
        merges=[merge(merged, survivor)],
    )

    assert holds(database, row(team_id=survivor))[survivor][0] == hold.RAISED_CASE
    assert holds(database, row(team_id=merged, registration="440009"), row(team_id=survivor))[survivor][0] == (
        hold.RAISED_CASE
    )


def test_each_team_in_one_call_is_judged_on_its_own_games():
    """A plan carries many rows; a team other than the first can be the one that clashes."""
    database = db(
        games=[game(pid="440009"), *clash(team_id="team-b", other_team="team-b")],
        teams=[team(), team("team-b")],
        aliases=[alias(pid="440009"), alias(team_id="team-b")],
    )

    found = holds(database, row(registration="440009"), row(team_id="team-b"))

    assert list(found) == ["team-b"]
    assert found["team-b"][0] == hold.RAISED_CASE


def test_a_planned_opponent_is_still_identified_through_the_merge_map():
    """An opponent filed under a live row that carries a merge entry is its survivor, plan or not."""
    same_opponent = clash()
    same_opponent[1]["away_team_master_id"] = "opp-a-old"
    database = db(
        games=same_opponent,
        teams=[team(), team("opp-a-old")],
        aliases=[alias(), alias(team_id="opp-a-old", pid="440009")],
        merges=[merge("opp-a-old", "opp-a")],
    )

    assert code(database) is None
    assert code(database, row(), row(team_id="opp-a-old", registration="440009")) is None


UUID = "0f6a3c2e-1b2d-4c5e-8f90-123456789abc"


@pytest.mark.parametrize(
    "spelling",
    [UUID.upper(), UUID.replace("-", ""), "{" + UUID.upper() + "}", "0f6a-3c2e-1b2d4c5e8f90123456789abc"],
    ids=["upper", "no-hyphens", "braces", "hyphen-after-any-four"],
)
def test_any_spelling_the_database_reads_as_the_uuid_is_judged(spelling):
    """Postgres reads a uuid in any of these spellings; the hold judges the row it would write."""
    found = holds(db(teams=[team(UUID)], aliases=[]), row(team_id=spelling))

    assert hold.team_key(spelling) == UUID
    assert found == {spelling: (hold.CHANGED_LINK, "GotSport registration 440001 no longer links to this team")}


@pytest.mark.parametrize(
    "spelling",
    [f" {UUID} ", "urn:uuid:" + UUID, "{" + UUID, UUID + "}", "{{" + UUID + "}}", "0-f6a3c2e1b2d4c5e8f90123456789abc",
     UUID + "-"],
    ids=["padded", "urn", "open-brace", "close-brace", "double-braces", "hyphen-after-one", "trailing-hyphen"],
)
def test_a_spelling_the_database_refuses_is_not_read_as_the_uuid(spelling):
    """Left as written, it reaches the database at the first read, which refuses it before any write."""
    assert hold.team_key(spelling) == spelling.lower()


def test_a_decisive_game_on_the_third_page_is_read():
    """Four ordinary games fill two pages before the clash, so a read that stops early misses it."""
    ordinary = [game(pid=REGISTRATION, day=f"2026-09-0{n}", game_id=f"g-0{n}") for n in range(1, 5)]

    assert code(db(games=ordinary + clash(game_ids=("g-91", "g-92")))) == hold.RAISED_CASE


@pytest.mark.parametrize("filed_under", ["old-099", "old-100"], ids=["last-of-first-batch", "first-of-second-batch"])
def test_a_family_past_one_hundred_ids_is_read_in_batches(filed_under):
    merges = [merge(f"old-{i:03d}", TEAM) for i in range(101)]

    assert code(db(games=clash(other_team=filed_under), merges=merges)) == hold.RAISED_CASE


def test_three_families_cost_the_reads_of_one(monkeypatch):
    monkeypatch.setattr(guard_double, "ROW_CAP", 1000)
    teams = ["team-a", "team-b", "team-c"]
    one = db()
    three = db(
        games=[game(team=t, pid=f"44000{n}") for n, t in enumerate(teams, 1)],
        teams=[team(team_id=t) for t in teams],
        aliases=[alias(team_id=t, pid=f"44000{n}") for n, t in enumerate(teams, 1)],
    )

    holds(one)
    holds(three, *(row(team_id=t, registration=f"44000{n}") for n, t in enumerate(teams, 1)))

    assert Counter(three.executed) == Counter(one.executed)


@pytest.mark.parametrize("table", ["providers", "team_merge_map", "teams", "team_alias_map", "games"])
def test_a_failed_read_raises(table):
    database = db(games=clash(), merges=[merge("team-a-old", TEAM)])
    database.failures[table] = 1

    with pytest.raises(RuntimeError, match="connection reset"):
        holds(database)


def test_every_paged_read_orders_by_a_unique_column():
    database = db(games=clash(), merges=[merge("team-a-old", TEAM)])

    holds(database)

    assert set(database.orders) == {
        ("providers", None),
        ("teams", "team_id_master"),
        ("team_merge_map", "deprecated_team_id"),
        ("team_alias_map", "id"),
        ("games", "id"),
    }


def test_no_rows_reads_nothing():
    database = db()

    assert hold.reused_id_holds(database, [], today=TODAY) == {}
    assert database.executed == []


def test_every_read_goes_through_the_caller_s_wrapper():
    database = db(games=clash(), merges=[merge("team-a-old", TEAM)])
    started = []

    def wrapper(run):
        started.append(len(database.executed))
        return run()

    hold.reused_id_holds(database, [row()], today=TODAY, execute=wrapper)

    assert started == list(range(len(database.executed)))
    assert len(database.executed) > 5


# --------------------------------------------------------------------------- the decision alone


def _decide(alias_owner=TEAM, games=(), gotsport_name="Club FC 2013/14 Blue", family=frozenset({TEAM})):
    live = {"team_id_master": TEAM, "team_name": LIVE_NAME, "club_name": CLUB}
    return hold.hold_reason(row(gotsport_name=gotsport_name), live, family, alias_owner, games, lambda t: t, TODAY)


def test_hold_reason_needs_the_alias_owner_inside_the_family():
    assert _decide(alias_owner=None)[0] == hold.CHANGED_LINK
    assert _decide(alias_owner="team-b")[0] == hold.CHANGED_LINK
    assert _decide(alias_owner="team-a-old", family=frozenset({TEAM, "team-a-old"})) is None


def test_hold_reason_reads_games_through_the_season_s_aug_1():
    played = [game(pid=REGISTRATION, day="2026-08-01")]
    red = "Club FC 2013/14 Red"

    assert _decide(games=played, gotsport_name=red)[0] == hold.RAISED_CASE
    assert _decide(games=[], gotsport_name=red)[0] == hold.DORMANT_OTHER_SQUAD
