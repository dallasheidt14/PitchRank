#!/usr/bin/env python3
"""
Auto-match unknown opponents exported from partial-linked games.

Pipeline:
1) Read aggregate CSV from export_unknown_opponents.py
2) Build unknown team profile (optionally resolve GotSport team details)
3) Score candidates using Step-3-style logic (score_team_pair)
4) Classify into auto/review/no_match buckets
5) Optional --execute:
   - upsert team_alias_map
   - backfill missing home/away team_master_id in games

Examples:
    python3 scripts/auto_match_unknown_opponents.py --input data/exports/unknown_opponents_*.csv
    python3 scripts/auto_match_unknown_opponents.py --input ... --provider gotsport --limit 500
    python3 scripts/auto_match_unknown_opponents.py --input ... --execute --auto-threshold 0.97
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from dotenv import load_dotenv

from supabase import create_client

# Ensure sibling scripts are importable when invoked from repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.append(str(Path(__file__).resolve().parent.parent))

# Reuse existing queue/step-3 matching logic
from find_fuzzy_duplicate_teams import score_team_pair
from find_queue_matches import (
    UNMATCHABLE_AGE_GROUP,
    extract_age_group,
    extract_gender,
    has_protected_division,
)

from src.utils.age_group import normalize_age_group
from src.utils.gotsport_team_details import TeamDetailsPacer
from src.utils.placeholder_team_names import PLACEHOLDER_TEAM_NAME
from src.utils.provider_ids import is_blank_provider_id
from src.utils.second_squad_guard import second_squad_block
from src.utils.team_association_map import to_state_code
from src.utils.team_name_utils import squad_labels_differ, u19_shared_year_ambiguous

# A report row's block_reason: the second-squad rule that refused or held its id.
SECOND_SQUAD = "second_squad"
SECOND_SQUAD_SAME_RUN = "second_squad_same_run"
SECOND_SQUAD_CHECK_FAILED = "second_squad_check_failed"


def _execute_with_retry(query_func, max_retries: int = 3, base_delay: float = 1.0):
    """Execute a Supabase query with exponential backoff on transient HTTP errors."""
    last_exception = None
    for attempt in range(max_retries + 1):
        try:
            return query_func()
        except Exception as e:
            last_exception = e
            err_msg = str(e).lower()
            is_transient = (
                "remoteprotocolerror" in type(e).__name__.lower()
                or "connectionterminated" in err_msg
                or "remoteprotocolerror" in err_msg
                or ("connection" in err_msg and "closed" in err_msg)
            )
            if not is_transient or attempt >= max_retries:
                raise
            delay = base_delay * (2**attempt)
            print(f"  [retry {attempt + 1}/{max_retries}] Transient HTTP error, retrying in {delay:.1f}s: {e}")
            time.sleep(delay)
    raise last_exception  # unreachable, but satisfies type checkers


def load_env() -> None:
    env_local = Path(".env.local")
    if env_local.exists():
        load_dotenv(env_local, override=True)
    else:
        load_dotenv()


def get_supabase():
    supabase_url = os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL")
    supabase_key = (
        os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SERVICE_KEY") or os.getenv("SUPABASE_KEY")
    )
    if not supabase_url or not supabase_key:
        raise ValueError(
            "Missing Supabase credentials. "
            "Need SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY/SUPABASE_SERVICE_KEY/SUPABASE_KEY."
        )
    return create_client(supabase_url, supabase_key)


def _to_gender_full(v: Optional[str]) -> Optional[str]:
    if not v:
        return None
    s = str(v).strip().lower()
    if s in {"male", "m", "boys", "boy", "b"}:
        return "Male"
    if s in {"female", "f", "girls", "girl", "g"}:
        return "Female"
    return None


class GotSportResolver:
    BASE_URL = "https://system.gotsport.com/api/v1/team_ranking_data/team_details"

    def __init__(self, timeout: int = 15, pacer: Optional[TeamDetailsPacer] = None):
        self.timeout = timeout
        self.session = requests.Session()
        self.pacer = pacer or TeamDetailsPacer()
        self.cache: Dict[str, Dict[str, str]] = {}

    def resolve(self, provider_team_id: str) -> Dict[str, str]:
        key = str(provider_team_id).strip()
        if not key:
            return {}
        if key in self.cache:
            return self.cache[key]
        try:
            response = self.pacer.get(
                self.session,
                self.BASE_URL,
                params={"team_id": key},
                timeout=self.timeout,
            )
            if response.status_code == 404:
                # "Can not find team" is a permanent answer, so cache it.
                self.cache[key] = {}
                return {}
            response.raise_for_status()
            payload = response.json() if response.content else {}
            if not isinstance(payload, dict):
                payload = {}
        except Exception:
            # A WAF block, timeout or 429 says nothing about this team, so it is
            # not cached; a later row retries unless the pacer has stopped lookups.
            return {}

        # team_details has no full_name, state, age or gender key; the real fields
        # are team_association, display_age_group and display_gender.
        resolved = {
            "unknown_team_name": str(payload.get("name") or "").strip(),
            "unknown_club_name": str(payload.get("club_name") or "").strip(),
            "unknown_state": to_state_code(payload.get("team_association")) or "",
            "unknown_age": str(payload.get("display_age_group") or "").strip(),
            "unknown_gender": str(payload.get("display_gender") or "").strip(),
        }
        self.cache[key] = resolved
        return resolved


@dataclass
class UnknownProfile:
    team_name: str
    club_name: str
    age_group: Optional[str]
    gender: Optional[str]
    state_code: Optional[str]


def build_unknown_profile(row: Dict[str, str], resolver: Optional[GotSportResolver]) -> UnknownProfile:
    provider_code = (row.get("provider_code") or "").strip().lower()
    unknown_provider_team_id = (row.get("unknown_provider_team_id") or "").strip()

    # Start with CSV fields
    full_name = (row.get("unknown_team_full_name") or "").strip()
    short_name = (row.get("unknown_team_name") or "").strip()
    club_name = (row.get("unknown_club_name") or "").strip()
    state = (row.get("unknown_state") or "").strip()
    age_group = normalize_age_group(row.get("unknown_age"))
    gender = _to_gender_full(row.get("unknown_gender"))

    # Optional resolver backfill.
    if resolver and provider_code == "gotsport" and unknown_provider_team_id:
        resolved = resolver.resolve(unknown_provider_team_id)
        short_name = short_name or resolved.get("unknown_team_name", "")
        club_name = club_name or resolved.get("unknown_club_name", "")
        state = state or resolved.get("unknown_state", "")
        age_group = age_group or normalize_age_group(resolved.get("unknown_age"))
        gender = gender or _to_gender_full(resolved.get("unknown_gender"))

    # Prefer full_name for fuzzy matching, then short_name
    name = full_name or short_name or PLACEHOLDER_TEAM_NAME

    # Parse the team's own name before reaching for the team it played. A cohort
    # written in the name describes this team; the opponent's describes a
    # fixture, and same-age is a convention rather than a rule.
    # Both parsers read `details` only as a fallback for the value each call is
    # already guarded on, so there is nothing for them to read.
    if not age_group:
        parsed = extract_age_group(name, {})
        # UNMATCHABLE_AGE_GROUP survives the fold: it exists so a name yielding no
        # real cohort keeps the age filter on in fetch_candidates. Normalizing it
        # to None would drop that filter and search every cohort instead.
        age_group = parsed if parsed == UNMATCHABLE_AGE_GROUP else normalize_age_group(parsed)
    if not gender:
        gender = _to_gender_full(extract_gender(name, {}))

    # Last resort: known-side context from the export row.
    if not age_group:
        age_group = normalize_age_group(row.get("top_known_team_age_group"))
    if not gender:
        gender = _to_gender_full(row.get("top_known_team_gender"))
    if not state:
        state = (row.get("top_known_team_state") or "").strip()

    return UnknownProfile(
        team_name=name,
        club_name=club_name,
        age_group=age_group,
        gender=gender,
        state_code=state.upper() if state else None,
    )


def fetch_candidates(
    supabase,
    profile: UnknownProfile,
    strict_club: bool,
    max_candidates: int,
    cache: Dict[Tuple, List[Dict]],
) -> List[Dict]:
    key = (
        profile.club_name.lower(),
        profile.age_group or "",
        profile.gender or "",
        profile.state_code or "",
        strict_club,
        max_candidates,
    )
    if key in cache:
        return cache[key]

    # Base query
    query = (
        supabase.table("teams")
        .select("team_id_master,team_name,club_name,age_group,gender,state_code,is_deprecated")
        .eq("is_deprecated", False)
    )

    if profile.gender:
        query = query.ilike("gender", profile.gender)
    if profile.age_group:
        age = profile.age_group.upper()
        query = query.or_(f"age_group.eq.{age},age_group.eq.{age.lower()},age_group.eq.{age.upper()}")
    if profile.state_code:
        query = query.eq("state_code", profile.state_code)

    # Club-first narrowing
    candidates: List[Dict] = []
    if profile.club_name:
        club_q = query.ilike("club_name", profile.club_name)
        candidates = _execute_with_retry(lambda q=club_q: q.limit(max_candidates).execute()).data or []

    if strict_club and profile.club_name:
        cache[key] = candidates
        return candidates

    # Fallback broader query if strict club off and club-specific results are sparse.
    if not candidates:
        candidates = _execute_with_retry(lambda q=query: q.limit(max_candidates).execute()).data or []

    cache[key] = candidates
    return candidates


def guarded_row(provider_id: str, unknown_provider_team_id: str, guard_provider_id: Optional[str]) -> bool:
    """Whether the second-squad check covers a row."""
    return (
        bool(guard_provider_id)
        and provider_id == guard_provider_id
        and not is_blank_provider_id(unknown_provider_team_id)
    )


def match_row(
    row: Dict[str, str],
    supabase,
    resolver: Optional[GotSportResolver],
    strict_club: bool,
    max_candidates: int,
    auto_threshold: float,
    review_threshold: float,
    candidate_cache: Dict[Tuple, List[Dict]],
    provider_id: str = "",
    guard_provider_id: Optional[str] = None,
    decision_day: Optional[date] = None,
) -> Dict[str, object]:
    """Classify one export row. A row of `guard_provider_id` is not proposed for a team that
    is playing this season, as of `decision_day`, under another id of that provider."""
    profile = build_unknown_profile(row, resolver)

    if has_protected_division(profile.team_name):
        return {
            "action": "skip_protected_division",
            "best_score": 0.0,
            "best_match": None,
            "profile": profile,
            "candidate_count": 0,
            "block_reason": "",
        }

    candidates = fetch_candidates(
        supabase=supabase,
        profile=profile,
        strict_club=strict_club,
        max_candidates=max_candidates,
        cache=candidate_cache,
    )

    best = None
    best_score = 0.0
    unknown_team = {"team_name": profile.team_name, "club_name": profile.club_name}

    for candidate in candidates:
        # continue, not demote: another squad of the club must not block this squad's own row,
        # and with none left the row is a no-match, which discovery turns into its own team.
        if squad_labels_differ(profile.team_name, candidate["team_name"], profile.club_name, candidate["club_name"]):
            continue
        score = score_team_pair(unknown_team, candidate)
        if score is None:
            continue
        if score > best_score:
            best_score = score
            best = candidate

    if not best:
        action = "no_match"
    elif best_score >= auto_threshold:
        action = "auto_link"
    elif best_score >= review_threshold:
        action = "review"
    else:
        action = "no_match"

    if action == "auto_link" and u19_shared_year_ambiguous(profile.team_name, best["team_name"], best["age_group"]):
        action = "review"

    block_reason = ""
    unknown_pid = (row.get("unknown_provider_team_id") or "").strip()
    if action == "auto_link" and guarded_row(provider_id, unknown_pid, guard_provider_id):
        # no_match, not the next-best candidate: a team already playing under another id is
        # this squad's best match, so the id is its own team, which discovery creates.
        try:
            other_id = second_squad_block(
                supabase,
                best["team_id_master"],
                provider_id,
                unknown_pid,
                decision_day,
                execute=_execute_with_retry,
            )
        except Exception as exc:
            # Held, not linked: the next run's export proposes the id again.
            print(f"  Second-squad check could not run ({type(exc).__name__}); row held for the next run")
            action, block_reason = "review", SECOND_SQUAD_CHECK_FAILED
        else:
            if other_id:
                action, block_reason = "no_match", SECOND_SQUAD

    return {
        "action": action,
        "best_score": best_score,
        "best_match": best,
        "profile": profile,
        "candidate_count": len(candidates),
        "block_reason": block_reason,
    }


def settle_second_squads(report_rows: List[Dict[str, object]], guard_provider_id: str) -> None:
    """Give each id the second-squad check refused or held one answer across its report rows.

    The export writes a row per id per missing side, and a field the provider left blank is
    borrowed from each row's own known opponent, so an id's rows can reach different teams.
    Due diligence reads the auto_link rows and discovery the no_match rows, so a refusal on
    one row would not otherwise stop the id being linked, or given a team, through another.
    """
    rows = [r for r in report_rows if guarded_row(r["provider_id"], r["unknown_provider_team_id"], guard_provider_id)]

    # Neither id's games are filed under the team yet, so the per-row check cannot see the
    # other, and at most one of them is that team's own new id, so each is refused. A row
    # whose check could not run is still a proposal for its team.
    proposed_for = defaultdict(set)
    for r in rows:
        if r["action"] == "auto_link" or r["block_reason"] == SECOND_SQUAD_CHECK_FAILED:
            proposed_for[r["matched_team_id_master"]].add(r["unknown_provider_team_id"])
    for r in rows:
        if r["action"] == "auto_link" and len(proposed_for[r["matched_team_id_master"]]) > 1:
            r["action"], r["block_reason"] = "no_match", SECOND_SQUAD_SAME_RUN

    rows_of = defaultdict(list)
    for r in rows:
        rows_of[r["unknown_provider_team_id"]].append(r)
    for id_rows in rows_of.values():
        reasons = [r["block_reason"] for r in id_rows if r["block_reason"]]
        if SECOND_SQUAD_CHECK_FAILED in reasons:
            # review on every row, a plain no_match included, or discovery would create the team.
            for r in id_rows:
                r["action"], r["block_reason"] = "review", SECOND_SQUAD_CHECK_FAILED
        elif reasons:
            for r in id_rows:
                if r["action"] == "auto_link":
                    r["action"], r["block_reason"] = "no_match", reasons[0]


def execute_auto_link(
    supabase,
    provider_id: str,
    provider_code: str,
    unknown_provider_team_id: str,
    missing_side: str,
    match_team_id: str,
    match_score: float,
) -> Tuple[str, int]:
    # Check existing alias first for safety.
    existing = (
        _execute_with_retry(
            lambda: (
                supabase.table("team_alias_map")
                .select("id,team_id_master")
                .eq("provider_id", provider_id)
                .eq("provider_team_id", unknown_provider_team_id)
                .limit(1)
                .execute()
            )
        ).data
        or []
    )
    if existing and existing[0].get("team_id_master") != match_team_id:
        return "alias_conflict", 0

    # Upsert alias mapping
    _execute_with_retry(
        lambda: (
            supabase.table("team_alias_map")
            .upsert(
                {
                    "provider_id": provider_id,
                    "provider_team_id": unknown_provider_team_id,
                    "team_id_master": match_team_id,
                    "match_method": "fuzzy_auto",
                    "match_confidence": float(f"{match_score:.4f}"),
                    "review_status": "approved",
                },
                on_conflict="provider_id,provider_team_id",
            )
            .execute()
        )
    )

    # Backfill missing side only.
    if missing_side == "home":
        update = _execute_with_retry(
            lambda: (
                supabase.table("games")
                .update({"home_team_master_id": match_team_id})
                .eq("provider_id", provider_id)
                .eq("home_provider_id", unknown_provider_team_id)
                .is_("home_team_master_id", "null")
                .execute()
            )
        )
    else:
        update = _execute_with_retry(
            lambda: (
                supabase.table("games")
                .update({"away_team_master_id": match_team_id})
                .eq("provider_id", provider_id)
                .eq("away_provider_id", unknown_provider_team_id)
                .is_("away_team_master_id", "null")
                .execute()
            )
        )
    updated_rows = len(update.data or [])
    return "linked", updated_rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-match unknown opponents from export CSV")
    parser.add_argument("--input", required=True, help="Aggregate CSV from export_unknown_opponents.py")
    parser.add_argument("--provider", default=None, help="Optional provider code filter")
    parser.add_argument("--limit", type=int, default=None, help="Limit rows processed from input CSV")
    parser.add_argument("--auto-threshold", type=float, default=0.95, help="Score threshold for auto-link")
    parser.add_argument("--review-threshold", type=float, default=0.90, help="Score threshold for review bucket")
    parser.add_argument("--strict-club", action="store_true", help="Require exact club filtering when club is known")
    parser.add_argument("--max-candidates", type=int, default=120, help="Max team candidates per unknown row")
    parser.add_argument(
        "--resolve-gotsport-details", action="store_true", help="Fetch missing unknown team details from GotSport API"
    )
    parser.add_argument("--execute", action="store_true", help="Apply auto_link rows (alias + backfill)")
    parser.add_argument(
        "--output",
        default=None,
        help="Output report CSV path (default: data/exports/unknown_opponent_match_report_<timestamp>.csv)",
    )
    args = parser.parse_args()

    if args.review_threshold > args.auto_threshold:
        raise ValueError("--review-threshold cannot be greater than --auto-threshold")

    load_env()
    supabase = get_supabase()

    providers = _execute_with_retry(lambda: supabase.table("providers").select("id,code,name").execute()).data or []
    code_to_id = {p["code"]: p["id"] for p in providers}
    guard_provider_id = code_to_id.get("gotsport")
    if not guard_provider_id:
        raise ValueError("providers has no gotsport row, so the second-squad check cannot run")

    provider_filter = args.provider.lower() if args.provider else None
    if provider_filter and provider_filter not in code_to_id:
        raise ValueError(f"Unknown provider code: {provider_filter}")

    # Read input rows
    with open(args.input, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = [r for r in reader]

    if provider_filter:
        rows = [r for r in rows if (r.get("provider_code") or "").strip().lower() == provider_filter]
    if args.limit:
        rows = rows[: args.limit]

    resolver = GotSportResolver() if args.resolve_gotsport_details else None
    candidate_cache: Dict[Tuple, List[Dict]] = {}
    decision_day = date.today()

    report_rows: List[Dict[str, object]] = []
    stats = {
        "total": 0,
        "auto_link": 0,
        "review": 0,
        "no_match": 0,
        "skip_protected_division": 0,
        "executed_linked": 0,
        "executed_conflict": 0,
        "games_backfilled": 0,
    }

    for idx, row in enumerate(rows, start=1):
        provider_code = (row.get("provider_code") or "").strip().lower()
        provider_id = (row.get("provider_id") or "").strip() or code_to_id.get(provider_code, "")
        unknown_pid = (row.get("unknown_provider_team_id") or "").strip()
        missing_side = (row.get("missing_side") or "").strip().lower()

        result = match_row(
            row=row,
            supabase=supabase,
            resolver=resolver,
            strict_club=args.strict_club,
            max_candidates=args.max_candidates,
            auto_threshold=args.auto_threshold,
            review_threshold=args.review_threshold,
            candidate_cache=candidate_cache,
            provider_id=provider_id,
            guard_provider_id=guard_provider_id,
            decision_day=decision_day,
        )

        action = result["action"]
        best_score = float(result["best_score"])
        best_match = result["best_match"]
        profile: UnknownProfile = result["profile"]  # type: ignore[assignment]
        candidate_count = int(result["candidate_count"])

        stats["total"] += 1
        if action in stats:
            stats[action] += 1

        exec_status = "dry_run"
        updated_rows = 0

        if (
            args.execute
            and action == "auto_link"
            and best_match
            and provider_id
            and unknown_pid
            and missing_side in {"home", "away"}
        ):
            exec_status, updated_rows = execute_auto_link(
                supabase=supabase,
                provider_id=provider_id,
                provider_code=provider_code,
                unknown_provider_team_id=unknown_pid,
                missing_side=missing_side,
                match_team_id=best_match["team_id_master"],
                match_score=best_score,
            )
            if exec_status == "linked":
                stats["executed_linked"] += 1
                stats["games_backfilled"] += updated_rows
            elif exec_status == "alias_conflict":
                stats["executed_conflict"] += 1

        report_rows.append(
            {
                "provider_code": provider_code,
                "provider_id": provider_id,
                "unknown_provider_team_id": unknown_pid,
                "missing_side": missing_side,
                "games_count": row.get("games_count", ""),
                "unknown_team_name_used": profile.team_name,
                "unknown_club_name_used": profile.club_name,
                "unknown_age_group_used": profile.age_group or "",
                "unknown_gender_used": profile.gender or "",
                # The record's own GotSport gender from the export, and nothing else: the gate
                # reads it as evidence, where unknown_gender_used may hold the opponent's.
                "unknown_provider_gender": (row.get("unknown_gender") or "").strip(),
                "unknown_state_used": profile.state_code or "",
                "candidate_count": candidate_count,
                "action": action,
                "best_score": f"{best_score:.4f}",
                "matched_team_id_master": best_match["team_id_master"] if best_match else "",
                "matched_team_name": best_match["team_name"] if best_match else "",
                "matched_team_club": best_match["club_name"] if best_match else "",
                "matched_team_age_group": best_match["age_group"] if best_match else "",
                "matched_team_gender": best_match["gender"] if best_match else "",
                "matched_team_state": best_match["state_code"] if best_match else "",
                "execute_status": exec_status,
                "games_backfilled": updated_rows,
                "block_reason": result["block_reason"],
            }
        )

        if idx % 200 == 0:
            print(f"Processed {idx}/{len(rows)} rows...")

    # Under --execute each row was acted on as it was decided, so the report stands as it is.
    if not args.execute:
        settle_second_squads(report_rows, guard_provider_id)
        for action in ("auto_link", "review", "no_match"):
            stats[action] = sum(r["action"] == action for r in report_rows)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = Path(args.output or f"data/exports/unknown_opponent_match_report_{timestamp}.csv")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(report_rows[0].keys()) if report_rows else [])
        if report_rows:
            writer.writeheader()
            for report_row in report_rows:
                writer.writerow(report_row)

    print("=== Unknown Opponent Auto-Match ===")
    print(f"Input rows processed: {stats['total']:,}")
    print(f"Auto-link candidates: {stats['auto_link']:,}")
    print(f"Review bucket: {stats['review']:,}")
    print(f"No match: {stats['no_match']:,}")
    print(f"Skipped (protected division): {stats['skip_protected_division']:,}")
    if args.execute:
        print(f"Executed links: {stats['executed_linked']:,}")
        print(f"Alias conflicts: {stats['executed_conflict']:,}")
        print(f"Games backfilled: {stats['games_backfilled']:,}")
    print(f"Report CSV: {output_path}")

    # Print top sample auto-link suggestions
    top = [r for r in report_rows if r["action"] == "auto_link"]
    top.sort(key=lambda r: float(str(r["best_score"])), reverse=True)
    print("\nTop 10 auto-link suggestions:")
    for i, row in enumerate(top[:10], start=1):
        print(
            f"  {i:>2}. [{row['provider_code']}] {row['unknown_provider_team_id']} "
            f"-> {row['matched_team_name']} ({row['matched_team_id_master']}) "
            f"score={row['best_score']}"
        )

    # Printed last, as counts: a log missing either line means the script did not finish.
    blocked = len(
        {
            r["unknown_provider_team_id"]
            for r in report_rows
            if r["block_reason"] in (SECOND_SQUAD, SECOND_SQUAD_SAME_RUN)
        }
    )
    check_failed = len(
        {r["unknown_provider_team_id"] for r in report_rows if r["block_reason"] == SECOND_SQUAD_CHECK_FAILED}
    )
    print(f"SECOND_SQUAD_BLOCKED={blocked}")
    print(f"SECOND_SQUAD_CHECK_FAILED={check_failed}")


if __name__ == "__main__":
    main()
