"""Weekly paired score and winner report for the three released cohorts."""

import argparse
import json
from datetime import datetime, timezone

from scripts.capture_released_compare_goals import FOLDER, VERSION
from scripts.compare_goal_study import Archive, digest, encode, grouped_reads

COHORTS = ((10, "M"), (11, "M"), (11, "F"))


def metrics(pairs):
    if not pairs:
        return {"settled": 0}
    result = {"settled": len(pairs)}
    for arm in ("previous", "released"):
        error = bias = correct = 0
        for record, home, away in pairs:
            pred = record[arm]
            a, b = (pred["expectedScore"][team] for team in ("teamA", "teamB"))
            error += abs(a - home) + abs(b - away)
            bias += a + b - home - away
            correct += pred["predictedWinner"] == ("team_a" if home > away else "team_b" if away > home else "draw")
        result[arm] = {
            "score_error_per_team": error / (2 * len(pairs)),
            "total_goal_bias": bias / len(pairs),
            "winner_accuracy": correct / len(pairs),
        }
    return result


def review(db, today):
    by_cohort = {key: [] for key in COHORTS}
    seen = set()
    groups = {key: set() for key in COHORTS}
    for directory in db.list(FOLDER):
        day = directory["name"]
        if len(day) != 10 or day > today:
            continue
        folder = FOLDER + "/" + day
        entries = {
            e["name"][:-5]: e["created_at"]
            for e in db.list(folder)
            if e["name"].endswith(".json") and e["created_at"] and e["created_at"][:10] < day
        }
        fields = "id,source_game_id,actual_game_id,actual_home_score,actual_away_score,game_date,evaluation_group_key"
        parents = [
            p
            for p in grouped_reads(
                db,
                "prospective_match_predictions",
                entries,
                "id",
                fields,
                evaluation_status="eq.settled",
                game_date="eq." + day,
            )
            if p["source_game_id"] == p["actual_game_id"]
        ]
        identity = ("home_team_master_id", "away_team_master_id", "source_url", "provider_id")
        games = {
            g["id"]: g
            for g in grouped_reads(
                db,
                "games",
                (p["source_game_id"] for p in parents),
                "id",
                "id,home_score,away_score," + ",".join(identity),
                game_date="eq." + day,
                is_excluded="eq.false",
            )
        }
        for p in sorted(parents, key=lambda p: (entries[p["id"]], p["id"])):
            src = p["source_game_id"]
            game = games.get(src)
            if not game or src in seen:
                continue
            saved = json.loads(db.read(folder + "/" + p["id"] + ".json"))
            record = saved["record"]
            key = (record["age"], record["gender"])
            if (
                saved["version"] != VERSION
                or record["id"] != p["id"]
                or record["source"] != src
                or record["day"] != day
                or record["inputTime"][:10] >= day
            ):
                raise ValueError("Release forecast provenance differs")
            if (
                not record["adjusted"]
                or key not in by_cohort
                or any(saved["snapshot"].get(k) != game[k] for k in identity)
            ):
                continue
            home, away = game["home_score"], game["away_score"]
            if home is None or away is None or (home, away) != (p["actual_home_score"], p["actual_away_score"]):
                continue
            seen.add(src)
            groups[key].add(p["evaluation_group_key"])
            by_cohort[key].append((record, home, away))
    return {
        "version": VERSION,
        "as_of": today,
        "cohorts": {
            f"U{age}-{gender}": {**metrics(pairs), "competition_groups": len(groups[age, gender])}
            for (age, gender), pairs in by_cohort.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    archive = Archive()
    report = review(archive, datetime.now(timezone.utc).date().isoformat())
    if args.execute:
        raw = encode(report)
        archive.put(FOLDER + "/reviews/" + digest(raw) + ".json", raw)
    print(json.dumps(report, sort_keys=True))
