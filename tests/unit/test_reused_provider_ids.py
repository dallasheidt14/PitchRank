"""The handed-over-id rule: when an id linked to a team names another squad, and the fix a card
would propose.

The base case is a GotSport id 111 on a u14 team (band 2013) whose provider name now states the
2013/14 band (2014) and another squad word. Its opponents' own names sat at the team's band last
season and at the provider's band since Aug 1. Each test changes one input and asserts literal
results.
"""

import importlib
import itertools
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from src.utils import reused_provider_ids as rule
from src.utils.reused_provider_ids import Candidate, Case, Fixture, LinkedTeam, MergeEdge, NewTeam, Statement

AS_OF = date(2026, 12, 10)
CLUB = "Club FC"
T = "team-t"
MOVING, OWN = "111", "222"
P_BAND, T_BAND = "2013/14", "2012/13"  # 2014 = u13, 2013 = u14 in 2026-27

THIS_SEASON = ["2026-09-05", "2026-09-12", "2026-09-19", "2026-09-26"]
LAST_SEASON = ["2025-10-04", "2025-10-11", "2025-10-18", "2025-10-25", "2025-11-01"]

_ids = itertools.count(1)


def fx(pid, day, band, *, row=T, opp=None, club=None, own=2, against=1, event="Cup", match_id=None, side="home", **kw):
    n = next(_ids)
    opponent = opp or f"opp-{n}"
    return Fixture(
        game_id=f"g-{n:04d}",
        day=day,
        side=side,
        row=row,
        provider_team_id=pid,
        opponent_row=opponent,
        opponent=opponent,
        opponent_name=f"Rival {n} {band}" if band else f"Rival {n}",
        opponent_club=club or f"club-{n}",
        own_score=own,
        opponent_score=against,
        event=event,
        match_id=match_id,
        **kw,
    )


def history(pid=MOVING, *, now_p=3, now_t=0, before_t=3, before_p=0, **kw):
    """`pid`'s band-named fixtures: now_p/now_t this season, before_t/before_p last season."""
    now = [P_BAND] * now_p + [T_BAND] * now_t
    before = [T_BAND] * before_t + [P_BAND] * before_p
    return [fx(pid, f"2026-09-{i + 1:02d}", band, **kw) for i, band in enumerate(now)] + [
        fx(pid, f"2025-10-{i + 1:02d}", band, **kw) for i, band in enumerate(before)
    ]


def team(**kw):
    base = dict(
        team_id=T,
        family=frozenset({T}),
        name="Club FC Blue",
        age_group="u14",
        gender="Female",
        state="GA",
        club=CLUB,
        club_key="club fc",
        provider="gotsport",
        provider_team_id=OWN,
    )
    return LinkedTeam(**{**base, **kw})


def statement(pid=MOVING, **kw):
    base = dict(
        provider_team_id=pid,
        read_ok=True,
        name="Club FC 2013/14 Red",
        raw_age="U13",
        raw_gender="Female",
        club=CLUB,
        club_key="club fc",
        state="GA",
        dated="2026-11-01",
    )
    return Statement(**{**base, **kw})


def case(fixtures=None, statements=None, **kw):
    base = dict(
        provider="gotsport",
        provider_team_id=MOVING,
        team=team(),
        as_of=AS_OF,
        fixtures=tuple(history() if fixtures is None else fixtures),
        statements={MOVING: statement()} if statements is None else statements,
    )
    return Case(**{**base, **kw})


def candidate(team_id="target-1", **kw):
    base = dict(
        team_id=team_id,
        provider="gotsport",
        club_key="club fc",
        gender="Female",
        state="GA",
        age_group="u13",
        name="Club FC 2013/14 Red",
        club=CLUB,
    )
    return Candidate(**{**base, **kw})


# --------------------------------------------------------------------------- #
# Reading bands
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", ["Rival 2013/14", "Rival 14/13", "Rival B2013-2014", "Rival 2013/2014 Girls"])
def test_a_two_year_band_reads_as_its_younger_year(name):
    assert rule.name_band(name, 2026, u_age_counts=False) == 2014


def test_a_u_age_places_a_name_only_for_the_season_it_was_written_in():
    assert rule.name_band("Rival U13", 2026, u_age_counts=True) == 2014
    assert rule.name_band("Rival U13", 2026, u_age_counts=False) is None


@pytest.mark.parametrize("u_age_counts", [True, False])
def test_a_lone_birth_year_never_places_a_squad(u_age_counts):
    assert rule.name_band("Rival 2014 Girls", 2026, u_age_counts=u_age_counts) is None


@pytest.mark.parametrize(
    "name,band",
    [("Rival GU 18/19 Red", None), ("Rival GU 12 Gold", 2015), ("Rival U 14G", 2013), ("MK MU 12 Boys", None)],
    ids=["spaced-u-age-range", "spaced-u-age", "spaced-u-age-gender-after", "club-initials"],
)
def test_a_u_age_written_with_a_space_reads_as_a_u_age_not_a_pair_of_years(name, band):
    assert rule.name_band(name, 2026, u_age_counts=True) == band


def test_stored_u19_is_either_of_its_two_bands():
    assert rule.age_group_bands("u19", 2026) == {2008, 2009}
    assert rule.age_group_bands("u13", 2026) == {2014}
    assert rule.age_group_bands("U14 ", 2026) == {2013}
    assert rule.age_group_bands("", 2026) == frozenset()


def test_an_opponent_u_age_counts_this_season_and_not_last():
    fixtures = [fx(MOVING, "2026-09-05", "U13"), fx(MOVING, "2025-10-04", "U13")]
    bands = rule.fixture_bands(fixtures, date(2025, 8, 1), AS_OF, 2026)
    assert list(bands.values()) == [2014]


def test_one_fixture_stored_twice_votes_once():
    twice = [fx(MOVING, "2026-09-05", P_BAND, opp="opp-x"), fx(MOVING, "2026-09-05", P_BAND, opp="opp-x")]
    bands = rule.fixture_bands(twice, date(2026, 8, 1), AS_OF, 2026)
    assert rule.count_votes(bands, frozenset({2014}), frozenset({2013})) == (1, 0)


@pytest.mark.parametrize(
    "change",
    [{"excluded": True}, {"own": None}, {"against": None}],
    ids=["excluded", "no-own-score", "no-opponent-score"],
)
def test_a_hidden_or_unscored_fixture_does_not_vote(change):
    bands = rule.fixture_bands([fx(MOVING, "2026-09-05", P_BAND, **change)], date(2026, 8, 1), AS_OF, 2026)
    assert bands == {}


def test_a_fixture_after_the_as_of_date_does_not_vote():
    bands = rule.fixture_bands([fx(MOVING, "2026-12-11", P_BAND)], date(2026, 8, 1), AS_OF, 2026)
    assert bands == {}


# --------------------------------------------------------------------------- #
# Reading a provider's own name: one band, two possible bands, or none
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "name", ["Club 2013/14 Red", "Club 14/13", "Club B2013-2014", "Club 2013/2014 Girls", "Club 2013/14 U13"]
)
def test_a_two_year_band_or_an_agreeing_u_age_names_one_band(name):
    assert rule.read_name_bands(name, 2026, u_age_counts=True) == rule.NameReading(frozenset({2014}), True)


@pytest.mark.parametrize(
    "name",
    [
        "Club 2013/14 U12",
        "Club 2013/14 U–15",
        "Club 2013/14 GU 20",
        "Club GU 6",
        "Club U13 U14",
        "Club 13/14U Black",
        "Club U13 / 14 / 15",
        "Club U13/14",
        "Club 18/19U",
        "Club GU 18/19",
        "FC Stars 2013G U15",
        "Club U13 B2012",
        "Club 2006/07",
        "Club 2025-26 Red",
        "MK MU 12 Boys",
        "Club Blue",
    ],
    ids=[
        "band-and-u-age-disagree",
        "band-and-en-dash-u-age-disagree",
        "out-of-range-spaced-u-age",
        "too-young-spaced-u-age",
        "two-u-ages",
        "trailing-u-range",
        "spaced-u-range",
        "u-range",
        "u18-u19-range",
        "spaced-gender-u-range",
        "u-age-disagrees-with-year",
        "u-age-disagrees-with-year-after",
        "aged-out-band",
        "season-pair",
        "club-initials",
        "no-age",
    ],
)
def test_a_name_whose_labels_contradict_or_name_no_age_gives_no_band(name):
    assert rule.read_name_bands(name, 2026, u_age_counts=True) == rule.NameReading()


def test_a_u_age_agreeing_with_a_single_year_names_its_band():
    assert rule.read_name_bands("Club U13 B2014", 2026, u_age_counts=True) == rule.NameReading(
        frozenset({2014}), True
    )


def test_a_u_age_from_a_flight_that_began_before_aug_1_is_not_read():
    assert rule.read_name_bands("Club U13 Red", 2026, u_age_counts=False) == rule.NameReading()
    assert rule.read_name_bands("Club U13 Red", 2026, u_age_counts=True) == rule.NameReading(frozenset({2014}), True)


def test_a_single_birth_year_names_its_two_bands_less_any_no_board_holds():
    assert rule.read_name_bands("Club 2014 Girls", 2026, u_age_counts=True) == rule.NameReading(
        frozenset({2014, 2015}), False
    )
    # 2007 alone sits in u19 (2007/08, younger year 2008) or the aged-out 2006/07.
    assert rule.read_name_bands("Club 2007 Boys", 2026, u_age_counts=True) == rule.NameReading(
        frozenset({2008}), False
    )


def test_a_name_mismatches_a_team_only_when_it_shares_none_of_its_bands():
    u19 = rule.age_group_bands("u19", 2026)
    assert rule.mismatches(rule.NameReading(frozenset({2009}), True), u19) is False
    assert rule.mismatches(rule.NameReading(frozenset({2010}), True), u19) is True
    assert rule.mismatches(rule.NameReading(frozenset({2014, 2015}), False), frozenset({2015})) is False
    assert rule.mismatches(rule.NameReading(), frozenset({2013})) is False
    assert rule.mismatches(rule.NameReading(frozenset({2014}), True), frozenset()) is False


# --------------------------------------------------------------------------- #
# The switch test: last season's play under the id voted for the team's band
# --------------------------------------------------------------------------- #

SEASON_2026 = 2026
TEAM_2013 = frozenset({2013})
NAME_2014 = rule.NameReading(frozenset({2014}), True)


def test_a_merged_rows_fixtures_vote_but_another_side_s_or_another_id_s_do_not():
    fixtures = [
        fx(MOVING, "2025-10-04", T_BAND),
        fx(MOVING, "2025-10-11", T_BAND, row="merged-row"),
        fx(OWN, "2025-10-18", T_BAND),
        fx(MOVING, "2025-10-25", T_BAND, row="other-team"),
    ]

    votes = rule.switch_votes(fixtures, MOVING, frozenset({T, "merged-row"}), TEAM_2013, SEASON_2026)

    assert votes == (2, 0)


def test_one_fixture_stored_twice_votes_once_and_a_hidden_one_not_at_all():
    fixtures = [
        fx(MOVING, "2025-10-04", T_BAND, opp="opp-x"),
        fx(MOVING, "2025-10-04", T_BAND, opp="opp-x"),
        fx(MOVING, "2025-10-11", T_BAND, excluded=True),
        fx(MOVING, "2025-10-18", T_BAND, own=None),
    ]

    assert rule.switch_votes(fixtures, MOVING, frozenset({T}), TEAM_2013, SEASON_2026) == (1, 0)


def test_this_season_s_games_cast_no_switch_vote():
    fixtures = [fx(MOVING, day, T_BAND) for day in THIS_SEASON]

    assert rule.switch_votes(fixtures, MOVING, frozenset({T}), TEAM_2013, SEASON_2026) == (0, 0)


def test_a_vote_for_a_third_band_counts_against_the_team():
    fixtures = [
        fx(MOVING, "2025-10-04", T_BAND),
        fx(MOVING, "2025-10-11", T_BAND),
        fx(MOVING, "2025-10-18", "2010/11"),
    ]

    votes = rule.switch_votes(fixtures, MOVING, frozenset({T}), TEAM_2013, SEASON_2026)

    assert votes == (2, 1)
    assert rule.has_switched(NAME_2014, TEAM_2013, votes) is False


@pytest.mark.parametrize(
    "reading,votes,switched",
    [
        (NAME_2014, (2, 0), True),
        (NAME_2014, (3, 1), True),
        (NAME_2014, (2, 1), False),
        (NAME_2014, (1, 0), False),
        (rule.NameReading(frozenset({2013}), True), (5, 0), False),
    ],
    ids=["two-nil", "three-to-one", "ratio-short", "minimum-short", "name-agrees"],
)
def test_each_switch_condition_alone_refuses_the_switch(reading, votes, switched):
    assert rule.has_switched(reading, TEAM_2013, votes) is switched


# --------------------------------------------------------------------------- #
# Its own name and band: the provider's name names another squad and the band stepped
# --------------------------------------------------------------------------- #


def test_a_reused_id_meeting_every_condition_settles():
    decision = rule.decide(case())

    assert (decision.verdict, decision.moving_id, decision.path, decision.reasons) == (
        "settled",
        MOVING,
        rule.NAME_AND_BAND,
        (),
    )


@pytest.mark.parametrize(
    "counts,check",
    [
        ({"now_p": 1}, "this_season_minimum"),
        ({"now_p": 3, "now_t": 1}, "this_season_none_for_team"),
        ({"before_t": 1}, "last_season_minimum"),
        ({"before_t": 3, "before_p": 2}, "last_season_ratio"),
    ],
    ids=["this-season-minimum", "none-for-team", "last-season-minimum", "last-season-ratio"],
)
def test_each_fixture_condition_alone_leaves_the_case_unsettled(counts, check):
    decision = rule.decide(case(history(**counts)))

    assert {name for name, ok in decision.checks.items() if not ok} == {check}
    assert (decision.verdict, decision.reasons) == ("unsettled", (f"the evidence does not settle it: {check}",))


def test_a_provider_band_equal_to_the_team_s_does_not_settle():
    decision = rule.decide(case(statements={MOVING: statement(name="Club FC 2012/13 Red", raw_age="U14")}))

    assert decision.verdict == "unsettled"
    assert decision.checks["band_differs"] is False


@pytest.mark.parametrize(
    "name,age",
    [("Club FC Red", ""), ("Club FC 2013/14 Red", "U12")],
    ids=["no-band", "name-and-age-disagree"],
)
def test_a_provider_stating_no_single_band_does_not_settle(name, age):
    decision = rule.decide(case(statements={MOVING: statement(name=name, raw_age=age)}))

    assert decision.verdict == "unsettled"
    assert decision.checks["provider_states_band"] is False


def test_the_gotsport_age_alone_states_the_band():
    decision = rule.decide(case(statements={MOVING: statement(name="Club FC Red", raw_age="U13")}))

    assert decision.verdict == "settled"


def test_a_shared_squad_word_with_no_clash_raises_no_case():
    """Same squad, another age: an ordinary correction the age lanes keep."""
    decision = rule.decide(case(statements={MOVING: statement(name="Club FC 2013/14 Blue")}))

    assert decision.verdict == "none"


def test_a_league_word_is_not_a_squad_word():
    """Without its league word the provider's name has no squad word to compare."""
    decision = rule.decide(
        case(statements={MOVING: statement(name="Club FC 2013/14 DPL", league_words=frozenset({"dpl"}))})
    )

    assert decision.verdict == "none"
    assert rule.different_squad("Club FC DPL", "Club FC Blue", (CLUB,), ()) is True
    assert rule.different_squad("Club FC DPL", "Club FC Blue", (CLUB,), {"dpl"}) is None


def test_a_pre_read_club_strips_the_provider_s_club_words_before_any_read():
    """GotSport spells out the club the team abbreviates; its words are the club, not a squad."""
    logged = dict(
        statements={},
        team=team(name="TSA Sabercats 2013/14", club="TSA"),
        pre_read_name="Tucson Soccer Academy 2013/14 Boys",
    )

    assert rule.raise_case(case(**logged, pre_read_club="Tucson Soccer Academy")) is False
    assert rule.raise_case(case(**logged)) is True


def test_an_id_with_no_game_since_aug_1_raises_no_case():
    decision = rule.decide(case(history(now_p=0)))

    assert decision.verdict == "none"


def test_a_relabelled_team_raises_a_case_without_a_game_this_season():
    relabelled = case(history(now_p=0), team=team(relabel_old_age_group="u14", age_group="u13"))

    assert rule.raise_case(relabelled) is True


def test_a_relabelled_team_s_band_is_its_logged_old_age():
    """Relabelled u14 -> u13, so the stored label now equals the provider's band; the logged old
    age keeps the comparison on the squad the team was."""
    relabelled = case(team=team(relabel_old_age_group="u14", age_group="u13"))

    assert rule.decide(relabelled).verdict == "settled"
    assert rule.decide(case(team=team(age_group="u13"))).verdict == "unsettled"


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #


def test_a_failed_read_is_unevaluated_not_unsettled():
    decision = rule.decide(case(statements={MOVING: statement(read_ok=False)}, pre_read_name="Club FC 2013/14 Red"))

    assert (decision.verdict, decision.reasons) == ("unevaluated", ("the provider read failed",))


def test_a_case_raised_from_a_logged_name_but_never_read_is_unevaluated():
    decision = rule.decide(case(statements={}, pre_read_name="Club FC 2013/14 Red"))

    assert (decision.verdict, decision.reasons) == ("unevaluated", ("the provider was not read",))


def test_a_statement_not_dated_by_a_game_since_aug_1_is_not_current():
    decision = rule.decide(case(statements={MOVING: statement(dated="2026-07-30")}))

    assert (decision.verdict, decision.reasons) == (
        "unsettled",
        ("the provider's statement is not dated by a game this season",),
    )


def test_a_statement_dated_by_a_game_of_next_season_is_not_current():
    decision = rule.decide(case(statements={MOVING: statement(dated="2027-08-15")}))

    assert (decision.verdict, decision.reasons) == (
        "unsettled",
        ("the provider's statement is not dated by a game this season",),
    )


def test_a_failed_read_is_unevaluated_even_where_nothing_else_raises_the_case():
    """No name was logged before the read, so only the read could have raised this case."""
    decision = rule.decide(case(statements={MOVING: statement(read_ok=False, name="")}))

    assert (decision.verdict, decision.reasons) == ("unevaluated", ("the provider read failed",))


# --------------------------------------------------------------------------- #
# Holds: reasons a settled case is left to the owner
# --------------------------------------------------------------------------- #

HOLDS = {
    "own-name-states-provider-band": (
        {"team": team(name="Club FC Blue 2013/14")},
        "the team's own name states the provider's band",
    ),
    "names-state-different-bands": (
        {"team": team(name="Club FC Blue 2012/13", original_name="Club FC Blue 2011/12")},
        "the team's current and original names state different bands",
    ),
    "age-outside-youth": (
        {"statements": {MOVING: statement(raw_age="U20")}},
        "the provider's age U20 is outside u7-u19",
    ),
    "coed": ({"statements": {MOVING: statement(raw_gender="Coed")}}, "the provider's gender is Coed"),
    "no-gender": ({"statements": {MOVING: statement(raw_gender="")}}, "the provider's gender is missing"),
    "owner-hold": ({"team": team(owner_hold="left_held 2026-10-11")}, "held by the owner: left_held 2026-10-11"),
    "kitman-alias": (
        {"team": team(alias_providers=frozenset({"mlsnext_kitman", "tgs"}))},
        "protected: carries a mlsnext_kitman alias",
    ),
    "academy-token": ({"team": team(name="Club FC Blue AD")}, "protected: 'Club FC Blue AD' names AD"),
    "mls-next-name": (
        {"statements": {MOVING: statement(name="Club FC 2013/14 Red MLS NEXT")}},
        "protected: 'Club FC 2013/14 Red MLS NEXT' names MLS NEXT",
    ),
    "club-differs": (
        {"statements": {MOVING: statement(club_key="other fc")}},
        "the provider's club differs from the team's",
    ),
    "state-differs": ({"statements": {MOVING: statement(state="AL")}}, "the provider's state differs from the team's"),
    "compound-alias": ({"compound_alias": True}, "the id sits in a compound alias"),
    "cross-provider-clash": ({"cross_provider_clash": True}, "the clash is between ids of different providers"),
}


@pytest.mark.parametrize("change,reason", HOLDS.values(), ids=HOLDS.keys())
def test_each_reason_unsettles_an_otherwise_settled_case(change, reason):
    decision = rule.decide(case(**change))

    assert (decision.verdict, decision.reasons) == ("unsettled", (reason,))


def test_a_provider_giving_no_name_is_a_reason():
    decision = rule.decide(case(statements={MOVING: statement(name="")}, pre_read_name="Club FC 2013/14 Red"))

    assert decision.verdict == "unsettled"
    assert "the provider gives no name" in decision.reasons


@pytest.mark.parametrize("name", ["Club FC ECNL G2013/14", "Club FC ECNL RL G2013/14", "Club FC Academy Red"])
def test_an_ordinary_ecnl_or_academy_word_is_not_protected(name):
    assert rule.protected_reason((), (name,)) is None


@pytest.mark.parametrize("name", ["Club FC U14 HD", "Club FC U14 EA", "Club FC MLS-Next U14"])
def test_mls_next_divisions_are_protected(name):
    assert rule.protected_reason((), (name,)) is not None


def test_a_modular11_alias_is_protected():
    assert rule.protected_reason({"modular11"}, ("Club FC Blue",)) == "carries a modular11 alias"


# --------------------------------------------------------------------------- #
# A clash: two ids of one provider on the team played apart
# --------------------------------------------------------------------------- #


def two_ids(moving_now=P_BAND, moving_before=T_BAND, own_now=T_BAND, own_before=T_BAND, *, same_opponents=False):
    """111 and the team's own 222 played different games on 09-05 and 09-12; both names share a
    squad word, so only the clash can raise the case."""
    fixtures = []
    for i, day in enumerate(THIS_SEASON[:3]):
        fixtures.append(fx(MOVING, day, moving_now, club="club-shared" if same_opponents else None, own=0, against=3))
        if i < 2:
            band = moving_now if same_opponents else own_now
            fixtures.append(fx(OWN, day, band, club="club-shared" if same_opponents else None, event="League"))
    fixtures.append(fx(OWN, THIS_SEASON[3], own_now, event="League"))
    fixtures += [fx(MOVING, day, moving_before) for day in LAST_SEASON[:3]]
    fixtures += [fx(OWN, day, own_before) for day in LAST_SEASON[3:5] + ["2025-11-08"]]
    return fixtures


def two_id_case(fixtures=None, own=None, moving=None, **kw):
    statements = {
        MOVING: moving or statement(MOVING, name="Club FC Blue", raw_age="U13"),
        OWN: own or statement(OWN, name="Club FC Blue", raw_age="U14"),
    }
    return case(two_ids() if fixtures is None else fixtures, statements, **kw)


def test_two_ids_apart_on_two_days_settle_on_the_one_that_stepped():
    decision = rule.decide(two_id_case())

    assert (decision.verdict, decision.moving_id, decision.path, decision.reasons) == (
        "settled",
        MOVING,
        rule.CLASH,
        (),
    )


def test_the_id_chosen_to_move_is_held_for_its_own_registration_s_reasons():
    """The case starts on 111, but 222 is the id that stepped; 222's registration is Coed, at
    another club and in another state, and neither id is the team's own registration."""
    fixtures = two_ids(moving_now=T_BAND, moving_before=T_BAND, own_now=P_BAND, own_before=T_BAND)
    other = statement(OWN, name="Other FC Red", raw_age="U13", raw_gender="Coed", club_key="other fc", state="AL")
    decision = rule.decide(
        case(
            fixtures,
            {MOVING: statement(MOVING, name="Club FC Blue", raw_age="U14"), OWN: other},
            team=team(provider_team_id="999"),
        )
    )

    assert (decision.verdict, decision.moving_id) == ("unsettled", OWN)
    assert decision.reasons == (
        "222: the provider's gender is Coed",
        "222: the provider's club differs from the team's",
        "222: the provider's state differs from the team's",
    )


def test_a_registration_the_provider_gives_no_name_is_not_named_differently():
    decision = rule.decide(two_id_case(own=statement(OWN, name="", raw_age="U14")))

    assert decision.verdict == "unsettled"
    assert decision.checks[f"named_differently:{OWN}"] is False


def test_clash_day_opponents_of_one_club_count_when_their_bands_differ():
    shared = [replace(f, opponent_club="club-shared") for f in two_ids()]

    decision = rule.decide(two_id_case(shared))

    assert (decision.verdict, decision.moving_id, decision.path) == ("settled", MOVING, rule.CLASH)


def test_an_id_with_too_few_band_named_fixtures_this_season_is_unsettled():
    fixtures = [
        replace(f, opponent_name="Rival") if f.provider_team_id == MOVING and f.day in THIS_SEASON[1:3] else f
        for f in two_ids()
    ]

    decision = rule.decide(two_id_case(fixtures))

    assert (decision.verdict, decision.reasons) == (
        "unsettled",
        (
            "111 has too few band-named fixtures in one season to place it",
            "the evidence does not settle it: squad_words_differ, this_season_minimum, moving_id_found:222",
        ),
    )


def test_a_clash_case_whose_moving_id_states_no_band_is_unsettled():
    no_band = two_id_case(moving=statement(MOVING, name="Club FC Blue", raw_age=""))

    decision, proposal = rule.evaluate(no_band, [])

    assert (decision.verdict, proposal.target, proposal.new_team) == ("unsettled", None, None)
    assert "the provider states no band" in decision.reasons


def test_one_clash_day_raises_but_does_not_settle():
    fixtures = [f for f in two_ids() if not (f.provider_team_id == OWN and f.day == THIS_SEASON[1])]
    decision = rule.decide(two_id_case(fixtures))

    assert decision.verdict == "unsettled"
    assert decision.checks[f"two_clash_days:{OWN}"] is False


def test_a_side_with_no_provider_id_is_not_another_registration():
    """The other id's sides carry no id: nothing is left to clash with, so a shared squad word raises
    no case."""
    blank = [replace(f, provider_team_id="") if f.provider_team_id == OWN else f for f in two_ids()]

    assert rule.raise_case(two_id_case(blank)) is False
    assert rule.raise_case(two_id_case(two_ids())) is True


def test_days_against_the_same_club_and_band_do_not_count():
    decision = rule.decide(two_id_case(two_ids(same_opponents=True)))

    assert decision.verdict == "unsettled"
    assert decision.checks[f"two_clash_days:{OWN}"] is False


def test_registrations_the_provider_names_alike_do_not_settle():
    decision = rule.decide(two_id_case(own=statement(OWN, name="Club FC Blue", raw_age="U13")))

    assert decision.verdict == "unsettled"
    assert decision.checks[f"named_differently:{OWN}"] is False


def test_a_failed_read_of_the_other_registration_is_unevaluated():
    decision = rule.decide(two_id_case(own=statement(OWN, read_ok=False)))

    assert decision.verdict == "unevaluated"


def test_with_no_step_the_team_s_own_id_stays_and_the_other_moves():
    decision = rule.decide(two_id_case(two_ids(moving_before=P_BAND)))

    assert (decision.verdict, decision.moving_id, decision.path) == ("settled", MOVING, rule.CLASH)


def test_with_no_step_and_neither_id_the_team_s_own_it_is_unsettled():
    decision = rule.decide(two_id_case(two_ids(moving_before=P_BAND), team=team(provider_team_id="999")))

    assert decision.verdict == "unsettled"
    assert "neither id stepped and neither is the team's own registration" in decision.reasons


def test_both_ids_stepping_is_unsettled():
    decision = rule.decide(two_id_case(two_ids(own_now=P_BAND)))

    assert "both ids stepped to another band" in decision.reasons


def test_an_id_with_too_little_history_is_unsettled():
    fixtures = [
        f for f in two_ids() if not (f.provider_team_id == OWN and f.day < "2026-08-01" and f.day != "2025-11-08")
    ]
    decision = rule.decide(two_id_case(fixtures))

    assert f"{OWN} has too few band-named fixtures in one season to place it" in decision.reasons


# --------------------------------------------------------------------------- #
# The target
# --------------------------------------------------------------------------- #


def test_exactly_one_fitting_team_is_the_target():
    decision, proposal = rule.evaluate(case(), [candidate(), candidate("t-other-club", club_key="other fc")])

    assert (decision.verdict, proposal.target, proposal.new_team, proposal.reasons) == ("settled", "target-1", None, ())
    assert len(proposal.games) == 3


def test_no_fitting_team_proposes_a_new_one_from_the_provider_s_name():
    decision, proposal = rule.evaluate(case(), [])

    assert decision.verdict == "settled"
    assert proposal.new_team == NewTeam("Club FC 2013/14 Red", "u13", "Female", CLUB, "GA")


def test_two_fitting_teams_are_unsettled():
    decision, proposal = rule.evaluate(case(), [candidate(), candidate("target-2")])

    assert (decision.verdict, proposal.reasons) == ("unsettled", ("2 existing teams fit the incoming squad",))


def test_a_team_with_no_state_cannot_have_a_new_team_made_for_it():
    decision, proposal = rule.evaluate(case(team=team(state="")), [])

    assert proposal.reasons == ("no existing team fits and the team has no state for a new one",)
    assert decision.verdict == "unsettled"


CANDIDATE_MISFITS = {
    "other-club": {"club_key": "other fc"},
    "other-gender": {"gender": "Male"},
    "other-state": {"state": "AL"},
    "other-band": {"age_group": "u14"},
    "other-name": {"name": "Club FC 2013/14 Gold"},
    "other-tier": {"tiers": frozenset({"ecnl rl"})},
    "other-provider": {"provider": "tgs"},
    "another-live-alias": {"played_aliases": frozenset({"333"})},
    "played-the-moving-id": {"fixtures": (fx("444", "2026-10-03", P_BAND, opponent_provider_team_id=MOVING),)},
    "merged-row-played-another-game-that-day": {
        "fixtures": (fx("444", "2026-09-01", P_BAND, row="target-1-old"),),
    },
}


@pytest.mark.parametrize("misfit", CANDIDATE_MISFITS.values(), ids=CANDIDATE_MISFITS.keys())
def test_a_team_failing_one_condition_is_not_the_target(misfit):
    _, proposal = rule.evaluate(case(), [candidate(**misfit)])

    assert (proposal.target, proposal.new_team.name) == (None, "Club FC 2013/14 Red")


def test_a_target_name_folds_case_punctuation_and_club_prefix():
    _, proposal = rule.evaluate(case(), [candidate(name="club fc - 2013/14 RED")])

    assert proposal.target == "target-1"


def test_an_alias_carded_to_move_this_week_does_not_block_the_target():
    _, proposal = rule.evaluate(case(), [candidate(played_aliases=frozenset({"333"}))], moving_this_week={"333"})

    assert proposal.target == "target-1"


def test_a_freed_team_s_games_under_the_leaving_id_do_not_clash_with_the_incoming_squad():
    """333 played on 09-01, a day 111 played a different game; that game leaves with 333's card,
    while 444's game on 09-02, another day 111 played, still clashes."""
    leaving = candidate(played_aliases=frozenset({"333"}), fixtures=(fx("333", "2026-09-01", P_BAND, row="target-1"),))
    staying = replace(leaving, fixtures=leaving.fixtures + (fx("444", "2026-09-02", P_BAND, row="target-1"),))

    _, freed = rule.evaluate(case(), [leaving], moving_this_week=frozenset({"333"}))
    _, blocked = rule.evaluate(case(), [staying], moving_this_week=frozenset({"333"}))

    assert (freed.target, freed.freed_by) == ("target-1", frozenset({"333"}))
    assert (blocked.target, blocked.freed_by) == (None, frozenset())


def test_a_copy_the_leaving_id_takes_off_the_target_does_not_keep_t_s_game_from_moving():
    moving = history()
    first = moving[0]
    copy = replace(first, game_id="g-copy", row="target-1", provider_team_id="333")
    target = candidate(played_aliases=frozenset({"333"}), fixtures=(copy,))

    _, proposal = rule.evaluate(case(moving), [target], moving_this_week=frozenset({"333"}))

    assert proposal.target == "target-1"
    assert (first.game_id in proposal.games, proposal.target_holds) == (True, ())


def test_two_cases_claiming_one_target_are_both_unsettled():
    first = (case(), *rule.evaluate(case(), [candidate()]))
    other = case(history(row="team-u"), team=team(team_id="team-u", family=frozenset({"team-u"})))
    second = (other, *rule.evaluate(other, [candidate()]))

    results = rule.reconcile_claims([first, second])

    assert [(d.verdict, p.reasons) for _, d, p in results] == [
        ("unsettled", ("another case picks the same target",)),
        ("unsettled", ("another case picks the same target",)),
    ]


def test_two_ids_on_one_team_both_settling_are_unsettled():
    a = (case(), *rule.evaluate(case(), []))
    b_case = case(provider_team_id="555", fixtures=history("555"), statements={"555": statement("555")})
    b = (b_case, *rule.evaluate(b_case, []))

    results = rule.reconcile_claims([a, b])

    assert [d.verdict for _, d, _ in results] == ["unsettled", "unsettled"]
    assert "two ids on the team both qualify" in results[0][2].reasons


# --------------------------------------------------------------------------- #
# The games and the hides
# --------------------------------------------------------------------------- #


def test_a_stepped_id_s_season_mixing_in_the_team_s_band_is_unsettled():
    fixtures = two_ids(moving_now=P_BAND) + [fx(MOVING, "2026-10-10", T_BAND)]
    decision, proposal = rule.evaluate(two_id_case(fixtures), [])

    assert decision.verdict == "unsettled"
    assert "the id's games since Aug 1 mix in the team's own band" in proposal.reasons


def test_last_season_moves_only_for_an_id_that_kept_its_band_and_played_apart_then():
    apart_then = two_ids(moving_before=P_BAND) + [
        fx(MOVING, "2025-11-15", P_BAND, own=0, against=3),
        fx(OWN, "2025-11-15", T_BAND, event="League"),
    ]
    _, kept_band = rule.evaluate(two_id_case(apart_then), [])
    _, never_apart = rule.evaluate(two_id_case(two_ids(moving_before=P_BAND)), [])
    _, stepped = rule.evaluate(two_id_case(two_ids() + apart_then[-2:]), [])

    assert len(kept_band.games) == 3 + 4
    assert len(never_apart.games) == 3
    assert len(stepped.games) == 3


def test_last_season_moves_for_a_head_to_head_with_the_staying_id():
    met = two_ids(moving_before=P_BAND) + [fx(MOVING, "2025-11-15", P_BAND, opponent_provider_team_id=OWN)]
    hidden = two_ids(moving_before=P_BAND) + [
        fx(MOVING, "2025-11-15", P_BAND, opponent_provider_team_id=OWN, excluded=True)
    ]

    _, played = rule.evaluate(two_id_case(met), [])
    _, not_played = rule.evaluate(two_id_case(hidden), [])

    assert len(played.games) == 3 + 4
    assert len(not_played.games) == 3


def test_an_unscored_head_to_head_alone_moves_none_of_last_season():
    unscored_meeting = two_ids(moving_before=P_BAND) + [
        fx(MOVING, "2025-11-15", P_BAND, opponent_provider_team_id=OWN, own=None, against=None)
    ]

    _, proposal = rule.evaluate(two_id_case(unscored_meeting), [])

    assert (len(proposal.games), len(proposal.hides)) == (3, 0)


def test_last_season_s_unscored_fixtures_are_hidden_and_its_hidden_games_stay():
    apart_then = two_ids(moving_before=P_BAND) + [
        fx(MOVING, "2025-11-15", P_BAND, own=0, against=3),
        fx(OWN, "2025-11-15", T_BAND, event="League"),
    ]
    blank = fx(MOVING, "2025-12-06", None, own=None, against=None)
    hidden = fx(MOVING, "2025-12-13", P_BAND, excluded=True)

    _, proposal = rule.evaluate(two_id_case(apart_then + [blank, hidden]), [])

    assert blank.game_id in proposal.hides
    assert hidden.game_id not in proposal.games + proposal.hides


def test_last_season_stays_when_the_id_played_another_band_then():
    """111 kept no band in T's, so nothing stepped, but its opponents last season were 2014/15:
    another squad then, even though the two ids played apart."""
    apart_then = two_ids(moving_before="2014/15") + [
        fx(MOVING, "2025-11-15", "2014/15", own=0, against=3),
        fx(OWN, "2025-11-15", T_BAND, event="League"),
    ]
    decision, proposal = rule.evaluate(two_id_case(apart_then), [])

    assert (decision.verdict, len(proposal.games)) == ("settled", 3)


def test_unscored_fixtures_since_aug_1_are_hidden_not_moved():
    fixtures = history() + [fx(MOVING, "2026-11-20", P_BAND, own=None, against=None)]
    _, proposal = rule.evaluate(case(fixtures), [])

    assert (len(proposal.games), len(proposal.hides)) == (3, 1)


def test_an_upcoming_unscored_fixture_is_hidden_with_the_rest():
    upcoming = fx(MOVING, "2027-03-06", P_BAND, own=None, against=None)
    _, proposal = rule.evaluate(case(history() + [upcoming]), [])

    assert (len(proposal.games), proposal.hides) == (3, (upcoming.game_id,))


def test_a_game_the_target_already_holds_stays_there_and_t_s_copy_is_hidden():
    fixtures = history()
    first = fixtures[0]
    held = fx("444", first.day, P_BAND, row="target-1", opp=first.opponent, own=2, against=1)
    decision, proposal = rule.evaluate(case(fixtures), [candidate(fixtures=(held,))])

    assert decision.verdict == "settled"
    assert (first.game_id in proposal.games, proposal.target_holds) == (False, (held.game_id,))
    assert first.game_id in proposal.hides


def test_a_hidden_copy_on_the_target_does_not_keep_t_s_game_from_moving():
    fixtures = history()
    first = fixtures[0]
    hidden = fx("444", first.day, P_BAND, row="target-1", opp=first.opponent, own=2, against=1, excluded=True)
    decision, proposal = rule.evaluate(case(fixtures), [candidate(fixtures=(hidden,))])

    assert decision.verdict == "settled"
    assert (first.game_id in proposal.games, first.game_id in proposal.hides, proposal.target_holds) == (
        True,
        False,
        (),
    )


def test_the_same_fixture_with_another_score_on_the_target_is_unsettled():
    first = history()[0]
    clash = fx("444", first.day, P_BAND, row="target-1", opp=first.opponent, own=5, against=0)
    decision, proposal = rule.evaluate(case([first, *history()[1:]]), [candidate(fixtures=(clash,))])

    assert decision.verdict == "unsettled"
    assert proposal.reasons == (f"{first.day}: the target holds this fixture with another score",)


def test_two_games_of_one_day_against_one_opponent_are_told_apart_by_match_id():
    first = replace(history()[0], match_id="9001")
    rematch = fx("444", first.day, P_BAND, row="target-1", opp=first.opponent, own=5, against=0, match_id="9002")
    decision, proposal = rule.evaluate(case([first, *history()[1:]]), [candidate(fixtures=(rematch,))])

    assert decision.verdict == "settled"
    assert first.game_id in proposal.games


def test_one_match_id_is_one_game_whatever_opponent_row_it_was_filed_against():
    first = replace(history()[0], match_id="9001")
    copy = fx("444", first.day, P_BAND, row="target-1", opp="opp-dupe-row", match_id="9001")
    _, proposal = rule.evaluate(case([first, *history()[1:]]), [candidate(fixtures=(copy,))])

    assert proposal.target_holds == (copy.game_id,)


def test_one_match_id_stored_with_two_scores_is_unsettled():
    first = replace(history()[0], match_id="9001")
    copy = fx("444", first.day, P_BAND, row="target-1", opp=first.opponent, match_id="9001", own=0, against=4)
    decision, proposal = rule.evaluate(case([first, *history()[1:]]), [candidate(fixtures=(copy,))])

    assert (decision.verdict, proposal.reasons) == (
        "unsettled",
        (f"{first.day}: the target holds this fixture with another score",),
    )


@pytest.mark.parametrize(
    "provider,uid,expected",
    [
        ("gotsport", "gotsport:2026-09-05:111:999:4455", "4455"),
        ("gotsport", "gotsport:2026-09-05:111:999:u13", None),
        ("gotsport", "gotsport:2026-09-05:111:999:u13:Premier", None),
        ("gotsport", "gotsport:2026-09-05:111:999", None),
        ("tgs", "tgs:2026-09-05:111:999:4455", None),
    ],
    ids=["repeat-day-id", "age-suffix", "age-and-division-suffix", "no-suffix", "tgs"],
)
def test_only_a_gotsport_repeat_day_suffix_is_a_match_id(provider, uid, expected):
    assert rule.match_id_from_uid(provider, uid) == expected


def test_a_hide_the_exclusion_trigger_would_carry_to_another_game_is_unsettled():
    blank = fx(MOVING, "2026-11-20", P_BAND, own=None, against=None)
    twin = {
        "id": "other-game",
        "game_date": blank.day,
        "home_team_master_id": blank.opponent_row,
        "away_team_master_id": T,
        "home_score": None,
        "away_score": None,
        "is_excluded": False,
    }
    decision, proposal = rule.evaluate(case(history() + [blank]), [], cascade_games=[twin])

    assert decision.verdict == "unsettled"
    assert proposal.collisions == ("other-game",)


def test_an_away_side_s_hide_is_keyed_as_the_trigger_keys_its_stored_game():
    """T played away; the target holds the game, so T's copy is hidden, and a home/away-swapped
    copy of the same game would be hidden with it."""
    fixtures = history(side="away")
    first = fixtures[0]
    held = fx("444", first.day, P_BAND, row="target-1", opp=first.opponent, own=2, against=1)
    twin = {
        "id": "swapped-copy",
        "game_date": first.day,
        "home_team_master_id": T,
        "away_team_master_id": first.opponent_row,
        "home_score": 2,
        "away_score": 1,
        "is_excluded": False,
    }
    decision, proposal = rule.evaluate(case(fixtures), [candidate(fixtures=(held,))], cascade_games=[twin])

    assert (decision.verdict, proposal.collisions) == ("unsettled", ("swapped-copy",))


def test_every_raw_row_holding_a_moved_game_is_listed():
    fixtures = history() + [fx(MOVING, "2026-10-17", P_BAND, row="team-t-old")]
    _, proposal = rule.evaluate(case(fixtures, team=team(family=frozenset({T, "team-t-old"}))), [])

    assert proposal.rows == {T, "team-t-old"}


# --------------------------------------------------------------------------- #
# Renaming T and the merge candidate
# --------------------------------------------------------------------------- #


def test_a_team_wearing_the_moved_squad_s_name_is_renamed_to_its_staying_registration():
    named = two_id_case(
        team=team(name="Club FC Blue"),
        moving=statement(MOVING, name="Club FC Blue", raw_age="U13"),
        own=statement(OWN, name="Club FC 2012/13 Navy", raw_age="U14"),
    )
    _, proposal = rule.evaluate(named, [])

    assert (proposal.rename, proposal.ages_decline, proposal.staying_id) == ("Club FC 2012/13 Navy", False, OWN)


def test_a_team_wearing_the_moved_name_with_no_known_staying_name_declines_its_ages():
    """Two named registrations stay, 222 and 333, so none of them is the one name to take."""
    third = [fx("333", "2026-10-03", T_BAND, event="Friendly")]
    unnamed = two_id_case(
        two_ids() + third,
        moving=statement(MOVING, name="Club FC Blue", raw_age="U13"),
        own=statement(OWN, name="Club FC Navy", raw_age="U14"),
    )
    unnamed = replace(unnamed, statements={**unnamed.statements, "333": statement("333", name="Club FC Gold")})
    _, proposal = rule.evaluate(unnamed, [])

    assert (proposal.rename, proposal.ages_decline) == (None, True)


def test_a_team_wearing_the_moved_name_with_a_suffix_is_renamed():
    suffixed = two_id_case(
        moving=statement(MOVING, name="Club FC Blue", raw_age="U13"),
        own=statement(OWN, name="Club FC Navy", raw_age="U14"),
        team=team(name="Club FC Blue 2025-26"),
    )
    _, proposal = rule.evaluate(suffixed, [])

    assert (proposal.rename, proposal.ages_decline) == ("Club FC Navy", False)


def test_a_staying_id_that_played_only_last_season_is_no_name_to_take():
    fixtures = two_ids() + [fx("333", "2025-10-04", T_BAND, event="Friendly")]
    c = two_id_case(
        fixtures,
        moving=statement(MOVING, name="Club FC Blue", raw_age="U13"),
        own=statement(OWN, name="Club FC Navy", raw_age="U14"),
    )
    c = replace(c, statements={**c.statements, "333": statement("333", name="Club FC Gold")})
    _, proposal = rule.evaluate(c, [])

    assert (proposal.rename, proposal.staying_id) == ("Club FC Navy", OWN)


def test_a_team_wearing_its_own_name_is_not_renamed():
    _, proposal = rule.evaluate(case(), [])

    assert (proposal.rename, proposal.ages_decline) == (None, False)


def test_the_old_squad_playing_on_another_row_is_named_as_a_merge_candidate():
    old_squad = candidate(
        "old-squad", age_group="u14", name="Club FC Blue", fixtures=(fx("666", "2026-10-03", T_BAND),)
    )
    _, proposal = rule.evaluate(case(), [old_squad])

    assert proposal.merge_candidates == ("old-squad",)


def test_a_relabelled_team_s_card_restores_its_logged_age():
    _, proposal = rule.evaluate(case(team=team(relabel_old_age_group="u14", age_group="u13")), [])

    assert proposal.age_restore == "u14"


# --------------------------------------------------------------------------- #
# The id's path to the team
# --------------------------------------------------------------------------- #


def merged_case(*edge_actors, reverted=None, cleanup_auto=False):
    """111's games sat on old-row before its 2026-01-05 merge into mid-row, which merged into T on
    2026-03-01; later games were filed under T."""
    fixtures = history(row="old-row")
    fixtures = [replace(f, row=T) if f.day >= "2026-08-01" else f for f in fixtures]
    edges = [
        MergeEdge("old-row", "mid-row", "2026-01-05T10:00:00+00:00", edge_actors[0], automatic_lane=cleanup_auto),
        MergeEdge("mid-row", T, "2026-03-01T10:00:00+00:00", edge_actors[1], reverted_at=reverted),
    ]
    return case(fixtures, team=team(family=frozenset({T, "old-row", "mid-row"}))), edges


def test_a_path_of_job_merges_is_traced_and_raises_nothing():
    c, edges = merged_case("pitchrank-bot", "cleany-auto")
    path = rule.merge_path(c, MOVING, edges)

    assert (path.first_holder, [e.survivor for e in path.edges], path.reasons) == ("old-row", ["mid-row", T], ())


def test_a_person_s_merge_after_a_job_merge_is_a_reason():
    c, edges = merged_case("pitchrank-bot", "someone@example.com")
    decision, proposal = rule.evaluate(c, edges=edges)

    assert proposal.path.reasons == ("merge by someone@example.com on 2026-03-01 is in the id's path",)
    assert decision.verdict == "unsettled"


@pytest.mark.parametrize(
    "auto,expected", [(True, ()), (False, ("merge by team-cleanup:2026-09-02-all on 2026-01-05 is in the id's path",))]
)
def test_a_cleanup_merge_is_a_job_only_from_its_automatic_lane(auto, expected):
    c, edges = merged_case("team-cleanup:2026-09-02-all", "pitchrank-bot", cleanup_auto=auto)

    assert rule.merge_path(c, MOVING, edges).reasons == expected


def test_a_merge_reverted_before_the_case_date_is_not_in_the_path():
    """With the person's merge undone, the id's games since Aug 1 under T are a direct link."""
    c, edges = merged_case("pitchrank-bot", "someone@example.com", reverted="2026-06-01T00:00:00+00:00")

    assert rule.merge_path(c, MOVING, edges) == rule.MergePath()


def test_a_merge_after_the_case_date_is_not_in_the_path():
    c, edges = merged_case("pitchrank-bot", "someone@example.com")
    c = replace(c, as_of=date(2026, 2, 1), fixtures=tuple(f for f in c.fixtures if f.day < "2026-02-01"))

    assert rule.merge_path(c, MOVING, edges).reasons == ("the id's path to the team cannot be traced",)


def test_a_merge_reverted_after_the_case_date_is_still_in_the_path():
    c, edges = merged_case("pitchrank-bot", "someone@example.com", reverted="2026-12-20T00:00:00+00:00")

    assert rule.merge_path(c, MOVING, edges).reasons == (
        "merge by someone@example.com on 2026-03-01 is in the id's path",
    )


def test_a_path_that_reaches_no_row_holding_the_id_s_early_games_is_untraceable():
    fixtures = [replace(f, row="stray-row") for f in history()]
    path = rule.merge_path(case(fixtures), MOVING, [])

    assert path.reasons == ("the id's path to the team cannot be traced",)


def test_a_merged_row_holding_the_id_only_after_its_merge_did_not_first_hold_it():
    fixtures = [replace(f, row="old-row") for f in history() if f.day >= "2026-08-01"]
    edge = MergeEdge("old-row", T, "2026-01-05T10:00:00+00:00", "pitchrank-bot")
    path = rule.merge_path(case(fixtures, team=team(family=frozenset({T, "old-row"}))), MOVING, [edge])

    assert path.reasons == ("the id's path to the team cannot be traced",)


def test_a_direct_link_has_an_empty_path():
    assert rule.merge_path(case(), MOVING, []) == rule.MergePath()


def test_a_merge_whose_own_season_shows_two_squads_is_proposed_for_revert():
    c, edges = merged_case("pitchrank-bot", "cleany-auto")
    apart = [
        fx(MOVING, "2025-11-15", T_BAND, row="old-row", own=0, against=3),
        fx(OWN, "2025-11-15", T_BAND, row="mid-row", event="League"),
        fx(MOVING, "2025-11-22", T_BAND, row="old-row", own=0, against=3),
        fx(OWN, "2025-11-22", T_BAND, row="mid-row", event="League"),
    ]
    c = replace(c, fixtures=c.fixtures + tuple(apart))

    assert rule.merge_path(c, MOVING, edges).revert == edges[0]


def test_two_squad_days_count_only_inside_the_window_asked_for():
    c = case(
        [
            fx(MOVING, "2025-10-04", P_BAND, own=0, against=3),
            fx(OWN, "2025-10-04", T_BAND, event="League"),
            fx(MOVING, "2025-10-11", P_BAND, own=0, against=3),
            fx(OWN, "2025-10-11", T_BAND, event="League"),
        ]
    )

    assert rule.two_squad_days(c, MOVING, OWN, c.season_start, c.as_of) == set()
    assert rule.two_squad_days(c, MOVING, OWN, date(2025, 8, 1), date(2026, 7, 31)) == {"2025-10-04", "2025-10-11"}


def apart_before_the_merge():
    return [
        fx(MOVING, "2025-11-15", T_BAND, row="old-row", own=0, against=3),
        fx(OWN, "2025-11-15", T_BAND, row="mid-row", event="League"),
        fx(MOVING, "2025-11-22", T_BAND, row="old-row", own=0, against=3),
        fx(OWN, "2025-11-22", T_BAND, row="mid-row", event="League"),
    ]


def test_a_revert_of_a_person_s_merge_is_held_for_the_owner():
    c, edges = merged_case("someone@example.com", "cleany-auto")
    c = replace(c, fixtures=c.fixtures + tuple(apart_before_the_merge()))

    decision, proposal = rule.evaluate(c, edges=edges)

    assert (decision.verdict, proposal.path.revert, decision.reasons) == (
        "unsettled",
        edges[0],
        ("merge by someone@example.com on 2026-01-05 is in the id's path",),
    )


def test_a_revert_proposal_keeps_the_relabelled_team_s_age_restore():
    c, edges = merged_case("pitchrank-bot", "cleany-auto")
    relabelled = team(family=c.team.family, relabel_old_age_group="u14", age_group="u13")
    c = replace(c, team=relabelled, fixtures=c.fixtures + tuple(apart_before_the_merge()))

    _, proposal = rule.evaluate(c, edges=edges)

    assert (proposal.path.revert, proposal.age_restore) == (edges[0], "u14")


def test_a_merge_proposed_for_revert_replaces_the_split():
    c, edges = merged_case("pitchrank-bot", "cleany-auto")
    apart = [
        fx(MOVING, "2025-11-15", T_BAND, row="old-row", own=0, against=3),
        fx(OWN, "2025-11-15", T_BAND, row="mid-row", event="League"),
        fx(MOVING, "2025-11-22", T_BAND, row="old-row", own=0, against=3),
        fx(OWN, "2025-11-22", T_BAND, row="mid-row", event="League"),
    ]
    c = replace(c, fixtures=c.fixtures + tuple(apart))

    decision, proposal = rule.evaluate(c, [candidate()], edges=edges)

    assert (decision.verdict, proposal.path.revert, proposal.target, proposal.new_team, proposal.games) == (
        "settled",
        edges[0],
        None,
        None,
        (),
    )


# --------------------------------------------------------------------------- #
# The definitions other scripts import from their old homes
# --------------------------------------------------------------------------- #


def test_moved_definitions_are_the_same_objects_through_their_old_import_paths():
    from scripts import audit_second_squad_links as audit
    from scripts import exclude_none_opponent_games as exclude

    triage_dir = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "reconcile-gotsport" / "scripts"
    sys.path.insert(0, str(triage_dir))
    try:
        triage = importlib.import_module("triage_reconcile")
    finally:
        sys.path.remove(str(triage_dir))

    assert (triage.squad_words, triage._WORD, triage._NOISE) == (rule.squad_words, rule._WORD, rule._NOISE)
    assert (exclude.cascade_key, exclude.cascade_collisions) == (rule.cascade_key, rule.cascade_collisions)
    assert (audit.clash_days, audit.Side) == (rule.clash_days, rule.Side)
