#!/usr/bin/env python3
"""Count, for one week of the TGS chain, the games the band-shift hold would keep out of the import.

Run it once a week, after that week's chain has finished and before the next Monday run. It reads
the hold step's per-shard reports from the week's chain runs, refuses a week that is not complete or
did not run report-only, and reports, each fixture counted once:

  - the ids and fixtures that would be held, by how far TGS's band sits from the linked team's;
  - how many of those fixtures were stored before this week and how many first this week;
  - the ids listed as "mismatch, no switch shown" or "stored age unreadable";
  - how many linked teams are ranked;
  - for this week's new fixtures, how many opponents would lose a game and how many teams on a
    public board would cross 10 games, counted as the ranking run reads games.

Read-only: GitHub reads through `gh`, database reads only. It writes `summary.md` and
`held_fixtures.csv` under --out-dir, local files that may carry TGS ids; it prints no TGS id.

Usage:
    python scripts/summarize_tgs_band_shift_holds.py [--seed-run RUN_ID] [--out-dir DIR] [--today YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import check_scheduled_jobs as gh_runs  # noqa: E402
from scripts.audit_reused_provider_ids import (  # noqa: E402
    Changes,
    crossings,
    eligible_counts,
    expanded_exclusions,
    ranking_exclusions,
    ranking_loader,
    team_meta,
    today_utc,
    write_rows,
)
from scripts.find_cross_provider_duplicates import batched, get_client  # noqa: E402
from scripts.fix_band_cohorts import csv_unsafe  # noqa: E402
from scripts.hold_band_shifted_tgs_games import (  # noqa: E402
    ARTIFACT_NAME,
    ARTIFACT_PATTERN,
    HELD,
    HELD_COLUMNS,
    NO_SWITCH,
    REPORT,
    REPORT_COLUMNS,
    REQUIRED_COLUMNS,
    SIDES,
    UNREADABLE_AGE,
    ReadFailed,
    _read,
    fixture_key,
    games_naming,
    oriented_scores,
    side_key,
    tgs_provider_id,
)

WORKFLOW = "tgs-event-scrape-import.yml"
WORKFLOW_PATH = f".github/workflows/{WORKFLOW}"
HOLD_STEP, IMPORT_STEP = "Hold band-shifted games", "Import Games"
GITHUB_TRIES = 3
CHAIN_ARM = re.compile(r'^\s*"(\d+)-(\d+)"\)', re.M)
RANGE = re.compile(r"(\d+)-(\d+)")
SHARD_JOB = re.compile(r"^(scrape|import) \((\d+)\)$")
SEED_LOOKBACK_DAYS = 60
DISTANCES = ("one younger", "two or more younger", "older", "uncertain")
STORED_COPY_COLS = (
    "id,game_date,home_provider_id,away_provider_id,home_team_master_id,away_team_master_id,"
    "home_score,away_score,is_excluded,created_at"
)
FIXTURE_FIELDS = (
    "game_date",
    "side_a",
    "side_b",
    "name_a",
    "name_b",
    "score_a",
    "score_b",
    "held_ids",
    "linked_teams",
    "distances",
    "weekly_class",
    "links",
    "shards",
)
ALREADY_STORED, NEW, NOT_STORED = "already stored", "new", "not stored at chain end"


class Incomplete(Exception):
    """The week cannot be measured; the message says why."""


@dataclass
class Fixture:
    key: tuple
    names: dict = field(default_factory=dict)
    held_ids: set = field(default_factory=set)
    linked_teams: set = field(default_factory=set)
    distances: set = field(default_factory=set)
    links: set = field(default_factory=set)
    shards: set = field(default_factory=set)
    copies: list = field(default_factory=list)
    weekly_class: str = NOT_STORED


# --------------------------------------------------------------------------- the week's runs


def created(run: dict) -> datetime:
    return gh_runs.ts(run["created_at"])


def seeds_around(seed_run: Optional[int], today: date) -> tuple:
    """(previous seed, target seed, next seed or None) among the workflow's scheduled runs."""
    since = datetime.combine(today - timedelta(days=SEED_LOOKBACK_DAYS), datetime.min.time()).astimezone()
    seeds = sorted(gh_runs.list_runs(WORKFLOW, gh_runs.runs_query("schedule", since)), key=created)
    if seed_run is None:
        finished = [run for run in seeds if run.get("status") == "completed"]
        if not finished:
            raise Incomplete("no completed scheduled run to summarize")
        target = finished[-1]
    else:
        target = next((run for run in seeds if run["id"] == seed_run), None)
        if target is None:
            raise Incomplete(f"run {seed_run} is not one of the last {SEED_LOOKBACK_DAYS} days' scheduled runs")
    earlier = [run for run in seeds if created(run) < created(target)]
    later = [run for run in seeds if created(run) > created(target)]
    if not earlier:
        raise Incomplete("no earlier scheduled run, so the week's start cannot be set")
    return earlier[-1], target, (later[0] if later else None)


def run_range(run: dict) -> tuple:
    match = RANGE.search(run.get("display_title") or "")
    if not match:
        raise Incomplete(f"run {run['run_number']} names no event range")
    return int(match[1]), int(match[2])


def chain_links(seed: dict, next_seed: Optional[dict]) -> dict:
    """range -> run: the seed, then each `(chain)` dispatch made after it and before the next seed,
    the newest run per range. The query rounds its lower bound to a date, so the bounds are applied
    again here."""
    links = {run_range(seed): seed}
    dispatched = gh_runs.list_runs(WORKFLOW, gh_runs.runs_query("workflow_dispatch", created(seed), bot=True))
    for run in sorted(dispatched, key=created):
        if not (run.get("display_title") or "").endswith("(chain)"):
            continue
        if created(run) <= created(seed) or (next_seed and created(run) >= created(next_seed)):
            continue
        links[run_range(run)] = run
    return links


def workflow_at(sha: str) -> str:
    """The workflow file as it was at `sha`, so a link added since does not read as missing."""
    command = [
        "gh",
        "api",
        "-H",
        "Accept: application/vnd.github.raw+json",
        "-H",
        "X-GitHub-Api-Version: 2026-03-10",
        f"repos/{gh_runs.REPO}/contents/{WORKFLOW_PATH}?ref={sha}",
    ]
    for attempt in range(GITHUB_TRIES):
        try:
            return subprocess.run(command, capture_output=True, text=True, check=True, timeout=60).stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            if attempt == GITHUB_TRIES - 1:
                raise
            time.sleep(5 * (attempt + 1))
    raise AssertionError("unreachable")


def expected_ranges(workflow_text: str) -> set:
    steps = yaml.safe_load(workflow_text)["jobs"]["finalize"]["steps"]
    dispatch = next(step for step in steps if step.get("name") == "Dispatch next chain link")
    return {(int(a), int(b)) for a, b in CHAIN_ARM.findall(dispatch["run"])}


def _step(job: dict, name: str) -> Optional[dict]:
    return next((step for step in job.get("steps") or [] if step.get("name") == name), None)


def judge_link(run: dict, jobs_cache: dict) -> list:
    """The shard indices whose hold step succeeded, after checking the link's jobs; raises Incomplete."""
    label = f"link {run_range(run)[0]}-{run_range(run)[1]} (run {run['run_number']})"
    if run.get("status") != "completed":
        raise Incomplete(f"{label} has not completed")
    jobs = gh_runs.run_jobs(run, jobs_cache)
    by_kind = defaultdict(dict)
    prepare = None
    for job in jobs:
        if job.get("name") == "prepare":
            prepare = job
        elif match := SHARD_JOB.match(job.get("name") or ""):
            by_kind[match[1]][int(match[2])] = job
    if not prepare or prepare.get("conclusion") != "success":
        raise Incomplete(f"{label}: its prepare job did not succeed")
    if not by_kind["import"] or set(by_kind["scrape"]) != set(by_kind["import"]):
        raise Incomplete(f"{label}: its scrape and import shards do not match")
    held = []
    for kind in ("scrape", "import"):
        for shard, job in sorted(by_kind[kind].items()):
            if job.get("conclusion") != "success":
                raise Incomplete(f"{label}: {kind} shard {shard} concluded {job.get('conclusion')}")
    for shard, job in sorted(by_kind["import"].items()):
        hold_step, import_step = _step(job, HOLD_STEP), _step(job, IMPORT_STEP)
        hold_result = (hold_step or {}).get("conclusion")
        if hold_result == "success":
            held.append(shard)
        elif hold_result != "skipped":
            raise Incomplete(f"{label}: shard {shard}'s hold step concluded {hold_result}")
        elif (import_step or {}).get("conclusion") not in (None, "skipped"):
            raise Incomplete(f"{label}: shard {shard} imported without its hold step")
    return held


def download(run: dict, folder: Path) -> None:
    subprocess.run(
        ["gh", "run", "download", str(run["id"]), "-R", gh_runs.REPO, "-p", ARTIFACT_PATTERN, "-D", str(folder)],
        capture_output=True,
        text=True,
        check=True,
        timeout=600,
    )


def _read_csv(path: Path) -> tuple:
    if not path.is_file() or path.stat().st_size == 0:
        raise Incomplete(f"{path.parent.name}: {path.name} is missing or empty")
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = [{key: csv_unsafe(value) for key, value in row.items()} for row in reader]
        return list(reader.fieldnames or []), rows


def read_shard(folder: Path, shard: int) -> dict:
    """One shard's checked report: its manifest, held rows and id report."""
    manifest_path = folder / "shard.json"
    if not manifest_path.is_file():
        raise Incomplete(f"{folder.name}: shard.json is missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError:
        raise Incomplete(f"{folder.name}: shard.json does not parse") from None
    if str(manifest.get("shard")) != str(shard) or "mode" not in manifest:
        raise Incomplete(f"{folder.name}: shard.json does not describe shard {shard}")
    held_columns, held = _read_csv(folder / "held_games.csv")
    report_columns, report = _read_csv(folder / "id_report.csv")
    if (
        held_columns[-len(HELD_COLUMNS) :] != list(HELD_COLUMNS)
        or not set(REQUIRED_COLUMNS) <= set(held_columns)
        or report_columns != list(REPORT_COLUMNS)
    ):
        raise Incomplete(f"{folder.name}: a report file does not carry the hold step's header")
    if len({fixture_key(row) for row in held}) != manifest.get("fixtures_held"):
        raise Incomplete(f"{folder.name}: held_games.csv does not hold the fixtures shard.json counts")
    fixtures_by_id = defaultdict(set)
    for row in held:
        for tgs_id in filter(None, row["held_ids"].split(";")):
            fixtures_by_id[tgs_id].add(fixture_key(row))
    reported = {row["tgs_id"]: row["held_fixtures"] for row in report if row["disposition"] == HELD}
    if reported != {tgs_id: str(len(keys)) for tgs_id, keys in fixtures_by_id.items()}:
        raise Incomplete(f"{folder.name}: id_report.csv does not list the ids held_games.csv holds")
    return {"manifest": manifest, "held": held, "report": report}


def gather(links: dict, jobs_cache: dict, workdir: Path) -> dict:
    """(range, shard) -> checked report, after judging every link."""
    reports = {}
    for chain_range, run in sorted(links.items()):
        held_shards = judge_link(run, jobs_cache)
        if not held_shards:
            continue
        folder = workdir / str(run["id"])
        download(run, folder)
        for shard in held_shards:
            name = ARTIFACT_NAME.format(run_number=run["run_number"], shard=shard)
            reports[(chain_range, shard)] = read_shard(folder / name, shard)
    if not reports:
        raise Incomplete("no hold report in the week: the chain did not run the hold step")
    modes = {report["manifest"]["mode"] for report in reports.values()}
    if modes != {REPORT}:
        raise Incomplete(f"the week did not run report-only (modes: {', '.join(sorted(modes))})")
    return reports


def window(previous_links: dict, links: dict) -> tuple:
    start = max(gh_runs.ts(run["updated_at"]) for run in previous_links.values())
    end = max(gh_runs.ts(run["updated_at"]) for run in links.values())
    if not start < end:
        raise Incomplete("the week's window is empty: the previous chain ended after this one")
    return start, end


# --------------------------------------------------------------------------- the fixtures


def fixtures_of(reports: dict) -> dict:
    """key -> Fixture, each held fixture once across perspectives, sides, shards and links. Each
    held id's distance comes from the id report of its own shard."""
    fixtures = {}
    for (chain_range, shard), report in sorted(reports.items()):
        distance = {row["tgs_id"]: row["distance"] for row in report["report"] if row["disposition"] == HELD}
        for row in report["held"]:
            key = fixture_key(row)
            fixture = fixtures.setdefault(key, Fixture(key))
            ids = [i for i in row["held_ids"].split(";") if i]
            teams = row["linked_teams"].split(";")
            fixture.held_ids.update(ids)
            fixture.linked_teams.update(t for t in teams if t)
            fixture.distances.update(distance[i] for i in ids if distance.get(i))
            fixture.links.add(f"{chain_range[0]}-{chain_range[1]}")
            fixture.shards.add(f"{chain_range[0]}-{chain_range[1]}#{shard}")
            for id_column, name_column, _, _ in SIDES:
                fixture.names[side_key(row, id_column, name_column)] = row[name_column]
    return fixtures


def stored_copies(sb, provider_id: str, fixtures: dict) -> list:
    keyed = [key for key in fixtures if not (key[1].startswith("name:") or key[2].startswith("name:"))]
    if not keyed:
        return []
    ids = {side for key in keyed for side in key[1:3]}
    first, last = min(key[0] for key in keyed), max(key[0] for key in keyed)
    columns = ("home_provider_id", "away_provider_id")
    return list(games_naming(sb, provider_id, columns, STORED_COPY_COLS, ids, first, last).values())


def _lines_up(copy: dict, key: tuple) -> bool:
    _, low, _, low_score, high_score = key
    return oriented_scores(copy, low) == (low_score, high_score)


def assign_copies(fixtures: dict, copies: list) -> int:
    """Give each fixture its stored copies, by date and pair; scores decide only between fixtures
    sharing a date and pair. Returns how many date-pairs held several fixtures."""
    by_pair = defaultdict(list)
    for fixture in fixtures.values():
        by_pair[(fixture.key[0], frozenset(fixture.key[1:3]))].append(fixture)
    shared = 0
    for copy in copies:
        pair = frozenset((str(copy["home_provider_id"]), str(copy["away_provider_id"])))
        group = by_pair.get((copy["game_date"], pair))
        if not group:
            continue
        if len(group) == 1:
            group[0].copies.append(copy)
            continue
        matching = [fixture for fixture in group if _lines_up(copy, fixture.key)]
        if len(matching) == 1:
            matching[0].copies.append(copy)
    for group in by_pair.values():
        shared += len(group) > 1
    return shared


def classify(fixtures: dict, start: datetime, end: datetime) -> None:
    for fixture in fixtures.values():
        made = sorted(gh_runs.ts(copy["created_at"]) for copy in fixture.copies)
        if not made or made[0] > end:
            fixture.weekly_class = NOT_STORED
        elif made[0] <= start:
            fixture.weekly_class = ALREADY_STORED
        else:
            fixture.weekly_class = NEW


# --------------------------------------------------------------------------- the ranking counts


def kept_copies(fixtures: dict, start: datetime, end: datetime, today: date) -> list:
    """(fixture, copy) for each new fixture's copies the ranking run would read: stored inside the
    week, inside its 365-day window, scored and not hidden."""
    first, last = (today - timedelta(days=365)).isoformat(), today.isoformat()
    return [
        (fixture, copy)
        for fixture in fixtures.values()
        if fixture.weekly_class == NEW
        for copy in fixture.copies
        if start < gh_runs.ts(copy["created_at"]) <= end
        and first <= copy["game_date"] <= last
        and copy["home_score"] is not None
        and copy["away_score"] is not None
        and not copy["is_excluded"]
    ]


def merge_map_of(sb) -> dict:
    rows = _read(
        "team_merge_map",
        lambda: sb.table("team_merge_map").select("deprecated_team_id,canonical_team_id"),
        "deprecated_team_id",
    )
    return {row["deprecated_team_id"]: row["canonical_team_id"] for row in rows}


def opponents_losing(sb, kept: list) -> set:
    """Teams across from a held side of a kept copy whose game the ranking run would count."""
    if not kept:
        return set()
    meta, merge_map = team_meta(sb), merge_map_of(sb)
    excluded = expanded_exclusions(ranking_exclusions(sb), merge_map)
    opponents = set()
    for fixture, copy in kept:
        credited = eligible_counts([copy], meta, merge_map, excluded)
        for side, other in (("home", "away"), ("away", "home")):
            if str(copy[f"{side}_provider_id"]) not in fixture.held_ids:
                continue
            team = copy[f"{other}_team_master_id"]
            resolved = merge_map.get(team, team)
            if team and credited.get(resolved):
                opponents.add(resolved)
    return opponents


def ranked_teams(sb, team_ids: set) -> int:
    ranked = set()
    for batch in batched(sorted(team_ids)):
        rows = _read(
            "rankings_full",
            lambda b=batch: (
                sb.table("rankings_full").select("team_id").in_("team_id", b).not_.is_("rank_in_cohort_final", "null")
            ),
            "team_id",
        )
        ranked.update(row["team_id"] for row in rows)
    return len(ranked)


# --------------------------------------------------------------------------- the report


def summarize(sb, reports: dict, start: datetime, end: datetime, today: date) -> tuple:
    fixtures = fixtures_of(reports)
    copies = stored_copies(sb, tgs_provider_id(sb), fixtures)
    shared = assign_copies(fixtures, copies)
    classify(fixtures, start, end)
    rows = [row for report in reports.values() for row in report["report"]]
    held_rows = [row for row in rows if row["disposition"] == HELD]
    kept = kept_copies(fixtures, start, end, today)
    crossing_rows, _, _ = crossings(
        sb, today, ranking_loader, ranking_exclusions, Changes(hidden={copy["id"] for _, copy in kept})
    )
    counts = {
        "fixtures": len(fixtures),
        "ids": len({row["tgs_id"] for row in held_rows}),
        "by_distance": {
            d: {
                "ids": len({row["tgs_id"] for row in held_rows if row["distance"] == d}),
                "fixtures": sum(1 for f in fixtures.values() if d in f.distances),
            }
            for d in DISTANCES
        },
        "by_class": {
            c: sum(1 for f in fixtures.values() if f.weekly_class == c) for c in (ALREADY_STORED, NEW, NOT_STORED)
        },
        "no_switch_ids": len({row["tgs_id"] for row in rows if row["disposition"] == NO_SWITCH}),
        "unreadable_age_ids": len({row["tgs_id"] for row in rows if row["disposition"] == UNREADABLE_AGE}),
        "ranked_linked_teams": ranked_teams(sb, {row["team_id_master"] for row in held_rows}),
        "opponents_losing_a_game": len(opponents_losing(sb, kept)),
        "board_teams_crossing_10": len(crossing_rows),
        "shared_date_pairs": shared,
    }
    return counts, fixtures


def summary_markdown(seed: dict, start: datetime, end: datetime, counts: dict) -> str:
    lines = [
        f"# TGS band-shift hold, week of seed run {seed['run_number']} ({seed['id']})",
        "",
        f"Window: {start.isoformat()} to {end.isoformat()}. The figures cover the held fixtures the chain "
        "observed; a fixture TGS stopped listing, or a flight that errored, is not among them.",
        "",
        f"- Would hold: {counts['fixtures']} fixtures across {counts['ids']} TGS ids.",
    ]
    for d in DISTANCES:
        part = counts["by_distance"][d]
        lines.append(f"  - {d}: {part['ids']} ids, {part['fixtures']} fixtures")
    by_class = counts["by_class"]
    lines += [
        f"- Already stored before the week: {by_class[ALREADY_STORED]}; first stored this week: {by_class[NEW]}; "
        f"not stored at chain end: {by_class[NOT_STORED]}.",
        f"- Mismatch, no switch shown: {counts['no_switch_ids']} ids. Stored age unreadable: "
        f"{counts['unreadable_age_ids']} ids.",
        f"- Linked teams that are ranked: {counts['ranked_linked_teams']}.",
        f"- This week's new fixtures: {counts['opponents_losing_a_game']} opponents would lose a game; "
        f"{counts['board_teams_crossing_10']} teams on a public board would cross 10 games.",
        f"- Dates on which one pair played more than one held fixture: {counts['shared_date_pairs']}.",
    ]
    return "\n".join(lines) + "\n"


def fixture_rows(fixtures: dict) -> list:
    out = []
    for key, fixture in sorted(fixtures.items(), key=lambda item: tuple(str(part) for part in item[0])):
        day, side_a, side_b, score_a, score_b = key
        out.append(
            {
                "game_date": day,
                "side_a": side_a,
                "side_b": side_b,
                "name_a": fixture.names.get(side_a, ""),
                "name_b": fixture.names.get(side_b, ""),
                "score_a": score_a,
                "score_b": score_b,
                "held_ids": ";".join(sorted(fixture.held_ids)),
                "linked_teams": ";".join(sorted(fixture.linked_teams)),
                "distances": ";".join(sorted(fixture.distances)),
                "weekly_class": fixture.weekly_class,
                "links": ";".join(sorted(fixture.links)),
                "shards": ";".join(sorted(fixture.shards)),
            }
        )
    return out


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed-run", type=int)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--today", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)
    today = args.today or today_utc()
    try:
        previous, seed, next_seed = seeds_around(args.seed_run, today)
        previous_links = chain_links(previous, seed)
        links = chain_links(seed, next_seed)
        expected = expected_ranges(workflow_at(seed["head_sha"]))
        unexpected = sorted(set(links) - expected)
        missing = sorted(expected - set(links))
        if unexpected or missing:
            raise Incomplete(f"the week's links do not match the chain: missing {missing}, unexpected {unexpected}")
        start, end = window(previous_links, links)
        with tempfile.TemporaryDirectory() as workdir:
            reports = gather(links, {}, Path(workdir))
            sb = get_client()
            counts, fixtures = summarize(sb, reports, start, end, today)
    except Incomplete as exc:
        print(f"The week is not complete: {exc}", file=sys.stderr)
        return 1
    except ReadFailed as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # a client error's text carries the request URL and its TGS ids
        print(f"the summary failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    out_dir = args.out_dir or Path("data/exports") / f"tgs_band_shift_holds_{created(seed).date().isoformat()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    text = summary_markdown(seed, start, end, counts)
    (out_dir / "summary.md").write_text(text, encoding="utf-8")
    write_rows(out_dir / "held_fixtures.csv", FIXTURE_FIELDS, fixture_rows(fixtures), FIXTURE_FIELDS)
    print(text, end="")
    print(f"Wrote {out_dir / 'summary.md'} and {out_dir / 'held_fixtures.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
