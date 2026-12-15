#!/usr/bin/env python3
"""Measure the handed-over-id rule in src/utils/reused_provider_ids.py on real teams.

Read-only: reads the database, GotSport's team_details and TGS's public schedules, writes CSVs under
--out-dir and never writes to the database.

What it reports:
  hand fixes   every id the splitting skill moved by hand on 2026-12-09/10, rebuilt as it stood before
               the fix from the fixes' own logs (old alias owners, old game sides, merges, hides, names
               and ages), and whether the rule proposes the same fix. A case whose logs are incomplete
               is listed as unrebuildable with the missing piece.
  triage       agreement with the 2026-11-23 reconcile triage: reused_id should raise a case and
               relabel should not. Those labels were never reviewed, so this is agreement, not accuracy.
  live cases   raised, settled, unsettled and unevaluated cases by provider and by source, from the
               triage rows still as triaged, the newest GotSport reconcile-log row per team,
               same-provider clash pairs this season, teams an age lane relabelled younger since Aug 1,
               and TGS ids in the flights of events imported in the last four weeks
  age lanes    how many rows of the latest plan of each age lane the age applier would not write, by the
               first reason that applies (a hold, or an update that would reach no row), decided as the
               applier decides it from this run's reads
  crossings    teams on a public board crossing the ranking threshold (MIN_GAMES_PROVISIONAL) in either
               direction if every settled live case were applied, under the ranking loader's own filters

What it cannot see:
  - GotSport reads stop at --gotsport-limit, spent in source order from the hand fixes on, with ranked
    teams first within the reconcile-log and relabelled sources; every case left unread is counted as
    unread, so the counts cover only the read candidates.
  - --offline reads the saved GotSport answers in fused_rows_2026-12-09/gotsport_details.json instead
    and marks every TGS case unevaluated, since no saved TGS answer holds a gender.
  - The hand fixes' logs do not record teams.provider_team_id rewrites or whether a split target
    existed before the fix; teams.created_at stands in for the second.

Usage:
    python scripts/audit_reused_provider_ids.py --offline --input-root C:/PitchRank/data/exports
    python scripts/audit_reused_provider_ids.py --gotsport-limit 600
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / ".env.local", override=True)

from config.settings import AGE_GROUPS  # noqa: E402
from scripts.find_cross_provider_duplicates import batched, get_client, resolver  # noqa: E402
from scripts.find_cross_provider_duplicates import page as _page  # noqa: E402
from scripts.find_squad_key_duplicates import stated_leagues  # noqa: E402
from scripts.fix_band_cohorts import (  # noqa: E402
    EVIDENCE_GOTSPORT,
    csv_safe,
    csv_unsafe,
    latest_rows,
    load_owner_decisions,
    miss_result,
    name_contradiction,
    provenance_hold,
    read_csv,
    read_our_csv,
    write_matches,
)
from scripts.reconcile_tgs_scores import LiveFetchError, event_id_of  # noqa: E402
from src.utils import reused_provider_ids as rule  # noqa: E402
from src.utils.club_normalizer import are_same_club, normalize_to_club  # noqa: E402
from src.utils.placeholder_clubs import is_placeholder_club  # noqa: E402
from src.utils.provider_ids import clean_provider_id  # noqa: E402
from src.utils.reused_id_hold import CHANGED_LINK, DORMANT_OTHER_SQUAD, RAISED_CASE, hold_reason, team_key  # noqa: E402
from src.utils.second_squad_guard import season_start_for  # noqa: E402
from src.utils.team_name_utils import normalize_club_for_comparison  # noqa: E402
from src.utils.team_utils import calculate_age_group_from_band  # noqa: E402

PROVIDERS = ("gotsport", "tgs")
TEAM_COLS = (
    "team_id_master,team_name,team_name_original,club_name,age_group,gender,state_code,provider_id,"
    "provider_team_id,is_deprecated,created_at"
)
GAME_COLS = (
    "id,game_uid,provider_id,game_date,home_team_master_id,away_team_master_id,home_provider_id,"
    "away_provider_id,home_score,away_score,is_excluded,event_name,competition,source_url"
)
WINDOW_COLS = "id,game_date,home_team_master_id,away_team_master_id,home_score,away_score"
ALIAS_COLS = "id,team_id_master,provider_id,provider_team_id,review_status"
MERGE_COLS = "id,deprecated_team_id,canonical_team_id,merged_at,merged_by"
AUDIT_COLS = "id,deprecated_team_id,canonical_team_id,action,performed_by,performed_at,reverted_at"
CHANGE_COLS = "id,team_id_master,stage,actor,log_file,applied_at"

HAND_FIX_FOLDERS = (
    "atlfire_girls_split_20261209",
    "fused_rows_2026-12-09",
    "owner_review_2026-12-10",
    "tgs_band_shift_20261209",
    "two_squad_scan_20261209",
)
HAND_FIX_STAMPS = ("20261209", "20261210")
SAVED_GOTSPORT = Path("fused_rows_2026-12-09") / "gotsport_details.json"
TRIAGE_GLOB = "reconcile_triage_20261123_*.csv"
LANE_PLANS = {
    "bulk lane": "fix_band_cohorts_plan_*.csv",
    "Tuesday recheck": "weekly_age_recheck_plan_*.csv",
    "triage relabel": "reconcile_triage_relabel_age_plan_*.csv",
    "triage reused ID": "reconcile_triage_reused_id_age_plan_*.csv",
}
LANE_OUTCOMES = (
    "owner decision",
    "missing provenance",
    "failed read",
    "changed link",
    "dormant id, other squad's name",
    "raised case",
    "name contradicts",
    "team gone",
    "already applied",
    "moved since the plan",
)
LANE_CODES = {
    CHANGED_LINK: "changed link",
    DORMANT_OTHER_SQUAD: "dormant id, other squad's name",
    RAISED_CASE: "raised case",
}
MISS_BUCKETS = {
    "skipped_missing": "team gone",
    "skipped_deprecated": "team gone",
    "already_applied": "already applied",
    "skipped_moved": "moved since the plan",
}
TGS_EVENT_DAYS = 28
# The split tool creates a team and then stamps its log, so a team created this soon before a fix
# was made by that fix.
CREATED_BY_FIX = timedelta(minutes=10)
TGS_WORKERS = 8
UNREAD = "unread: past --gotsport-limit or no saved answer"
FREED_ONLY_IF = "its target is free only if another card is accepted"
_LOGGED_PATH = re.compile(r"(move_game_sides_\d{8}_\d{6}\.json|split_provider_ids_\w+\.json)")

CASE_FIELDS = (
    "source",
    "provider",
    "provider_team_id",
    "team_id_master",
    "team_name",
    "ranked",
    "verdict",
    "path",
    "moving_id",
    "reasons",
    "provider_name",
    "target",
    "new_team_name",
    "new_team_age_group",
    "games_to_move",
    "hides",
    "target_holds",
    "rename",
    "ages_decline",
    "merge_candidates",
    "revert_merge",
)
HAND_FIELDS = (
    "folder",
    "provider",
    "provider_team_id",
    "team_id_master",
    "fixed_target",
    "target_was_new",
    "moved_since_aug_1",
    "moved_before_aug_1",
    "outcome",
    "verdict",
    "rule_target",
    "rule_new_team",
    "rule_games",
    "detail",
)
NOT_LINKED = "id moved off the team"
RELABELLED_SINCE = "relabelled since the triage"
JUDGED = "judged"
TRIAGE_FIELDS = (
    "team_id_master",
    "provider_team_id",
    "triage_class",
    "status",
    "verdict",
    "agrees",
    "also_relabelled",
    "reasons",
)
LANE_FIELDS = ("lane", "plan", "rows_to_write", "collisions", "own_name_unaffected", *LANE_OUTCOMES, "would_pass")
CROSSING_FIELDS = ("team_id_master", "games_before", "games_after", "direction")


# --------------------------------------------------------------------------- reading


def club_identity(club_name: Optional[str]) -> str:
    """The matcher's club identity: a registered club's id, else its comparison form; none for a
    placeholder such as "No Club Selection", which pools unrelated teams."""
    if is_placeholder_club(club_name):
        return ""
    result = normalize_to_club(club_name)
    return result.club_id if result.matched_canonical else normalize_club_for_comparison(club_name)


# The gateway closes an HTTP/2 connection after 20,000 requests, failing the one in flight; a run
# makes more than that. Reads are safe to repeat.
TRANSIENT = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.ConnectError,
    httpx.ReadTimeout,
    httpx.PoolTimeout,
)
READ_TRIES = 3


def retrying(read: Callable):
    for attempt in range(READ_TRIES):
        try:
            return read()
        except TRANSIENT:
            if attempt == READ_TRIES - 1:
                raise
            time.sleep(2 * (attempt + 1))


def page(build, order_col, size=10000) -> list:
    return retrying(lambda: _page(build, order_col, size))


def keyset(build, size=10000) -> Iterable[dict]:
    """Rows of a query in id order, a page at a time, each page after the last id read."""
    last = None
    while True:

        def one_page(after=last):
            query = build()
            if after is not None:
                query = query.gt("id", after)
            return query.order("id").limit(size).execute().data or []

        rows = retrying(one_page)
        if not rows:
            return
        yield from rows
        last = rows[-1]["id"]


class Reader:
    """Live reads of teams, games, aliases and merge records, all cached except the pre-window and
    same-day game reads."""

    def __init__(self, sb, today: date):
        self.sb, self.today = sb, today
        self.season_start = season_start_for(today)
        self.since = date(self.season_start.year - 1, 8, 1)
        providers = retrying(lambda: sb.table("providers").select("id,code").execute().data)
        self.provider_ids = {p["code"]: p["id"] for p in providers}
        self.provider_codes = {p["id"]: p["code"] for p in providers}
        self.merge_rows = page(lambda: sb.table("team_merge_map").select(MERGE_COLS), "id")
        self._teams: dict = {}
        self._game_rows: dict = {}
        self._games_of: dict = {}
        self._aliases_on: dict = {}
        self._edges: Optional[list] = None
        self._ranked: Optional[set] = None

    def teams(self, ids) -> dict:
        wanted = {i for i in ids if i}
        missing = sorted(wanted - self._teams.keys())
        for batch in batched(missing):
            for t in page(
                lambda b=batch: self.sb.table("teams").select(TEAM_COLS).in_("team_id_master", b), "team_id_master"
            ):
                self._teams[t["team_id_master"]] = t
        for team_id in missing:
            self._teams.setdefault(team_id, None)
        return {i: self._teams[i] for i in wanted if self._teams.get(i)}

    def games_of(self, team_ids) -> list:
        missing = sorted(set(team_ids) - self._games_of.keys())
        for team_id in missing:
            self._games_of[team_id] = set()
        for side in ("home_team_master_id", "away_team_master_id"):
            for batch in batched(missing):
                rows = page(
                    lambda b=batch, s=side: (
                        self.sb.table("games").select(GAME_COLS).in_(s, b).gte("game_date", self.since.isoformat())
                    ),
                    "id",
                )
                for g in rows:
                    self._game_rows[g["id"]] = g
                    self._games_of[g[side]].add(g["id"])
        ids = set().union(*(self._games_of[t] for t in team_ids)) if team_ids else set()
        return [self._game_rows[i] for i in sorted(ids)]

    def games_before(self, team_ids, provider_id: str) -> list:
        """The provider's games filed under `team_ids` before the window, to trace how an id
        reached them and whether two of its ids played apart before a merge."""
        rows = {}
        for side in ("home", "away"):
            for batch in batched(sorted(team_ids)):
                for g in page(
                    lambda b=batch, s=side: (
                        self.sb.table("games")
                        .select(GAME_COLS)
                        .eq("provider_id", provider_id)
                        .in_(f"{s}_team_master_id", b)
                        .lt("game_date", self.since.isoformat())
                    ),
                    "id",
                ):
                    rows[g["id"]] = g
        return [rows[i] for i in sorted(rows)]

    def games_by_id(self, game_ids) -> dict:
        missing = sorted(set(game_ids) - self._game_rows.keys())
        for batch in batched(missing):
            for g in page(lambda b=batch: self.sb.table("games").select(GAME_COLS).in_("id", b), "id"):
                self._game_rows[g["id"]] = g
        return {i: self._game_rows[i] for i in game_ids if i in self._game_rows}

    def aliases_on(self, team_ids) -> list:
        missing = sorted(set(team_ids) - self._aliases_on.keys())
        for team_id in missing:
            self._aliases_on[team_id] = []
        for batch in batched(missing):
            rows = page(
                lambda b=batch: (
                    self.sb.table("team_alias_map")
                    .select(ALIAS_COLS)
                    .eq("review_status", "approved")
                    .in_("team_id_master", b)
                ),
                "id",
            )
            for a in rows:
                self._aliases_on[a["team_id_master"]].append(a)
        return [a for t in team_ids for a in self._aliases_on[t]]

    def alias_owners(self, provider_code: str, pids) -> dict:
        owners = {}
        for batch in batched(sorted(set(pids))):
            rows = page(
                lambda b=batch: (
                    self.sb.table("team_alias_map")
                    .select(ALIAS_COLS)
                    .eq("provider_id", self.provider_ids[provider_code])
                    .eq("review_status", "approved")
                    .in_("provider_team_id", b)
                ),
                "id",
            )
            owners.update((a["provider_team_id"], a["team_id_master"]) for a in rows)
        return owners

    def edges(self) -> list:
        """Merge actions with their own endpoints and actors, and merge-map rows older than the
        merge audit. A later merge rewrites a map row's survivor and keeps its actor, so a map row
        with no audit record never counts as a job's merge."""
        if self._edges is None:
            audit = page(lambda: self.sb.table("team_merge_audit").select(AUDIT_COLS).eq("action", "merge"), "id")
            changes = page(
                lambda: self.sb.table("team_cleanup_changes").select(CHANGE_COLS).eq("stage", "merges"), "id"
            )
            auto = {
                (c["team_id_master"], c["actor"])
                for c in changes
                if "merges\\auto\\" in (c["log_file"] or "") or "merges/auto/" in (c["log_file"] or "")
            }
            edges = [
                rule.MergeEdge(
                    a["deprecated_team_id"],
                    a["canonical_team_id"],
                    a["performed_at"],
                    a["performed_by"] or "",
                    a["reverted_at"],
                    (a["deprecated_team_id"], a["performed_by"]) in auto,
                )
                for a in audit
            ]
            audited = {a["deprecated_team_id"] for a in audit}
            edges += [
                rule.MergeEdge(
                    m["deprecated_team_id"],
                    m["canonical_team_id"],
                    m["merged_at"],
                    f"{m['merged_by'] or 'unknown'} (no merge record)",
                )
                for m in self.merge_rows
                if m["deprecated_team_id"] not in audited
            ]
            self._edges = edges
        return self._edges

    def ranked(self) -> set:
        if self._ranked is None:
            rows = page(
                lambda: self.sb.table("rankings_full").select("team_id").not_.is_("rank_in_cohort_final", "null"),
                "team_id",
            )
            self._ranked = {r["team_id"] for r in rows}
        return self._ranked

    def same_day_games(self, day: str, pair: tuple) -> list:
        rows = page(
            lambda: (
                self.sb.table("games")
                .select(GAME_COLS)
                .eq("game_date", day)
                .in_("home_team_master_id", list(pair))
                .in_("away_team_master_id", list(pair))
            ),
            "id",
        )
        return rows


@dataclass
class Overlay:
    """The state before the hand fixes, as their logs recorded it, laid over the live tables."""

    aliases: dict = field(default_factory=dict)
    sides: dict = field(default_factory=dict)
    merges_added: dict = field(default_factory=dict)
    merges_removed: set = field(default_factory=set)
    unreverted: set = field(default_factory=set)
    deprecated: dict = field(default_factory=dict)
    unhidden: set = field(default_factory=set)
    names: dict = field(default_factory=dict)
    ages: dict = field(default_factory=dict)
    touched: set = field(default_factory=set)


class View:
    """The tables as one moment saw them: live, or live with an Overlay laid over it."""

    def __init__(self, reader: Reader, overlay: Optional[Overlay] = None):
        self.reader, self.overlay = reader, overlay or Overlay()
        merge_map = {m["deprecated_team_id"]: m["canonical_team_id"] for m in reader.merge_rows}
        for removed in self.overlay.merges_removed:
            merge_map.pop(removed, None)
        merge_map.update(self.overlay.merges_added)
        self.merge_map = merge_map
        self.canonical = resolver(merge_map)
        self._absorbed = defaultdict(set)
        for old in merge_map:
            self._absorbed[self.canonical(old)].add(old)

    def family(self, team_id) -> frozenset:
        survivor = self.canonical(team_id)
        return frozenset({survivor, *self._absorbed[survivor]})

    def teams(self, ids) -> dict:
        found = self.reader.teams(ids)
        out = {}
        for team_id, t in found.items():
            t = dict(t)
            if team_id in self.overlay.names:
                t["team_name"] = self.overlay.names[team_id]
            if team_id in self.overlay.ages:
                t["age_group"] = self.overlay.ages[team_id]
            if team_id in self.overlay.deprecated:
                t["is_deprecated"] = self.overlay.deprecated[team_id]
            out[team_id] = t
        return out

    def team(self, team_id) -> Optional[dict]:
        return self.teams([team_id]).get(team_id)

    def _spread(self, team_ids) -> set:
        wanted = set(team_ids)
        if wanted & self.overlay.touched:
            wanted |= {row for t in self.overlay.touched for row in self.family(t)}
        return wanted

    def _as_before(self, g: dict) -> dict:
        g = dict(g)
        for side in ("home", "away"):
            moved = self.overlay.sides.get((g["id"], side))
            if moved:
                g[f"{side}_team_master_id"] = moved
        if g["id"] in self.overlay.unhidden:
            g["is_excluded"] = False
        return g

    def games(self, team_ids) -> list:
        rows = set(team_ids)
        games = (self._as_before(g) for g in self.reader.games_of(sorted(self._spread(rows))))
        return [g for g in games if g["home_team_master_id"] in rows or g["away_team_master_id"] in rows]

    def games_before(self, team_ids, provider_id: str) -> list:
        rows = set(team_ids)
        games = (self._as_before(g) for g in self.reader.games_before(self._spread(rows), provider_id))
        return [g for g in games if g["home_team_master_id"] in rows or g["away_team_master_id"] in rows]

    def same_day_games(self, day: str, pair: tuple) -> list:
        """The day's games between the two rows, with the sides the hand fixes moved off them."""
        moved_off = [game_id for (game_id, _), before in self.overlay.sides.items() if before in pair]
        games = [*self.reader.same_day_games(day, pair), *self.reader.games_by_id(moved_off).values()]
        found = {g["id"]: self._as_before(g) for g in games if g["game_date"] == day}
        return [g for g in found.values() if {g["home_team_master_id"], g["away_team_master_id"]} <= set(pair)]

    def aliases_on(self, team_ids) -> list:
        rows = set(team_ids)
        out = []
        for a in self.reader.aliases_on(sorted(self._spread(rows))):
            owner = self.overlay.aliases.get((a["provider_id"], a["provider_team_id"]), a["team_id_master"])
            if owner in rows:
                out.append({**a, "team_id_master": owner})
        return out

    def edges(self) -> list:
        out = []
        for e in self.reader.edges():
            if (e.deprecated, e.survivor) in self.overlay.unreverted:
                e = rule.MergeEdge(e.deprecated, e.survivor, e.merged_at, e.actor, None, e.automatic_lane)
            if e.deprecated in self.overlay.merges_removed and e.deprecated not in self.overlay.merges_added:
                continue
            out.append(e)
        return out


# --------------------------------------------------------------------------- provider statements


class Unread(Exception):
    """The provider was not read for this id: over the read limit, or no saved answer."""


class GotSportStatements:
    """GotSport's team_details for an id, paced, at most `limit` reads; or saved answers."""

    def __init__(self, limit: int, resolver=None, saved: Optional[dict] = None):
        self.limit, self.resolver, self.saved = limit, resolver, saved
        self.reads = 0
        self.answers: dict = {}

    def get(self, pid: str) -> dict:
        if pid in self.answers:
            return self.answers[pid]
        if self.saved is not None:
            if pid not in self.saved:
                raise Unread(pid)
            s = self.saved[pid]
            answer = {"read_ok": True, "name": s.get("name") or "", "club": s.get("club") or ""}
            answer.update(age=s.get("age") or "", gender=s.get("gender") or "", state=s.get("state") or "")
        else:
            if self.reads >= self.limit:
                raise Unread(pid)
            self.reads += 1
            details = self.resolver.resolve(pid)
            answer = {
                "read_ok": pid not in self.resolver.failed,
                "name": details.get("name", ""),
                "club": details.get("club_name", ""),
                "age": details.get("age", ""),
                "gender": details.get("gender", ""),
                "state": details.get("state", ""),
            }
        self.answers[pid] = answer
        return answer


class TgsStatements:
    """TGS's names for its ids, from the flights of the events they played in: the flight's place
    in the girls' or boys' list gives the gender, and its games' dates date the name."""

    def __init__(self, get_json: Callable, get_flight: Callable, base: str, offline: bool = False):
        self.get_json, self.get_flight, self.base, self.offline = get_json, get_flight, base, offline
        self._events: dict = {}

    def event(self, event_id: str) -> tuple:
        """({tgs id: {name, club, gender, dated}}, whether any flight failed). Raises on a failed
        schedule read."""
        if event_id in self._events:
            return self._events[event_id]
        structure = self.get_json(f"{self.base}/Event/get-event-schedule-or-standings/{event_id}")
        try:
            data = structure.get("data") or {}
            flights = [
                (int(flight["flightID"]), gender)
                for key, gender in (("girlsDivAndFlightList", "Female"), ("boysDivAndFlightList", "Male"))
                for division in data.get(key) or []
                for flight in division.get("flightList") or []
                if flight.get("hasActiveSchedule")
            ]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise LiveFetchError(f"event {event_id}: unexpected schedule structure") from exc
        with ThreadPoolExecutor(max_workers=TGS_WORKERS) as pool:
            answers = list(pool.map(lambda f: (f[1], self.get_flight(int(event_id), f[0])), flights))
        named, failed = {}, False
        for gender, games in answers:
            if not games:
                failed = True
            for g in games or []:
                day = str(g.get("gameDate") or "")[:10]
                for side in ("home", "away"):
                    pid = str(g.get(f"{side}teamID") or "")
                    if not pid or (pid in named and named[pid]["dated"] >= day):
                        continue
                    named[pid] = {
                        "name": str(g.get(f"{side}Team") or "").strip(),
                        "club": str(g.get(f"{side}TeamClub") or "").strip(),
                        "gender": gender,
                        "dated": day,
                    }
        self._events[event_id] = (named, failed)
        return self._events[event_id]

    def get(self, pid: str, event_ids: Iterable[str]) -> dict:
        if self.offline:
            raise Unread(pid)
        best, failed = None, False
        for event_id in sorted(set(event_ids)):
            try:
                named, flight_failed = self.event(event_id)
            except LiveFetchError:
                failed = True
                continue
            failed |= flight_failed and pid not in named
            if pid in named and (best is None or named[pid]["dated"] > best["dated"]):
                best = named[pid]
        if best is None:
            return {"read_ok": not failed, "name": "", "club": "", "age": "", "gender": "", "state": "", "dated": None}
        return {"read_ok": True, "age": "", "state": "", **best}


def same_club_key(club: Optional[str], team_club: Optional[str]) -> str:
    """The team's club identity when the matcher would call `club` the same club, else its own."""
    if club and team_club and are_same_club(club, team_club):
        return club_identity(team_club)
    return club_identity(club)


def statement_from(pid: str, answer: dict, dated: Optional[str], team_club: str = "") -> rule.Statement:
    name = answer.get("name") or ""
    return rule.Statement(
        provider_team_id=pid,
        read_ok=answer["read_ok"],
        name=name,
        raw_age=answer.get("age") or "",
        raw_gender=answer.get("gender") or "",
        club=answer.get("club") or "",
        club_key=same_club_key(answer.get("club"), team_club),
        state=answer.get("state") or "",
        tiers=stated_leagues(name),
        league_words=rule.league_words(name),
        dated=answer.get("dated", dated) or dated,
    )


# --------------------------------------------------------------------------- building a case


@dataclass
class Built:
    case: rule.Case
    games: list
    candidates: Optional[list] = None
    older_read: bool = False


def fixtures_of(view: View, games: list, family: frozenset, provider_id: Optional[str], provider_code: str) -> list:
    """One Fixture per side of `games` filed under a row of `family`, of one provider or of any."""
    sides = []
    for g in games:
        if provider_id is not None and g["provider_id"] != provider_id:
            continue
        for side, other in (("home", "away"), ("away", "home")):
            if g[f"{side}_team_master_id"] in family:
                sides.append((g, side, other))
    opponents = view.teams({view.canonical(g[f"{o}_team_master_id"]) for g, _, o in sides if g[f"{o}_team_master_id"]})
    out = []
    for g, side, other in sides:
        opponent_row = g[f"{other}_team_master_id"]
        opponent = view.canonical(opponent_row) if opponent_row else None
        opp = opponents.get(opponent) or {}
        code = view.reader.provider_codes.get(g["provider_id"], provider_code)
        out.append(
            rule.Fixture(
                game_id=g["id"],
                day=g["game_date"],
                side=side,
                row=g[f"{side}_team_master_id"],
                provider_team_id=clean_provider_id(g[f"{side}_provider_id"]),
                opponent_row=opponent_row,
                opponent=opponent,
                opponent_name=opp.get("team_name") or "",
                opponent_club=club_identity(opp.get("club_name")),
                opponent_provider_team_id=clean_provider_id(g[f"{other}_provider_id"]),
                own_score=g[f"{side}_score"],
                opponent_score=g[f"{other}_score"],
                event=g["event_name"] or g["competition"],
                match_id=rule.match_id_from_uid(code, g["game_uid"]),
                excluded=bool(g["is_excluded"]),
            )
        )
    return out


def build_case(
    view: View,
    provider_code: str,
    pid: str,
    team_id: str,
    as_of: date,
    decided: dict,
    *,
    pre_read_name: str = "",
    relabel: Optional[str] = None,
) -> Optional[Built]:
    survivor = view.canonical(team_id)
    family = view.family(survivor)
    teams = view.teams(family)
    team = teams.get(survivor)
    if not team:
        return None
    provider_id = view.reader.provider_ids[provider_code]
    games = view.games(family)
    fixtures = fixtures_of(view, games, family, provider_id, provider_code)
    aliases = view.aliases_on(family)
    codes = view.reader.provider_codes
    season_start = season_start_for(as_of).isoformat()
    mine = [f for f in fixtures if f.provider_team_id == pid and f.scored and not f.excluded and f.day >= season_start]
    other_games = [g for g in games if g["provider_id"] != provider_id and g["game_date"] in {f.day for f in mine}]
    cross = any(
        o.opponent != m.opponent and (o.own_score, o.opponent_score) != (m.own_score, m.opponent_score)
        for o in fixtures_of(view, other_games, family, None, provider_code)
        for m in mine
        if o.day == m.day and o.scored and not o.excluded
    )
    hold = next((decided[row] for row in sorted(family) if row in decided), None)
    linked = rule.LinkedTeam(
        team_id=survivor,
        family=family,
        name=team.get("team_name") or "",
        original_name=team.get("team_name_original") or "",
        age_group=team.get("age_group") or "",
        gender=team.get("gender") or "",
        state=(team.get("state_code") or "").strip(),
        club=team.get("club_name") or "",
        club_key=club_identity(team.get("club_name")),
        league_words=rule.league_words(team.get("team_name")),
        provider=codes.get(team.get("provider_id"), ""),
        provider_team_id=clean_provider_id(team.get("provider_team_id")),
        relabel_old_age_group=relabel,
        alias_providers=frozenset(codes.get(a["provider_id"], "") for a in aliases),
        owner_hold=f"{hold[0]}: {hold[1]}" if hold else None,
    )
    compound = any(
        a["provider_id"] == provider_id and ";" in a["provider_team_id"] and pid in a["provider_team_id"].split(";")
        for a in aliases
    )
    case = rule.Case(
        provider=provider_code,
        provider_team_id=pid,
        team=linked,
        as_of=as_of,
        fixtures=tuple(fixtures),
        pre_read_name=pre_read_name,
        pre_read_league_words=rule.league_words(pre_read_name),
        compound_alias=compound,
        cross_provider_clash=cross,
    )
    return Built(case, games)


def dated(case: rule.Case, pid: str) -> Optional[str]:
    start = case.season_start.isoformat()
    days = [f.day for f in case.fixtures_of(pid) if start <= f.day <= case.as_of.isoformat()]
    return max(days) if days else None


def links_to(view: View, case: rule.Case, pid: str) -> bool:
    """Whether the provider's id still links to the case's team or a row merged into it."""
    provider_id = view.reader.provider_ids[case.provider]
    return any(
        a["provider_id"] == provider_id and clean_provider_id(a["provider_team_id"]) == pid
        for a in view.aliases_on(case.team.family)
    )


def candidates_for(view: View, built: Built, band: int, created_before: Optional[str]) -> list:
    """Live teams of the provider in T's state at the provider's band or T's, of T's club."""
    case = built.case
    team = case.team
    groups = {team.age_group}
    group = calculate_age_group_from_band(band, current_year=case.season)
    if group:
        groups.add(group.lower())
    if team.relabel_old_age_group:
        groups.add(team.relabel_old_age_group)
    sb = view.reader.sb
    rows = page(
        lambda: (
            sb.table("teams")
            .select(TEAM_COLS)
            .eq("provider_id", view.reader.provider_ids[case.provider])
            .eq("state_code", team.state)
            .eq("is_deprecated", False)
            .in_("age_group", sorted(g for g in groups if g))
        ),
        "team_id_master",
    )
    rows = [r for r in view.teams(r["team_id_master"] for r in rows).values() if not r["is_deprecated"]]
    rows = [
        r
        for r in rows
        if team.club_key
        and same_club_key(r["club_name"], team.club) == team.club_key
        and r["team_id_master"] not in team.family
        and (created_before is None or (r.get("created_at") or "") < created_before)
    ]
    provider_id = view.reader.provider_ids[case.provider]
    since = case.season_start.isoformat()
    out = []
    for r in rows:
        family = view.family(r["team_id_master"])
        games = view.games(family)
        played = {
            clean_provider_id(g[f"{side}_provider_id"])
            for g in games
            if g["provider_id"] == provider_id and g["game_date"] >= since
            for side in ("home", "away")
            if g[f"{side}_team_master_id"] in family
        }
        aliases = {a["provider_team_id"] for a in view.aliases_on(family) if a["provider_id"] == provider_id}
        out.append(
            rule.Candidate(
                team_id=r["team_id_master"],
                provider=case.provider,
                club_key=same_club_key(r["club_name"], team.club),
                gender=r["gender"] or "",
                state=(r["state_code"] or "").strip(),
                age_group=r["age_group"] or "",
                name=r["team_name"] or "",
                club=r["club_name"] or "",
                tiers=stated_leagues(r["team_name"]),
                played_aliases=frozenset((aliases & played) - {""}),
                fixtures=tuple(fixtures_of(view, games, family, None, case.provider)),
            )
        )
    return out


def cascade_neighbours(view: View, built: Built, hide_ids: Iterable[str]) -> list:
    by_id = {g["id"]: g for g in built.games}
    out = []
    for game_id in hide_ids:
        g = by_id.get(game_id)
        if not g or not g["home_team_master_id"] or not g["away_team_master_id"]:
            continue
        out += view.same_day_games(g["game_date"], (g["home_team_master_id"], g["away_team_master_id"]))
    return out


@dataclass
class Outcome:
    source: str
    built: Optional[Built]
    decision: rule.Decision
    proposal: rule.Proposal
    provider: str
    pid: str
    team_id: str


class Evaluator:
    """Builds, reads and evaluates cases, spending provider reads in the order cases arrive."""

    def __init__(self, gotsport: GotSportStatements, tgs: TgsStatements, decided: dict):
        self.gotsport, self.tgs, self.decided = gotsport, tgs, decided
        self.unread: list = []

    def _answer(self, built: Built, pid: str) -> rule.Statement:
        case = built.case
        if case.provider == "gotsport":
            return statement_from(pid, self.gotsport.get(pid), dated(case, pid), case.team.club)
        events = {
            event
            for g in built.games
            if (event := event_id_of(g.get("source_url")))
            and g["game_date"] >= case.season_start.isoformat()
            and pid in (clean_provider_id(g["home_provider_id"]), clean_provider_id(g["away_provider_id"]))
        }
        return statement_from(pid, self.tgs.get(pid, events), dated(case, pid), case.team.club)

    def evaluate(
        self,
        source: str,
        view: View,
        provider_code: str,
        pid: str,
        team_id: str,
        as_of: date,
        *,
        pre_read_name: str = "",
        relabel: Optional[str] = None,
        statements: Optional[dict] = None,
        created_before: Optional[str] = None,
        read_first: bool = False,
    ) -> Outcome:
        """`read_first` reads the provider before asking whether the case is raised, for an id
        known to be a case whose provider name was never logged."""
        built = build_case(
            view, provider_code, pid, team_id, as_of, self.decided, pre_read_name=pre_read_name, relabel=relabel
        )
        if built is None:
            missing = rule.Decision(rule.UNEVALUATED, ("the team row was not found",))
            return Outcome(source, None, missing, rule.Proposal(), provider_code, pid, team_id)
        case = built.case
        if not read_first and not rule.raise_case(case):
            return Outcome(source, built, rule.Decision(rule.NONE), rule.Proposal(), provider_code, pid, team_id)
        read = dict(statements or {})
        try:
            if pid not in read:
                read[pid] = self._answer(built, pid)
            while True:
                case = replace(case, statements=dict(read))
                decision = rule.decide(case)
                wanted = decision.evidence.get("needs_read")
                if decision.verdict != rule.UNEVALUATED or not wanted or wanted in read:
                    break
                read[wanted] = self._answer(built, wanted)
        except Unread:
            self.unread.append((source, provider_code, pid, team_id))
            unread = rule.Decision(rule.UNEVALUATED, (UNREAD,))
            return Outcome(source, built, unread, rule.Proposal(), provider_code, pid, team_id)
        built.case = case
        decision, proposal = self.propose(view, built, decision.moving_id, created_before)
        return Outcome(source, built, decision, proposal, provider_code, pid, team_id)

    def repick(self, view: View, outcome: Outcome, moving_this_week: frozenset) -> Outcome:
        """The outcome again, with the ids other cases move off their teams this week freed."""
        decision, proposal = self.propose(view, outcome.built, outcome.decision.moving_id, None, moving_this_week)
        return replace(outcome, decision=decision, proposal=proposal)

    def propose(
        self,
        view: View,
        built: Built,
        moving_id: Optional[str],
        created_before: Optional[str],
        moving_this_week: frozenset = frozenset(),
    ) -> tuple:
        """The rule's full decision and proposal for a read case.

        A settled case on a team that holds merged rows is traced again once with the provider's
        older games on them, which can show the row that held the id first and whether two of its
        ids played apart before a merge."""
        case = built.case
        edges = [e for e in view.edges() if e.deprecated in case.team.family]
        if built.candidates is None:
            built.candidates = []
            if moving_id:
                band, _ = rule.provider_band(case.statements[moving_id], case.provider, case.season)
                if band is not None:
                    built.candidates = candidates_for(view, built, band, created_before)
        candidates = built.candidates
        decision, proposal = rule.evaluate(case, candidates, edges, moving_this_week=moving_this_week)
        if decision.verdict == rule.SETTLED and edges and not built.older_read:
            built.older_read = True
            provider_id = view.reader.provider_ids[case.provider]
            older = view.games_before(case.team.family, provider_id)
            if older:
                fixtures = fixtures_of(view, older, case.team.family, provider_id, case.provider)
                case = built.case = replace(case, fixtures=case.fixtures + tuple(fixtures))
                decision, proposal = rule.evaluate(case, candidates, edges, moving_this_week=moving_this_week)
        if proposal.hides:
            neighbours = cascade_neighbours(view, built, proposal.hides)
            decision, proposal = rule.evaluate(case, candidates, edges, neighbours, moving_this_week)
        moving = decision.moving_id
        if moving and moving != case.provider_team_id and not links_to(view, case, moving):
            decision, proposal = rule.unsettle(decision, proposal, f"{moving}: the id no longer links to the team")
        return decision, proposal


# --------------------------------------------------------------------------- the hand fixes


@dataclass
class HandCase:
    folder: str
    provider_id: str
    pid: str
    team: str
    target: str
    at: str
    target_was_new: bool = False
    revert: bool = False


@dataclass
class Receipts:
    cases: dict = field(default_factory=dict)
    alias_events: dict = field(default_factory=lambda: defaultdict(list))
    moves: list = field(default_factory=list)
    reverts: list = field(default_factory=list)
    merges_made: set = field(default_factory=set)
    merges_made_deprecated: set = field(default_factory=set)
    hides: set = field(default_factory=set)
    names: list = field(default_factory=list)
    ages: list = field(default_factory=list)
    missing: dict = field(default_factory=lambda: defaultdict(list))


def _strings(value) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _named_logs(folder: Path) -> set:
    """Basenames of the logs a folder's progress files, run outputs and record name."""
    names = set()
    for path in folder.rglob("*"):
        if path.name == "progress.json" or path.suffix in (".out", ".md"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.suffix == ".json":
                text = "\n".join(_strings(json.loads(text)))
            names |= {m.group(1) for m in _LOGGED_PATH.finditer(text)}
    return names


def _file_time(path: Path) -> str:
    match = re.search(r"(\d{8})_(\d{6})", path.name)
    if match:
        return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).isoformat()
    for stamp in HAND_FIX_STAMPS:
        if stamp in str(path):
            return datetime.strptime(stamp, "%Y%m%d").replace(tzinfo=timezone.utc).isoformat()
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()


def inventory(root: Path, provider_codes: dict) -> Receipts:
    """Every completed operation the hand fixes logged, from their folders and the logs the folders
    name at the exports root."""
    receipts = Receipts()
    gotsport = next((pid for pid, code in provider_codes.items() if code == "gotsport"), None)

    def add_case(folder, provider_id, pid, team, target, at, *, revert=False):
        receipts.alias_events[(provider_id, pid)].append((at, folder, team, target, revert))

    for name in HAND_FIX_FOLDERS:
        folder = root / name
        if not folder.is_dir():
            receipts.missing[name].append(f"folder {folder}")
            continue
        paths = {p.resolve() for p in folder.rglob("*.json")}
        for logged in sorted(_named_logs(folder)):
            found = [p for p in (root / logged, *folder.rglob(logged)) if p.exists()]
            if not found:
                receipts.missing[name].append(logged)
            paths |= {p.resolve() for p in found}
        for path in sorted(paths):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                receipts.missing[name].append(f"unreadable {path.name}")
                continue
            at = _file_time(path)
            if isinstance(data, dict) and isinstance(data.get("aliases"), list):
                for a in data["aliases"]:
                    if {"provider_id", "provider_team_id", "from", "to"} <= a.keys():
                        add_case(
                            name, a["provider_id"], a["provider_team_id"], a["from"], a["to"], data.get("at") or at
                        )
            elif (
                isinstance(data, list)
                and data
                and all(isinstance(m, dict) and {"game_id", "side", "from", "to"} <= m.keys() for m in data)
            ):
                receipts.moves += [{**m, "at": at, "folder": name} for m in data if m.get("result") == "moved"]
            elif isinstance(data, dict) and data.get("executed") is True and isinstance(data.get("merge_row"), dict):
                merge = data["merge_row"]
                receipts.reverts.append(merge)
                for a in data.get("aliases_predicted_to_move") or []:
                    add_case(
                        name,
                        a["provider_id"],
                        a["provider_team_id"],
                        merge["canonical_team_id"],
                        merge["deprecated_team_id"],
                        data.get("written_at") or at,
                        revert=True,
                    )
            elif (
                isinstance(data, list)
                and data
                and all(isinstance(m, dict) and {"merge_id", "keep_id"} <= m.keys() for m in data)
            ):
                for m in data:
                    if (m.get("result") or {}).get("success"):
                        receipts.merges_made.add(m.get("map_id"))
                        receipts.merges_made_deprecated.add(m["merge_id"])
            elif (
                isinstance(data, list)
                and data
                and all(isinstance(m, dict) and {"id", "provider_team_id", "row", "at"} <= m.keys() for m in data)
            ):
                receipts.hides |= {m["id"] for m in data}
            elif (
                isinstance(data, dict)
                and isinstance(data.get("hidden"), list)
                and all(isinstance(m, dict) and "id" in m for m in data["hidden"])
            ):
                receipts.hides |= {m["id"] for m in data["hidden"]}
            elif path.name == "progress.json" and isinstance(data, dict):
                for pid, entry in data.items():
                    if (
                        isinstance(entry, dict)
                        and isinstance(entry.get("merge_snapshot"), dict)
                        and entry.get("status") == "done"
                    ):
                        snap = entry["merge_snapshot"]
                        merge = {**snap, "deprecated_team_id": entry["deprecated"]}
                        receipts.reverts.append(merge)
                        add_case(name, gotsport, pid, snap["canonical_team_id"], entry["deprecated"], at, revert=True)
        for path in sorted(folder.rglob("apply_team_fields_*.csv")):
            receipts.names += [
                r for r in read_csv(path) if r.get("result") == "updated" and r.get("field") == "team_name"
            ]
        for path in sorted(folder.rglob("fix_band_cohorts_apply_*.csv")):
            receipts.ages += [r for r in read_csv(path) if r.get("result") == "updated"]
    for (provider_id, pid), events in receipts.alias_events.items():
        events.sort()
        first, last = events[0], events[-1]
        receipts.cases[(provider_id, pid)] = HandCase(
            first[1], provider_id, pid, first[2], last[3], first[0], revert=last[4]
        )
    return receipts


def overlay_from(receipts: Receipts) -> Overlay:
    """Each logged change undone, newest first, so every key ends at its earliest prior value."""
    overlay = Overlay()
    for case in receipts.cases.values():
        overlay.aliases[(case.provider_id, case.pid)] = case.team
        overlay.touched |= {case.team, case.target}
    for move in sorted(receipts.moves, key=lambda m: m["at"], reverse=True):
        overlay.sides[(move["game_id"], move["side"])] = move["from"]
        overlay.touched |= {move["from"], move["to"]}
    for merge in receipts.reverts:
        if merge.get("id") in receipts.merges_made:
            continue
        overlay.merges_added[merge["deprecated_team_id"]] = merge["canonical_team_id"]
        overlay.unreverted.add((merge["deprecated_team_id"], merge["canonical_team_id"]))
        overlay.deprecated[merge["deprecated_team_id"]] = True
    for deprecated in receipts.merges_made_deprecated:
        if deprecated not in overlay.merges_added:
            overlay.merges_removed.add(deprecated)
            overlay.deprecated[deprecated] = False
    overlay.unhidden = set(receipts.hides)
    for row in reversed(receipts.names):
        overlay.names[row["team_id_master"]] = csv_unsafe(row["old_value"])
    for row in reversed(receipts.ages):
        overlay.ages[row["team_id_master"]] = row["old_age_group"]
    return overlay


def score_hand_fix(hand: HandCase, outcome: Outcome, moved: dict, folder_missing: list) -> dict:
    """`moved` maps each game id the fix moved for the id to its date. Both the fixes and the rule
    move last season's games where the two squads were apart then, so every completed move counts."""
    d, p = outcome.decision, outcome.proposal
    since = season_start_for(outcome.built.case.as_of).isoformat() if outcome.built else "2026-08-01"
    row = {
        "folder": hand.folder,
        "provider": outcome.provider,
        "provider_team_id": hand.pid,
        "team_id_master": hand.team,
        "fixed_target": hand.target,
        "target_was_new": hand.target_was_new,
        "moved_since_aug_1": sum(1 for day in moved.values() if day >= since),
        "moved_before_aug_1": sum(1 for day in moved.values() if day < since),
        "verdict": d.verdict,
        "rule_target": p.target or "",
        "rule_new_team": p.new_team.name if p.new_team else "",
        "rule_games": len(p.games),
    }
    if folder_missing:
        return {**row, "outcome": "unrebuildable", "detail": "missing: " + "; ".join(folder_missing)}
    if outcome.built is None:
        return {**row, "outcome": "unrebuildable", "detail": "the team row before the fix was not found"}
    if d.verdict == rule.UNEVALUATED:
        return {**row, "outcome": "unevaluated", "detail": "; ".join(d.reasons)}
    if d.verdict != rule.SETTLED:
        return {**row, "outcome": "miss", "detail": f"{d.verdict}: " + "; ".join(d.reasons)}
    problems = []
    if p.moving_id != hand.pid:
        problems.append(f"moves {p.moving_id}, not {hand.pid}")
    if hand.revert or p.path.revert is not None:
        restored = p.path.revert.deprecated if p.path.revert is not None else None
        if not hand.revert:
            problems.append(f"reverts the merge of {restored} where the fix split the id")
        elif restored != hand.target:
            action = f"restores {restored}" if restored else "splits the id"
            problems.append(f"{action} where the fix restored {hand.target}")
        return {**row, "outcome": "miss" if problems else "matched", "detail": "; ".join(problems)}
    if hand.target_was_new and p.new_team is None:
        problems.append(f"picks existing {p.target} where the fix made a new team")
    if not hand.target_was_new and p.target != hand.target:
        problems.append(f"picks {p.target or 'a new team'} where the fix used {hand.target}")
    if set(p.games) != set(moved):
        extra, missed = set(p.games) - set(moved), set(moved) - set(p.games)
        problems.append(f"moves {len(extra)} game(s) the fix did not and misses {len(missed)}")
    if problems:
        return {**row, "outcome": "miss", "detail": "; ".join(problems)}
    return {**row, "outcome": "matched", "detail": ""}


def replay_hand_fixes(reader: Reader, evaluator: Evaluator, root: Path) -> list:
    receipts = inventory(root, reader.provider_codes)
    overlay = overlay_from(receipts)
    view = View(reader, overlay)
    targets = reader.teams({c.target for c in receipts.cases.values()})
    moved_games = reader.games_by_id({m["game_id"] for m in receipts.moves})
    rows = []
    for (provider_id, pid), hand in sorted(receipts.cases.items(), key=lambda kv: (kv[1].at, kv[0])):
        code = reader.provider_codes.get(provider_id)
        if code not in PROVIDERS:
            continue
        fix_start = (datetime.fromisoformat(hand.at) - CREATED_BY_FIX).isoformat()
        hand.target_was_new = ((targets.get(hand.target) or {}).get("created_at") or "") >= fix_start
        as_of = date.fromisoformat(hand.at[:10])
        moved = {
            m["game_id"]: g["game_date"]
            for m in receipts.moves
            if (g := moved_games.get(m["game_id"]))
            and g["provider_id"] == provider_id
            and clean_provider_id(g[f"{m['side']}_provider_id"]) == pid
        }
        outcome = evaluator.evaluate(
            "hand fix", view, code, pid, hand.team, as_of, created_before=fix_start, read_first=True
        )
        rows.append(score_hand_fix(hand, outcome, moved, receipts.missing.get(hand.folder, [])))
    seen = {hand.folder for hand in receipts.cases.values()}
    for folder, missing in sorted(receipts.missing.items()):
        if folder not in seen:
            rows.append(
                {**dict.fromkeys(HAND_FIELDS, ""), "folder": folder, "outcome": "unrebuildable"}
                | {"detail": "missing: " + "; ".join(missing)}
            )
    return rows


# --------------------------------------------------------------------------- the live population


def _group(age_group: Optional[str]) -> Optional[int]:
    match = re.fullmatch(r"u([0-9]{1,2})", (age_group or "").strip().lower())
    return int(match.group(1)) if match else None


def reconcile_candidates(root: Path, reader: Reader) -> list:
    """GotSport-log rows whose GotSport band differs from the stored one and whose logged GotSport
    name names another squad: (team, GotSport id, logged name)."""
    season = reader.season_start.year
    out = []
    for row in latest_rows(sorted(root.glob("reconcile_teams_with_gotsport_*.csv"))):
        stored, theirs = row.get("stored_age_group"), row.get("gotsport_age_group")
        if not _group(stored) or not _group(theirs):
            continue
        if rule.age_group_bands(stored, season) & rule.age_group_bands(theirs, season):
            continue
        name = row.get("gotsport_team_name") or ""
        clubs = (row.get("stored_club_name"), row.get("gotsport_club_name"))
        words = rule.league_words(name) | rule.league_words(row.get("stored_team_name"))
        if rule.different_squad(name, row.get("stored_team_name"), clubs, words):
            out.append((row["team_id_master"], clean_provider_id(row.get("provider_team_id")), name))
    return out


def _settled_moves(outcomes: dict) -> set:
    return {(o.provider, o.decision.moving_id) for o in outcomes.values() if o.decision.verdict == rule.SETTLED}


def settle_claims(outcomes: dict, evaluator: Evaluator, view: View) -> None:
    """Re-pick the target of each case one of whose candidates plays an id a settled case moves
    away this week, which can free that team or make it a second fit; unsettle competing claims;
    then unsettle every case whose target is free only through a move left unsettled, until none
    is."""
    moving = _settled_moves(outcomes)
    for key, o in outcomes.items():
        if not o.built or not o.decision.moving_id or not o.built.candidates:
            continue
        others = frozenset(pid for code, pid in moving if code == o.provider and pid != o.decision.moving_id)
        if any(c.played_aliases & others for c in o.built.candidates):
            outcomes[key] = evaluator.repick(view, o, others)
    settled = [key for key, o in outcomes.items() if o.built and o.decision.verdict == rule.SETTLED]
    resolved = rule.reconcile_claims(
        [(outcomes[k].built.case, outcomes[k].decision, outcomes[k].proposal) for k in settled]
    )
    for key, (_, decision, proposal) in zip(settled, resolved):
        outcomes[key] = replace(outcomes[key], decision=decision, proposal=proposal)
    while True:
        moving = _settled_moves(outcomes)
        stale = [
            key
            for key, o in outcomes.items()
            if o.decision.verdict == rule.SETTLED
            and any((o.provider, pid) not in moving for pid in o.proposal.freed_by)
        ]
        if not stale:
            return
        for key in stale:
            decision, proposal = rule.unsettle(outcomes[key].decision, outcomes[key].proposal, FREED_ONLY_IF)
            outcomes[key] = replace(outcomes[key], decision=decision, proposal=proposal)


def relabelled_teams(roots: Iterable[Path], reader: Reader, canonical: Callable = lambda team_id: team_id) -> dict:
    """team -> the old age of an age lane's newest relabel of the team or a row merged into it
    since Aug 1, where that relabel moved it younger; the 2026-12-09/10 corrections left out."""
    since = reader.season_start.strftime("%Y%m%d")
    newest = {}
    for root in roots:
        for path in sorted(root.glob("fix_band_cohorts_apply_*.csv")):
            stamp = re.search(r"(\d{8})_\d{6}", path.name)
            if not stamp or stamp.group(1) < since or stamp.group(1) in HAND_FIX_STAMPS:
                continue
            for row in read_csv(path):
                old, new = _group(row.get("old_age_group")), _group(row.get("new_age_group"))
                if row.get("result") == "updated" and old and new:
                    key = canonical(row["team_id_master"])
                    if key not in newest or path.name > newest[key][0]:
                        newest[key] = (path.name, old, new, row["old_age_group"].strip().lower())
    return {team: label for team, (_, old, new, label) in newest.items() if new < old}


def prefetch(view: View, team_ids: Iterable[str]) -> None:
    """Read the games, aliases and opponents of many teams in batches before they are judged one
    at a time, which would otherwise cost several requests each."""
    rows = sorted({row for team_id in team_ids for row in view.family(team_id)})
    if not rows:
        return
    view.reader.teams(rows)
    view.reader.aliases_on(rows)
    games = view.reader.games_of(rows)
    view.teams({view.canonical(g[f"{side}_team_master_id"]) for g in games for side in ("home", "away")} - {None})


def still_linked(view: View, pairs: Iterable[tuple], provider_code: str = "gotsport") -> set:
    """The (team, provider id) pairs whose id still links to the team or a row merged into it."""
    pairs = list(pairs)
    owners = view.reader.alias_owners(provider_code, {pid for _, pid in pairs if pid})
    return {
        (team_id, pid)
        for team_id, pid in pairs
        if pid in owners and view.canonical(owners[pid]) == view.canonical(team_id)
    }


def stage(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def kept_relabels(view: View, relabels: dict, as_of: date) -> dict:
    """Relabels whose band-named opponents last season sat at the old age, by the rule's
    MIN_FIXTURES and RATIO."""
    season = season_start_for(as_of).year
    first, last = date(season - 1, 8, 1), date(season, 7, 31)
    families = {team_id: view.family(team_id) for team_id in relabels}
    prefetch(view, relabels)
    kept = {}
    for team_id, old in relabels.items():
        family = families[team_id]
        fixtures = fixtures_of(view, view.games(family), family, None, "")
        bands = rule.fixture_bands(fixtures, first, last, season)
        old_bands = rule.age_group_bands(old, season)
        at_old, elsewhere = rule.count_votes(bands, old_bands, frozenset(set(bands.values()) - old_bands))
        if at_old >= rule.MIN_FIXTURES and at_old >= rule.RATIO * elsewhere:
            kept[team_id] = old
    return kept


def clash_pairs(reader: Reader, view: View) -> list:
    """(team, provider, id) for every id that played a different game from another id of the same
    provider on one team on a day since Aug 1, read a week at a time."""
    found = set()
    start, today = reader.season_start, reader.today
    provider_ids = [reader.provider_ids[c] for c in PROVIDERS if c in reader.provider_ids]
    day = start
    while day <= today:
        end = min(day + timedelta(days=7), today + timedelta(days=1))
        sides = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        for g in keyset(
            lambda d=day, e=end: (
                reader.sb.table("games")
                .select(GAME_COLS)
                .in_("provider_id", provider_ids)
                .gte("game_date", d.isoformat())
                .lt("game_date", e.isoformat())
                .eq("is_excluded", False)
                .not_.is_("home_score", "null")
                .not_.is_("away_score", "null")
            )
        ):
            for side, other in (("home", "away"), ("away", "home")):
                pid = clean_provider_id(g[f"{side}_provider_id"])
                if not g[f"{side}_team_master_id"] or not pid:
                    continue
                team = view.canonical(g[f"{side}_team_master_id"])
                opponent = view.canonical(g[f"{other}_team_master_id"]) if g[f"{other}_team_master_id"] else None
                event = g["event_name"] or g["competition"]
                sides[(team, g["provider_id"])][pid][g["game_date"]].append(
                    rule.Side(opponent, event, g[f"{side}_score"], g[f"{other}_score"])
                )
        for (team, provider_id), by_id in sides.items():
            for a in by_id:
                for b in by_id:
                    if a < b and rule.clash_days(by_id[a], by_id[b], day, end, reference=True):
                        code = reader.provider_codes[provider_id]
                        found |= {(team, code, a), (team, code, b)}
        day = end
    return sorted(found)


def tgs_flight_ids(reader: Reader, tgs: TgsStatements) -> tuple:
    """(team, TGS id, name) for each linked TGS id in the flights of events imported in the last
    four weeks, and the events with a flight or more that could not be read."""
    if "tgs" not in reader.provider_ids or tgs.offline:
        return [], []
    since = (datetime.now(timezone.utc) - timedelta(days=TGS_EVENT_DAYS)).isoformat()
    events = set()
    for g in keyset(
        lambda: (
            reader.sb.table("games")
            .select("id,source_url")
            .eq("provider_id", reader.provider_ids["tgs"])
            .gte("created_at", since)
        )
    ):
        event = event_id_of(g.get("source_url"))
        if event:
            events.add(event)
    named, failed = {}, []
    for event_id in sorted(events):
        try:
            ids, flight_failed = tgs.event(event_id)
        except LiveFetchError:
            failed.append(event_id)
            continue
        if flight_failed:
            failed.append(event_id)
        for pid, statement in ids.items():
            if statement["dated"] >= reader.season_start.isoformat():
                named[pid] = statement["name"]
    owners = reader.alias_owners("tgs", named)
    return sorted((owners[pid], pid, named[pid]) for pid in owners), failed


# --------------------------------------------------------------------------- age lanes


def latest_plans(root: Path, cleanup_root: Optional[Path]) -> dict:
    plans = {}
    for lane, pattern in LANE_PLANS.items():
        found = sorted(root.glob(pattern), key=lambda p: p.stat().st_mtime)
        if found:
            plans[lane] = found[-1]
    if cleanup_root and cleanup_root.is_dir():
        found = sorted(cleanup_root.glob("runs/*/ages/plan.csv"), key=lambda p: p.stat().st_mtime)
        if found:
            plans["cleanup ages"] = found[-1]
    return plans


def team_family(view: View, team_id: str) -> frozenset:
    """The team and every row merged into it: the plan's own row, as the age applier reads it, even
    where that row also carries a merge entry of its own."""
    if view.canonical(team_id) == team_id:
        return view.family(team_id)
    return frozenset({team_id, *(old for old, survivor in view.merge_map.items() if survivor == team_id)})


def needs_reused_id_check(row: dict, decided: dict) -> bool:
    return (
        row.get("evidence_source") == EVIDENCE_GOTSPORT
        and row["team_id_master"] not in decided
        and not provenance_hold(row)
    )


def lane_bucket(row: dict, view: View, decided: dict, owners: dict, today: date) -> str:
    """The one bucket the age applier, run as documented with --skip-name-contradictions and
    --execute, would put a plan row in, in its order: the owner's decision, what the plan itself
    records, the reused-id hold on the plan's own team, the name hold, then whether its update
    reaches the row and, when it does not, why. A written row whose evidence is not GotSport counts
    as own_name_unaffected. `row`'s team id has been through team_key."""
    team_id = row["team_id_master"]
    if team_id in decided:
        return "owner decision"
    held = provenance_hold(row)
    if held:
        unregistered = held[0] == "held_no_provenance" or not clean_provider_id(row.get("gotsport_registration"))
        return "missing provenance" if unregistered else "failed read"
    team = view.team(team_id)
    judged = team if team and not team.get("is_deprecated") else None
    gotsport = row.get("evidence_source") == EVIDENCE_GOTSPORT
    if gotsport and judged:
        registration = clean_provider_id(row.get("gotsport_registration"))
        family = team_family(view, team_id)
        gotsport_id = view.reader.provider_ids["gotsport"]
        window = (view.reader.season_start.isoformat(), today.isoformat())
        games = [
            g
            for g in view.games(family)
            if g["provider_id"] == gotsport_id and window[0] <= g["game_date"] <= window[1]
        ]
        reason = hold_reason(row, judged, family, owners.get(registration), games, view.canonical, today)
        if reason:
            return LANE_CODES[reason[0]]
    if name_contradiction(row.get("team_name"), row["new_age_group"]):
        return "name contradicts"
    if write_matches(team, row.get("old_age_group")):
        return "would_pass" if gotsport else "own_name_unaffected"
    return MISS_BUCKETS[miss_result(team, row["new_age_group"])]


def lane_counts(plans: dict, view: View, decided: dict, today: date) -> list:
    """Rows each plan would write, each counted in the bucket of :func:`lane_bucket`, and its rows held
    for a same-named team in the new group, which the applier leaves out unless asked."""
    rows = []
    for lane, path in plans.items():
        plan = read_our_csv(path)
        selected = [
            {**row, "team_id_master": team_key(row["team_id_master"])}
            for row in plan
            if row.get("action") == "would_update"
        ]
        teams = view.reader.teams({row["team_id_master"] for row in selected})
        judged = {team_id for team_id, team in teams.items() if not team.get("is_deprecated")}
        checked = [
            row for row in selected if row["team_id_master"] in judged and needs_reused_id_check(row, decided)
        ]
        prefetch(view, [row["team_id_master"] for row in checked])
        registrations = {clean_provider_id(row.get("gotsport_registration")) for row in checked}
        owners = view.reader.alias_owners("gotsport", registrations)
        counts = Counter(lane_bucket(row, view, decided, owners, today) for row in selected)
        counts["rows_to_write"] = len(selected)
        counts["collisions"] = sum(1 for row in plan if row.get("action") == "would_update_collision")
        rows.append({"lane": lane, "plan": str(path), **{f: counts.get(f, 0) for f in LANE_FIELDS[2:]}})
    return rows


# --------------------------------------------------------------------------- crossings


@dataclass
class Changes:
    sides: dict = field(default_factory=dict)
    hidden: set = field(default_factory=set)
    unmerged: set = field(default_factory=set)
    new_teams: dict = field(default_factory=dict)

    @property
    def teams(self) -> set:
        return set(self.sides.values()) | self.unmerged


def changes_from(outcomes: Iterable[Outcome]) -> Changes:
    changes = Changes()
    for o in outcomes:
        if o.decision.verdict != rule.SETTLED or o.built is None:
            continue
        p = o.proposal
        target = p.target or f"new:{o.provider}:{p.moving_id}"
        if p.new_team:
            changes.new_teams[target] = p.new_team
        by_id = {f.game_id: f for f in o.built.case.fixtures_of(p.moving_id)}
        for game_id in p.games:
            changes.sides[(game_id, by_id[game_id].side)] = target
        changes.hidden |= set(p.hides)
        if p.path.revert:
            changes.unmerged.add(p.path.revert.deprecated)
    return changes


def eligible_counts(games: Iterable[dict], meta: dict, merge_map: dict, excluded: set) -> Counter:
    """Each team's games under the ranking loader's filters, once per game: both teams known with an
    age and a gender, merges resolved one hop as MergeResolver does, deprecated survivors dropped,
    excluded teams' games dropped on both sides, and no team playing itself."""
    counts = Counter()
    for g in games:
        home, away = g["home_team_master_id"], g["away_team_master_id"]
        if not (home and away) or g["home_score"] is None or g["away_score"] is None:
            continue
        if not (meta.get(home, (False,))[0] and meta.get(away, (False,))[0]):
            continue
        team_home, team_away = merge_map.get(home, home), merge_map.get(away, away)
        if team_home == team_away or team_home in excluded or team_away in excluded:
            continue
        for team in (team_home, team_away):
            if not meta.get(team, (False, False))[1]:
                counts[team] += 1
    return counts


def on_board(age_group) -> bool:
    return str(age_group or "").strip().lower() in AGE_GROUPS


def team_meta(sb) -> dict:
    """team -> (has an age and a gender, deprecated, on a public board), the first two read as the
    loader reads them."""
    out = {}
    for t in keyset(lambda: sb.table("teams").select("id,team_id_master,age_group,gender,is_deprecated")):
        age = re.search(r"[0-9]+", str(t["age_group"] or "").lower().lstrip("u"))
        gender = (t["gender"] or "").strip()
        out[t["team_id_master"]] = (bool(age) and bool(gender), bool(t["is_deprecated"]), on_board(t["age_group"]))
    return out


def expanded_exclusions(excluded: set, merge_map: dict) -> set:
    """The loader's exclusion list: each listed team's survivor and every row merged into it."""
    if not merge_map:
        return set(excluded)
    canonical = {merge_map.get(t, t) for t in excluded}
    return set(excluded) | canonical | {d for d, c in merge_map.items() if c in canonical}


def crossings(sb, today: date, loader: Callable, exclusions: Callable, changes: Changes) -> tuple:
    """(rows, games checked, teams apart from the loader only by games saved during the run) for
    teams on a public board crossing MIN_GAMES_PROVISIONAL once the settled cases are applied.
    Raises when the recount disagrees with the ranking loader for any other team."""
    from src.etl.glicko_config import GlickoConfig

    threshold = GlickoConfig.MIN_GAMES_PROVISIONAL
    # Scrapers stamp a naive local time that reads as UTC, hence the day's margin.
    started = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    loaded = loader(sb, today)
    merge_map = {
        m["deprecated_team_id"]: m["canonical_team_id"]
        for m in page(
            lambda: sb.table("team_merge_map").select("deprecated_team_id,canonical_team_id"), "deprecated_team_id"
        )
    }
    meta = team_meta(sb)
    listed = exclusions(sb)
    excluded = expanded_exclusions(listed, merge_map)
    after_merges = {d: c for d, c in merge_map.items() if d not in changes.unmerged}
    after_excluded = expanded_exclusions(listed, after_merges)
    first = (today - timedelta(days=365)).isoformat()
    counts, kept, seen = Counter(), [], 0
    watched = changes.teams | (excluded ^ after_excluded)

    def window():
        return (
            sb.table("games")
            .select(WINDOW_COLS)
            .gte("game_date", first)
            .lte("game_date", today.isoformat())
            .not_.is_("home_team_master_id", "null")
            .not_.is_("away_team_master_id", "null")
            .not_.is_("home_score", "null")
            .not_.is_("away_score", "null")
            .eq("is_excluded", False)
        )

    for g in keyset(window):
        seen += 1
        counts.update(eligible_counts([g], meta, merge_map, excluded))
        if (
            g["id"] in changes.hidden
            or (g["id"], "home") in changes.sides
            or (g["id"], "away") in changes.sides
            or g["home_team_master_id"] in watched
            or g["away_team_master_id"] in watched
            or merge_map.get(g["home_team_master_id"]) in watched
            or merge_map.get(g["away_team_master_id"]) in watched
        ):
            kept.append(g)
    disagree = {t for t in set(counts) | set(loaded) if counts.get(t, 0) != loaded.get(t, 0)}
    saved = saved_during_run(sb, disagree, merge_map, first, today, started)
    unexplained = {t for t in disagree if abs(counts.get(t, 0) - loaded.get(t, 0)) > saved.get(t, 0)}
    if unexplained:
        sample = ", ".join(sorted(unexplained)[:5])
        raise RuntimeError(f"the recount disagrees with the ranking loader for {len(unexplained)} teams ({sample})")

    after_meta = dict(meta)
    after_meta.update((t, (True, False, on_board(new.age_group))) for t, new in changes.new_teams.items())
    after_meta.update(
        (t, (meta[t][0], False, meta[t][2]) if t in meta else (False, False, False)) for t in changes.unmerged
    )
    moved = []
    for g in kept:
        if g["id"] in changes.hidden:
            continue
        g = dict(g)
        for side in ("home", "away"):
            g[f"{side}_team_master_id"] = changes.sides.get((g["id"], side), g[f"{side}_team_master_id"])
        moved.append(g)
    before = eligible_counts(kept, meta, merge_map, excluded)
    after = eligible_counts(moved, after_meta, after_merges, after_excluded)
    rows = []
    for team in sorted(set(before) | set(after)):
        old = counts.get(team, 0)
        new = old - before.get(team, 0) + after.get(team, 0)
        if (old < threshold) != (new < threshold) and after_meta.get(team, (False, False, False))[2]:
            rows.append(
                {
                    "team_id_master": team,
                    "games_before": old,
                    "games_after": new,
                    "direction": "gains a rank" if new >= threshold else "loses its rank",
                }
            )
    return rows, seen, len(disagree)


def saved_during_run(sb, teams: set, merge_map: dict, first: str, today: date, started: str) -> Counter:
    """Each of `teams`' window games saved or scored since `started`: an import running between
    the loader's read and the recount explains a difference of up to that many games."""
    raw = {d for d, c in merge_map.items() if c in teams} | set(teams)
    touched = defaultdict(set)
    for column in ("created_at", "scraped_at"):
        for side in ("home_team_master_id", "away_team_master_id"):
            for batch in batched(sorted(raw)):
                rows = page(
                    lambda b=batch, s=side, c=column: (
                        sb.table("games")
                        .select(WINDOW_COLS)
                        .in_(s, b)
                        .gte("game_date", first)
                        .lte("game_date", today.isoformat())
                        .gte(c, started)
                    ),
                    "id",
                )
                for g in rows:
                    for t in (g["home_team_master_id"], g["away_team_master_id"]):
                        if t and merge_map.get(t, t) in teams:
                            touched[merge_map.get(t, t)].add(g["id"])
    return Counter({team: len(ids) for team, ids in touched.items()})


def ranking_loader(sb, today: date) -> dict:
    """Each team's eligible games as the ranking loader returns them on `today`, once per game."""
    import pandas as pd

    from src.rankings.data_adapter import fetch_games_for_rankings
    from src.utils.merge_resolver import MergeResolver

    frame = asyncio.run(fetch_games_for_rankings(sb, today=pd.Timestamp(today), merge_resolver=MergeResolver(sb)))
    if frame.empty:
        return {}
    counts = frame.groupby("team_id")["id"].nunique()
    return {str(team): int(n) for team, n in counts.items()}


def ranking_exclusions(sb) -> set:
    from src.rankings.data_adapter import fetch_excluded_team_ids

    return fetch_excluded_team_ids(sb)


# --------------------------------------------------------------------------- the run


@dataclass
class Report:
    hand: list = field(default_factory=list)
    triage: list = field(default_factory=list)
    cases: list = field(default_factory=list)
    lanes: list = field(default_factory=list)
    crossings: list = field(default_factory=list)
    games_checked: int = 0
    saved_during_run: int = 0
    unread: list = field(default_factory=list)
    tgs_failed_events: list = field(default_factory=list)
    gotsport_reads: int = 0


def case_row(o: Outcome, ranked: set) -> dict:
    p, d = o.proposal, o.decision
    team = o.built.case.team if o.built else None
    statement = o.built.case.statements.get(o.pid) if o.built else None
    return {
        "source": o.source,
        "provider": o.provider,
        "provider_team_id": o.pid,
        "team_id_master": o.team_id,
        "team_name": team.name if team else "",
        "ranked": bool(team and team.team_id in ranked),
        "verdict": d.verdict,
        "path": d.path,
        "moving_id": d.moving_id or "",
        "reasons": "; ".join(d.reasons),
        "provider_name": statement.name if statement else "",
        "target": p.target or "",
        "new_team_name": p.new_team.name if p.new_team else "",
        "new_team_age_group": p.new_team.age_group if p.new_team else "",
        "games_to_move": len(p.games),
        "hides": len(p.hides),
        "target_holds": len(p.target_holds),
        "rename": p.rename or "",
        "ages_decline": p.ages_decline,
        "merge_candidates": ";".join(p.merge_candidates),
        "revert_merge": f"{p.path.revert.deprecated}->{p.path.revert.survivor}" if p.path.revert else "",
    }


def scan(
    sb,
    today: date,
    *,
    input_root: Path,
    cleanup_root: Optional[Path],
    gotsport: GotSportStatements,
    tgs: TgsStatements,
    loader: Optional[Callable] = None,
    exclusions: Optional[Callable] = None,
) -> Report:
    reader = Reader(sb, today)
    decided = load_owner_decisions(sb)
    evaluator = Evaluator(gotsport, tgs, decided)
    report = Report()
    stage("rebuilding the hand fixes")
    report.hand = replay_hand_fixes(reader, evaluator, input_root)

    live = View(reader)
    ranked = reader.ranked()
    outcomes: dict = {}
    relabel_roots = (input_root, *([cleanup_root / "exports"] if cleanup_root else []))
    stage("reading the age lanes' younger relabels")
    relabels = kept_relabels(live, relabelled_teams(relabel_roots, reader, live.canonical), today)
    relabel_of = {live.canonical(t): old for t, old in relabels.items()}
    relabelled = set(relabel_of)

    def run(source, code, pid, team_id, **kw):
        """Each id on a team is judged once, whichever source reaches it first, with the team's
        younger relabel since Aug 1 as its evidence."""
        if not pid or not team_id:
            return None
        team = live.canonical(team_id)
        key = (code, pid, team)
        if key not in outcomes:
            outcomes[key] = evaluator.evaluate(
                source, live, code, pid, team_id, today, relabel=relabel_of.get(team), **kw
            )
        return outcomes[key]

    def ranked_first(items, team_of):
        return sorted(items, key=lambda item: live.canonical(team_of(item)) not in ranked)

    triage_files = sorted(input_root.glob(TRIAGE_GLOB))
    if triage_files:
        rows = [{k: csv_unsafe(v) for k, v in row.items()} for row in read_csv(triage_files[-1])]
        rows = [row for row in rows if row["class"] in ("reused_id", "relabel")]
        stage(f"the 2026-11-23 triage: {len(rows):,} rows")
        prefetch(live, [row["team_id_master"] for row in rows])
        pairs = [(row["team_id_master"], clean_provider_id(row["provider_team_id"])) for row in rows]
        linked = still_linked(live, pairs)
        for row in rows:
            pid, name = clean_provider_id(row["provider_team_id"]), row.get("gotsport_team_name") or ""
            team = live.team(live.canonical(row["team_id_master"])) or {}
            if (row["team_id_master"], pid) not in linked:
                status = NOT_LINKED
            elif _group(team.get("age_group")) != _group(row.get("stored_age_group")):
                status = RELABELLED_SINCE
            else:
                status = JUDGED
            if status != JUDGED:
                report.triage.append(
                    {
                        "team_id_master": row["team_id_master"],
                        "provider_team_id": row["provider_team_id"],
                        "triage_class": row["class"],
                        "status": status,
                        "verdict": "",
                        "agrees": "",
                        "also_relabelled": live.canonical(row["team_id_master"]) in relabelled,
                        "reasons": "",
                    }
                )
                continue
            o = run("triage", "gotsport", pid, row["team_id_master"], pre_read_name=name)
            verdict = o.decision.verdict if o else rule.UNEVALUATED
            raised = verdict in (rule.SETTLED, rule.UNSETTLED)
            agrees = "" if verdict == rule.UNEVALUATED else (raised if row["class"] == "reused_id" else not raised)
            report.triage.append(
                {
                    "team_id_master": row["team_id_master"],
                    "provider_team_id": row["provider_team_id"],
                    "triage_class": row["class"],
                    "status": JUDGED,
                    "verdict": verdict,
                    "agrees": agrees,
                    "also_relabelled": live.canonical(row["team_id_master"]) in relabelled,
                    "reasons": "; ".join(o.decision.reasons) if o else "",
                }
            )
    logged = ranked_first(reconcile_candidates(input_root, reader), lambda c: c[0])
    linked = still_linked(live, [(team_id, pid) for team_id, pid, _ in logged])
    stage(
        f"GotSport reconcile logs: {len(logged):,} teams whose logged name names another squad, "
        f"{len(logged) - len(linked):,} of them no longer linked to the id"
    )
    logged = [c for c in logged if (c[0], c[1]) in linked]
    prefetch(live, [team_id for team_id, _, _ in logged])
    for team_id, pid, name in logged:
        run("reconcile log", "gotsport", pid, team_id, pre_read_name=name)
    stage("same-provider clash pairs since Aug 1")
    pairs = clash_pairs(reader, live)
    stage(f"  {len(pairs):,} ids in clash pairs")
    prefetch(live, [team_id for team_id, _, _ in pairs])
    linked = {
        (team_id, code, pid)
        for code in PROVIDERS
        for team_id, pid in still_linked(live, [(t, pid) for t, c, pid in pairs if c == code], code)
    }
    linked_per_team = Counter((team_id, code) for team_id, code, _ in linked)
    for team_id, code, pid in pairs:
        if (team_id, code, pid) not in linked:
            continue
        team = live.team(team_id) or {}
        own = code == reader.provider_codes.get(team.get("provider_id")) and pid == clean_provider_id(
            team.get("provider_team_id")
        )
        if own and linked_per_team[(team_id, code)] > 1:
            continue
        run("clash pair", code, pid, team_id)
    stage(f"relabelled teams kept: {len(relabels):,}")
    for team_id, _ in ranked_first(relabels.items(), lambda r: r[0]):
        family = live.family(team_id)
        for alias in live.aliases_on(family):
            if reader.provider_codes.get(alias["provider_id"]) == "gotsport":
                run("relabelled", "gotsport", clean_provider_id(alias["provider_team_id"]), team_id)
    stage("TGS flights of recently imported events")
    flight_ids, report.tgs_failed_events = tgs_flight_ids(reader, tgs)
    prefetch(live, [team_id for team_id, _, _ in flight_ids])
    for team_id, pid, name in flight_ids:
        run("TGS flights", "tgs", pid, team_id, pre_read_name=name)

    settle_claims(outcomes, evaluator, live)
    report.cases = [case_row(o, ranked) for o in outcomes.values()]
    report.unread = evaluator.unread
    report.gotsport_reads = gotsport.reads
    report.lanes = lane_counts(latest_plans(input_root, cleanup_root), live, decided, today)
    stage("ranking crossings: the ranking loader, then the recount")
    report.crossings, report.games_checked, report.saved_during_run = crossings(
        sb, today, loader or ranking_loader, exclusions or ranking_exclusions, changes_from(outcomes.values())
    )
    return report


def write_rows(path: Path, fields: tuple, rows: list, text_fields=()) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(fields))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_safe(v) if k in text_fields and isinstance(v, str) else v for k, v in row.items()})


def print_summary(report: Report, offline: bool, limit: int) -> None:
    hand = Counter(r["outcome"] for r in report.hand)
    print("=== Handed-over provider ids: the rule measured (read-only) ===")
    print(f"Hand fixes of 2026-12-09/10: {len(report.hand):,} ids")
    for outcome in ("matched", "miss", "unevaluated", "unrebuildable"):
        print(f"  {outcome:14s} {hand.get(outcome, 0):>5,}")
    reasons = Counter(r["detail"].split(":")[0] for r in report.hand if r["outcome"] == "miss")
    for reason, n in reasons.most_common(8):
        print(f"    miss: {reason[:90]}  ({n})")
    agree = Counter((r["triage_class"], r["agrees"]) for r in report.triage if r["status"] == JUDGED)
    status = Counter((r["triage_class"], r["status"]) for r in report.triage)
    print("\n2026-11-23 triage, agreement only (its labels were never reviewed):")
    for cls in ("reused_id", "relabel"):
        print(
            f"  {cls:10s} still as triaged {status.get((cls, JUDGED), 0):>4,}: agree {agree.get((cls, True), 0):>4,},"
            f" disagree {agree.get((cls, False), 0):>4,}, unevaluated {agree.get((cls, ''), 0):>4,}"
        )
        print(
            f"  {'':10s} {RELABELLED_SINCE} {status.get((cls, RELABELLED_SINCE), 0):>4,};"
            f" {NOT_LINKED} {status.get((cls, NOT_LINKED), 0):>4,}"
        )
    also = sum(1 for r in report.triage if r["also_relabelled"])
    print(f"  {also:,} triage rows are also relabelled teams, which raise a case by construction")
    print("\nLive cases by provider and source:")
    table = Counter((r["provider"], r["source"], r["verdict"]) for r in report.cases)
    for provider, source in sorted({(r["provider"], r["source"]) for r in report.cases}):
        cells = "  ".join(
            f"{v} {table.get((provider, source, v), 0):>5,}"
            for v in (rule.SETTLED, rule.UNSETTLED, rule.NONE, rule.UNEVALUATED)
        )
        print(f"  {provider:9s} {source:14s} {cells}")
    by_path = Counter(r["path"] for r in report.cases if r["verdict"] == rule.SETTLED)
    print(
        f"  settled by its own name and band {by_path.get(rule.NAME_AND_BAND, 0):,},"
        f" by a clash with another id {by_path.get(rule.CLASH, 0):,}"
    )
    reads = "saved answers, offline" if offline else f"limit {limit:,}"
    print(f"\nGotSport reads: {report.gotsport_reads:,} ({reads}); unread cases: {len(report.unread):,}")
    print("  The counts above cover only the cases that were read.")
    if offline:
        print("  Offline: every TGS case is unevaluated and the TGS flights source did not run.")
    if report.tgs_failed_events:
        print(f"  TGS events not read in full: {len(report.tgs_failed_events):,}")
    print("\nAge-lane plans, rows the age applier would not write, by the first reason that applies:")
    for r in report.lanes:
        held = ", ".join(f"{h} {r[h]:,}" for h in LANE_OUTCOMES if r[h]) or "none held back"
        print(f"  {r['lane']:18s} {r['rows_to_write']:>6,} to write; {held}")
        print(
            f"  {'':18s} own name, unaffected {r['own_name_unaffected']:,}; would pass {r['would_pass']:,};"
            f" left out for a same-named team in the new group {r['collisions']:,}"
        )
    gains = sum(1 for r in report.crossings if r["direction"] == "gains a rank")
    print(f"\nIf every settled live case were applied ({report.games_checked:,} games checked):")
    print(
        f"  the recount matched the ranking loader, {report.saved_during_run:,} teams apart only by games saved"
        " during the run"
    )
    print(f"  {gains:,} teams would gain a published rank and {len(report.crossings) - gains:,} would lose one")


def today_utc() -> date:
    """The ranking loader's day: it windows games on the UTC date."""
    return datetime.now(timezone.utc).date()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--input-root",
        type=Path,
        default=ROOT / "data" / "exports",
        help="the exports folder holding the hand fixes' logs, reconcile logs and plans",
    )
    ap.add_argument(
        "--cleanup-root", type=Path, default=Path.home() / "pitchrank-cleanup-runs", help="the weekly cleanup's folder"
    )
    ap.add_argument("--gotsport-limit", type=int, default=600, help="most GotSport reads, 3 seconds apart")
    ap.add_argument("--offline", action="store_true", help="read saved GotSport answers and no TGS")
    ap.add_argument("--out-dir", default=None, help="default data/exports/reused_ids_measure_<stamp>")
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else ROOT / "data" / "exports" / f"reused_ids_measure_{stamp}"
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    from scripts.reconcile_tgs_scores import _get_json
    from scripts.scrape_tgs_event import BASE, get_games_for_flight

    if args.offline:
        saved = json.loads((args.input_root / SAVED_GOTSPORT).read_text(encoding="utf-8"))
        gotsport = GotSportStatements(0, saved=saved)
    else:
        from scripts.discover_teams_from_opponents import GotSportResolver

        gotsport = GotSportStatements(args.gotsport_limit, resolver=GotSportResolver())
    tgs = TgsStatements(_get_json, get_games_for_flight, BASE, offline=args.offline)
    report = scan(
        get_client(),
        today_utc(),
        input_root=args.input_root,
        cleanup_root=args.cleanup_root,
        gotsport=gotsport,
        tgs=tgs,
    )

    write_rows(out_dir / "hand_fixes.csv", HAND_FIELDS, report.hand, ("rule_new_team", "detail"))
    write_rows(out_dir / "triage_agreement.csv", TRIAGE_FIELDS, report.triage, ("provider_team_id", "reasons"))
    write_rows(
        out_dir / "cases.csv",
        CASE_FIELDS,
        report.cases,
        ("team_name", "provider_name", "new_team_name", "rename", "reasons"),
    )
    write_rows(out_dir / "age_lanes.csv", LANE_FIELDS, report.lanes)
    write_rows(out_dir / "crossings.csv", CROSSING_FIELDS, report.crossings)
    write_rows(
        out_dir / "unread.csv",
        ("source", "provider", "provider_team_id", "team_id_master"),
        [dict(zip(("source", "provider", "provider_team_id", "team_id_master"), u)) for u in report.unread],
    )
    print_summary(report, args.offline, args.gotsport_limit)
    print(f"\nwrote {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
