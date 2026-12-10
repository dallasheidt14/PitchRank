"""The second-squad audit lists the right links and replays the guard as of each link's date.

These drive ``scan`` and ``main``, so every row is read through the script's own queries: the
population filter, the guard replay and the clash counts all fail in what gets fetched as well
as in how it is judged.
"""

import csv
import sys
from datetime import date

import pytest

from scripts import audit_second_squad_links as audit
from tests.unit.test_second_squad_guard import _DB, GOTSPORT, TGS, game, merge

TODAY = date(2026, 12, 10)
SINCE = date(2026, 8, 1)
T1 = "team-1"
OWN, LINKED = "440001", "770001"
PROVIDERS = [
    {"id": GOTSPORT, "code": "gotsport", "name": "GotSport"},
    {"id": TGS, "code": "tgs", "name": "TGS"},
]


def team(team_id, own_pid, *, provider=GOTSPORT, deprecated=False):
    return {
        "team_id_master": team_id,
        "team_name": f"Team {team_id}",
        "club_name": "Club",
        "age_group": "u12",
        "gender": "Male",
        "state_code": "OH",
        "is_deprecated": deprecated,
        "provider_id": provider,
        "provider_team_id": own_pid,
    }


def alias(
    alias_id,
    team_id,
    pid,
    *,
    created="2026-10-01T12:00:00+00:00",
    method="fuzzy_auto",
    confidence=1.0,
    status="approved",
    provider=GOTSPORT,
):
    return {
        "id": alias_id,
        "team_id_master": team_id,
        "provider_id": provider,
        "provider_team_id": pid,
        "match_method": method,
        "match_confidence": confidence,
        "review_status": status,
        "created_at": created,
    }


def build(*, teams, aliases, games=(), merges=()):
    return _DB(games=games, merges=merges, providers=PROVIDERS, teams=teams, team_alias_map=aliases)


def scan(db):
    records, extras = audit.scan(db, "gotsport", SINCE, TODAY)
    return {r["alias_id"]: r for r in records}, extras


def one_link(games=(), aliases=(), merges=(), **link):
    """T1 plays under OWN and LINKED was linked to it on 2026-10-01."""
    db = build(
        teams=[team(T1, OWN)],
        aliases=[alias("a1", T1, LINKED, **link), *aliases],
        games=games,
        merges=merges,
    )
    return scan(db)[0]["a1"]


# --------------------------------------------------------------------------- #
# Which links are counted
# --------------------------------------------------------------------------- #


def test_only_an_automatic_second_id_on_a_live_team_of_the_provider_is_counted():
    db = build(
        teams=[
            team(T1, OWN),
            team("t-deprecated", "440002", deprecated=True),
            team("t-tgs", "t-3", provider=TGS),
            team("t-blank-own", ""),
            team("t-survivor", "440005"),
            team("t-merged-in", "550005", deprecated=True),
        ],
        merges=[merge("t-merged-in", "t-survivor")],
        aliases=[
            alias("a-counted", T1, LINKED),
            alias("a-before-since", T1, "770002", created="2026-07-31T23:00:00+00:00"),
            alias("a-pending", T1, "770003", status="pending"),
            alias("a-direct-id", T1, "770004", method="direct_id"),
            alias("a-deprecated-team", "t-deprecated", "770005"),
            alias("a-other-provider-team", "t-tgs", "770006"),
            alias("a-own-id", T1, OWN),
            alias("a-blank-own", "t-blank-own", "770008"),
            alias("a-through-a-merge", "t-survivor", "550005"),
            alias("a-counted-on-survivor", "t-survivor", "770010"),
            alias("a-tgs-alias", T1, "770011", provider=TGS),
        ],
    )

    records, _ = scan(db)

    assert sorted(records) == ["a-counted", "a-counted-on-survivor"]


@pytest.mark.parametrize(
    "confidence,writer",
    [
        (1.0, "daily job, dashboard approval or match --execute"),
        (0.97, "importer, event intake or match --execute"),
        (None, "unknown"),
    ],
)
def test_the_writer_is_labelled_only_as_far_as_the_confidence_shows(confidence, writer):
    assert one_link(confidence=confidence)["writer"] == writer


# --------------------------------------------------------------------------- #
# The guard, replayed as of the link's date
# --------------------------------------------------------------------------- #


def test_the_team_s_own_id_playing_before_the_link_blocks_it():
    record = one_link(games=[game(team=T1, pid=OWN, day="2026-09-20")])

    assert (record["blocked"], record["blocking_ids"], record["blocked_at_link_time"]) == ("yes", OWN, "yes")


def test_a_game_played_after_the_link_date_does_not_block_it():
    record = one_link(games=[game(team=T1, pid=OWN, day="2026-10-02")])

    assert (record["blocked"], record["blocking_ids"], record["blocked_at_link_time"]) == ("no", "", "")


def test_the_link_s_own_games_do_not_block_it():
    record = one_link(games=[game(team=T1, pid=LINKED, day="2026-09-20")])

    assert record["blocked"] == "no"


@pytest.mark.parametrize(
    "other_alias,merged_at,expected",
    [
        ("2026-08-15T10:00:00+00:00", None, "yes"),
        ("2026-11-01T10:00:00+00:00", None, "no"),
        (None, None, "unknown"),
        ("2026-08-15T10:00:00+00:00", "2026-09-01T00:00:00+00:00", "yes"),
        ("2026-08-15T10:00:00+00:00", "2026-11-01T00:00:00+00:00", "no"),
    ],
    ids=["linked-before", "linked-later", "no-alias", "merged-in-before", "merged-in-later"],
)
def test_an_id_that_reached_the_team_after_the_link_is_marked(other_alias, merged_at, expected):
    """660001 played before the link, but today's filing cannot say it was on the team then:
    its alias, or the merge that brought its row in, dates that."""
    teams = [team(T1, OWN)]
    merges = []
    filed_under = T1
    if merged_at:
        teams.append(team("t-old", "660001", deprecated=True))
        merges.append(merge("t-old", T1, merged_at=merged_at))
        filed_under = "t-old"
    aliases = [alias("a1", T1, LINKED)]
    if other_alias:
        aliases.append(alias("a-other", T1, "660001", created=other_alias, method="direct_id"))
    db = build(
        teams=teams, aliases=aliases, merges=merges, games=[game(team=filed_under, pid="660001", day="2026-09-20")]
    )

    record = scan(db)[0]["a1"]

    assert (record["blocked"], record["blocking_ids"], record["blocked_at_link_time"]) == ("yes", "660001", expected)


def test_an_id_nothing_dates_outweighs_one_that_came_later():
    """660001 has no alias to date it; 660002 was linked after the link under audit."""
    record = one_link(
        aliases=[alias("a-later", T1, "660002", created="2026-11-01T10:00:00+00:00", method="direct_id")],
        games=[game(team=T1, pid="660001", day="2026-09-20"), game(team=T1, pid="660002", day="2026-09-21")],
    )

    assert (record["blocking_ids"], record["blocked_at_link_time"]) == ("660001;660002", "unknown")


def test_a_link_made_before_aug_1_is_replayed_against_its_own_season():
    db = build(
        teams=[team(T1, OWN)],
        aliases=[alias("a1", T1, LINKED, created="2026-06-15T12:00:00+00:00")],
        games=[game(team=T1, pid=OWN, day="2025-10-01")],
    )

    records, _ = audit.scan(db, "gotsport", date(2026, 5, 1), TODAY)

    assert (records[0]["blocked"], records[0]["blocked_at_link_time"]) == ("yes", "yes")


def test_one_id_already_on_the_team_outweighs_one_that_came_later():
    record = one_link(
        aliases=[alias("a-later", T1, "660001", created="2026-11-01T10:00:00+00:00", method="direct_id")],
        games=[game(team=T1, pid="660001", day="2026-09-20"), game(team=T1, pid=OWN, day="2026-09-21")],
    )

    assert (record["blocking_ids"], record["blocked_at_link_time"]) == (f"{OWN};660001", "yes")


# --------------------------------------------------------------------------- #
# Whether the two ids were two squads
# --------------------------------------------------------------------------- #


def clash_day(day, *, own_event="League", linked_event="Cup", linked_opponent=None, linked_score=(0, 3)):
    return [
        game(team=T1, pid=OWN, day=day, opponent=f"opp-own-{day}", event=own_event, home_score=2, away_score=1),
        game(
            team=T1,
            pid=LINKED,
            day=day,
            opponent=linked_opponent or f"opp-linked-{day}",
            event=linked_event,
            home_score=linked_score[0],
            away_score=linked_score[1],
        ),
    ]


def truth(games, merges=()):
    record = one_link(games=games, merges=merges)
    return record["reference_clash_days"], record["looser_clash_days"], record["truth"]


def test_two_days_at_different_events_against_different_opponents_is_a_reference_clash():
    assert truth(clash_day("2026-09-05") + clash_day("2026-09-12")) == (2, 2, "reference_clash")


def test_one_such_day_is_only_a_looser_clash():
    assert truth(clash_day("2026-09-05")) == (1, 1, "looser_clash_only")


def test_days_inside_one_event_are_only_a_looser_clash():
    games = clash_day("2026-09-05", linked_event="League") + clash_day("2026-09-12", linked_event="League")

    assert truth(games) == (0, 2, "looser_clash_only")


def test_days_with_the_same_score_are_only_a_looser_clash():
    games = clash_day("2026-09-05", linked_score=(2, 1)) + clash_day("2026-09-12", linked_score=(2, 1))

    assert truth(games) == (0, 2, "looser_clash_only")


def test_last_season_s_days_are_only_a_looser_clash():
    assert truth(clash_day("2025-10-04") + clash_day("2025-10-11")) == (0, 2, "looser_clash_only")


def test_days_before_the_previous_season_are_no_clash():
    assert truth(clash_day("2025-07-19") + clash_day("2025-07-26")) == (0, 0, "no_clash")


def test_days_whose_opponent_scores_differ_are_a_reference_clash():
    """Both ids scored 2; the goals against differ, so the scores differ."""
    games = clash_day("2026-09-05", linked_score=(2, 3)) + clash_day("2026-09-12", linked_score=(2, 3))

    assert truth(games) == (2, 2, "reference_clash")


def test_the_first_day_of_the_season_before_counts_toward_a_looser_clash():
    assert truth(clash_day("2025-08-01")) == (0, 1, "looser_clash_only")


def test_reference_days_are_counted_against_one_other_id_at_a_time():
    """One day apart from the team's own id and one from 660001 is no reference clash."""
    games = clash_day("2026-09-05") + [
        game(team=T1, pid="660001", day="2026-09-12", opponent="opp-a", event="League", home_score=2, away_score=1),
        game(team=T1, pid=LINKED, day="2026-09-12", opponent="opp-b", event="Cup", home_score=0, away_score=3),
    ]

    assert truth(games) == (1, 2, "looser_clash_only")


def test_another_provider_s_games_are_no_part_of_a_clash():
    games = [
        game(team=T1, pid=LINKED, day="2026-09-05", opponent="opp-b", event="Cup", home_score=0, away_score=3),
        game(team=T1, pid="t-9", day="2026-09-05", opponent="opp-a", event="League", provider=TGS),
    ]

    assert truth(games) == (0, 0, "no_clash")


def test_a_live_team_carrying_a_merge_entry_keeps_its_clash():
    """The linked row is live but also recorded as merged into another row, as resolve_target allows."""
    games = clash_day("2026-09-05") + clash_day("2026-09-12")

    assert truth(games, [merge(T1, "team-1-survivor")]) == (2, 2, "reference_clash")


def test_a_sibling_row_merged_into_the_same_survivor_supplies_games_and_arrival():
    """T1 and R both carry merge entries into one survivor; R's own id played before the link, once
    filed under R and once under the survivor."""
    sibling, sibling_id, survivor = "team-r", "440009", "team-1-survivor"
    games = [
        game(team=team_id, pid=pid, day=day, opponent=f"opp-{pid}-{day}", event=event, home_score=score)
        for day, filed_under in (("2026-09-05", sibling), ("2026-09-12", survivor))
        for team_id, pid, event, score in ((filed_under, sibling_id, "League", 2), (T1, LINKED, "Cup", 0))
    ]
    db = build(
        teams=[team(T1, OWN), team(sibling, sibling_id, deprecated=True)],
        aliases=[alias("a1", T1, LINKED)],
        games=games,
        merges=[merge(T1, survivor), merge(sibling, survivor, "2026-09-01T00:00:00+00:00")],
    )
    record = scan(db)[0]["a1"]

    assert (record["blocking_ids"], record["blocked_at_link_time"]) == (sibling_id, "yes")
    assert (record["reference_clash_days"], record["truth"]) == (2, "reference_clash")


def test_one_opponent_under_two_merged_rows_is_no_clash():
    """Both ids played the same opponent, recorded once under a row since merged into the other."""
    days = ["2026-09-05", "2026-09-12"]
    games = [g for day in days for g in clash_day(day, linked_opponent=f"opp-own-{day}-old")]
    merges = [merge(f"opp-own-{day}-old", f"opp-own-{day}") for day in days]

    assert truth(games, merges) == (0, 0, "no_clash")


def test_an_excluded_or_unscored_game_is_no_part_of_a_clash():
    games = clash_day("2026-09-05") + clash_day("2026-09-12")
    games[1]["is_excluded"] = True
    games[3]["home_score"] = None

    assert truth(games) == (0, 0, "no_clash")


# --------------------------------------------------------------------------- #
# What the guard cannot see, and what the same-run rule would have refused
# --------------------------------------------------------------------------- #


def unfiled(pid, **kwargs):
    return game(team=None, pid=pid, **kwargs)


def test_unfiled_scored_sides_of_a_linked_id_are_counted():
    db = build(
        teams=[team(T1, OWN)],
        aliases=[
            alias("a1", T1, LINKED),
            alias("a-unfiled", T1, "880001", method="direct_id"),
            alias("a-rejected", T1, "880003", method="direct_id", status="rejected"),
        ],
        games=[
            unfiled("880001", side="home"),
            unfiled("880001", side="away"),
            unfiled("880002"),
            unfiled("880003"),
            unfiled("880001", day="2026-07-31"),
            unfiled("880001", day="2026-12-11"),
            unfiled("880001", home_score=None),
            unfiled("880001", away_score=None),
            unfiled("880001", excluded=True),
            unfiled("880001", provider=TGS),
            game(team=T1, pid="880001"),
        ],
    )

    _, extras = scan(db)

    assert extras["unfiled_sides_with_alias"] == 2


def test_two_job_marked_links_landing_on_one_team_in_a_day_are_counted():
    db = build(
        teams=[team(T1, OWN), team("team-2", "440002")],
        aliases=[
            alias("a1", T1, "770001", created="2026-10-01T18:30:00+00:00"),
            alias("a2", T1, "770002", created="2026-10-01T18:31:00+00:00"),
            alias("a3", T1, "770003", created="2026-10-02T18:30:00+00:00"),
            alias("a4", "team-2", "770004", created="2026-10-01T18:30:00+00:00"),
            alias("a5", "team-2", "770005", created="2026-10-01T18:32:00+00:00", confidence=0.97),
        ],
    )

    _, extras = scan(db)

    assert (extras["same_day_team_days"], extras["same_day_links"]) == (1, 2)


def test_same_day_links_on_a_team_and_a_row_merged_into_it_land_on_one_team():
    db = build(
        teams=[team(T1, OWN), team("t-old", "440009", deprecated=True)],
        merges=[merge("t-old", T1)],
        aliases=[
            alias("a1", T1, "770001", created="2026-10-01T18:30:00+00:00"),
            alias("a2", "t-old", "770002", created="2026-10-01T18:31:00+00:00"),
        ],
    )

    _, extras = scan(db)

    assert (extras["same_day_team_days"], extras["same_day_links"]) == (1, 2)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #


def test_main_writes_one_row_per_link_and_prints_both_tables(tmp_path, monkeypatch, capsys):
    db = build(
        teams=[team(T1, OWN), team("team-2", "440002")],
        aliases=[alias("a1", T1, LINKED), alias("a2", "team-2", "770002", confidence=0.97)],
        games=[game(team=T1, pid=OWN, day="2026-09-20")],
    )
    monkeypatch.setattr(audit, "get_client", lambda: db)
    monkeypatch.setattr(sys, "argv", ["audit", "--since", "2026-08-01", "--out-dir", str(tmp_path)])

    assert audit.main() == 0

    [report] = tmp_path.glob("second_squad_links_gotsport_*.csv")
    with report.open(encoding="utf-8") as f:
        rows = {r["alias_id"]: r for r in csv.DictReader(f)}
    assert {alias_id: (r["blocked"], r["writer"]) for alias_id, r in rows.items()} == {
        "a1": ("yes", "daily job, dashboard approval or match --execute"),
        "a2": ("no", "importer, event intake or match --execute"),
    }
    out = capsys.readouterr().out
    assert "All 2 links" in out
    assert "1 links with blocked_at_link_time = yes" in out
    assert "maintain_gotsport_direct_id_aliases.py" in out
    assert "games of an id linked to the team after this link count against it" in out
