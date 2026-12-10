#!/usr/bin/env python3
"""Measure the automatic links that put a second id of one provider on a team, and replay the
second-squad guard over them.

Read-only: reads the database, writes one CSV under --out-dir and never writes to the database.
It makes no provider calls.

A link is counted when it is an approved `fuzzy_auto` alias created on or after --since, on a
live team whose own registration is the same provider under a different id, and the id did not
arrive as the own id of a row merged into that team.

What the list cannot show. scripts/maintain_gotsport_direct_id_aliases.py rewrites approved
GotSport aliases to `direct_id` whenever it runs, which removes them from this list, so two runs
are comparable only when that job has not run between them. And the writer is known only as far
as the confidence shows: the unknown-opponent job's write step and the dashboard's Approve & Link
button both store 1.0, and the match step's own --execute stores its score, 1.0 for a perfect one.

The replay calls the guard's own functions with each link's date as the decision day. That bounds
the game date, not when a game was filed: the replay reads today's filing, so games of an id
linked to the team after this link count against it, where the live guard would not have seen
them. `blocked_at_link_time` separates the two: `yes` when a blocking id was already on the team,
`no` when every one arrived later, `unknown` when nothing dates its arrival. It dates when an id
reached the team, not when its games were filed, so a game imported after the link still counts.

Two measures of whether the two ids were two squads, never pooled. `reference_clash_days` is the
scan in .claude/skills/splitting-fused-provider-ids/references/finding-at-scale.md: within the
link's season, the most days any one other id and the linked id played different opponents at
different events with different scores; two or more is a clash. `looser_clash_days` counts the
days since the start of the season before, on which the linked id and any other id played
different opponents.

Usage:
    python scripts/audit_second_squad_links.py --since 2026-08-01
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import NamedTuple, Optional

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / ".env.local", override=True)

from scripts.find_cross_provider_duplicates import batched, fetch_games, get_client, page, resolver  # noqa: E402
from scripts.fix_band_cohorts import csv_safe  # noqa: E402
from src.utils.provider_ids import clean_provider_id  # noqa: E402
from src.utils.second_squad_guard import ids_played_this_season, resolve_target, season_start_for  # noqa: E402

ALIAS_COLS = "id,team_id_master,provider_team_id,match_confidence,created_at"
TEAM_COLS = "team_id_master,team_name,provider_id,provider_team_id,is_deprecated"
GAME_COLS = (
    "id,provider_id,game_date,home_team_master_id,away_team_master_id,home_provider_id,away_provider_id,"
    "home_score,away_score,is_excluded,event_name,competition"
)

JOB_OR_DASHBOARD = "daily job, dashboard approval or match --execute"
OTHER_WRITER = "importer, event intake or match --execute"
TRUTHS = ("reference_clash", "looser_clash_only", "no_clash")
REFERENCE_CLASH_DAYS = 2

RECORD_FIELDS = (
    "alias_id",
    "created_at",
    "writer",
    "match_confidence",
    "team_id_master",
    "team_name",
    "own_provider_team_id",
    "linked_provider_team_id",
    "blocked",
    "blocking_ids",
    "blocked_at_link_time",
    "reference_clash_days",
    "looser_clash_days",
    "truth",
)


class Side(NamedTuple):
    opponent: Optional[str]
    event: Optional[str]
    own_score: int
    opponent_score: int


def _instant(value) -> Optional[datetime]:
    """A stored timestamp as an aware instant; the importer writes naive ones, read here as UTC."""
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def writer_label(confidence) -> str:
    if confidence is None:
        return "unknown"
    return JOB_OR_DASHBOARD if float(confidence) == 1.0 else OTHER_WRITER


def truth_label(reference_days: int, looser_days: int) -> str:
    if reference_days >= REFERENCE_CLASH_DAYS:
        return "reference_clash"
    return "looser_clash_only" if looser_days else "no_clash"


def sides_played(game_rows, provider_id, canonical, tracked):
    """row -> provider team id -> game date -> the scored, non-excluded sides it played."""
    played = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for g in game_rows:
        if g["provider_id"] != provider_id or g["is_excluded"]:
            continue
        if g["home_score"] is None or g["away_score"] is None:
            continue
        for side, other in (("home", "away"), ("away", "home")):
            team, opponent = g[f"{side}_team_master_id"], g[f"{other}_team_master_id"]
            played_as = clean_provider_id(g[f"{side}_provider_id"])
            if not team or not played_as or canonical(team) not in tracked:
                continue
            played[canonical(team)][played_as][g["game_date"]].append(
                Side(
                    canonical(opponent) if opponent else None,
                    g["event_name"] or g["competition"],
                    g[f"{side}_score"],
                    g[f"{other}_score"],
                )
            )
    return played


def clash_days(mine, theirs, first: date, last: date, *, reference: bool) -> set:
    """The days two ids on one row played different opponents; `reference` also asks for
    different events and different scores, as the fused-row scan does."""
    days = set()
    for day in mine.keys() & theirs.keys():
        if not first.isoformat() <= day <= last.isoformat():
            continue
        for a in mine[day]:
            for b in theirs[day]:
                apart = a.opponent != b.opponent
                if reference:
                    apart = (
                        apart
                        and a.event != b.event
                        and (a.own_score, a.opponent_score) != (b.own_score, b.opponent_score)
                    )
                if apart:
                    days.add(day)
    return days


def present_at_link(other_id, linked_at, own_id, merged_in_at, alias_created_at) -> str:
    """Whether a blocking id was already on the team when the link was made."""
    if other_id == own_id:
        return "yes"
    arrived = merged_in_at[other_id] if other_id in merged_in_at else alias_created_at.get(other_id)
    if arrived is None:
        return "unknown"
    return "yes" if arrived < linked_at else "no"


def unfiled_sides_with_alias(sb, provider_id, today: date) -> int:
    """Scored game sides this season with no team whose id an approved alias already links: the
    games the guard cannot see, since it reads only games filed under the team."""
    unfiled = []
    for side in ("home", "away"):
        rows = page(
            lambda s=side: (
                sb.table("games")
                .select(f"id,{s}_provider_id")
                .eq("provider_id", provider_id)
                .is_(f"{s}_team_master_id", "null")
                .gte("game_date", season_start_for(today).isoformat())
                .lte("game_date", today.isoformat())
                .not_.is_("home_score", "null")
                .not_.is_("away_score", "null")
                .eq("is_excluded", False)
            ),
            "id",
        )
        unfiled += [pid for pid in (clean_provider_id(r[f"{side}_provider_id"]) for r in rows) if pid]
    linked = set()
    for batch in batched(sorted(set(unfiled))):
        linked |= {
            r["provider_team_id"]
            for r in page(
                lambda b=batch: (
                    sb.table("team_alias_map")
                    .select("id,provider_team_id")
                    .eq("provider_id", provider_id)
                    .eq("review_status", "approved")
                    .in_("provider_team_id", b)
                ),
                "id",
            )
        }
    return sum(pid in linked for pid in unfiled)


def same_day_links(recent, canonical) -> tuple[int, int]:
    """Team-days on which two or more job-marked links landed on one team, and the links on them."""
    landed = defaultdict(set)
    for a in recent:
        if writer_label(a["match_confidence"]) == JOB_OR_DASHBOARD:
            landed[(canonical(a["team_id_master"]), _instant(a["created_at"]).date())].add(a["provider_team_id"])
    crowded = [ids for ids in landed.values() if len(ids) > 1]
    return len(crowded), sum(len(ids) for ids in crowded)


def scan(sb, provider_code: str, since: date, today: date):
    providers = {p["code"]: p["id"] for p in sb.table("providers").select("id,code").execute().data}
    if provider_code not in providers:
        raise SystemExit(f"Unknown provider code: {provider_code}")
    provider_id = providers[provider_code]

    recent = page(
        lambda: (
            sb.table("team_alias_map")
            .select(ALIAS_COLS)
            .eq("provider_id", provider_id)
            .eq("review_status", "approved")
            .eq("match_method", "fuzzy_auto")
            .gte("created_at", since.isoformat())
        ),
        "id",
    )
    merge_rows = page(
        lambda: sb.table("team_merge_map").select("id,deprecated_team_id,canonical_team_id,merged_at"), "id"
    )
    canonical = resolver({m["deprecated_team_id"]: m["canonical_team_id"] for m in merge_rows})
    absorbed = defaultdict(dict)
    for m in merge_rows:
        absorbed[canonical(m["deprecated_team_id"])][m["deprecated_team_id"]] = _instant(m["merged_at"])

    def fetch_teams(team_ids):
        rows = {}
        for batch in batched(sorted(team_ids)):
            found = page(lambda b=batch: sb.table("teams").select(TEAM_COLS).in_("team_id_master", b), "team_id_master")
            rows.update((t["team_id_master"], t) for t in found)
        return rows

    teams = fetch_teams({a["team_id_master"] for a in recent})

    def own_id(team):
        return clean_provider_id(team["provider_team_id"]) if team["provider_id"] == provider_id else ""

    second_ids = [
        a
        for a in recent
        if (team := teams.get(a["team_id_master"]))
        and not team["is_deprecated"]
        and own_id(team)
        and clean_provider_id(a["provider_team_id"]) not in ("", own_id(team))
    ]
    linked_teams = {a["team_id_master"] for a in second_ids}
    # Keyed on the survivor: a live row can itself carry a merge entry, as resolve_target allows.
    merged_rows = fetch_teams({old for team_id in linked_teams for old in absorbed[canonical(team_id)]})
    merged_in_at = {
        team_id: {
            own_id(merged_rows[old]): merged_at
            for old, merged_at in absorbed[canonical(team_id)].items()
            if old in merged_rows and own_id(merged_rows[old])
        }
        for team_id in linked_teams
    }
    links = [a for a in second_ids if clean_provider_id(a["provider_team_id"]) not in merged_in_at[a["team_id_master"]]]
    linked_teams = {a["team_id_master"] for a in links}

    alias_created_at = defaultdict(dict)
    for batch in batched(sorted(linked_teams)):
        for a in page(
            lambda b=batch: (
                sb.table("team_alias_map")
                .select("id,team_id_master,provider_team_id,created_at")
                .eq("provider_id", provider_id)
                .in_("team_id_master", b)
            ),
            "id",
        ):
            created, known = _instant(a["created_at"]), alias_created_at[a["team_id_master"]]
            pid = clean_provider_id(a["provider_team_id"])
            if created and (pid not in known or created < known[pid]):
                known[pid] = created

    survivors = {canonical(team_id) for team_id in linked_teams}
    cluster = linked_teams | survivors | {old for team_id in survivors for old in absorbed[team_id]}
    played = sides_played(fetch_games(sb, sorted(cluster), columns=GAME_COLS), provider_id, canonical, survivors)

    families = {}
    records = []
    for a in links:
        team_id, team = a["team_id_master"], teams[a["team_id_master"]]
        linked_id, linked_at = clean_provider_id(a["provider_team_id"]), _instant(a["created_at"])
        link_day = linked_at.date()
        if team_id not in families:
            families[team_id] = resolve_target(sb, team_id)[1]
        season_start = season_start_for(link_day)
        blocking = sorted(
            set(ids_played_this_season(sb, families[team_id], provider_id, season_start, link_day)) - {linked_id}
        )
        presence = {
            present_at_link(other, linked_at, own_id(team), merged_in_at[team_id], alias_created_at[team_id])
            for other in blocking
        }

        season_last = min(today, date(season_start.year + 1, 7, 31))
        mine = played[canonical(team_id)][linked_id]
        others = [sides for other, sides in played[canonical(team_id)].items() if other != linked_id]
        reference_days = max(
            (len(clash_days(mine, theirs, season_start, season_last, reference=True)) for theirs in others), default=0
        )
        looser_from = date(season_start.year - 1, 8, 1)
        looser_days = len(
            set().union(*(clash_days(mine, theirs, looser_from, today, reference=False) for theirs in others))
        )

        records.append(
            {
                "alias_id": a["id"],
                "created_at": a["created_at"],
                "writer": writer_label(a["match_confidence"]),
                "match_confidence": a["match_confidence"],
                "team_id_master": team_id,
                "team_name": team["team_name"],
                "own_provider_team_id": own_id(team),
                "linked_provider_team_id": linked_id,
                "blocked": "yes" if blocking else "no",
                "blocking_ids": ";".join(blocking),
                "blocked_at_link_time": next((v for v in ("yes", "unknown", "no") if v in presence), ""),
                "reference_clash_days": reference_days,
                "looser_clash_days": looser_days,
                "truth": truth_label(reference_days, looser_days),
            }
        )

    team_days, crowded_links = same_day_links(recent, canonical)
    extras = {
        "unfiled_sides_with_alias": unfiled_sides_with_alias(sb, provider_id, today),
        "same_day_team_days": team_days,
        "same_day_links": crowded_links,
    }
    return records, extras


def print_table(records, blocked) -> None:
    counts = Counter((r["writer"], blocked(r), r["truth"]) for r in records)
    print(f"  {'writer':<44}{'blocked':<9}" + "".join(f"{t:>19}" for t in TRUTHS))
    for writer in sorted({r["writer"] for r in records}):
        for is_blocked in (True, False):
            cells = "".join(f"{counts[(writer, is_blocked, t)]:>19,}" for t in TRUTHS)
            print(f"  {writer:<44}{'yes' if is_blocked else 'no':<9}{cells}")
    for truth in TRUTHS[:2]:
        of = [r for r in records if r["truth"] == truth]
        print(f"  {truth} links blocked: {sum(blocked(r) for r in of):,} of {len(of):,}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 8, 1), help="count links created from here")
    ap.add_argument("--provider", default="gotsport", help="provider code")
    ap.add_argument("--out-dir", default="data/exports", help="where to write the CSV")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    today = date.today()
    records, extras = scan(get_client(), args.provider, args.since, today)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"second_squad_links_{args.provider}_since_{args.since.isoformat()}_{stamp}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(RECORD_FIELDS))
        writer.writeheader()
        for record in records:
            writer.writerow({**record, "team_name": csv_safe(record["team_name"])})

    present = Counter(r["blocked_at_link_time"] for r in records)
    print(f"=== Second-squad links: {args.provider}, created since {args.since.isoformat()} ===")
    print("Counted: approved fuzzy_auto aliases on a live team whose own id is the same provider's.")
    print("Not counted: any alias scripts/maintain_gotsport_direct_id_aliases.py has since rewritten to")
    print("direct_id, so compare two runs only when that job has not run between them.")
    print("Replay: the guard's own functions, each link's date as the decision day. That bounds the game")
    print("date, not when a game was filed: games of an id linked to the team after this link count against it.")
    print("blocked_at_link_time dates when a blocking id reached the team, not when its games were filed.")
    print()
    print(f"All {len(records):,} links, blocked as today's filing reads:")
    print_table(records, lambda r: r["blocked"] == "yes")
    print()
    print(
        f"{present['yes']:,} links with blocked_at_link_time = yes, counted as the only blocked ones "
        f"({present['unknown']:,} unknown and {present['no']:,} no counted as not blocked):"
    )
    print_table(records, lambda r: r["blocked_at_link_time"] == "yes")
    print()
    print(f"Unfiled scored sides this season whose id an approved alias links: {extras['unfiled_sides_with_alias']:,}")
    print(
        f"Team-days with two or more job-marked links on one team: {extras['same_day_team_days']:,} "
        f"({extras['same_day_links']:,} links)"
    )
    print(f"\nwrote {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
