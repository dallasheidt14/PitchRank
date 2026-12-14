"""Archive the deployed Compare forecast and its v8 reference on identical pregame inputs."""

import argparse
import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.compare_goal_study import FRONT, ROOT, Archive, encode, grouped_reads

VERSION = "compare_young_goals_v1"
FOLDER = "released/" + VERSION
URL = "https://www.pitchrank.io/api/match-prediction"
RELEASE_FILES = [
    "frontend/lib",
    "frontend/scripts/prepare-compare-release.cjs",
    "frontend/app/api/match-prediction/route.ts",
    "frontend/public/data/calibration",
]


def production():
    response = requests.get(URL, timeout=30, allow_redirects=False)
    response.raise_for_status()
    profile = response.json()
    revision = profile["deployment_revision"]
    observed = datetime.fromisoformat(profile["observed_at"].replace("Z", "+00:00"))
    if not re.fullmatch("[0-9a-f]{40}", revision) or abs((datetime.now(timezone.utc) - observed).total_seconds()) > 300:
        raise ValueError("Stale or unidentified deployment")
    return profile


def verify_revision(revision):
    git = ["git", "-C", str(ROOT)]
    if subprocess.run([*git, "cat-file", "-e", revision + "^{commit}"], capture_output=True).returncode:
        subprocess.run([*git, "fetch", "--no-tags", "origin", revision], check=True)
    subprocess.run([*git, "diff", "--quiet", revision, "HEAD", "--", *RELEASE_FILES], check=True)


def capture(limit, execute):
    profile = production()
    if profile["predictor_version"] != VERSION:
        return {"status": "release inactive", "captured": 0}
    verify_revision(profile["deployment_revision"])
    db = Archive()
    registration = json.loads(db.read("registration.json"))
    signature = registration["monitor"]
    now = datetime.now(timezone.utc)
    today = now.date()
    recent = {
        r["baseline_forecast_id"]
        for r in db.rows(
            "compare_monitoring_forecasts",
            "baseline_forecast_id",
            "baseline_forecast_id",
            monitor_signature="eq." + signature,
            captured_at="gte." + (today - timedelta(days=8)).isoformat(),
        )
    }
    captured = adjusted = 0
    for offset in range(1, 8):
        day = (today + timedelta(days=offset)).isoformat()
        folder = FOLDER + "/" + day
        known = {entry["name"].removesuffix(".json") for entry in db.list(folder)}
        parents = {
            row["id"]: row
            for row in db.rows(
                "prospective_match_predictions",
                "id,source_game_id,snap:fixture_payload->source_snapshot",
                "id",
                game_date="eq." + day,
                source_system="eq.database_games",
            )
            if row["id"] in recent and row["id"] not in known
        }
        identity = ["provider_id", "source_url", "home_team_master_id", "away_team_master_id"]
        games = {
            g["id"]: g
            for g in grouped_reads(
                db,
                "games",
                (p["source_game_id"] for p in parents.values()),
                "id",
                "id," + ",".join(identity),
                game_date="eq." + day,
                home_score="is.null",
                away_score="is.null",
                is_excluded="eq.false",
            )
        }
        ids = [
            key
            for key, p in parents.items()
            if p["source_game_id"] in games
            and p["snap"]
            and all(p["snap"].get(k) == games[p["source_game_id"]][k] for k in identity)
        ][: limit - captured]
        if not ids:
            continue
        rows = [
            {
                "id": r["baseline_forecast_id"],
                "day": day,
                "source": parents[r["baseline_forecast_id"]]["source_game_id"],
                "context": r["ctx"],
                "time": r["clock"],
                "prediction": r["pred"],
            }
            for r in grouped_reads(
                db,
                "compare_monitoring_forecasts",
                ids,
                "baseline_forecast_id",
                "baseline_forecast_id,ctx:payload->context,clock:payload->>reference_time,pred:payload->prediction",
                monitor_signature="eq." + signature,
            )
        ]
        if len(rows) != len(ids):
            raise ValueError("Missing registered pregame inputs")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "inputs").write_bytes(b"\n".join(encode(row) for row in rows))
            (path / "profile").write_bytes(encode(profile))
            subprocess.run(
                [
                    "node",
                    "node_modules/tsx/dist/cli.mjs",
                    "scripts/verify-young-goal-replay.ts",
                    "--capture",
                    str(path / "inputs"),
                    str(path / "pairs"),
                    str(path / "profile"),
                ],
                cwd=FRONT,
                check=True,
            )
            records = json.loads((path / "pairs").read_bytes())
        if {r["id"] for r in records} != set(ids):
            raise ValueError("Incomplete release replay")
        current = production()
        if any(
            current.get(k) != profile.get(k)
            for k in ("deployment_revision", "predictor_version", "calibration", "goal_calibration_sha256")
        ):
            raise ValueError("Deployment changed during capture")
        if datetime.now(timezone.utc).date().isoformat() >= day:
            raise ValueError("Fixture day already started")
        if execute:
            for record in records:
                if datetime.now(timezone.utc).date().isoformat() >= day:
                    raise ValueError("Fixture day started before archive write")
                key = folder + "/" + record["id"] + ".json"
                receipt = {
                    "version": VERSION,
                    "deployment": profile["deployment_revision"],
                    "baseline_monitor": signature,
                    "goal_calibration_sha256": profile["goal_calibration_sha256"],
                    "record": record,
                    "snapshot": parents[record["id"]]["snap"],
                }
                db.put(key, encode(receipt))
        captured += len(records)
        adjusted += sum(row["adjusted"] for row in records)
        if captured >= limit:
            break
    return {"status": "saved and verified" if execute else "preview", "pairs": captured, "adjusted": adjusted}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=500, choices=range(1, 501), metavar="1..500")
    parser.add_argument("--execute", action="store_true")
    options = parser.parse_args()
    print(capture(options.limit, options.execute))
