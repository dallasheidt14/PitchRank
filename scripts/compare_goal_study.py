"""Capture frozen Compare goal-study predictions in private, create-only storage."""

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"
BUCKET = "prediction-input-archives"
PREFIX = "compare-goals/2026-12-11-v1"
FIRST, LAST = date(2026, 12, 12), date(2027, 1, 31)
REVIEW = date(2027, 2, 8)
POLICY = {
    "first": FIRST.isoformat(),
    "last": LAST.isoformat(),
    "review": REVIEW.isoformat(),
    "minimum_pairs": 3000,
    "minimum_u10_u12_per_gender": 250,
    "primary": "displayed goals MAE per team",
    "minimum_gain_vs_current": 0.02,
    "require_upper_paired_95_below_zero_vs_current": True,
    "gender_arm_requires_upper_95_below_zero_vs_pooled": True,
    "maximum_winner_accuracy_loss": 0.01,
    "maximum_brier_increase": 0.005,
    "maximum_log_loss_increase": 0.01,
    "maximum_young_gender_mae_increase": 0.03,
    "automatic_promotion": False,
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class Archive:
    def __init__(self):
        self.url = os.environ["SUPABASE_URL"].rstrip("/")
        parsed = urlparse(self.url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not parsed.hostname.endswith(".supabase.co")
            or parsed.netloc != parsed.hostname
        ):
            raise ValueError("Unexpected Supabase endpoint")
        key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        self.client = requests.Session()
        self.client.headers.update({"apikey": key, "Authorization": "Bearer " + key})

    def request(self, method, path, **kwargs):
        response = self.client.request(method, self.url + path, timeout=90, allow_redirects=False, **kwargs)
        if not response.ok:
            raise RuntimeError(f"Private archive request failed (HTTP {response.status_code})")
        return response

    def rows(self, table, fields, order, **filters):
        result = []
        while True:
            page = self.request(
                "GET",
                "/rest/v1/" + table,
                params={**filters, "select": fields, "order": order, "offset": len(result), "limit": 250},
            ).json()
            result.extend(page)
            if len(page) < 250:
                return result

    def list(self, prefix):
        result = []
        while True:
            page = self.request(
                "POST",
                "/storage/v1/object/list/" + BUCKET,
                json={
                    "prefix": PREFIX + "/" + prefix if prefix else PREFIX,
                    "offset": len(result),
                    "limit": 100,
                    "sortBy": {"column": "name", "order": "asc"},
                },
            ).json()
            result.extend(page)
            if len(page) < 100:
                return result

    def read(self, key):
        return self.request("GET", f"/storage/v1/object/authenticated/{BUCKET}/{PREFIX}/{key}").content

    def put(self, key, data):
        resp = self.client.post(
            f"{self.url}/storage/v1/object/{BUCKET}/{PREFIX}/{key}",
            headers={"content-type": "application/octet-stream", "x-upsert": "false"},
            data=data,
            allow_redirects=False,
            timeout=90,
        )
        if not resp.ok and resp.status_code not in (400, 409):
            raise RuntimeError(f"Private archive write failed (HTTP {resp.status_code})")
        if self.read(key) != data:
            raise ValueError("Immutable archive readback differs")


def protocol(monitor):
    files = [
        "frontend/lib/compareFormulaPin.json",
        "frontend/lib/compareFormulaResearch.ts",
        "frontend/lib/compareGoalStudy.ts",
        "frontend/lib/compareGoalRates.ts",
        "frontend/lib/compareGoalCalibration.json",
        "frontend/scripts/replay-compare-goals.ts",
        "frontend/package-lock.json",
        "scripts/evaluate_compare_goals.py",
        "scripts/compare_goal_study.py",
        "scripts/review_compare_goals.py",
        "scripts/run_compare_goal_study.py",
        "src/predictions/prospective_fixtures.py",
    ]
    return {
        "policy": POLICY,
        "monitor": monitor,
        "files": {f: digest((ROOT / f).read_text(encoding="utf-8").encode()) for f in files},
    }


def archived(db, day, registration):
    saved = {}
    for obj in db.list(day):
        name = obj["name"]
        if not name.endswith(".gz"):
            continue
        raw = gzip.decompress(db.read(day + "/" + name))
        if digest(raw) + ".gz" != name:
            raise ValueError("Archived forecast digest differs")
        bundle = json.loads(raw)
        if bundle["registration"] != registration or not obj["created_at"]:
            raise ValueError("Archive provenance differs")
        if datetime.fromisoformat(obj["created_at"].replace("Z", "+00:00")).astimezone(
            timezone.utc
        ).date() >= date.fromisoformat(day):
            continue
        for row in bundle["records"]:
            if row["day"] != day or (row["id"] in saved and saved[row["id"]] != row):
                raise ValueError("Conflicting archived capture")
            saved[row["id"]] = row
    return saved


def grouped_reads(db, table, ids, key, fields, **filters):
    ids = sorted(set(ids))
    for start in range(0, len(ids), 12):
        yield from db.rows(table, fields, key, **filters, **{key: "in.(" + ",".join(ids[start : start + 12]) + ")"})


def capture(db, monitor, registration, execute, limit):
    today = datetime.now(timezone.utc).date()
    first = max(FIRST, today + timedelta(days=1))
    last = min(LAST, today + timedelta(days=7))
    count = 0
    if first > last:
        return count
    recent = db.rows(
        "compare_monitoring_forecasts",
        "baseline_forecast_id,captured_at",
        "baseline_forecast_id",
        monitor_signature="eq." + monitor,
        captured_at="gte." + str(today - timedelta(days=14)),
    )
    for offset in range((last - first).days + 1):
        day = (first + timedelta(days=offset)).isoformat()
        previous = archived(db, day, registration)
        parents = {
            r["id"]: r
            for r in db.rows(
                "prospective_match_predictions",
                "id,source_game_id,evaluation_group_key,snap:fixture_payload->source_snapshot,provider_code",
                "id",
                game_date="eq." + day,
            )
            if r["id"] not in previous
        }
        if not parents:
            continue
        candidates = [
            c["baseline_forecast_id"]
            for c in recent
            if c["captured_at"][:10] < day and c["baseline_forecast_id"] in parents
        ]
        pending = {
            r["id"]: r
            for r in grouped_reads(
                db,
                "games",
                (parents[k]["source_game_id"] for k in candidates),
                "id",
                "id,provider_id,source_url,home_team_master_id,away_team_master_id",
                game_date="eq." + day,
                home_score="is.null",
                away_score="is.null",
                is_excluded="eq.false",
            )
        }
        ids = []
        for key in candidates:
            p = parents[key]
            g = pending.get(p["source_game_id"])
            if g and all(g[k] == p["snap"].get(k) for k in g if k != "id"):
                ids.append(key)
        ids = ids[: limit - count]
        fields = "baseline_forecast_id,pred:payload->prediction,ctx:payload->context,clock:payload->>reference_time"
        monitors = list(
            grouped_reads(
                db,
                "compare_monitoring_forecasts",
                ids,
                "baseline_forecast_id",
                fields,
                monitor_signature="eq." + monitor,
            )
        )
        if not monitors:
            continue
        with tempfile.TemporaryDirectory() as temp:
            source, output = Path(temp) / "in.ndjson", Path(temp) / "out.ndjson"
            with source.open("w", encoding="utf-8") as f:
                for m in monitors:
                    key = m["baseline_forecast_id"]
                    p = parents[key]
                    f.write(
                        json.dumps(
                            {
                                "id": key,
                                "day": day,
                                "group": p["evaluation_group_key"],
                                "context": m["ctx"],
                                "time": m["clock"],
                                "prediction": m["pred"],
                            }
                        )
                        + "\n"
                    )
            subprocess.run(
                ["node", "node_modules/tsx/dist/cli.mjs", "scripts/replay-compare-goals.ts", str(source), str(output)],
                cwd=FRONT,
                check=True,
            )
            records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        if {r["id"] for r in records} != set(ids):
            raise ValueError("Incomplete paired capture")
        for row in records:
            parent = parents[row["id"]]
            row.update(source=parent["source_game_id"], snapshot=parent["snap"], provider=parent["provider_code"])
        raw = encode({"registration": registration, "records": records})
        if execute:
            if datetime.now(timezone.utc).date().isoformat() >= day:
                raise ValueError("Match day started before commit")
            db.put(day + "/" + digest(raw) + ".gz", gzip.compress(raw, mtime=0))
            if not set(ids) <= set(archived(db, day, registration)):
                raise ValueError("Server did not verify pregame creation")
        count += len(records)
        if count >= limit:
            break
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Archive the registration and future predictions")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()
    if not 1 <= args.limit <= 2000:
        parser.error("Limit must be between 1 and 2000")
    db = Archive()
    monitor = os.environ["COMPARE_GOAL_MONITOR_SIGNATURE"]
    if len(monitor) != 64 or any(c not in "0123456789abcdef" for c in monitor):
        raise ValueError("Invalid monitor signature")
    raw = encode(protocol(monitor))
    if args.execute:
        db.put("registration.json", raw)
    print("Paired games", capture(db, monitor, digest(raw), args.execute, args.limit), "archive enabled", args.execute)


if __name__ == "__main__":
    main()
