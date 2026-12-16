"""The weekly count of the games the band-shift hold would keep out of the import.

The base week: seed run 200 (2026-12-15) and its `(chain)` successors cover every range the
workflow's dispatch step lists; seed run 100 (2026-12-07) and its successors are the week before. Shard 0 of the seed
link held one fixture, TGS id 501 (team T) against 601 (team C) on 2026-12-12, first stored inside
the week. Every other shard found no games, so its hold step was skipped. Each test changes one
input. `gh` and the database are doubles; nothing reaches GitHub or Supabase.
"""

import json
import logging
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

from scripts import audit_reused_provider_ids as audit
from scripts import check_scheduled_jobs as gh_runs
from scripts import hold_band_shifted_tgs_games as hold
from scripts import summarize_tgs_band_shift_holds as summ
from tests.unit.test_second_squad_guard import _Query as _GuardQuery

WORKFLOW_FILE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "tgs-event-scrape-import.yml"
REAL_WORKFLOW = WORKFLOW_FILE.read_text(encoding="utf-8")
TODAY = "2026-12-16"
TGS_UUID, GS_UUID = "prov-tgs", "prov-gs"
T, C, D = "team-t", "team-c", "team-d"
START = "2026-12-07T22:33:28+00:00"
END = "2026-12-15T04:35:45+00:00"
ROW_CAP = 5
COLUMNS = {
    "providers": {"id", "code"},
    "teams": {"id", "team_id_master", "team_name", "age_group", "gender", "is_deprecated"},
    "team_merge_map": {"deprecated_team_id", "canonical_team_id"},
    "rankings_full": {"team_id", "rank_in_cohort_final"},
    "games": {
        "id",
        "game_date",
        "provider_id",
        "home_team_master_id",
        "away_team_master_id",
        "home_provider_id",
        "away_provider_id",
        "home_score",
        "away_score",
        "is_excluded",
        "created_at",
        "scraped_at",
    },
}
CSV_COLS = [
    "provider",
    "event_id",
    "schedule_id",
    "team_id",
    "team_name",
    "opponent_id",
    "opponent_name",
    "game_date",
    "goals_for",
    "goals_against",
]


def _arms(text):
    steps = yaml.safe_load(text)["jobs"]["finalize"]["steps"]
    run = next(step for step in steps if step.get("name") == "Dispatch next chain link")["run"]
    return [(int(a), int(b)) for a, b in re.findall(r'^\s*"(\d+)-(\d+)"\)', run, re.M)]


ARMS = _arms(REAL_WORKFLOW)


# --------------------------------------------------------------------------- the database double


class _Query(_GuardQuery):
    def __init__(self, db, table):
        super().__init__(db, table)
        self._limit = None

    def _known(self, column):
        assert column in COLUMNS[self._table], f"{self._table}: unknown column {column!r}"

    def gt(self, column, value):
        assert isinstance(value, str)
        return self._add(column, lambda row: row[column] is not None and row[column] > value)

    def limit(self, n):
        self._limit = n
        return self

    def execute(self):
        assert self._order or (self._window is None and self._limit is None)
        self._db.executed.append(self._table)
        if self._db.failures.get(self._table, 0) > 0:
            self._db.failures[self._table] -= 1
            raise self._db.error
        rows = [row for row in self._db.tables[self._table] if all(test(row) for test in self._tests)]
        if self._order:
            rows.sort(key=lambda row: row[self._order])
        if self._window:
            rows = rows[self._window[0] : self._window[1] + 1]
        if self._limit is not None:
            rows = rows[: self._limit]
        return SimpleNamespace(data=[{c: row[c] for c in self._columns} for row in rows[:ROW_CAP]])


class _DB:
    def __init__(self, **tables):
        for name in COLUMNS:
            tables.setdefault(name, [])
        for name, rows in tables.items():
            for row in rows:
                assert set(row) == COLUMNS[name], f"{name} row has wrong columns: {set(row) ^ COLUMNS[name]}"
        self.tables = {name: list(reversed(rows)) for name, rows in tables.items()}
        self.executed, self.failures = [], {}
        self.error = RuntimeError("connection reset")

    def table(self, name):
        assert name in self.tables, f"query against unseeded table {name!r}"
        return _Query(self, name)


def team(team_id, age="u14", name=None):
    return {
        "id": f"row-{team_id}",
        "team_id_master": team_id,
        "team_name": name or team_id,
        "age_group": age,
        "gender": "Male",
        "is_deprecated": False,
    }


_gid = iter(range(1, 100_000))


def game(day, home, away, home_pid, away_pid, created, *, score=(2, 1), provider=TGS_UUID, excluded=False, gid=None):
    return {
        "id": gid or f"g-{next(_gid):05d}",
        "game_date": day,
        "provider_id": provider,
        "home_team_master_id": home,
        "away_team_master_id": away,
        "home_provider_id": home_pid,
        "away_provider_id": away_pid,
        "home_score": score[0],
        "away_score": score[1],
        "is_excluded": excluded,
        "created_at": created,
        "scraped_at": created,
    }


INSIDE = "2026-12-15T03:00:00+00:00"
BEFORE = "2026-12-01T00:00:00+00:00"
AFTER = "2026-12-15T09:00:00+00:00"


def base_db(games=None, teams=None, ranked=()):
    return _DB(
        providers=[{"id": TGS_UUID, "code": "tgs"}, {"id": GS_UUID, "code": "gotsport"}],
        teams=[team(T), team(C), team(D)] if teams is None else teams,
        games=[game("2026-12-12", T, C, "501", "601", INSIDE, gid="g-base")] if games is None else games,
        rankings_full=[{"team_id": t, "rank_in_cohort_final": 3} for t in ranked],
    )


# --------------------------------------------------------------------------- the GitHub double


def stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def run_record(run_id, number, event, created, title, *, updated=None, actor="github-actions[bot]", sha="sha-1"):
    return {
        "id": run_id,
        "run_number": number,
        "event": event,
        "status": "completed",
        "conclusion": "success",
        "created_at": stamp(created),
        "updated_at": stamp(updated or created + timedelta(minutes=8)),
        "display_title": title,
        "actor": {"login": actor},
        "head_sha": sha,
        "run_attempt": 1,
    }


def shard_jobs(shards=range(5), held=(), imported=(), import_failed=(), scrape_failed=()):
    jobs = [{"id": 1, "name": "prepare", "conclusion": "success", "steps": []}]
    for n in shards:
        conclusion = "failure" if n in scrape_failed else "success"
        jobs.append({"id": 10 + n, "name": f"scrape ({n})", "conclusion": conclusion})
    for n in shards:
        hold_result = "success" if n in held else "skipped"
        import_result = "success" if n in held or n in imported else "skipped"
        jobs.append(
            {
                "id": 20 + n,
                "name": f"import ({n})",
                "conclusion": "failure" if n in import_failed else "success",
                "steps": [
                    {"name": "Find scraped CSV file", "conclusion": "success"},
                    {"name": "Hold band-shifted games", "conclusion": hold_result},
                    {"name": "Import Games", "conclusion": import_result},
                ],
            }
        )
    return jobs


class World:
    def __init__(self):
        self.runs, self.jobs, self.artifacts = {}, {}, {}
        self.workflows = {"sha-1": REAL_WORKFLOW}
        self.calls = []
        self.contents_failures = 0
        self.held_columns = {}

    def week(self, seed_id, number, created, *, ranges=None):
        """range -> run: a seed and one `(chain)` successor per further range."""
        links = {}
        for i, (a, b) in enumerate(ranges or ARMS):
            moment = created + timedelta(minutes=10 * i)
            if i == 0:
                title = f"TGS Event Scrape · {a}-{b} (scheduled, chain start)"
                record = run_record(seed_id, number, "schedule", moment, title)
            else:
                title = f"TGS Event Scrape · {a}-{b} (chain)"
                record = run_record(seed_id + i, number + i, "workflow_dispatch", moment, title)
            self.add(record)
            links[(a, b)] = record
        return links

    def add(self, record, jobs=None):
        self.runs[record["id"]] = record
        self.jobs[record["id"]] = jobs or shard_jobs()
        return record

    def artifact(self, record, shard, *, held=(), report=(), mode="report", manifest=None, drop=(), held_columns=None):
        name = f"tgs-band-shift-hold-{record['run_number']}-shard-{shard}"
        keys = {hold.fixture_key(row) for row in held}
        files = {
            "shard.json": manifest
            or {
                "mode": mode,
                "shard": str(shard),
                "fixtures_total": len(keys),
                "fixtures_in_scope": len(keys),
                "fixtures_held": len(keys),
                "fixtures_passed": len(keys),
            },
            "held_games.csv": list(held),
            "id_report.csv": list(report),
        }
        for name_to_drop in drop:
            files.pop(name_to_drop)
        self.held_columns[name] = held_columns or [*CSV_COLS, *hold.HELD_COLUMNS]
        self.artifacts.setdefault(record["id"], {})[name] = files

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        if command[:3] == ["gh", "run", "download"]:
            return self._download(command)
        assert command[:2] == ["gh", "api"], command
        if "Accept: application/vnd.github.raw+json" in command:
            if self.contents_failures:
                self.contents_failures -= 1
                raise subprocess.CalledProcessError(1, command, stderr="HTTP 502")
            sha = parse_qs(urlsplit(command[-1]).query)["ref"][0]
            return subprocess.CompletedProcess(command, 0, stdout=self.workflows[sha], stderr="")
        path = command[4].split("/actions/", 1)[1]
        url = urlsplit(path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        if url.path.endswith("/runs"):
            since = query["created"].lstrip(">=")
            runs = [
                r
                for r in self.runs.values()
                if r["event"] == query["event"]
                and ("actor" not in query or r["actor"]["login"] == query["actor"])
                and r["created_at"][:10] >= since
            ]
            payload = {"total_count": len(runs), "workflow_runs": runs}
        else:
            run_id = int(url.path.split("/")[1])
            payload = {"total_count": len(self.jobs[run_id]), "jobs": self.jobs[run_id]}
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(payload), stderr="")

    def _download(self, command):
        run_id, pattern = int(command[3]), command[command.index("-p") + 1]
        folder = Path(command[command.index("-D") + 1])
        assert pattern == hold.ARTIFACT_PATTERN
        artifacts = self.artifacts.get(run_id, {})
        if not artifacts:
            message = "no artifact matches any of the names or patterns provided"
            raise subprocess.CalledProcessError(1, command, stderr=message)
        for name, files in artifacts.items():
            target = folder / name
            target.mkdir(parents=True)
            for file_name, content in files.items():
                if file_name == "shard.json":
                    text = json.dumps(content) if content is not None else ""
                    (target / file_name).write_text(text, encoding="utf-8")
                elif content is None:
                    (target / file_name).write_bytes(b"")
                else:
                    columns = self.held_columns[name] if file_name == "held_games.csv" else hold.REPORT_COLUMNS
                    audit.write_rows(target / file_name, columns, content, columns)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")


def held_rows(a, b, day="2026-12-12", score=(2, 1), *, held=("a",), name_a="Club FC 2013/14", name_b="Other SC"):
    """A held fixture's two perspective rows, as the hold step writes them."""
    ids = {"a": a, "b": b}
    held_ids = ";".join(ids[side] for side in held)
    extra = {
        "held_ids": held_ids,
        "linked_teams": ";".join(f"team-of-{ids[side]}" for side in held),
        "linked_ages": "u14",
        "name_bands": "2014",
        "votes_for_team": "2",
        "votes_other": "0",
        "stored_match": "none",
        "mode": "report",
    }
    base = {"provider": "tgs", "event_id": "4160", "schedule_id": "9001", "game_date": day}
    return [
        {**base, "team_id": a, "team_name": name_a, "opponent_id": b, "opponent_name": name_b,
         "goals_for": str(score[0]), "goals_against": str(score[1]), **extra},
        {**base, "team_id": b, "team_name": name_b, "opponent_id": a, "opponent_name": name_a,
         "goals_for": str(score[1]), "goals_against": str(score[0]), **extra},
    ]


def report_row(tgs_id, team_id, disposition="held", distance="one younger", held_fixtures=1):
    return {
        "tgs_id": tgs_id,
        "tgs_name": f"TGS team {tgs_id}",
        "name_date": "2026-12-12",
        "schedule_id": "9001",
        "name_bands": "2014",
        "name_unique": "True",
        "team_id_master": team_id,
        "team_name": team_id,
        "team_age_group": "u14",
        "team_bands": "2013",
        "distance": distance if disposition == "held" else "",
        "votes_for_team": "2",
        "votes_other": "0",
        "held_fixtures": str(held_fixtures) if disposition == "held" else "0",
        "disposition": disposition,
        "mode": "report",
        "shard": "0",
    }


def base_world():
    world = World()
    world.previous = world.week(100, 400, datetime(2026, 12, 7, 19, 58, 30, tzinfo=timezone.utc))
    last = world.previous[ARMS[-1]]
    last["updated_at"] = "2026-12-07T22:33:28Z"
    world.this = world.week(200, 421, datetime(2026, 12, 15, 2, 20, 16, tzinfo=timezone.utc))
    world.this[ARMS[-1]]["updated_at"] = "2026-12-15T04:35:45Z"
    seed = world.this[ARMS[0]]
    world.jobs[seed["id"]] = shard_jobs(held=(0,))
    world.artifact(seed, 0, held=held_rows("501", "601"), report=[report_row("501", T)])
    return world


def fake_loader(database):
    def load(sb, today):
        meta = audit.team_meta(sb)
        first = (today - timedelta(days=365)).isoformat()
        games = [
            g
            for g in database.tables["games"]
            if first <= g["game_date"] <= today.isoformat()
            and g["home_score"] is not None
            and g["away_score"] is not None
            and not g["is_excluded"]
            and g["home_team_master_id"]
            and g["away_team_master_id"]
        ]
        return dict(audit.eligible_counts(games, meta, {}, set()))

    return load


@pytest.fixture(autouse=True)
def _github_state(monkeypatch):
    monkeypatch.setattr(gh_runs, "_github_failed", False)


def run(tmp_path, monkeypatch, world=None, database=None, *args, loader=None):
    world = world or base_world()
    database = database or base_db()
    monkeypatch.setattr(subprocess, "run", world)
    monkeypatch.setattr(summ, "get_client", lambda: database)
    monkeypatch.setattr(summ, "ranking_loader", loader or fake_loader(database))
    monkeypatch.setattr(summ, "ranking_exclusions", lambda sb: set())
    out = tmp_path / "out"
    code = summ.main(["--out-dir", str(out), "--today", TODAY, *args])
    summary = (out / "summary.md").read_text(encoding="utf-8") if (out / "summary.md").exists() else ""
    return SimpleNamespace(code=code, out=out, summary=summary, world=world, db=database)


def counts_line(summary, label):
    return next(line for line in summary.splitlines() if label in line)


# --------------------------------------------------------------------------- complete weeks


def test_a_complete_week_whose_final_link_found_no_games_is_summarized(tmp_path, monkeypatch, capsys):
    result = run(tmp_path, monkeypatch)

    assert result.code == 0, capsys.readouterr().err
    assert "Would hold: 1 fixtures across 1 TGS ids." in result.summary
    assert "first stored this week: 1" in result.summary
    downloads = [c for c in result.world.calls if c[:3] == ["gh", "run", "download"]]
    assert [c[3] for c in downloads] == ["200"]


def test_a_red_finalize_after_successful_imports_still_counts(tmp_path, monkeypatch):
    world = base_world()
    world.this[ARMS[-1]]["conclusion"] = "failure"

    assert run(tmp_path, monkeypatch, world).code == 0


def test_a_report_only_week_that_held_nothing_still_reports_its_other_ids(tmp_path, monkeypatch):
    world = base_world()
    seed = world.this[ARMS[0]]
    world.artifacts.clear()
    others = [report_row("511", T, "mismatch, no switch shown"), report_row("512", C, "stored age unreadable")]
    world.artifact(seed, 0, report=others)
    result = run(tmp_path, monkeypatch, world)

    assert result.code == 0
    assert "Would hold: 0 fixtures across 0 TGS ids." in result.summary
    assert "Mismatch, no switch shown: 1 ids. Stored age unreadable: 1 ids." in result.summary
    assert "0 opponents would lose a game; 0 teams on a public board" in result.summary
    assert (result.out / "held_fixtures.csv").read_text(encoding="utf-8").strip().count("\n") == 0


def _refused(tmp_path, monkeypatch, world, capsys, needle):
    result = run(tmp_path, monkeypatch, world)
    err = capsys.readouterr().err
    assert result.code == 1
    assert needle in err, err
    assert not (result.out / "summary.md").exists()


def test_a_failed_import_shard_on_the_seed_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.jobs[200] = shard_jobs(held=(0,), import_failed=(2,))
    _refused(tmp_path, monkeypatch, world, capsys, "import shard 2 concluded failure")


def test_a_failed_scrape_shard_on_the_final_link_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    final = world.this[ARMS[-1]]
    world.jobs[final["id"]] = shard_jobs(scrape_failed=(1,))
    _refused(tmp_path, monkeypatch, world, capsys, "scrape shard 1 concluded failure")


def test_a_missing_link_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    del world.runs[world.this[ARMS[3]]["id"]]
    _refused(tmp_path, monkeypatch, world, capsys, f"missing [{ARMS[3]}]")


def test_a_link_the_workflow_at_the_seed_s_commit_does_not_list_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    a, b = ARMS[2]
    world.workflows["sha-1"] = REAL_WORKFLOW.replace(f'"{a}-{b}")', '"1-2")')
    _refused(tmp_path, monkeypatch, world, capsys, f"unexpected [{ARMS[2]}]")


def test_a_link_that_never_built_its_import_shards_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    link = world.this[ARMS[1]]
    world.jobs[link["id"]] = [j for j in shard_jobs() if not j["name"].startswith("import")]
    _refused(tmp_path, monkeypatch, world, capsys, "its scrape and import shards do not match")


def test_a_second_successful_hold_shard_without_its_own_artifact_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.jobs[200] = shard_jobs(held=(0, 1))
    _refused(tmp_path, monkeypatch, world, capsys, "tgs-band-shift-hold-421-shard-1: shard.json is missing")


@pytest.mark.parametrize("missing", ["shard.json", "held_games.csv", "id_report.csv"])
def test_an_artifact_missing_any_of_its_three_files_refuses_the_week(tmp_path, monkeypatch, capsys, missing):
    world = base_world()
    world.artifacts.clear()
    world.artifact(world.this[ARMS[0]], 0, held=held_rows("501", "601"), report=[report_row("501", T)], drop=(missing,))
    _refused(tmp_path, monkeypatch, world, capsys, missing)


def test_a_zero_byte_id_report_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.artifacts[200]["tgs-band-shift-hold-421-shard-0"]["id_report.csv"] = None
    _refused(tmp_path, monkeypatch, world, capsys, "id_report.csv is missing or empty")


def test_a_manifest_naming_another_shard_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.artifacts[200]["tgs-band-shift-hold-421-shard-0"]["shard.json"]["shard"] = "3"
    _refused(tmp_path, monkeypatch, world, capsys, "does not describe shard 0")


def test_held_rows_disagreeing_with_the_manifest_s_count_refuse_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.artifacts[200]["tgs-band-shift-hold-421-shard-0"]["shard.json"]["fixtures_held"] = 2
    _refused(tmp_path, monkeypatch, world, capsys, "does not hold the fixtures shard.json counts")


def test_an_import_beside_a_skipped_hold_step_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.jobs[200] = shard_jobs(held=(0,), imported=(3,))
    _refused(tmp_path, monkeypatch, world, capsys, "shard 3 imported without its hold step")


@pytest.mark.parametrize("modes", [("hold",), ("report", "hold")], ids=["all-hold", "mixed"])
def test_a_week_that_did_not_run_report_only_is_refused(tmp_path, monkeypatch, capsys, modes):
    world = base_world()
    world.artifacts.clear()
    world.jobs[200] = shard_jobs(held=tuple(range(len(modes))))
    for shard, mode in enumerate(modes):
        report = [report_row("511", T, "mismatch, no switch shown")]
        world.artifact(world.this[ARMS[0]], shard, report=report, mode=mode)
    _refused(tmp_path, monkeypatch, world, capsys, "did not run report-only")


def test_a_frozen_week_with_no_hold_report_is_refused(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.artifacts.clear()
    world.jobs[200] = shard_jobs()
    _refused(tmp_path, monkeypatch, world, capsys, "the chain did not run the hold step")


# --------------------------------------------------------------------------- seeds and the window


def test_an_older_seed_uses_only_its_own_week_while_the_next_week_runs(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.week(50, 300, datetime(2026, 11, 30, 19, 33, 22, tzinfo=timezone.utc))
    old_seed = world.previous[ARMS[0]]
    world.jobs[old_seed["id"]] = shard_jobs(held=(0,))
    world.artifact(old_seed, 0, held=held_rows("501", "601"), report=[report_row("501", T)])
    boundary = run_record(999, 999, "workflow_dispatch", datetime(2026, 12, 15, 2, 20, 16, tzinfo=timezone.utc),
                          f"TGS Event Scrape · {ARMS[1][0]}-{ARMS[1][1]} (chain)")
    world.add(boundary, shard_jobs(import_failed=(0,)))
    database = base_db(games=[game("2026-12-12", T, C, "501", "601", "2026-12-07T21:00:00+00:00", gid="g-old")])
    result = run(tmp_path, monkeypatch, world, database, "--seed-run", "100")

    assert result.code == 0, capsys.readouterr().err
    assert "week of seed run 400 (100)" in result.summary
    assert [c[3] for c in result.world.calls if c[:3] == ["gh", "run", "download"]] == ["100"]


def test_without_an_earlier_seed_the_week_s_start_cannot_be_set(tmp_path, monkeypatch, capsys):
    world = base_world()
    for record in world.previous.values():
        del world.runs[record["id"]]
    _refused(tmp_path, monkeypatch, world, capsys, "no earlier scheduled run")


def test_a_window_whose_start_is_not_before_its_end_is_refused(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.previous[ARMS[2]]["updated_at"] = "2026-12-15T05:00:00Z"
    _refused(tmp_path, monkeypatch, world, capsys, "the week's window is empty")


@pytest.mark.parametrize(
    "created,label",
    [
        ("2026-12-07T21:00:00+00:00", "Already stored before the week: 1"),
        (START, "Already stored before the week: 1"),
        (END, "first stored this week: 1"),
        (AFTER, "not stored at chain end: 1"),
    ],
    ids=["after-previous-seed-before-its-chain-ended", "exactly-at-start", "exactly-at-end", "after-end"],
)
def test_a_copy_is_aged_by_the_window_between_the_two_chains_ends(tmp_path, monkeypatch, created, label):
    database = base_db(games=[game("2026-12-12", T, C, "501", "601", created)])
    result = run(tmp_path, monkeypatch, None, database)

    assert result.code == 0
    assert label in result.summary


# --------------------------------------------------------------------------- counting fixtures


def test_one_fixture_seen_in_two_shards_counts_once(tmp_path, monkeypatch):
    world = base_world()
    world.jobs[200] = shard_jobs(held=(0, 1))
    world.artifact(world.this[ARMS[0]], 1, held=held_rows("501", "601")[::-1], report=[report_row("501", T)])
    result = run(tmp_path, monkeypatch, world)

    assert "Would hold: 1 fixtures across 1 TGS ids." in result.summary


@pytest.mark.parametrize(
    "stored,label",
    [
        (game("2026-12-12", C, T, "601", "501", INSIDE, score=(1, 2)), "first stored this week: 1"),
        (game("2026-12-12", T, C, "501", "601", BEFORE, score=(3, 1)), "Already stored before the week: 1"),
        (game("2026-12-12", T, C, "501", "601", INSIDE, provider=GS_UUID), "not stored at chain end: 1"),
    ],
    ids=["manual-run-copy-other-way-round", "re-scored-in-place", "another-provider"],
)
def test_the_stored_copy_is_found_by_date_and_pair_on_tgs_only(tmp_path, monkeypatch, stored, label):
    result = run(tmp_path, monkeypatch, None, base_db(games=[stored]))

    assert label in result.summary


def _spy_hidden(monkeypatch):
    seen = {}
    real = summ.crossings

    def spy(sb, today, loader, exclusions, changes):
        seen["hidden"] = set(changes.hidden)
        return real(sb, today, loader, exclusions, changes)

    monkeypatch.setattr(summ, "crossings", spy)
    return seen


def test_twins_one_before_the_week_leave_the_fixture_already_stored_and_hide_nothing(tmp_path, monkeypatch):
    seen = _spy_hidden(monkeypatch)
    database = base_db(
        games=[
            game("2026-12-12", T, C, "501", "601", INSIDE, gid="g-in"),
            game("2026-12-12", T, C, "501", "601", BEFORE, gid="g-old"),
        ]
    )
    result = run(tmp_path, monkeypatch, None, database)

    assert "Already stored before the week: 1" in result.summary
    assert seen["hidden"] == set()


def test_a_new_fixture_hides_only_its_copy_stored_inside_the_week(tmp_path, monkeypatch):
    seen = _spy_hidden(monkeypatch)
    database = base_db(
        games=[
            game("2026-12-12", T, C, "501", "601", INSIDE, gid="g-in"),
            game("2026-12-12", T, C, "501", "601", AFTER, gid="g-late"),
        ]
    )
    run(tmp_path, monkeypatch, None, database)

    assert seen["hidden"] == {"g-in"}


def test_a_same_day_rematch_with_one_stored_copy_gives_it_to_the_matching_fixture_only(tmp_path, monkeypatch):
    seen = _spy_hidden(monkeypatch)
    world = base_world()
    world.artifacts.clear()
    rows = held_rows("501", "601", score=(2, 2)) + held_rows("501", "601", score=(1, 4))
    world.artifact(world.this[ARMS[0]], 0, held=rows, report=[report_row("501", T, held_fixtures=2)])
    database = base_db(games=[game("2026-12-12", T, C, "501", "601", INSIDE, score=(1, 4), gid="g-one")])
    result = run(tmp_path, monkeypatch, world, database)

    assert "first stored this week: 1; not stored at chain end: 1" in result.summary
    assert "more than one held fixture: 1" in result.summary
    assert seen["hidden"] == {"g-one"}


def test_the_same_id_at_two_distances_in_two_shards_files_each_fixture_by_its_own_shard(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    world.jobs[200] = shard_jobs(held=(0, 1))
    seed = world.this[ARMS[0]]
    world.artifact(seed, 0, held=held_rows("501", "601"), report=[report_row("501", T, distance="one younger")])
    second = held_rows("501", "602", day="2026-12-13")
    world.artifact(seed, 1, held=second, report=[report_row("501", T, distance="older")])
    result = run(tmp_path, monkeypatch, world)

    assert "one younger: 1 ids, 1 fixtures" in result.summary
    assert "older: 1 ids, 1 fixtures" in result.summary
    assert "two or more younger: 0 ids, 0 fixtures" in result.summary


def test_an_uncertain_distance_is_counted(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    report = [report_row("501", T, distance="uncertain")]
    world.artifact(world.this[ARMS[0]], 0, held=held_rows("501", "601"), report=report)

    assert "uncertain: 1 ids, 1 fixtures" in run(tmp_path, monkeypatch, world).summary


def test_the_order_artifacts_arrive_in_does_not_change_the_totals(tmp_path, monkeypatch):
    def world_with(order):
        world = base_world()
        world.artifacts.clear()
        world.jobs[200] = shard_jobs(held=(0, 1))
        seed = world.this[ARMS[0]]
        artifacts = [
            (0, held_rows("501", "601"), [report_row("501", T)]),
            (
                1,
                held_rows("501", "601") + held_rows("502", "602"),
                [report_row("501", T), report_row("502", T, distance="older")],
            ),
        ]
        for shard, rows, report in (artifacts if order else artifacts[::-1]):
            world.artifact(seed, shard, held=rows, report=report)
        return world

    first = run(tmp_path / "a", monkeypatch, world_with(True)).summary
    second = run(tmp_path / "b", monkeypatch, world_with(False)).summary
    assert first == second
    assert "Would hold: 2 fixtures across 2 TGS ids." in first


# --------------------------------------------------------------------------- the ranking counts


def test_an_excluded_copy_is_not_counted_against_anyone(tmp_path, monkeypatch):
    seen = _spy_hidden(monkeypatch)
    database = base_db(games=[game("2026-12-12", T, C, "501", "601", INSIDE, excluded=True)])
    result = run(tmp_path, monkeypatch, None, database)

    assert seen["hidden"] == set()
    assert "0 opponents would lose a game" in result.summary


def test_a_fixture_held_on_both_sides_costs_both_teams_an_opponent(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    rows = held_rows("501", "601", held=("a", "b"))
    world.artifact(world.this[ARMS[0]], 0, held=rows, report=[report_row("501", T), report_row("601", C)])

    assert "2 opponents would lose a game" in run(tmp_path, monkeypatch, world).summary


def test_an_id_held_only_in_another_fixture_does_not_cost_this_fixture_an_opponent(tmp_path, monkeypatch):
    """601 is held in its own game against 701, not in this one: only 501's side of this game counts."""
    world = base_world()
    world.artifacts.clear()
    world.jobs[200] = shard_jobs(held=(0, 1))
    seed = world.this[ARMS[0]]
    world.artifact(seed, 0, held=held_rows("501", "601"), report=[report_row("501", T)])
    world.artifact(seed, 1, held=held_rows("601", "701", day="2026-12-05"), report=[report_row("601", C)])
    games = [game("2026-12-12", T, C, "501", "601", INSIDE), game("2026-12-05", C, D, "601", "701", INSIDE)]
    result = run(tmp_path, monkeypatch, world, base_db(games=games))

    assert "2 opponents would lose a game" in result.summary


def test_one_board_team_falling_from_ten_games_to_nine_is_one_crossing(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    world.artifact(
        world.this[ARMS[0]],
        0,
        held=held_rows("501", "601") + held_rows("502", "602"),
        report=[report_row("501", T), report_row("502", "team-x")],
    )
    games = [
        game("2026-12-12", T, C, "501", "601", INSIDE),
        game("2026-12-12", "team-x", "team-y", "502", "602", INSIDE),
    ]
    for n in range(9):
        games.append(game(f"2026-11-{n + 1:02d}", T, D, "501", "901", BEFORE))
        games.append(game(f"2026-11-{n + 1:02d}", "team-x", D, "502", "901", BEFORE))
    for n in range(10):
        games.append(game(f"2026-10-{n + 1:02d}", C, D, "601", "901", BEFORE))
        games.append(game(f"2026-10-{n + 1:02d}", "team-y", D, "602", "901", BEFORE))
    teams = [team(T), team(C), team(D), team("team-x", age="u9"), team("team-y")]
    result = run(tmp_path, monkeypatch, world, base_db(games=games, teams=teams))

    assert result.code == 0
    assert "1 teams on a public board would cross 10 games" in result.summary


def test_a_recount_that_disagrees_with_the_ranking_loader_stops_before_writing(tmp_path, monkeypatch, capsys):
    result = run(tmp_path, monkeypatch, loader=lambda sb, today: {T: 5})

    assert result.code == 1
    assert "the summary failed: RuntimeError" in capsys.readouterr().err
    assert not (result.out / "summary.md").exists()


def test_ranked_linked_teams_count_each_held_team_once(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    world.artifact(
        world.this[ARMS[0]],
        0,
        held=held_rows("501", "601") + held_rows("502", "602"),
        report=[report_row("501", T), report_row("502", T), report_row("511", C, "mismatch, no switch shown")],
    )
    result = run(tmp_path, monkeypatch, world, base_db(ranked=(T, C)))

    assert "Linked teams that are ranked: 1." in result.summary


def test_the_opponent_count_reads_team_metadata_once(tmp_path, monkeypatch):
    calls = []
    real = summ.team_meta
    monkeypatch.setattr(summ, "team_meta", lambda sb: calls.append(1) or real(sb))
    world = base_world()
    world.artifacts.clear()
    days = (("2026-12-12", "601"), ("2026-12-13", "602"), ("2026-12-14", "603"))
    rows = [r for day, opp in days for r in held_rows("501", opp, day=day)]
    world.artifact(world.this[ARMS[0]], 0, held=rows, report=[report_row("501", T, held_fixtures=3)])
    games = [game(day, T, C, "501", opp, INSIDE) for day, opp in days]
    run(tmp_path, monkeypatch, world, base_db(games=games))

    assert calls == [1]


def test_no_tgs_id_reaches_the_terminal_and_the_http_log_is_quiet(tmp_path, monkeypatch, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    result = run(tmp_path, monkeypatch)
    captured = capsys.readouterr()

    assert result.code == 0
    for text in (captured.out, captured.err, caplog.text):
        assert "501" not in text and "601" not in text
    assert logging.getLogger("httpx").level >= logging.WARNING


# --------------------------------------------------------------------------- the weekly sheet, shard checks and ranking filters


def _fixture_csv(result):
    import csv

    with (result.out / "held_fixtures.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_the_weekly_sheet_names_each_side_however_the_scrape_spelled_its_id(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    rows = held_rows("501.0", "601", name_a="Club FC 2013/14", name_b=" Other SC ")
    for row in rows:
        row["held_ids"] = "501"
    world.artifact(world.this[ARMS[0]], 0, held=rows, report=[report_row("501", T)])
    result = run(tmp_path, monkeypatch, world)

    sheet = _fixture_csv(result)
    assert [(r["side_a"], r["name_a"], r["side_b"], r["name_b"]) for r in sheet] == [
        ("501", "Club FC 2013/14", "601", " Other SC ")
    ]
    assert (sheet[0]["weekly_class"], sheet[0]["held_ids"]) == ("new", "501")


@pytest.mark.parametrize(
    "report,needle",
    [([], "does not list the ids"), ([report_row("501", T, held_fixtures=2)], "does not list the ids")],
    ids=["no-held-id-listed", "wrong-fixture-count"],
)
def test_an_id_report_disagreeing_with_the_held_games_refuses_the_week(tmp_path, monkeypatch, capsys, report, needle):
    world = base_world()
    world.artifacts.clear()
    world.artifact(world.this[ARMS[0]], 0, held=held_rows("501", "601"), report=report)
    _refused(tmp_path, monkeypatch, world, capsys, needle)


def test_a_held_games_file_without_the_hold_step_s_header_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.artifacts.clear()
    columns = [c for c in CSV_COLS if c != "goals_for"] + list(hold.HELD_COLUMNS)
    rows = [{k: v for k, v in r.items() if k != "goals_for"} for r in held_rows("501", "601")]
    world.artifact(world.this[ARMS[0]], 0, held=rows, report=[report_row("501", T)], held_columns=columns)
    _refused(tmp_path, monkeypatch, world, capsys, "does not carry the hold step's header")


def test_a_team_ranked_by_nothing_is_not_counted_ranked(tmp_path, monkeypatch):
    database = base_db()
    database.tables["rankings_full"] = [{"team_id": T, "rank_in_cohort_final": None}]

    assert "Linked teams that are ranked: 0." in run(tmp_path, monkeypatch, None, database).summary


def test_an_opponent_the_ranking_run_would_not_read_loses_no_game(tmp_path, monkeypatch):
    no_gender = dict(team(C), gender="")

    result = run(tmp_path, monkeypatch, None, base_db(teams=[team(T), no_gender, team(D)]))

    assert "0 opponents would lose a game" in result.summary


def test_an_opponent_filed_on_a_merged_away_row_counts_as_its_survivor(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    world.artifact(world.this[ARMS[0]], 0, held=held_rows("502", "602"), report=[report_row("502", T)])
    database = base_db(
        games=[game("2026-12-12", T, "old-c", "502", "602", INSIDE)],
        teams=[team(T), team(C), team(D), dict(team("old-c"), is_deprecated=True)],
    )
    database.tables["team_merge_map"] = [{"deprecated_team_id": "old-c", "canonical_team_id": C}]
    result = run(tmp_path, monkeypatch, world, database, loader=lambda sb, today: {T: 1, C: 1})

    assert "1 opponents would lose a game" in result.summary


def test_a_copy_matching_neither_game_of_a_rematch_goes_to_neither(tmp_path, monkeypatch):
    world = base_world()
    world.artifacts.clear()
    rows = held_rows("501", "601", score=(2, 2)) + held_rows("501", "601", score=(1, 4))
    world.artifact(world.this[ARMS[0]], 0, held=rows, report=[report_row("501", T, held_fixtures=2)])
    database = base_db(games=[game("2026-12-12", T, C, "501", "601", INSIDE, score=(3, 3))])

    assert "not stored at chain end: 2" in run(tmp_path, monkeypatch, world, database).summary


def test_a_link_still_running_refuses_the_week(tmp_path, monkeypatch, capsys):
    world = base_world()
    world.this[ARMS[-1]]["status"] = "in_progress"
    _refused(tmp_path, monkeypatch, world, capsys, "has not completed")


def test_without_a_seed_run_the_newest_finished_week_is_summarized(tmp_path, monkeypatch, capsys):
    world = base_world()
    running = run_record(300, 430, "schedule", datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc),
                         "TGS Event Scrape · 3400-3550 (scheduled, chain start)")
    running["status"] = "in_progress"
    world.add(running)
    result = run(tmp_path, monkeypatch, world)

    assert result.code == 0, capsys.readouterr().err
    assert "week of seed run 421 (200)" in result.summary


def test_a_recount_disagreement_prints_its_class_only(tmp_path, monkeypatch, capsys):
    run(tmp_path, monkeypatch, loader=lambda sb, today: {T: 5})

    assert capsys.readouterr().err == "the summary failed: RuntimeError\n"


def test_a_failed_database_read_names_only_the_table_and_the_error(tmp_path, monkeypatch, capsys):
    database = base_db()
    database.failures["games"] = 99
    database.error = RuntimeError("GET /rest/v1/games?home_provider_id=in.(501,601)")
    result = run(tmp_path, monkeypatch, None, database)

    assert result.code == 1
    assert capsys.readouterr().err == "failed reading games: RuntimeError\n"


def test_reading_the_workflow_at_the_seed_s_commit_is_retried(tmp_path, monkeypatch):
    world = base_world()
    world.contents_failures = 1
    monkeypatch.setattr(summ.time, "sleep", lambda seconds: None)

    assert run(tmp_path, monkeypatch, world).code == 0
