"""Pilot one fixture, scale after its verified final, then archive the private review."""

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.compare_goal_study import LAST, REVIEW, Archive, capture, digest, encode, protocol
from scripts.review_compare_goals import review


def run(db, monitor, *, execute):
    if len(monitor) != 64 or any(c not in "0123456789abcdef" for c in monitor):
        raise ValueError("Invalid monitor signature")
    raw = encode(protocol(monitor))
    today = datetime.now(timezone.utc).date()
    names = {entry["name"] for entry in db.list("")}
    registered = "registration.json" in names
    if registered and db.read("registration.json") != raw:
        raise ValueError("Registration differs; use the pinned study revision")
    if not registered and execute:
        db.put("registration.json", raw)
    if "final.json" in names:
        receipt = json.loads(db.read("final.json"))
        if (
            receipt["registration"] != digest(raw)
            or digest(db.read("reviews/" + receipt["report"] + ".json")) != receipt["report"]
        ):
            raise ValueError("Final receipt verification failed")
        return {"phase": "review archived", "games": receipt["games"]}
    if today >= REVIEW:
        report = review(db, monitor, release=True)
        settled = report.get("games", report.get("distinct_settled", 0))
        if execute:
            body = encode(report)
            db.put("reviews/" + digest(body) + ".json", body)
            db.put(
                "final.json",
                encode({"registration": digest(raw), "report": digest(body), "games": settled}),
            )
        return {"phase": "release review", "settled": settled}
    if "pilot-settled.json" in names:
        if json.loads(db.read("pilot-settled.json"))["registration"] != digest(raw):
            raise ValueError("Pilot receipt differs from registration")
        new = capture(db, monitor, digest(raw), execute, 500) if today < LAST else 0
        return {"new_pairs": new, "phase": "collecting" if today < LAST else "awaiting review"}
    coverage = review(db, monitor) if registered else {"captured": 0, "distinct_settled": 0}
    if coverage["distinct_settled"] and execute:
        proof = {"registration": digest(raw), "verified_games": coverage["distinct_settled"]}
        db.put("pilot-settled.json", encode(proof))
    limit = 500 if coverage["distinct_settled"] else max(0, 1 - coverage["captured"])
    if (
        not limit
        and coverage.get("last_fixture")
        and date.fromisoformat(coverage["last_fixture"]) + timedelta(days=3) <= today
    ):
        limit = 1
    new = capture(db, monitor, digest(raw), execute, limit) if limit and today < LAST else 0
    return {**coverage, "new_pairs": new, "phase": "collecting" if coverage["distinct_settled"] else "pilot"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    print(run(Archive(), os.environ["COMPARE_GOAL_MONITOR_SIGNATURE"], execute=args.execute))
