"""Read private pregame archives and reconcile exact-source settlements."""

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.compare_goal_study import POLICY, REVIEW, Archive, archived, digest, encode, grouped_reads, protocol
from scripts.evaluate_compare_goals import evaluate
from src.predictions.prospective_fixtures import ambiguous_pair_games, canonical, evaluation_group, strict_resolver
from supabase import create_client


def decision(report):
    if report["games"] < POLICY["minimum_pairs"] or any(
        report["slices"].get("u10-u12-" + gender, {}).get("games", 0) < POLICY["minimum_u10_u12_per_gender"]
        for gender in ("M", "F")
    ):
        return "More evidence needed"

    def qualifies(arm):
        diffs = report["paired"][arm + "-current"]
        primary = diffs["goals_mae"]
        interval = primary["interval95"]
        return (
            interval
            and interval[1] < 0
            and primary["difference"] <= -POLICY["minimum_gain_vs_current"]
            and diffs["winner"]["difference"] >= -POLICY["maximum_winner_accuracy_loss"]
            and diffs["brier"]["difference"] <= POLICY["maximum_brier_increase"]
            and diffs["log_loss"]["difference"] <= POLICY["maximum_log_loss_increase"]
            and all(
                report["slices"]["u10-u12-" + g]["paired"][arm + "-current"]["goals_mae"]["difference"]
                <= POLICY["maximum_young_gender_mae_increase"]
                for g in ("M", "F")
            )
        )

    extra = report["paired"]["ageGender-pooled"]["goals_mae"]["interval95"]
    if qualifies("ageGender") and extra and extra[1] < 0:
        return "Review age-and-gender for release"
    if qualifies("pooled"):
        return "Review pooled-age for release"
    return "Retain current Compare"


def review(db, monitor, release=False):
    today = datetime.now(timezone.utc).date()
    if release and today < REVIEW:
        raise ValueError("The prospective review date has not arrived")
    manifest = db.read("registration.json")
    if encode(protocol(monitor)) != manifest:
        raise ValueError("Registered study sources differ")
    all_rows = {}
    for entry in db.list(""):
        day = entry["name"]
        if len(day) == 10 and day[4] == "-" and day[7] == "-":
            for key, r in archived(db, day, digest(manifest)).items():
                if key in all_rows:
                    raise ValueError("Forecast occurs on multiple days")
                all_rows[key] = r
    counts = Counter(captured=len(all_rows))
    completed = {k: r for k, r in all_rows.items() if r["day"] <= today.isoformat()}
    fields = "id,source_game_id,actual_game_id,game_date,evaluation_status,evaluation_group_key"
    parents = {
        p["id"]: p
        for p in grouped_reads(db, "prospective_match_predictions", completed, "id", fields)
        if p["evaluation_status"] == "settled" and p["actual_game_id"] == p["source_game_id"]
    }
    candidates = [
        r
        for k, r in completed.items()
        if k in parents
        and parents[k]["actual_game_id"] == r["source"]
        and parents[k]["game_date"] == r["day"]
        and parents[k]["evaluation_group_key"] == r["group"]
    ]
    ids = [r["source"] for r in candidates]
    identity = ("provider_id", "source_url", "home_team_master_id", "away_team_master_id")
    fields = "id,game_date," + ",".join(identity) + (",home_score,away_score" if release else "")
    games = {
        g["id"]: g
        for g in grouped_reads(
            db, "games", ids, "id", fields, is_excluded="eq.false", home_score="gte.0", away_score="gte.0"
        )
    }
    if games:
        resolver = strict_resolver(create_client(db.url, os.environ["SUPABASE_SERVICE_ROLE_KEY"]))
        excluded = {
            canonical(resolver, e["team_id_master"])
            for e in db.rows("team_ranking_exclusions", "team_id_master", "team_id_master")
        }
        for day in sorted({g["game_date"] for g in games.values()}):
            same_day = db.rows("games", "id," + ",".join(identity), "id", game_date="eq." + day, is_excluded="eq.false")
            pairs = defaultdict(list)
            for g in same_day:
                teams = [canonical(resolver, g[k]) for k in ("home_team_master_id", "away_team_master_id")]
                if not all(teams) or teams[0] == teams[1] or excluded.intersection(teams):
                    games.pop(g["id"], None)
                    continue
                pairs[tuple(sorted(teams))].append(g)
            for members in pairs.values():
                if ambiguous_pair_games(members):
                    for g in members:
                        games.pop(g["id"], None)
    used = set()
    results = {}
    for r in sorted(candidates, key=lambda r: (r["time"], r["id"])):
        g = games.get(r["source"])
        if (
            not g
            or g["id"] in used
            or g["game_date"] != r["day"]
            or any(g[k] != r["snapshot"].get(k) for k in identity)
        ):
            continue
        if evaluation_group(r["provider"], {**r["snapshot"], "game_date": r["day"]})[1] != r["group"]:
            continue
        used.add(g["id"])
        if release:
            results[r["id"]] = [g["home_score"], g["away_score"]]
    counts["distinct_settled"] = len(used)
    if not release:
        return {**counts, "last_fixture": max((r["day"] for r in all_rows.values()), default=None)}
    if not results:
        return {**counts, "decision": "More evidence needed"}
    report = evaluate((json.dumps(r) for r in all_rows.values()), results)
    return {**report, "decision": decision(report)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true", help="Compute results after the registered review date")
    args = parser.parse_args()
    print(json.dumps(review(Archive(), os.environ["COMPARE_GOAL_MONITOR_SIGNATURE"], args.release), indent=2))
