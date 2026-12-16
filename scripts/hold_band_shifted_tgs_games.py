#!/usr/bin/env python3
"""Find the TGS games whose TGS id a club handed to another squad, before the import files them.

At the Aug 1 rollover a club can hand every TGS id to its next-younger squad while each id still
points at last season's team, and the import trusts an id match, so the new squad's games land on
that team. For one shard's scrape this reads each id's newest name since Aug 1, links the id through
its approved alias and the merge map, and marks it switched when no band the name can mean is one
the linked team holds and the id's games last season were against the team's band.

Report mode (the default) passes every game to the import and lists what it would hold; hold mode
leaves those games out. It writes nothing to the database, and prints counts and team names only:
TGS ids appear only in the files it writes for upload.

Usage:
    python scripts/hold_band_shifted_tgs_games.py <shard csv> [--mode report|hold] [--out-dir DIR]
        [--shard N] [--summary-file PATH] [--github-output PATH] [--as-of YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.audit_reused_provider_ids import READ_TRIES, page, today_utc, write_rows  # noqa: E402
from scripts.extract_and_import_tgs_teams import SIDES, _game_id  # noqa: E402
from scripts.find_cross_provider_duplicates import batched, get_client  # noqa: E402
from src.etl.enhanced_pipeline import EnhancedETLPipeline  # noqa: E402
from src.rankings.data_adapter import MERGE_MAP_LOAD_FAILED  # noqa: E402
from src.utils import reused_provider_ids as rule  # noqa: E402
from src.utils.merge_resolver import MergeResolver  # noqa: E402
from src.utils.provider_ids import clean_provider_id, is_blank_provider_id  # noqa: E402
from src.utils.second_squad_guard import season_start_for  # noqa: E402

logging.getLogger("httpx").setLevel(logging.WARNING)

TGS = "tgs"
ARTIFACT_PATTERN = "tgs-band-shift-hold-*"
ARTIFACT_NAME = "tgs-band-shift-hold-{run_number}-shard-{shard}"
REPORT, HOLD = "report", "hold"
VERB = {REPORT: "would hold", HOLD: "held"}
HELD, NO_SWITCH, UNREADABLE_AGE = "held", "mismatch, no switch shown", "stored age unreadable"
EXACT, OTHER_SCORE, UNSCORED, NONE = "exact", "other_score", "unscored", "none"
STORED_STRENGTH = (NONE, UNSCORED, OTHER_SCORE, EXACT)
REQUIRED_COLUMNS = (
    "team_id",
    "opponent_id",
    "team_name",
    "opponent_name",
    "schedule_id",
    "game_date",
    "goals_for",
    "goals_against",
)
HELD_COLUMNS = (
    "held_ids",
    "linked_teams",
    "linked_ages",
    "name_bands",
    "votes_for_team",
    "votes_other",
    "stored_match",
    "mode",
)
REPORT_COLUMNS = (
    "tgs_id",
    "tgs_name",
    "name_date",
    "schedule_id",
    "name_bands",
    "name_unique",
    "team_id_master",
    "team_name",
    "team_age_group",
    "team_bands",
    "distance",
    "votes_for_team",
    "votes_other",
    "held_fixtures",
    "disposition",
    "mode",
    "shard",
)
GAME_COLS = (
    "id,game_date,provider_id,home_team_master_id,away_team_master_id,home_provider_id,away_provider_id,"
    "home_score,away_score,is_excluded"
)
STORED_COLS = "id,game_date,home_provider_id,away_provider_id,home_score,away_score,is_excluded"
_MARKDOWN = re.compile(r"([\\|\[\]<>`*_!])")


class ReadFailed(Exception):
    """A failure the step cannot run past. Its message never carries a client error's text, which
    holds the request URL and the TGS ids in its filter."""


@dataclass
class IdReading:
    name: str
    day: str
    schedule_id: str
    reading: rule.NameReading


@dataclass
class Listed:
    tgs_id: str
    name: IdReading
    team: dict
    team_bands: frozenset
    disposition: str
    votes: tuple = (0, 0)
    fixtures: set = field(default_factory=set)


# --------------------------------------------------------------------------- reading the scrape


def score(value) -> object:
    """None when blank (the importer's test), an int when it parses, else the stripped text."""
    if EnhancedETLPipeline._is_empty_score(value):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return str(value).strip()


def side_key(row: dict, id_column: str, name_column: str) -> str:
    """A side of a game: its TGS id, or its name when TGS gave none."""
    return _game_id(row.get(id_column)) or f"name:{(row.get(name_column) or '').strip()}"


def fixture_key(row: dict) -> tuple:
    """(date, low side, high side, low side's score, high side's score): both rows of a game agree."""
    (team_id, team_name, _, _), (opponent_id, opponent_name, _, _) = SIDES
    sides = sorted(
        [
            (side_key(row, team_id, team_name), score(row.get("goals_for"))),
            (side_key(row, opponent_id, opponent_name), score(row.get("goals_against"))),
        ],
        key=lambda side: side[0],
    )
    return ((row.get("game_date") or "").strip(), sides[0][0], sides[1][0], sides[0][1], sides[1][1])


def in_scope(row: dict, season_start: date) -> bool:
    day = (row.get("game_date") or "").strip()
    return (
        day >= season_start.isoformat()
        and isinstance(score(row.get("goals_for")), int)
        and isinstance(score(row.get("goals_against")), int)
    )


def _flight_order(schedule_id: str) -> int:
    return int(schedule_id) if schedule_id.isdigit() else -1


def newest_names(rows: list, season_start: date) -> dict:
    """Each id's newest name since Aug 1, with that row's flight. A tie on the date goes to the
    greater flight, then the greater name, so the scrape's flight order cannot change it."""
    best: dict = {}
    for row in rows:
        day = (row.get("game_date") or "").strip()
        if day < season_start.isoformat():
            continue
        schedule_id = (row.get("schedule_id") or "").strip()
        for id_column, name_column, _, _ in SIDES:
            tgs_id = _game_id(row.get(id_column))
            if is_blank_provider_id(tgs_id):
                continue
            candidate = (day, _flight_order(schedule_id), (row.get(name_column) or "").strip(), schedule_id)
            if tgs_id not in best or candidate > best[tgs_id]:
                best[tgs_id] = candidate
    return {tgs_id: (name, day, schedule_id) for tgs_id, (day, _, name, schedule_id) in best.items()}


def flight_starts(rows: list) -> dict:
    """Each flight's first game date in the scrape."""
    starts: dict = {}
    for row in rows:
        day, schedule_id = (row.get("game_date") or "").strip(), (row.get("schedule_id") or "").strip()
        if day and (schedule_id not in starts or day < starts[schedule_id]):
            starts[schedule_id] = day
    return starts


def read_names(rows: list, season_start: date) -> dict:
    starts = flight_starts(rows)
    readings = {}
    for tgs_id, (name, day, schedule_id) in newest_names(rows, season_start).items():
        u_age_counts = starts.get(schedule_id, "") >= season_start.isoformat()
        reading = rule.read_name_bands(name, season_start.year, u_age_counts=u_age_counts)
        readings[tgs_id] = IdReading(name, day, schedule_id, reading)
    return readings


# --------------------------------------------------------------------------- deciding


def disposition(reading: rule.NameReading, team_bands: frozenset, votes: tuple) -> Optional[str]:
    """Whether to list an id, and how. None leaves it unlisted: its name gives no band, or agrees."""
    if not team_bands:
        return UNREADABLE_AGE
    if not rule.mismatches(reading, team_bands):
        return None
    return HELD if rule.has_switched(reading, team_bands, votes) else NO_SWITCH


def _category(d: int) -> str:
    if d < 0:
        return "older"
    return "one younger" if d == 1 else "two or more younger"


def distance(reading: rule.NameReading, team_bands: frozenset) -> str:
    """How far the name's band sits from the nearest of the team's: younger squads have the larger
    birth year. A single year's two possible bands are "uncertain" only when they fall in different
    categories."""
    categories = {
        _category(band - min(team_bands, key=lambda b: (abs(band - b), b))) for band in reading.bands
    }
    return categories.pop() if len(categories) == 1 else "uncertain"


def oriented_scores(game: dict, low: str) -> tuple:
    """A stored game's scores as (the side with TGS id `low`, the other side)."""
    scores = (game["home_score"], game["away_score"])
    return scores if str(game["home_provider_id"]) == low else scores[::-1]


def index_stored(stored: list) -> dict:
    """Stored games by (date, unordered pair of TGS ids)."""
    index = defaultdict(list)
    for game in stored:
        pair = frozenset((str(game["home_provider_id"]), str(game["away_provider_id"])))
        index[(game["game_date"], pair)].append(game)
    return index


def stored_match(key: tuple, index: dict) -> str:
    """How the database already holds a fixture: the strongest of its stored rows with the same date
    and pair of TGS ids, either way round. A fixture with a side TGS gave no id has none."""
    day, low, high, low_score, high_score = key
    if low.startswith("name:") or high.startswith("name:"):
        return NONE
    best = NONE
    for game in index.get((day, frozenset((low, high))), []):
        scores = oriented_scores(game, low)
        if scores == (low_score, high_score):
            found = EXACT
        elif None in scores:
            found = UNSCORED
        else:
            found = OTHER_SCORE
        best = max(best, found, key=STORED_STRENGTH.index)
    return best


# --------------------------------------------------------------------------- reading the database


def _read(table: str, build, order_col: str = "id") -> list:
    """Every row of a query, paged by `page`, which retries a transient failure itself."""
    try:
        return page(build, order_col)
    except Exception as exc:
        raise ReadFailed(f"failed reading {table}: {type(exc).__name__}") from None


def tgs_provider_id(sb) -> str:
    rows = _read("providers", lambda: sb.table("providers").select("id").eq("code", TGS))
    if not rows:
        raise ReadFailed("failed reading providers: no tgs row")
    return rows[0]["id"]


def approved_links(sb, provider_id: str, tgs_ids: list) -> dict:
    """Each id's approved alias target. A member of a compound `<id>;<id>` alias links only when the
    id has no plain approved alias."""
    plain = {}
    for batch in batched(sorted(tgs_ids)):
        rows = _read(
            "team_alias_map",
            lambda b=batch: (
                sb.table("team_alias_map")
                .select("id,provider_team_id,team_id_master")
                .eq("provider_id", provider_id)
                .eq("review_status", "approved")
                .in_("provider_team_id", b)
            ),
        )
        plain.update((str(row["provider_team_id"]), row["team_id_master"]) for row in rows)
    compound = _read(
        "team_alias_map",
        lambda: (
            sb.table("team_alias_map")
            .select("id,provider_team_id,team_id_master")
            .eq("provider_id", provider_id)
            .eq("review_status", "approved")
            .like("provider_team_id", "%;%")
        ),
    )
    wanted = set(tgs_ids)
    links = dict(plain)
    for row in compound:
        for member in (part.strip() for part in str(row["provider_team_id"]).split(";")):
            if member in wanted and member not in links:
                links[member] = row["team_id_master"]
    return links


def load_merges(sb) -> MergeResolver:
    """The merge map, reloaded on a failure: the resolver swallows its own error and only reports
    it through `version`, so a retry wrapper around it would never retry."""
    for _ in range(READ_TRIES):
        merges = MergeResolver(sb)
        merges.load_merge_map()
        if merges.version != MERGE_MAP_LOAD_FAILED:
            return merges
    raise ReadFailed("failed reading team_merge_map: the merge map did not load")


def read_teams(sb, team_ids, columns: str) -> dict:
    found = {}
    for batch in batched(sorted({t for t in team_ids if t})):
        rows = _read(
            "teams",
            lambda b=batch: sb.table("teams").select(columns).in_("team_id_master", b),
            "team_id_master",
        )
        found.update((row["team_id_master"], row) for row in rows)
    return found


def games_naming(
    sb, provider_id: str, columns: tuple, select: str, ids, first: str, last: Optional[str] = None
) -> dict:
    """id -> game: the TGS games dated from `first` (through `last`) with any of `ids` in one of
    `columns`."""

    def build(batch: list, column: str):
        query = sb.table("games").select(select).eq("provider_id", provider_id).in_(column, batch)
        query = query.gte("game_date", first)
        return query.lte("game_date", last) if last else query

    found = {}
    for column in columns:
        for batch in batched(sorted(set(ids))):
            for game in _read("games", lambda b=batch, c=column: build(b, c)):
                found[game["id"]] = game
    return found


def last_season_fixtures(sb, provider_id: str, merges: MergeResolver, families: dict, season: int) -> dict:
    """team -> its family's fixtures last season, read for every family in one batched pass."""
    rows = {row for family in families.values() for row in family}
    if not rows:
        return {}
    games = games_naming(
        sb,
        provider_id,
        ("home_team_master_id", "away_team_master_id"),
        GAME_COLS,
        rows,
        date(season - 1, 8, 1).isoformat(),
        date(season, 7, 31).isoformat(),
    )
    sides = [
        (g, side, other)
        for g in games.values()
        for side, other in (("home", "away"), ("away", "home"))
        if g[f"{side}_team_master_id"] in rows
    ]
    opponents = {merges.resolve(g[f"{o}_team_master_id"]) for g, _, o in sides if g[f"{o}_team_master_id"]}
    names = read_teams(sb, opponents, "team_id_master,team_name")
    fixtures = []
    for g, side, other in sides:
        opponent_row = g[f"{other}_team_master_id"]
        opponent = merges.resolve(opponent_row) if opponent_row else None
        fixtures.append(
            rule.Fixture(
                game_id=g["id"],
                day=g["game_date"],
                side=side,
                row=g[f"{side}_team_master_id"],
                provider_team_id=clean_provider_id(g[f"{side}_provider_id"]),
                opponent_row=opponent_row,
                opponent=opponent,
                opponent_name=(names.get(opponent) or {}).get("team_name") or "",
                own_score=g[f"{side}_score"],
                opponent_score=g[f"{other}_score"],
                excluded=bool(g["is_excluded"]),
            )
        )
    return {team: [f for f in fixtures if f.row in family] for team, family in families.items()}


def family_of(merges: MergeResolver, team_id: str) -> frozenset:
    return frozenset({team_id, *(d for d in merges.get_deprecated_teams() if merges.resolve(d) == team_id)})


# --------------------------------------------------------------------------- the step


def evaluate(sb, rows: list, as_of: date) -> tuple:
    """(listed ids by TGS id, stored games of the held ids indexed by date and pair)."""
    season_start = season_start_for(as_of)
    season = season_start.year
    readings = read_names(rows, season_start)
    scoped = {
        tgs_id
        for row in rows
        if in_scope(row, season_start)
        for id_column, _, _, _ in SIDES
        if not is_blank_provider_id(tgs_id := _game_id(row.get(id_column)))
    }
    provider_id = tgs_provider_id(sb)
    links = approved_links(sb, provider_id, sorted(scoped))
    merges = load_merges(sb)
    linked = {tgs_id: merges.resolve(team) for tgs_id, team in links.items()}
    teams = read_teams(sb, linked.values(), "team_id_master,team_name,age_group,is_deprecated")
    candidates = []
    for tgs_id in sorted(linked):
        team = teams.get(linked[tgs_id])
        if team and not team.get("is_deprecated") and tgs_id in readings:
            candidates.append((tgs_id, team, rule.stored_age_bands(team.get("age_group"), season)))
    mismatched = {
        team["team_id_master"]
        for tgs_id, team, bands in candidates
        if bands and rule.mismatches(readings[tgs_id].reading, bands)
    }
    families = {team_id: family_of(merges, team_id) for team_id in mismatched}
    fixtures = last_season_fixtures(sb, provider_id, merges, families, season)
    listed = {}
    for tgs_id, team, bands in candidates:
        team_id = team["team_id_master"]
        votes = (
            rule.switch_votes(fixtures[team_id], tgs_id, families[team_id], bands, season)
            if team_id in families
            else (0, 0)
        )
        kind = disposition(readings[tgs_id].reading, bands, votes)
        if kind:
            listed[tgs_id] = Listed(tgs_id, readings[tgs_id], team, bands, kind, votes)
    held_ids = {tgs_id for tgs_id, entry in listed.items() if entry.disposition == HELD}
    stored = (
        games_naming(
            sb, provider_id, ("home_provider_id", "away_provider_id"), STORED_COLS, held_ids, season_start.isoformat()
        )
        if held_ids
        else {}
    )
    return listed, index_stored(list(stored.values()))


def held_row_ids(row: dict, listed: dict) -> list:
    return [
        tgs_id
        for id_column, _, _, _ in SIDES
        if (tgs_id := _game_id(row.get(id_column))) in listed and listed[tgs_id].disposition == HELD
    ]


def _bands(bands) -> str:
    return "/".join(str(b) for b in sorted(bands))


def _cell(value) -> str:
    """Text a provider controls, made literal in a GitHub Markdown table cell."""
    return _MARKDOWN.sub(r"\\\1", str(value or "").replace("\r", " ").replace("\n", " ")).strip()


def summary_text(mode: str, shard: str, counts: dict, listed: dict, as_of: date) -> str:
    verb = VERB[mode]
    lines = [
        f"### TGS band-shift hold, shard {shard} ({mode} mode: {verb})",
        "",
        "| Fixtures | Count |",
        "|---|---|",
        f"| Found | {counts['fixtures_total']} ({counts['fixtures_in_scope']} scored since Aug 1) |",
        f"| {verb.capitalize()} | {counts['fixtures_held']} |",
        f"| Passed to import | {counts['fixtures_passed']} |",
        "",
    ]
    held = sorted((e for e in listed.values() if e.disposition == HELD), key=lambda e: e.name.name)
    if held:
        lines += ["| TGS team | Linked team | Fixtures |", "|---|---|---|"]
        lines += [f"| {_cell(e.name.name)} | {_cell(e.team.get('team_name'))} | {len(e.fixtures)} |" for e in held]
        lines.append("")
        if as_of.month == 7:
            lines += [
                "These games import onto the linked team at the next Aug 1 unless their card is decided first.",
                "",
            ]
    kinds = Counter(e.disposition for e in listed.values())
    lines.append(
        f"Mismatch, no switch shown: {kinds[NO_SWITCH]} ids. Stored age unreadable: {kinds[UNREADABLE_AGE]} ids."
    )
    return "\n".join(lines) + "\n"


def run(sb, csv_path: Path, out_dir: Path, mode: str, shard: str, as_of: date) -> tuple:
    """(counts, listed ids), after writing the step's four files."""
    with csv_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = list(reader.fieldnames or [])
        rows = list(reader)
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise ReadFailed(f"the scrape CSV lacks columns: {', '.join(missing)}")
    season_start = season_start_for(as_of)
    listed, stored = evaluate(sb, rows, as_of)
    all_keys, scoped_keys, held_keys = set(), set(), set()
    held_rows, kept = [], []
    for row in rows:
        key = fixture_key(row)
        all_keys.add(key)
        scoped = in_scope(row, season_start)
        ids = held_row_ids(row, listed) if scoped else []
        if scoped:
            scoped_keys.add(key)
        if not ids:
            kept.append(row)
            continue
        held_keys.add(key)
        entries = [listed[tgs_id] for tgs_id in ids]
        for entry in entries:
            entry.fixtures.add(key)
        held_rows.append(
            {
                **row,
                "held_ids": ";".join(ids),
                "linked_teams": ";".join(e.team["team_id_master"] for e in entries),
                "linked_ages": ";".join(e.team.get("age_group") or "" for e in entries),
                "name_bands": ";".join(_bands(e.name.reading.bands) for e in entries),
                "votes_for_team": ";".join(str(e.votes[0]) for e in entries),
                "votes_other": ";".join(str(e.votes[1]) for e in entries),
                "stored_match": stored_match(key, stored),
                "mode": mode,
            }
        )
    counts = {
        "mode": mode,
        "shard": shard,
        "fixtures_total": len(all_keys),
        "fixtures_in_scope": len(scoped_keys),
        "fixtures_held": len(held_keys),
        "fixtures_passed": len(all_keys) if mode == REPORT else len(all_keys) - len(held_keys),
    }
    report = [
        {
            "tgs_id": e.tgs_id,
            "tgs_name": e.name.name,
            "name_date": e.name.day,
            "schedule_id": e.name.schedule_id,
            "name_bands": _bands(e.name.reading.bands),
            "name_unique": e.name.reading.unique,
            "team_id_master": e.team["team_id_master"],
            "team_name": e.team.get("team_name") or "",
            "team_age_group": e.team.get("age_group") or "",
            "team_bands": _bands(e.team_bands),
            "distance": distance(e.name.reading, e.team_bands) if e.disposition == HELD else "",
            "votes_for_team": e.votes[0],
            "votes_other": e.votes[1],
            "held_fixtures": len(e.fixtures),
            "disposition": e.disposition,
            "mode": mode,
            "shard": shard,
        }
        for e in sorted(listed.values(), key=lambda e: e.tgs_id)
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    filtered = out_dir / "import.csv"
    if mode == REPORT:
        shutil.copyfile(csv_path, filtered)
    else:
        with filtered.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(kept)
    held_columns = (*columns, *HELD_COLUMNS)
    write_rows(out_dir / "held_games.csv", held_columns, held_rows, held_columns)
    write_rows(out_dir / "id_report.csv", REPORT_COLUMNS, report, REPORT_COLUMNS)
    (out_dir / "shard.json").write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
    return {**counts, "filtered_csv": str(filtered)}, listed


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("data/band-shift-hold"))
    parser.add_argument("--mode", choices=(REPORT, HOLD), default=REPORT)
    parser.add_argument("--shard", default="0")
    parser.add_argument("--summary-file", type=Path)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)
    as_of = args.as_of or today_utc()
    try:
        counts, listed = run(get_client(), args.csv_path, args.out_dir, args.mode, args.shard, as_of)
    except ReadFailed as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:  # a client error's text carries the request URL and its TGS ids
        print(f"the hold step failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    if args.summary_file:
        with args.summary_file.open("a", encoding="utf-8") as handle:
            handle.write(summary_text(args.mode, args.shard, counts, listed, as_of))
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as handle:
            handle.write(f"filtered_csv={counts['filtered_csv']}\n")
    kinds = Counter(e.disposition for e in listed.values())
    print(
        f"mode={args.mode} fixtures={counts['fixtures_total']} in_scope={counts['fixtures_in_scope']} "
        f"held={counts['fixtures_held']} passed={counts['fixtures_passed']} held_ids={kinds[HELD]} "
        f"no_switch_ids={kinds[NO_SWITCH]} unreadable_age_ids={kinds[UNREADABLE_AGE]}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
