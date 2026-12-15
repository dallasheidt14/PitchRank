"""Whether an age change taken from GotSport follows a registration GotSport may have handed to
another squad.

When a club's GotSport registration passes to a younger squad, GotSport reports the younger age
for it, and relabelling the team to that age files last season's squad on the wrong board. A row
is held when its registration no longer links to the team, when the registration has no game
since Aug 1 and GotSport's name for it names another squad, or when the shared reused-id rule
raises a case for it. GotSport's name is the one the reconcile logged with the age, so the two
describe one squad; nothing here calls GotSport.

Imports only the standard library and modules under src/utils. A failed read raises: holding
nothing because a read did not run would let every move through.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Callable, Iterable, Mapping, Optional

from src.utils import reused_provider_ids as rule
from src.utils.provider_ids import clean_provider_id
from src.utils.second_squad_guard import IN_BATCH, _once, _pages, season_start_for

CHANGED_LINK, DORMANT_OTHER_SQUAD, RAISED_CASE = "changed_link", "dormant_other_squad", "raised_case"
GAME_COLUMNS = (
    "id,game_date,home_team_master_id,away_team_master_id,home_provider_id,away_provider_id,"
    "home_score,away_score,event_name,competition,is_excluded"
)


def _fixtures(games: Iterable[dict], family: frozenset, survivor_of: Callable[[str], str]) -> tuple:
    """One Fixture per side of `games` filed under a row of `family`."""
    out = []
    for g in games:
        for side, other in (("home", "away"), ("away", "home")):
            row = g[f"{side}_team_master_id"]
            if row not in family:
                continue
            opponent_row = g[f"{other}_team_master_id"]
            out.append(
                rule.Fixture(
                    game_id=g["id"],
                    day=g["game_date"],
                    side=side,
                    row=row,
                    provider_team_id=clean_provider_id(g[f"{side}_provider_id"]),
                    opponent_row=opponent_row,
                    opponent=survivor_of(opponent_row) if opponent_row else None,
                    opponent_provider_team_id=clean_provider_id(g[f"{other}_provider_id"]),
                    own_score=g[f"{side}_score"],
                    opponent_score=g[f"{other}_score"],
                    event=g["event_name"] or g["competition"],
                    excluded=bool(g["is_excluded"]),
                )
            )
    return tuple(out)


def hold_reason(
    row: Mapping,
    live_team: Mapping,
    family: Iterable[str],
    alias_owner: Optional[str],
    games: Iterable[dict],
    survivor_of: Callable[[str], str],
    today: date,
) -> Optional[tuple[str, str]]:
    """(code, reason) for holding a plan row that names a GotSport registration, or None.

    `live_team` is the plan row's team, its `team_id_master`, `team_name` and `club_name` as stored
    now; `family` that team and every row merged into it; `alias_owner` the team holding the
    registration's approved GotSport alias; `games` the family's GotSport games from Aug 1 through
    `today`; `survivor_of` resolves a team id through the merge map."""
    family = frozenset(family)
    registration = clean_provider_id(row.get("gotsport_registration"))
    if alias_owner is None or alias_owner not in family:
        return CHANGED_LINK, f"GotSport registration {registration} no longer links to this team"
    gotsport_name = row.get("gotsport_team_name") or ""
    gotsport_club = row.get("gotsport_club_name") or ""
    name, club = live_team.get("team_name") or "", live_team.get("club_name") or ""
    case = rule.Case(
        provider="gotsport",
        provider_team_id=registration,
        team=rule.LinkedTeam(
            team_id=live_team["team_id_master"],
            family=family,
            name=name,
            club=club,
            league_words=rule.league_words(name),
            provider="gotsport",
            provider_team_id=registration,
        ),
        as_of=today,
        fixtures=_fixtures(games, family, survivor_of),
        pre_read_name=gotsport_name,
        pre_read_league_words=rule.league_words(gotsport_name),
        pre_read_club=gotsport_club,
    )
    if not rule.played_since_aug_1(case, registration) and rule.names_other_squad(case):
        return (
            DORMANT_OTHER_SQUAD,
            f"registration {registration} has no game since Aug 1 and GotSport's name for it names another squad",
        )
    if rule.raise_case(case):
        return RAISED_CASE, f"the reused-id rule raises a case for registration {registration}"
    return None


# The spellings Postgres reads as a uuid: any case, optionally in braces, a hyphen allowed after
# any group of four digits. It refuses padding, a urn: prefix and any other hyphen.
_PG_UUID = re.compile(r"(\{)?[0-9a-fA-F]{4}(?:-?[0-9a-fA-F]{4}){7}(?(1)\})")


def team_key(team_id: str) -> str:
    """A team id as the database answers it: a uuid spelling Postgres reads, in lower case with
    standard hyphens. Any other spelling is only lower-cased, so the database refuses the first
    read that sends it, as it would refuse the write."""
    if _PG_UUID.fullmatch(team_id):
        return str(uuid.UUID(team_id))
    return team_id.lower()


def _batches(values: Iterable[str]) -> Iterable[list]:
    ordered = sorted(set(values))
    for start in range(0, len(ordered), IN_BATCH):
        yield ordered[start : start + IN_BATCH]


def _merges(db, column: str, team_ids: Iterable[str], execute: Callable) -> Iterable[dict]:
    """The merge-map rows whose `column` is one of `team_ids`."""
    for batch in _batches(team_ids):
        yield from _pages(
            lambda batch=batch: (
                db.table("team_merge_map").select("deprecated_team_id,canonical_team_id").in_(column, batch)
            ),
            "deprecated_team_id",
            execute,
        )


def _merged_into(db, deprecated: Iterable[str], execute: Callable) -> dict:
    """deprecated id -> survivor, for each of `deprecated` the merge map holds."""
    rows = _merges(db, "deprecated_team_id", deprecated, execute)
    return {m["deprecated_team_id"]: m["canonical_team_id"] for m in rows}


def reused_id_holds(db, rows: Iterable[Mapping], *, today: date, execute: Callable = _once) -> dict:
    """team_id_master, as the plan spells it -> (code, reason) for each of `rows` to hold.

    Every row names a GotSport registration and GotSport's name for it. Each is judged on the team
    the write targets, the plan's own row, with every row merged into it: execute_team_merge
    flattens chains, so one hop reaches them. A row the teams read does not return live gets no
    reason, since the write's own guard skips it. The reads are batched across the rows."""
    rows = list(rows)
    if not rows:
        return {}
    provider = execute(lambda: db.table("providers").select("id").eq("code", "gotsport").execute()).data
    if not provider:
        raise LookupError("no gotsport provider row")
    provider_id = provider[0]["id"]

    planned = {team_key(r["team_id_master"]) for r in rows}
    live = {}
    for batch in _batches(planned):
        for t in _pages(
            lambda batch=batch: (
                db.table("teams")
                .select("team_id_master,team_name,club_name,is_deprecated")
                .in_("team_id_master", batch)
            ),
            "team_id_master",
            execute,
        ):
            if not t["is_deprecated"]:
                live[t["team_id_master"]] = t
    families = {team: {team} for team in live}
    for m in _merges(db, "canonical_team_id", list(families), execute):
        families[m["canonical_team_id"]].add(m["deprecated_team_id"])
    # A live team can still carry a merge entry into another planned team, so a row can sit in two
    # families, and each needs its games.
    teams_of_row = {}
    for team, family in families.items():
        for row in family:
            teams_of_row.setdefault(row, set()).add(team)

    owners = {}
    registrations = {clean_provider_id(r.get("gotsport_registration")) for r in rows}
    for batch in _batches(registrations):
        for a in _pages(
            lambda batch=batch: (
                db.table("team_alias_map")
                .select("id,team_id_master,provider_team_id")
                .eq("provider_id", provider_id)
                .in_("provider_team_id", batch)
                .eq("review_status", "approved")
            ),
            "id",
            execute,
        ):
            owners[clean_provider_id(a["provider_team_id"])] = a["team_id_master"]

    start = season_start_for(today).isoformat()
    games_of = {team: {} for team in families}
    for side in ("home", "away"):
        for batch in _batches(teams_of_row):
            for g in _pages(
                lambda side=side, batch=batch: (
                    db.table("games")
                    .select(GAME_COLUMNS)
                    .in_(f"{side}_team_master_id", batch)
                    .eq("provider_id", provider_id)
                    .gte("game_date", start)
                    .lte("game_date", today.isoformat())
                ),
                "id",
                execute,
            ):
                for team in teams_of_row[g[f"{side}_team_master_id"]]:
                    games_of[team][g["id"]] = g

    opponents = {
        g[f"{side}_team_master_id"] for games in games_of.values() for g in games.values() for side in ("home", "away")
    }
    # An opponent is whoever the merge map says it is, whether or not it is in the plan.
    opponent_survivors = _merged_into(db, opponents - {None}, execute)

    def survivor_of(team_id: str) -> str:
        return opponent_survivors.get(team_id, team_id)

    holds = {}
    for r in rows:
        team = team_key(r["team_id_master"])
        if team not in live:
            continue
        reason = hold_reason(
            r,
            live[team],
            families[team],
            owners.get(clean_provider_id(r.get("gotsport_registration"))),
            games_of[team].values(),
            survivor_of,
            today,
        )
        if reason:
            holds[r["team_id_master"]] = reason
    return holds
