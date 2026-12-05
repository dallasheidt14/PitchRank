#!/usr/bin/env python3
"""Start any daily queue job that GitHub's scheduler has not started 30 minutes after its slot.

GitHub starts scheduled runs late, often by hours, and some days not at all, while the drainer that
runs this is dispatched reliably every 30 minutes. For each check_scheduled_jobs.CATCH_UP_TARGETS job,
this takes its latest slot of the last 24 hours that is at least 30 minutes old, and starts the job on
main when no run of it, of any kind (a manual dry run included), was created since that slot. A
later GitHub start is harmless: each target re-reads its own state. check_scheduled_jobs counts only
scheduled and bot-started runs, so a slot only a manual run covered is still reported missed unless
one of those does the work in time.

A filtered run list sometimes comes back empty when it is not, so an empty list is read again before
a start. An unreadable list never leads to a start, and a start is never retried, since a lost
response can still mean the run began. The exit status is non-zero when any target could not be
checked or started; one target's failure does not stop the others, but an unreadable workflow list
stops everything.

Usage:
    python -m scripts.catch_up_daily_jobs
    python -m scripts.catch_up_daily_jobs --dry-run    # say what would start; start nothing
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timedelta, timezone

from scripts import check_scheduled_jobs as csj

GRACE_AFTER_SLOT = timedelta(minutes=30)
SLOT_LOOKBACK = timedelta(hours=24)


def due_slot(series: csj.Series, now: datetime) -> datetime | None:
    slots = [slot for slot in series.due_times(now - SLOT_LOOKBACK, now) if slot + GRACE_AFTER_SLOT <= now]
    return slots[-1] if slots else None


def runs_since(file: str, slot: datetime) -> int:
    """How many runs of the workflow on main were created at or after `slot`, whatever their event or status."""
    created = f"{slot.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
    payload = csj.github(f"workflows/{file}/runs?branch=main&created=>={created}&per_page=1")
    return csj.count_of(payload["total_count"])


def dispatch(file: str) -> None:
    command = [
        "gh",
        "api",
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
        f"repos/{csj.REPO}/actions/workflows/{file}/dispatches",
        "--method",
        "POST",
        "--input",
        "-",
    ]
    subprocess.run(command, input=json.dumps({"ref": "main"}), capture_output=True, text=True, check=True, timeout=60)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="say what would start; start nothing")
    args = ap.parse_args(argv)

    now = datetime.now(timezone.utc)
    workflows, broken = csj.load_workflows(csj.ROOT)
    by_file = {wf.file: wf for wf in workflows}
    try:
        states = csj.workflow_states()
    except csj.CHECK_ERRORS:
        print("GitHub's workflow list could not be read; nothing started")
        return 1

    failures = 0
    for file in csj.CATCH_UP_TARGETS:
        wf = by_file.get(file)
        if wf is None:
            print(f"{file}: not checked, it has {broken.get(file, 'no file or no schedule')}")
            failures += 1
            continue
        state = states.get(file)
        if state is None:
            print(f"{wf.name}: not in GitHub's workflow list")
            failures += 1
            continue
        if state.state != "active":
            print(f"{wf.name}: switched off")
            continue
        slot = due_slot(wf.series, now)
        if slot is None:
            print(f"{wf.name}: not due")
            continue
        due = f"due {slot:%Y-%m-%d %H:%M} UTC"
        try:
            ran = runs_since(file, slot)
            if ran == 0:
                ran = runs_since(file, slot)
        except csj.CHECK_ERRORS:
            print(f"{wf.name}: its runs could not be read ({due})")
            failures += 1
            continue
        if ran:
            print(f"{wf.name}: already ran ({due})")
        elif args.dry_run:
            print(f"would start {wf.name} ({due})")
        else:
            try:
                dispatch(file)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
                print(f"{wf.name}: could not be started ({due})")
                failures += 1
                continue
            print(f"started {wf.name} ({due})")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
