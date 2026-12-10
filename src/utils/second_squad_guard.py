"""Whether a team is already playing this season under another id of the same provider.

Linking a second id of one provider to a team still playing under its first puts two squads'
games on one row. The check reads the scored games filed under the team and under every row
merged into it.

Imports only the standard library and modules that do the same: the unknown-opponent job
installs three packages, and an import reaching numpy would stop its match step.

A failed read raises. Answering "nothing played" for a read that did not run would let the
link through.
"""

from __future__ import annotations

from datetime import date
from typing import Callable, Iterable, Iterator, Optional

from src.utils.provider_ids import clean_provider_id
from src.utils.team_utils import _soccer_season_year

IN_BATCH = 100  # URI length caps .in_() lists
PAGE_SIZE = 1000


def _once(run):
    return run()


def _pages(build, order_column: str, execute: Callable) -> Iterator[dict]:
    """Rows of a query until a page comes back empty.

    Advances by what came back: the server's row cap differs by deployment, so a short page
    is not the last one.
    """
    offset = 0
    while True:
        page = execute(lambda start=offset: build().order(order_column).range(start, start + PAGE_SIZE - 1).execute())
        rows = page.data or []
        if not rows:
            return
        yield from rows
        offset += len(rows)


def resolve_target(db, team_id_master: str, execute: Callable = _once) -> tuple[str, set[str]]:
    """The surviving row for a team, and every row its games can be filed under.

    A merge leaves `games` naming the merged-away row, and a live row can itself carry a merge
    entry. One hop reaches the survivor: execute_team_merge flattens chains.
    """
    merged = execute(
        lambda: (
            db.table("team_merge_map").select("canonical_team_id").eq("deprecated_team_id", team_id_master).execute()
        )
    )
    canonical = merged.data[0]["canonical_team_id"] if merged.data else team_id_master
    absorbed = _pages(
        lambda: db.table("team_merge_map").select("deprecated_team_id").eq("canonical_team_id", canonical),
        "deprecated_team_id",
        execute,
    )
    return canonical, {canonical, *(row["deprecated_team_id"] for row in absorbed)}


def ids_played_this_season(
    db,
    family: Iterable[str],
    provider_id: str,
    season_start: date,
    as_of: date,
    execute: Callable = _once,
) -> Iterator[str]:
    """The provider's id on each scored game a row of `family` played from `season_start`
    through `as_of`, one per game side, placeholders left out.

    `as_of` bounds the read above: a scored game dated after it has not been played.
    """
    team_ids = sorted(family)
    for side in ("home", "away"):
        for start in range(0, len(team_ids), IN_BATCH):
            games = _pages(
                lambda side=side, batch=team_ids[start : start + IN_BATCH]: (
                    db.table("games")
                    .select(f"id,{side}_provider_id")
                    .in_(f"{side}_team_master_id", batch)
                    .eq("provider_id", provider_id)
                    .gte("game_date", season_start.isoformat())
                    .lte("game_date", as_of.isoformat())
                    .not_.is_("home_score", "null")
                    .not_.is_("away_score", "null")
                    .eq("is_excluded", False)
                ),
                "id",
                execute,
            )
            for row in games:
                played_as = clean_provider_id(row[f"{side}_provider_id"])
                if played_as:
                    yield played_as


def other_id_played_this_season(
    db,
    family: Iterable[str],
    provider_id: str,
    incoming_provider_team_id: str,
    season_start: date,
    as_of: date,
    execute: Callable = _once,
) -> Optional[str]:
    incoming = clean_provider_id(incoming_provider_team_id)
    played = ids_played_this_season(db, family, provider_id, season_start, as_of, execute)
    return next((played_as for played_as in played if played_as != incoming), None)


def season_start_for(day: date) -> date:
    return date(_soccer_season_year(day), 8, 1)


def second_squad_block(
    db,
    team_id_master: str,
    provider_id: str,
    incoming_provider_team_id: str,
    day: date,
    execute: Callable = _once,
) -> Optional[str]:
    """The id that makes linking `incoming_provider_team_id` to the team a second squad, or None.

    Blocks when another id of the provider played a scored game for the team between the start
    of `day`'s season and `day`.
    """
    _, family = resolve_target(db, team_id_master, execute)
    return other_id_played_this_season(
        db, family, provider_id, incoming_provider_team_id, season_start_for(day), day, execute
    )
