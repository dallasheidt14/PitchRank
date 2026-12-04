#!/usr/bin/env python3
"""Link or create MLS NEXT teams from Kitman squads in PitchRank. Dry run unless --execute.

Reads ``squads.csv`` and ``match_report.csv``: a confident squad is linked to its one candidate,
a new squad is created (when its club has a state), and a review squad is held until a pick for it
arrives through ``--decisions`` (``provider_team_id,your_pick`` with a team id, ``new`` or
``skip``). This is the only thing that writes ``mlsnext_kitman`` aliases or creates MLS NEXT teams
from Kitman; the game import only follows the aliases written here.

``--names`` instead gives a team carrying a league squad's alias that squad's Kitman name
(``<club> U<age> <HD|AD>``, at the team's own age for a play-up club's team one board below its squad),
so a team from another provider takes it and a Kitman team keeps it current after the Aug 1 rollover;
``plan_renames`` says which teams it skips. Without ``--execute``
it lists the renames and writes nothing.

Every planning run writes ``link_plan.csv`` and the hand-back spreadsheet (``handback.csv`` plus
``handback_legend.txt``); without ``--execute`` it reads no database (a ``--names`` preview does).
An executed run also logs each alias and team it writes to ``link_log_<UTC>.jsonl``, and an
executed ``--names`` run each rename to ``names_log_<UTC>.jsonl``; ``--undo`` reverses either. The
``division`` set on an alias that was already approved is not logged.

Usage:
    python scripts/link_mlsnext_kitman_teams.py
    python scripts/link_mlsnext_kitman_teams.py --execute
    python scripts/link_mlsnext_kitman_teams.py --names [--execute]
    python scripts/link_mlsnext_kitman_teams.py --undo data/mlsnext_kitman/link_log_<UTC>.jsonl
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from postgrest.exceptions import APIError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.fix_band_cohorts import csv_safe  # noqa: E402
from scripts.scrape_mlsnext_kitman import Squad  # noqa: E402
from src.models.mlsnext_kitman_keys import (  # noqa: E402
    club_state_or_blank,
    plays_up,
    refuse_raw_keys,
    team_ages_for_squad,
)
from src.models.mlsnext_kitman_matcher import PROVIDER_CODE  # noqa: E402
from src.rankings.data_adapter import batch_fetch_rows  # noqa: E402
from src.tournaments.alias_writer import upsert_team_alias  # noqa: E402
from src.utils.team_name_utils import resolve_distinction  # noqa: E402
from src.utils.us_states import STATE_CODE_TO_NAME  # noqa: E402
from supabase import create_client  # noqa: E402

ALIAS_CONFIDENCE = {"direct_id": 1.0, "fuzzy_auto": 0.95, "manual": 1.0}
WRITTEN = ("created", "updated")
LEAGUES = {"HD": "MLS_NEXT_HD", "AD": "MLS_NEXT_AD"}
RENAME_TEAM_COLUMNS = "team_id_master, team_name, age_group, gender, is_deprecated, provider_id"
HANDBACK_COLUMNS = [
    "provider_team_id",
    "key",
    "team_name",
    "club",
    "division",
    "status",
    "pitchrank_team_id",
    "candidates",
    "your_pick",
]


@dataclass(frozen=True)
class LinkAction:
    provider_team_id: str
    key: str
    action: str
    team_id_master: str
    match_method: str
    display_name: str
    club_name: str
    age_group: str
    division: str
    state_code: str
    reason: str


def plan_links(squads: list[dict], report: list[dict], decisions: dict[str, str]) -> list[LinkAction]:
    by_id = {r["provider_team_id"]: r for r in report}
    plan = []
    for squad in squads:
        sid = squad["provider_team_id"]
        row = by_id.get(sid)
        pick = (decisions.get(sid) or "").strip()
        state = club_state_or_blank(squad["club_name"])
        base = {
            "provider_team_id": sid,
            "key": squad["key"],
            "display_name": squad["display_name"],
            "club_name": squad["club_name"],
            "age_group": squad["age_group"],
            "division": squad["division"],
            "state_code": state,
        }
        if row is None:
            step = ("hold", "", "", "not in match report")
        elif pick.lower() == "skip":
            step = ("hold", "", "", "your pick: skip")
        elif pick.lower() == "new":
            step = ("create", "", "direct_id", "your pick: new")
        elif pick:
            step = ("link", pick, "manual", "your pick")
        elif row["bucket"] == "linked":
            step = ("keep", row["candidate_ids"], "", "already linked")
        elif row["bucket"] == "confident":
            step = ("link", row["candidate_ids"], "fuzzy_auto", "confident")
        elif row["bucket"] == "new":
            step = ("create", "", "direct_id", "no match")
        else:
            step = ("hold", "", "", "needs review")
        action, team_id_master, match_method, reason = step
        if action == "create" and not state:
            action, match_method, reason = "hold", "", "club has no state in the club table"
        plan.append(
            LinkAction(**base, action=action, team_id_master=team_id_master, match_method=match_method, reason=reason)
        )
    return _hold_shared_targets(plan)


def _hold_shared_targets(plan: list[LinkAction]) -> list[LinkAction]:
    """A team is one squad, so two squads picking the same team means at least one pick is wrong."""
    squads_of_team: dict[str, set[str]] = {}
    for a in plan:
        if a.action in ("link", "keep"):
            squads_of_team.setdefault(a.team_id_master, set()).add(a.provider_team_id)
    return [
        replace(a, action="hold", team_id_master="", match_method="", reason="another squad links to the same team")
        if a.action == "link" and len(squads_of_team[a.team_id_master]) > 1
        else a
        for a in plan
    ]


def _existing_team(sb, provider_id: str, provider_team_id: str) -> str | None:
    try:
        row = (
            sb.table("teams")
            .select("team_id_master")
            .eq("provider_id", provider_id)
            .eq("provider_team_id", provider_team_id)
            .single()
            .execute()
        )
    except APIError as exc:
        if exc.code == "PGRST116":
            return None
        raise
    return row.data["team_id_master"]


def _create_team(sb, provider_id: str, action: LinkAction) -> str:
    team_id_master = str(uuid.uuid4())
    row = {
        "team_id_master": team_id_master,
        "team_name": action.display_name,
        "club_name": action.club_name,
        "age_group": action.age_group,
        "gender": "Male",
        "state_code": action.state_code,
        "provider_id": provider_id,
        "provider_team_id": action.key,
        "league": LEAGUES[action.division],
        "distinction": resolve_distinction(action.display_name, action.club_name, None),
    }
    if action.state_code in STATE_CODE_TO_NAME:
        row["state"] = STATE_CODE_TO_NAME[action.state_code]
    sb.table("teams").insert(row).execute()
    return team_id_master


def _linked_team(sb, provider_id: str, provider_team_id: str) -> str | None:
    rows = (
        sb.table("team_alias_map")
        .select("team_id_master")
        .eq("provider_id", provider_id)
        .eq("provider_team_id", provider_team_id)
        .eq("review_status", "approved")
        .limit(1)
        .execute()
        .data
    )
    return rows[0]["team_id_master"] if rows else None


def _alias_row(sb, provider_id: str, key: str) -> dict | None:
    """The alias row for this key in any review status: what an "updated" write overwrites."""
    rows = (
        sb.table("team_alias_map")
        .select("id, team_id_master, match_method, match_confidence, review_status, division")
        .eq("provider_id", provider_id)
        .eq("provider_team_id", key)
        .execute()
        .data
    )
    return rows[0] if rows else None


def _usable_target(sb, team_id_master: str, age_group: str, club_name: str) -> bool:
    """The game import rejects a link whose team is in another age or gender; refuse it here instead."""
    try:
        team = (
            sb.table("teams")
            .select("age_group, gender, is_deprecated")
            .eq("team_id_master", team_id_master)
            .single()
            .execute()
            .data
        )
    except APIError as exc:
        if exc.code == "PGRST116":
            return False
        raise
    return _fits_squad(team, team_ages_for_squad(age_group, club_name))


def _fits_squad(team: dict, ages: tuple[str, ...]) -> bool:
    return (
        (team.get("age_group") or "").lower() in ages
        and team.get("gender") == "Male"
        and team.get("is_deprecated") is not True
    )


def _set_division(sb, provider_id: str, key: str, team_id_master: str, division: str) -> bool:
    """``upsert_team_alias`` does not write ``division``; set it and read it back."""
    sb.table("team_alias_map").update({"division": division}).eq("provider_id", provider_id).eq(
        "provider_team_id", key
    ).eq("team_id_master", team_id_master).execute()
    row = _alias_row(sb, provider_id, key)
    return bool(row) and row.get("division") == division and row.get("team_id_master") == team_id_master


def apply_plan(sb, provider_id: str, plan: list[LinkAction], log_path: Path) -> tuple[dict[str, int], dict[str, str]]:
    """Returns the counts and ``{provider_team_id: team_id_master}`` for each create action this run.

    A team an interrupted earlier run already created is reused and reported here too, so the
    hand-back can name it; only the log, which undo reads, records the teams this run inserted.

    A squad that already has an approved alias is never re-pointed here: a create skips
    it, and a link to a different team is reported as needing a merge.
    """
    counts = {
        "teams_created": 0,
        "teams_reused": 0,
        "aliases_written": 0,
        "unchanged": 0,
        "conflicts": 0,
        "held": 0,
        "already_linked": 0,
        "needs_merge": 0,
        "links_rejected": 0,
        "division_unset": 0,
    }
    refuse_raw_keys(a.key for a in plan)
    created: dict[str, str] = {}
    with log_path.open("a", encoding="utf-8") as log:
        for action in plan:
            if action.action == "hold":
                counts["held"] += 1
                continue
            if action.action == "keep":
                counts["already_linked"] += 1
                continue
            linked = _linked_team(sb, provider_id, action.key)
            target = action.team_id_master
            if action.action == "link":
                if linked and linked != target:
                    counts["needs_merge"] += 1
                    print(f"Squad {action.provider_team_id} is already linked to {linked}; merge it into {target}")
                    continue
                if not _usable_target(sb, target, action.age_group, action.club_name):
                    counts["links_rejected"] += 1
                    print(f"Squad {action.provider_team_id}: {target} is missing, deprecated or another age/gender")
                    continue
            if action.action == "create":
                if linked:
                    counts["already_linked"] += 1
                    continue
                target = _existing_team(sb, provider_id, action.key)
                if target:
                    counts["teams_reused"] += 1
                else:
                    target = _create_team(sb, provider_id, action)
                    counts["teams_created"] += 1
                    log.write(json.dumps({"kind": "team", "team_id_master": target}) + "\n")
                created[action.provider_team_id] = target
            confidence = ALIAS_CONFIDENCE[action.match_method]
            prior = _alias_row(sb, provider_id, action.key)
            result = upsert_team_alias(
                sb,
                provider_uuid=provider_id,
                provider_team_id=action.key,
                team_id_master=target,
                provider_team_name=action.display_name,
                confidence=confidence,
                match_method=action.match_method,
                priority_score=confidence,
            )
            outcome = result.get("action")
            if outcome in WRITTEN:
                counts["aliases_written"] += 1
            elif outcome == "skipped_weaker_metadata":
                counts["unchanged"] += 1
            else:
                counts["conflicts"] += 1
                print(f"Alias for squad {action.provider_team_id} not written: {result}")
            entry = {"kind": "alias", "provider_team_id": action.key, "team_id_master": target, "result": outcome}
            if outcome == "updated":
                entry["prior"] = prior
            log.write(json.dumps(entry) + "\n")
            if outcome in WRITTEN or outcome == "skipped_weaker_metadata":
                if not _set_division(sb, provider_id, action.key, target, action.division):
                    counts["division_unset"] += 1
                    print(f"Alias for squad {action.provider_team_id}: division {action.division} did not read back")
    return counts, created


def plan_renames(
    provider_id: str, squads: list[dict], aliases: list[dict], teams: list[dict], holders: list[dict]
) -> list[dict]:
    """``{team_id_master, old, new}`` for each linked team not named its league squad's Kitman name at its own age.

    A team is renamed only when it carries a squad a league file lists (``source`` ``league`` in ``squads.csv``;
    a guest club's Fest-only squad is not one), fits its squad, is linked only to squads sharing one Kitman name,
    and no other live team holds or is given that name. ``teams.league`` cannot stand in for ``source``: linking
    leaves it as it was, and the league backfill fills it from the alias division, which guests' aliases carry.
    ``holders`` are live teams found holding a planned name, linked or not.
    A team from another provider is not renamed to a suffixed (``II``) squad's name, because the matcher reads
    a suffix only from a team Kitman created. A play-up team is named at its own age so the name follows its
    real age across the Aug 1 rollover.
    """
    squad_by_key = {s["key"]: s for s in squads}
    squads_of_team: dict[str, list[dict]] = {}
    for alias in aliases:
        if alias["provider_id"] == provider_id and alias["review_status"] == "approved":
            if alias["provider_team_id"] in squad_by_key:
                squads_of_team.setdefault(alias["team_id_master"], []).append(squad_by_key[alias["provider_team_id"]])
    current: dict[str, str] = {}
    planned: dict[str, str] = {}
    for team in teams:
        team_squads = squads_of_team.get(team["team_id_master"])
        if not team_squads or team.get("is_deprecated") is True:
            continue
        current[team["team_id_master"]] = team["team_name"]
        squad = team_squads[0]
        ages = team_ages_for_squad(squad["age_group"], squad["club_name"])
        if len({s["display_name"] for s in team_squads}) != 1 or not _fits_squad(team, ages):
            continue
        if not any(s.get("source") == "league" for s in team_squads):
            continue
        if squad.get("suffix") and team.get("provider_id") != provider_id:
            continue
        name = _name_at_age(squad, team["age_group"].lower())
        if team["team_name"] != name:
            planned[team["team_id_master"]] = name
    elsewhere = {h["team_name"] for h in holders if h["team_id_master"] not in current}
    while True:
        names = Counter({**current, **planned}.values())
        clashing = [tid for tid, new in planned.items() if names[new] > 1 or new in elsewhere]
        if not clashing:
            break
        for team_id_master in clashing:
            del planned[team_id_master]
    return [{"team_id_master": tid, "old": current[tid], "new": new} for tid, new in planned.items()]


def _name_at_age(squad: dict, age_group: str) -> str:
    if age_group == squad["age_group"].lower():
        return squad["display_name"]
    club_id, suffix = squad.get("club_id", ""), squad.get("suffix", "")
    at_age = Squad(squad["provider_team_id"], club_id, squad["club_name"], age_group, squad["division"], suffix)
    return at_age.display_name


def planned_renames(sb, provider_id: str, squads: list[dict]) -> list[dict]:
    """Plans twice: the first pass only finds which names to look up live holders for."""
    aliases = batch_fetch_rows(
        sb,
        "team_alias_map",
        "provider_team_id, team_id_master, review_status, provider_id",
        "provider_team_id",
        [s["key"] for s in squads],
    )
    teams = batch_fetch_rows(
        sb, "teams", RENAME_TEAM_COLUMNS, "team_id_master", sorted({a["team_id_master"] for a in aliases})
    )
    names = sorted({p["new"] for p in plan_renames(provider_id, squads, aliases, teams, [])})
    holders = [
        t
        for t in batch_fetch_rows(sb, "teams", "team_id_master, team_name, is_deprecated", "team_name", names)
        if t.get("is_deprecated") is not True
    ]
    return plan_renames(provider_id, squads, aliases, teams, holders)


def order_renames(renames: list[dict]) -> tuple[list[dict], list[dict]]:
    """``renames`` ordered so a name is vacated before it is reused, and those that trade names in a cycle.

    A cycle cannot be written one team at a time without two teams sharing a name, so it is held.
    """
    pending = list(renames)
    ordered: list[dict] = []
    while pending:
        vacating = Counter(rename["old"] for rename in pending)
        ready = [rename for rename in pending if not vacating[rename["new"]]]
        if not ready:
            break
        ordered += ready
        pending = [rename for rename in pending if vacating[rename["new"]]]
    return ordered, pending


def rename_linked_teams(sb, provider_id: str, squads: list[dict], log_path: Path) -> dict[str, int]:
    """Writes ``planned_renames``, each guarded on the name it replaces and on the team still being live.

    Renames run in ``order_renames`` order, and one whose new name a team still holds after its own
    rename did not move is skipped, so a failure partway down a chain never leaves two teams sharing a name.

    A team renamed or merged since it was read is skipped; a write that matched nothing on a team
    still holding its old name did not take, and is counted as failed. A write whose answer was lost
    is settled by reading the team back. Each rename is logged before its write, so ``--undo`` can
    restore one that committed however the run ends; undo touches only a team still holding the new name.
    """
    counts = {"teams_renamed": 0, "renames_skipped": 0, "renames_failed": 0}
    ordered, cycles = order_renames(planned_renames(sb, provider_id, squads))
    counts["renames_skipped"] += len(cycles)
    held: set[str] = set()
    with log_path.open("a", encoding="utf-8") as log:
        for rename in ordered:
            if rename["new"] in held:
                counts["renames_skipped"] += 1
                held.add(rename["old"])
                continue
            held.add(rename["old"])
            log.write(json.dumps({"kind": "rename", **rename}) + "\n")
            log.flush()
            answered = True
            try:
                moved = (
                    sb.table("teams")
                    .update({"team_name": rename["new"]})
                    .eq("team_id_master", rename["team_id_master"])
                    .eq("team_name", rename["old"])
                    .not_.is_("is_deprecated", "true")
                    .execute()
                    .data
                )
            except (APIError, httpx.HTTPError):
                moved, answered = None, False
            if not moved:
                now = (
                    sb.table("teams")
                    .select("team_name, is_deprecated")
                    .eq("team_id_master", rename["team_id_master"])
                    .execute()
                    .data
                )
                live = bool(now) and now[0]["is_deprecated"] is not True
                if live and now[0]["team_name"] == rename["old"]:
                    counts["renames_failed"] += 1
                    print(f"Rename of {rename['team_id_master']} did not take: {rename['old']!r} -> {rename['new']!r}")
                    continue
                if answered or not (now and now[0]["team_name"] == rename["new"]):
                    counts["renames_skipped"] += 1
                    continue
            held.discard(rename["old"])
            counts["teams_renamed"] += 1
    return counts


def _game_count(sb, team_id_master: str) -> int:
    total = 0
    for column in ("home_team_master_id", "away_team_master_id"):
        result = sb.table("games").select("id", count="exact").eq(column, team_id_master).limit(1).execute()
        total += result.count or 0
    return total


def undo(sb, provider_id: str, log_path: Path) -> dict[str, int]:
    """Removes the aliases a run created, restores the ones it updated and the names it changed, then
    removes the teams it created that no game references. An alias moved or a team renamed since the
    run is left as it now stands."""
    entries = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    counts = {"aliases_removed": 0, "aliases_restored": 0, "names_restored": 0, "teams_removed": 0, "teams_refused": 0}
    for entry in reversed(entries):
        if entry["kind"] == "rename":
            restored = (
                sb.table("teams")
                .update({"team_name": entry["old"]})
                .eq("team_id_master", entry["team_id_master"])
                .eq("team_name", entry["new"])
                .execute()
            )
            counts["names_restored"] += len(restored.data or [])
    for entry in entries:
        if entry["kind"] == "alias" and entry["result"] == "updated" and entry.get("prior"):
            prior = entry["prior"]
            restored = (
                sb.table("team_alias_map")
                .update({k: v for k, v in prior.items() if k != "id"})
                .eq("id", prior["id"])
                .eq("team_id_master", entry["team_id_master"])
                .execute()
            )
            counts["aliases_restored"] += len(restored.data or [])
        if entry["kind"] == "alias" and entry["result"] == "created":
            removed = (
                sb.table("team_alias_map")
                .delete()
                .eq("provider_id", provider_id)
                .eq("provider_team_id", entry["provider_team_id"])
                .eq("team_id_master", entry["team_id_master"])
                .execute()
            )
            counts["aliases_removed"] += len(removed.data or [])
    for entry in entries:
        if entry["kind"] != "team":
            continue
        if _game_count(sb, entry["team_id_master"]):
            counts["teams_refused"] += 1
            print(f"Kept team {entry['team_id_master']}: games already reference it")
            continue
        sb.table("teams").delete().eq("team_id_master", entry["team_id_master"]).execute()
        counts["teams_removed"] += 1
    return counts


def _candidates(row: dict) -> str:
    ids = [i for i in row.get("candidate_ids", "").split("|") if i]
    names = row.get("candidate_names", "").split("|")
    providers = row.get("candidate_providers", "").split("|")
    return " | ".join(
        f"{name} ({cid}{', ' + provider if provider else ''})" for name, cid, provider in zip(names, ids, providers)
    )


def write_handback(
    path: Path, plan: list[LinkAction], report: list[dict], created: dict[str, str], dry_run: bool = False
) -> None:
    by_id = {r["provider_team_id"]: r for r in report}
    rows = []
    for action in plan:
        if action.action not in ("create", "hold"):
            continue
        if action.action == "create":
            status = "would create" if dry_run else "created"
        elif action.reason.startswith("club has no state"):
            status = "needs state"
        else:
            status = "needs review: plays a year up" if plays_up(action.club_name) else "needs review"
        rows.append(
            {
                "provider_team_id": action.provider_team_id,
                "key": action.key,
                "team_name": csv_safe(action.display_name),
                "club": csv_safe(action.club_name),
                "division": action.division,
                "status": status,
                "pitchrank_team_id": created.get(action.provider_team_id, ""),
                "candidates": csv_safe(_candidates(by_id.get(action.provider_team_id, {}))),
                "your_pick": "",
            }
        )
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=HANDBACK_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    examples = {}
    for row in rows:
        examples.setdefault(row["status"], row)
    lines = [
        "How to fill in handback.csv",
        "",
        "One row per MLS NEXT squad that was created (or would be), needs a decision, or needs its club's state.",
        "Fill in only the your_pick column, then send the file back. Leave it empty to decide later.",
        "",
        "Created rows (status 'created' or 'would create'):",
        "  These are new PitchRank teams. If one already exists in PitchRank under another name or provider",
        "  (the candidates column shows teams of the same club at that age), put that team's id in your_pick",
        "  and the two will be merged by hand. (A team-id pick on a 'would create' row links it instead.)",
        "",
        "Needs review rows (status 'needs review'): their games stay out until you pick.",
        "  - a PitchRank team id (from the candidates column or your own search): this squad IS that team",
        "  - new: create it as its own new team",
        "  - skip: keep it out on runs given this sheet (the weekly run reads no sheet)",
        "  'needs review: plays a year up' marks a club in config/mlsnext_kitman_play_up_clubs.json. Its players are",
        "  usually a year younger than the squad's name says, so its team is usually the club's team one board",
        "  younger, not the one with the squad's name; new would file it at the squad's age.",
        "",
        "Needs state rows (status 'needs state'): the club is missing from config/mlsnext_kitman_club_states.json,",
        "  so the squad is held and no pick is needed here. Run scripts/prepare_mlsnext_kitman_club_states.py",
        "  to list the missing clubs in club_states_todo.csv, fill in your_state there, and run it again",
        "  with --answers <that file> --write.",
        "",
        "Example rows from this run:",
    ]
    for status, row in examples.items():
        lines.append(f"  [{status}] {row['team_name']} ({row['club']}) candidates: {row['candidates'] or 'none'}")
    path.with_name("handback_legend.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _new_client():
    load_dotenv()
    url = os.environ.get("SUPABASE_URL") or os.environ.get("NEXT_PUBLIC_SUPABASE_URL")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_KEY")
    if not url or not key:
        raise SystemExit("ERROR: missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY")
    return create_client(url, key)


# One HTTP/2 connection to Supabase is closed by the server after about 20,000 requests, and a
# squad costs roughly ten, so a full plan outruns it. A fresh client per chunk stays far below that.
CHUNK_SIZE = 200


def apply_plan_in_chunks(plan: list[LinkAction], log_path: Path) -> tuple[dict[str, int], dict[str, str]]:
    totals: dict[str, int] = {}
    created: dict[str, str] = {}
    for start in range(0, len(plan), CHUNK_SIZE):
        sb = _new_client()
        counts, made = apply_plan(sb, _provider_id(sb), plan[start : start + CHUNK_SIZE], log_path)
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
        created.update(made)
    return totals, created


def _provider_id(sb) -> str:
    try:
        return sb.table("providers").select("id").eq("code", PROVIDER_CODE).single().execute().data["id"]
    except APIError as exc:
        raise SystemExit(f"ERROR: provider {PROVIDER_CODE!r} is missing; apply migration 20261015120000 first") from exc


def apply_names(squads: list[dict], in_dir: Path, execute: bool) -> int:
    sb = _new_client()
    provider_id = _provider_id(sb)
    if not execute:
        renames, cycles = order_renames(planned_renames(sb, provider_id, squads))
        for rename in renames:
            print(f"{rename['team_id_master']}: {rename['old']!r} -> {rename['new']!r}")
        if cycles:
            print(f"{len(cycles)} renames held: those teams would trade names with each other")
        print(f"DRY RUN — nothing written; {len(renames)} renames planned. Re-run with --names --execute to apply.")
        return 0
    log_path = in_dir / f"names_log_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.jsonl"
    counts = rename_linked_teams(sb, provider_id, squads, log_path)
    print(" ".join(f"{k}={v}" for k, v in counts.items()))
    print(f"Undo with: --undo {log_path}")
    return 1 if counts["renames_failed"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--in-dir", type=Path, default=Path("data/mlsnext_kitman"))
    parser.add_argument("--decisions", type=Path, help="CSV with provider_team_id,your_pick")
    parser.add_argument("--execute", action="store_true", help="write links and new teams, or with --names the names")
    parser.add_argument("--names", action="store_true", help="give teams linked to league squads their Kitman names")
    parser.add_argument("--undo", type=Path, help="reverse the writes logged in this file")
    args = parser.parse_args(argv)

    if args.undo:
        sb = _new_client()
        counts = undo(sb, _provider_id(sb), args.undo)
        print(" ".join(f"{k}={v}" for k, v in counts.items()))
        return 0

    squads = _read_csv(args.in_dir / "squads.csv")
    if args.names:
        return apply_names(squads, args.in_dir, args.execute)

    report = _read_csv(args.in_dir / "match_report.csv")
    if {r["provider_team_id"] for r in report} != {s["provider_team_id"] for s in squads}:
        raise SystemExit("ERROR: squads.csv and match_report.csv list different squads; re-run the match report")
    decisions = {}
    if args.decisions:
        decisions = {r["provider_team_id"]: r.get("your_pick", "") for r in _read_csv(args.decisions)}
    plan = plan_links(squads, report, decisions)
    with (args.in_dir / "link_plan.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(LinkAction.__dataclass_fields__))
        writer.writeheader()
        writer.writerows(asdict(a) for a in plan)

    created: dict[str, str] = {}
    if args.execute:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        log_path = args.in_dir / f"link_log_{stamp}.jsonl"
        counts, created = apply_plan_in_chunks(plan, log_path)
        print(" ".join(f"{k}={v}" for k, v in counts.items()))
        print(f"Undo with: --undo {log_path}")
    else:
        actions = [a.action for a in plan]
        print(
            f"link={actions.count('link')} create={actions.count('create')} "
            f"keep={actions.count('keep')} hold={actions.count('hold')}"
        )
        print("DRY RUN — nothing written")
    write_handback(args.in_dir / "handback.csv", plan, report, created, dry_run=not args.execute)
    return 0


if __name__ == "__main__":
    sys.exit(main())
