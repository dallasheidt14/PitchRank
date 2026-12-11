"""Build the Compare goal-study asset from the reconciled SQL aggregate."""

import argparse
import hashlib
import json
from pathlib import Path

AGES = (10, 11, 12, 13, 14, 15, 16, 17, 19)
GENDERS = ("Female", "Male")


def rate(games, goals):
    return {"games": games, "goals": goals, "perTeam": goals / (2 * games)}


def build(rows, expected_records):
    if sum(int(r["records"]) for r in rows) != expected_records:
        raise ValueError("Training rows do not reconcile to the independent source count")
    groups = {}
    for row in rows:
        if row["status"] != "eligible":
            continue
        key = (row["age"], row["gender"])
        if key in groups or not 0 < row["fixtures"] <= int(row["records"]) or row["goals"] < 0:
            raise ValueError("Invalid or duplicate training aggregates")
        groups[key] = rate(row["fixtures"], row["goals"])
    if set(groups) != {(f"u{age}", gender) for age in AGES for gender in GENDERS}:
        raise ValueError("Incomplete age and gender coverage")
    ages = {}
    for age in AGES:
        genders = {g: groups[f"u{age}", g] for g in GENDERS}
        pooled = rate(sum(v["games"] for v in genders.values()), sum(v["goals"] for v in genders.values()))
        ages[f"u{age}"] = {**genders, "pooled": pooled}
    sql = Path(__file__).with_name("compare_goal_training.sql").read_text(encoding="utf-8")
    return {
        "schema": 1,
        "seasonStart": "2025-08-01",
        "seasonEnd": "2026-07-31",
        "sourceRecords": expected_records,
        "sqlSha256": hashlib.sha256(sql.encode()).hexdigest(),
        "aggregateSha256": hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "overall": rate(sum(v["games"] for v in groups.values()), sum(v["goals"] for v in groups.values())),
        "ages": ages,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("aggregate", type=Path)
    parser.add_argument("--source-records", type=int, required=True)
    parser.add_argument("--output", type=Path, help="Write the generated asset. Default prints it.")
    args = parser.parse_args()
    asset = build(json.loads(args.aggregate.read_text(encoding="utf-8")), args.source_records)
    contents = json.dumps(asset, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(contents, encoding="utf-8", newline="\n")
    else:
        print(contents, end="")
