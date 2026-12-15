#!/usr/bin/env python3
"""
List each reused GotSport record's old-squad archive team. Its apply is closed.

Apply refuses every plan, old ones included: its split (the record's older games to a new archive
team, the record relabelled to GotSport's age) is the opposite of the approved one, in which the
squad already on our team keeps our team row. An approved case is fixed by hand with the
splitting-fused-provider-ids skill.

  plan    Reads a triage CSV and writes an archive plan: one row per reused record with
          its archive team's name, id and age group. Read-only.
  apply   Refuses before reading the plan or building a database client.

Usage:
    python .claude/skills/reconcile-gotsport/scripts/archive_split.py plan --triage data/exports/<triage>.csv
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, NoReturn, Optional

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from scripts.fix_band_cohorts import csv_safe, csv_unsafe, read_csv  # noqa: E402
from src.utils.team_utils import _soccer_season_year  # noqa: E402

EXPORTS = ROOT / "data" / "exports"
PLAN_COLUMNS = [
    "team_id_master",
    "club_name",
    "record",
    "our_name",
    "gender",
    "state_code",
    "stored_age_group",
    "gotsport_name",
    "gotsport_age_group",
    "archive_name",
    "archive_age_group",
    "archive_provider_team_id",
]
TEXT_COLUMNS = ("club_name", "our_name", "gotsport_name", "archive_name")


def season_start(today: Optional[date] = None) -> str:
    return date(_soccer_season_year(today), 8, 1).isoformat()


def season_label(start: str) -> str:
    """'2025-26' for the season that ended when ``start`` began."""
    year = int(start[:4])
    return f"{year - 1}-{str(year)[2:]}"


def archive_identity(club: Optional[str], record: str, our_name: str, start: str) -> Dict[str, str]:
    """The archive team's name and provider_team_id for one record.

    The id starts ``archive_`` and carries no provider, as the first archive row
    (``archive_excel_2009_496638``) does, so no scrape-enqueue job selects it.
    """
    label = season_label(start)
    slug = re.sub(r"[^a-z0-9]+", "_", (club or "club").lower()).strip("_")
    return {
        "archive_name": f"{our_name} ({label} archive)",
        "archive_provider_team_id": f"archive_{slug}_{record}_{label.replace('-', '_')}",
    }


def plan_rows(triage: List[Dict], start: str) -> List[Dict]:
    """One plan row per reused_id triage row.

    The archive sits in the record's stored age group: the old squad's games were filed
    there, and the rollover already moved that label to the old squad's current cohort.
    """
    out = []
    for r in triage:
        if r.get("class") != "reused_id":
            continue
        ident = archive_identity(r.get("club_name"), r["provider_team_id"], r["team_name"], start)
        out.append(
            {
                "team_id_master": r["team_id_master"],
                "club_name": r.get("club_name") or "",
                "record": r["provider_team_id"],
                "our_name": r["team_name"],
                "gender": r["gender"],
                "state_code": r.get("state_code") or "",
                "stored_age_group": r["stored_age_group"],
                "gotsport_name": r["gotsport_team_name"],
                "gotsport_age_group": r["gotsport_age_group"],
                "archive_age_group": r["stored_age_group"],
                **ident,
            }
        )
    return out


def write_plan(rows: List[Dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=PLAN_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({k: csv_safe(v) if k in TEXT_COLUMNS else v for k, v in r.items()} for r in rows)


REFUSAL = (
    "archive_split.py apply is closed: a reused GotSport record goes to the weekly team cleanup's reused-id "
    "stage, and until that stage ships, to the splitting-fused-provider-ids skill by hand on the owner's word. "
    "Nothing was read or written."
)


def apply(sb, rows: List[Dict], execute: bool, stamp: str) -> NoReturn:
    """Refuses every plan; see the module docstring."""
    raise SystemExit(REFUSAL)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_plan = sub.add_parser("plan", help="Write an archive plan from a triage CSV (read-only)")
    p_plan.add_argument("--triage", type=Path, required=True)
    # The old options still parse, so an old command line reaches the refusal rather than an argparse error.
    p_apply = sub.add_parser("apply", help="Closed: refuses every plan")
    p_apply.add_argument("--plan", type=Path, help="Ignored: apply is closed")
    p_apply.add_argument("--names", nargs="*", help=argparse.SUPPRESS)
    p_apply.add_argument("--execute", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.command == "apply":
        raise SystemExit(REFUSAL)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    triage = [{k: csv_unsafe(v) for k, v in r.items()} for r in read_csv(args.triage)]
    rows = plan_rows(triage, season_start())
    path = EXPORTS / f"archive_split_plan_{stamp}.csv"
    write_plan(rows, path)
    print(f"{len(rows)} reused records. Plan: {path}")
    print("Check archive_age_group on any record already relabelled: it must be the old squad's cohort.")


if __name__ == "__main__":
    main()
