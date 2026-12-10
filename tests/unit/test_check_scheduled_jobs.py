"""Tests for the daily scheduled-job check.

No test reaches the real `gh` or the network: an autouse fixture refuses both unless a test
installs a fake. The GitHub fake routes by the exact Actions API path, query string included,
and records every call. One `requests.post` fake serves both hosts, because the script and the
email helper share the imported `requests` module: Supabase answers per query text, Resend with
a status the test sets, and every response decodes its JSON from its bytes.

Run ids, addresses and project refs are made up. Real workflow files are read where a rule is
about them; fixtures that drive the rules carry real timings.
"""

import html
import json
import logging
import re
import subprocess
import sys
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs

import pytest
import requests
import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT))

from scripts import check_scheduled_jobs as job  # noqa: E402

UTC = timezone.utc
FIXTURES = ROOT / "tests" / "fixtures" / "scheduled_jobs_check"
WORKFLOWS = ROOT / ".github" / "workflows"
NOW = datetime(2026, 11, 25, 15, 0, tzinfo=UTC)
TOKEN = "test-token"
PROJECT_URL = "https://abcdefgh.supabase.co"
DATED_LABEL = re.compile(r"[A-Za-z][A-Za-z ]* \d{4}-\d{2}-\d{2}")


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse_gh(*args, **kwargs):
        raise AssertionError("a test reached the real gh")

    def refuse_post(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(job.subprocess, "run", refuse_gh)
    monkeypatch.setattr(job.requests, "post", refuse_post)
    for name in (
        "GITHUB_ACTIONS",
        "GITHUB_RUN_ID",
        "GITHUB_SERVER_URL",
        "WEEKLY",
        "SUPABASE_URL",
        "SUPABASE_ACCESS_TOKEN",
        "RESEND_API_KEY",
        "ALERT_EMAIL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(job, "load_dotenv", lambda *args, **kwargs: False)
    monkeypatch.setattr(job, "_github_failed", False)
    monkeypatch.setattr(job, "github_calls", 0)
    monkeypatch.setattr(job.time, "sleep", lambda seconds: None)
    yield
    resend_logger = logging.getLogger("src.utils.resend_email")
    for f in list(resend_logger.filters):
        if isinstance(f, job._HideResendBody):
            resend_logger.removeFilter(f)


# --------------------------------------------------------------------------- #
# Doubles
# --------------------------------------------------------------------------- #


class FakeGh:
    """`subprocess.run` for `gh api`: answers by exact path, and fails a path while `fail` says so.
    A route set with `then()` answers its payloads in turn and then repeats the last."""

    def __init__(self, routes=None, fail=None):
        self.routes = dict(routes or {})
        self.sequences: dict[str, list] = {}
        self.fail = fail or (lambda path, calls: False)
        self.calls: list[str] = []

    def then(self, path, *payloads):
        self.sequences[path] = list(payloads)

    def __call__(self, command, **kwargs):
        assert command[:4] == ["gh", "api", "-H", "X-GitHub-Api-Version: 2026-03-10"]
        assert kwargs == {"capture_output": True, "text": True, "check": True, "timeout": 60}
        prefix = f"repos/{job.REPO}/actions/"
        assert command[4].startswith(prefix)
        path = command[4][len(prefix) :]
        self.calls.append(path)
        if self.fail(path, self.calls):
            raise subprocess.CalledProcessError(1, command, output="", stderr="HTTP 502")
        if path in self.sequences:
            queue = self.sequences[path]
            payload = queue.pop(0) if len(queue) > 1 else queue[0]
        elif path in self.routes:
            payload = self.routes[path]
        else:
            raise AssertionError(f"no gh route for {path}")
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(payload), stderr="")


class FakeResponse:
    def __init__(self, status_code, payload=None, content=None):
        self.status_code = status_code
        self.content = content if content is not None else json.dumps(payload).encode("utf-8")

    @property
    def ok(self):
        return self.status_code < 400

    @property
    def text(self):
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        try:
            return json.loads(self.content)
        except ValueError as exc:
            raise requests.exceptions.JSONDecodeError(str(exc), self.text, 0) from None


def row(**values):
    return [{"read_only": "on", **values}]


def healthy_answers():
    return {
        job.PUBLICATION_SQL: row(
            ranking_start="2026-11-23 12:30:00+00",
            row_count=150056,
            stale_rows=0,
            newest_calculated="2026-11-24 03:56:00.3+00",
            previous_snapshot_date="2026-11-19",
            previous_snapshot_rows=150562,
            complete=True,
        ),
        job.BUILD_HEARTBEAT_QUERY: row(heartbeats=[]),
        job.GAME_WINDOWS_QUERY: row(game_windows=[]),
        job.UNSCORED_GAMES_QUERY: row(unscored_games=[]),
        job.SCRAPE_QUEUE_QUERY: row(
            stuck_processing=0,
            oldest_stuck_claimed=None,
            oldest_pending_requested="2026-11-25 14:30:00+00",
            completed_recently=True,
        ),
        job.REDDIT_PULSE_QUERY: row(
            latest_week="2026-W48",
            latest_run_at="2026-11-24 15:00:00+00",
            latest_status="complete",
            latest_failed=0,
            latest_total=12,
            latest_balance=3.5,
            role_config="idle_in_transaction_session_timeout=60s;statement_timeout=30s",
            role_conn_limit=3,
            role_can_login=True,
            role_password_expired=False,
            role_db_overrides=0,
        ),
    }


class FakePost:
    """`requests.post` for both hosts. A Supabase answer is a payload, a (status, payload) pair,
    or an exception to raise."""

    def __init__(self, ref="abcdefgh"):
        self.ref = ref
        self.answers = healthy_answers()
        self.resend_status = 200
        self.resend_body = b'{"id": "made-up"}'
        self.calls: dict[str, list] = {"api.supabase.com": [], "api.resend.com": []}

    def __call__(self, url, **kwargs):
        if url.startswith("https://api.supabase.com/"):
            assert url == f"https://api.supabase.com/v1/projects/{self.ref}/database/query/read-only"
            assert kwargs["headers"] == {"Authorization": f"Bearer {TOKEN}"}
            assert kwargs["timeout"] == 60 and kwargs["allow_redirects"] is False
            answer = self.answers[kwargs["json"]["query"]]
            if isinstance(answer, BaseException):
                self.calls["api.supabase.com"].append(None)
                raise answer
            status, payload = answer if isinstance(answer, tuple) else (200, answer)
            self.calls["api.supabase.com"].append(status)
            return FakeResponse(status, payload)
        if url == "https://api.resend.com/emails":
            self.calls["api.resend.com"].append(kwargs["json"])
            return FakeResponse(self.resend_status, content=self.resend_body)
        raise AssertionError(f"unexpected POST to {url}")


def freeze(monkeypatch, moment=NOW):
    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment if tz else moment.replace(tzinfo=None)

    monkeypatch.setattr(job, "datetime", _Clock)


def runs_path(file, event, since_date, *, bot=False, page=1):
    """The run-list path, percent-encoded by hand rather than by the code under test."""
    actor = "&actor=github-actions%5Bbot%5D" if bot else ""
    return f"workflows/{file}/runs?branch=main&event={event}{actor}&created=%3E%3D{since_date}&per_page=100&page={page}"


SINCE_DATE = "2026-11-10"
INVENTORY = "workflows?per_page=100&page=1"


def gh_run(run_id, started, conclusion="success", *, status="completed", event="schedule"):
    return {
        "id": run_id,
        "event": event,
        "head_branch": "main",
        "status": status,
        "conclusion": conclusion,
        "run_started_at": started,
        "html_url": f"https://github.com/example/PitchRank/actions/runs/{run_id}",
    }


def runs_page(*runs, total=None):
    return {"total_count": len(runs) if total is None else total, "workflow_runs": list(runs)}


def jobs_path(run_id, page=1):
    return f"runs/{run_id}/jobs?per_page=100&page={page}"


def attempt_jobs_path(run_id, attempt, page=1):
    return f"runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page={page}"


def jobs_payload(*steps, conclusion="success", name="run", job_id=1):
    steps = [{"name": s, "conclusion": c} for s, c in steps]
    return {"total_count": 1, "jobs": [{"id": job_id, "name": name, "conclusion": conclusion, "steps": steps}]}


DID_WORK = jobs_payload(("Set up job", "success"), ("Do the work", "success"), ("Complete job", "success"))


def state_row(file, state="active", created="2026-10-01T09:00:00.000-07:00"):
    return {"id": zlib.crc32(file.encode()), "path": f".github/workflows/{file}", "state": state, "created_at": created}


def inventory(*rows):
    return {"total_count": len(rows), "workflows": list(rows)}


def write_workflow(root, file, crons, steps, name=None):
    doc = {
        "name": name or file,
        "on": {"schedule": [{"cron": c} for c in crons], "workflow_dispatch": None},
        "jobs": {"run": {"runs-on": "ubuntu-latest", "steps": steps}},
    }
    folder = root / ".github" / "workflows"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / file).write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


WORK_STEPS = [
    {"name": "Checkout repository", "uses": "actions/checkout@v5"},
    {"name": "Do the work", "run": "echo work"},
]


class World:
    def __init__(self, root, gh, post):
        self.root, self.gh, self.post = root, gh, post


@pytest.fixture
def world(tmp_path, monkeypatch):
    """One healthy weekly workflow whose last scheduled run did its work, healthy data, and every
    setting present."""
    write_workflow(tmp_path, "weekly.yml", ["0 6 * * 1"], WORK_STEPS, name="Weekly job")
    gh = FakeGh(
        {
            INVENTORY: inventory(state_row("weekly.yml")),
            runs_path("weekly.yml", "schedule", SINCE_DATE): runs_page(
                gh_run(101, "2026-11-23T13:00:00Z"), gh_run(100, "2026-11-16T13:00:00Z")
            ),
            jobs_path(101): DID_WORK,
            jobs_path(100): DID_WORK,
        }
    )
    post = FakePost()
    monkeypatch.setattr(job, "ROOT", tmp_path)
    monkeypatch.setattr(job.subprocess, "run", gh)
    monkeypatch.setattr(job.requests, "post", post)
    monkeypatch.setenv("SUPABASE_URL", PROJECT_URL)
    monkeypatch.setenv("SUPABASE_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("RESEND_API_KEY", "re_made_up")
    freeze(monkeypatch)
    return World(tmp_path, gh, post)


def make_problem(world):
    """A rankings publication missing two fifths of its rows, so the daily run has something to send."""
    world.post.answers[job.PUBLICATION_SQL] = row(
        ranking_start="2026-11-23 12:30:00+00",
        row_count=90000,
        stale_rows=0,
        newest_calculated="2026-11-24 03:56:00+00",
        previous_snapshot_date="2026-11-19",
        previous_snapshot_rows=150000,
        complete=False,
    )


def run_main(argv=(), caplog=None):
    with caplog.at_level(logging.INFO):
        return job.main(list(argv))


def messages(caplog):
    return [r.getMessage() for r in caplog.records]


def incomplete_lines(findings):
    return [f.text for f in findings if f.check == "incomplete"]


# --------------------------------------------------------------------------- #
# Cron and series
# --------------------------------------------------------------------------- #


def synthetic(crons, *, name="Synthetic", file="synthetic.yml", chain=False, guarded=False, productive=()):
    return job.Workflow(
        file=file,
        name=name,
        series=job.build_series(tuple(crons)),
        guarded=guarded,
        chain=chain,
        productive_names=frozenset(productive),
        setup_names=frozenset({"Checkout repository"}),
        importer_steps=(),
    )


@pytest.fixture(scope="module")
def real():
    workflows, broken = job.load_workflows(ROOT)
    assert broken == {}
    return {wf.file: wf for wf in workflows}


def test_a_tuesday_and_friday_cron_alternates_three_and_four_day_gaps():
    dues = job.due_times(job.parse_cron("23 5 * * 2,5"), at("2026-11-02 00:00"), at("2026-11-30 00:00"))
    gaps = {(b - a).days for a, b in zip(dues, dues[1:])}

    assert dues[0] == at("2026-11-03 05:23")
    assert gaps == {3, 4}
    assert [d.weekday() for d in dues[:4]] == [1, 4, 1, 4]


def test_a_quarter_hour_cron_is_frequent_and_a_daily_one_is_not():
    assert job.build_series(("7,22,37,52 * * * *",)).frequent is True
    assert job.build_series(("20 6 * * *",)).frequent is False


def test_day_of_week_seven_is_sunday():
    assert job.parse_cron("0 6 * * 7").weekdays == job.parse_cron("0 6 * * 0").weekdays == frozenset({0})


@pytest.mark.parametrize(
    "expr", ["0 6 * * MON", "0 6 1 * 1", "0 6 1 * *", "0 6 * 1 *", "0 6 L * *", "0 6 * * 1#2", "0 6 *"]
)
def test_a_cron_form_the_check_cannot_read_raises(expr):
    with pytest.raises(ValueError):
        job.parse_cron(expr)


def test_the_or_daylight_saving_pair_is_one_series_at_the_earlier_hour(real):
    series = real["or-scraper.yml"].series

    assert [cron.text for cron in series.crons] == ["30 6 * * 1"]
    assert series.grace == timedelta(hours=37)
    assert series.due_times(at("2026-11-23 00:00"), at("2026-11-24 00:00")) == [at("2026-11-23 06:30")]


@pytest.mark.parametrize(
    "crons", [("30 6 * * 1", "30 7 * * 1"), ("30 7 * * 1", "30 6 * * 1")], ids=["earlier first", "later first"]
)
def test_a_daylight_saving_pair_is_due_at_its_earlier_hour_in_either_order(crons):
    series = job.build_series(crons)

    assert ([cron.text for cron in series.crons], series.grace) == (["30 6 * * 1"], timedelta(hours=37))


def test_compare_live_monitoring_is_due_at_both_of_its_schedules(real):
    series = real["compare-live-monitoring.yml"].series

    assert [cron.text for cron in series.crons] == ["20 6 * * *", "30 17 * * 1"]
    assert series.grace == timedelta(hours=36)
    assert series.due_times(at("2026-11-23 00:00"), at("2026-11-24 12:00")) == [
        at("2026-11-23 06:20"),
        at("2026-11-23 17:30"),
        at("2026-11-24 06:20"),
    ]


def test_two_schedules_at_the_same_time_are_due_once():
    series = job.build_series(("0 6 * * 1", "0 6 * * 1,4"))

    assert series.due_times(at("2026-11-23 00:00"), at("2026-11-27 00:00")) == [
        at("2026-11-23 06:00"),
        at("2026-11-26 06:00"),
    ]


@pytest.mark.parametrize(
    "crons",
    [
        ("0 6 * * 1", "0 7 * * 1", "0 12 * * 4"),
        ("0 12 * * 4", "0 6 * * 1", "0 7 * * 1"),
        ("0 6 * * 1", "0 12 * * 4", "0 7 * * 1"),
        ("5 * * * *", "0 12 * * 1"),
        ("0 12 * * 1", "5 * * * *"),
        ("0,30 6 * * *", "0,30 7 * * *"),
    ],
    ids=[
        "pair beside another",
        "pair after another",
        "pair split by another",
        "hourly beside weekly",
        "hourly after weekly",
        "twice-daily crons an hour apart",
    ],
)
def test_schedules_this_check_cannot_judge_as_one_are_refused(crons):
    with pytest.raises(job.UncombinableSchedules):
        job.build_series(crons)


@pytest.mark.parametrize(
    "crons",
    [
        ("20 6 * * *", "30 17 * * 1"),
        ("41 6 * * *", "0 19 * * 2"),
        ("0 6 * * 1", "0 7 * * 2"),
        ("0 6 * * *", "0 18 * * *"),
        ("0 12 * * 0", "0 6 * * 1-5", "0 9 * * 1-5"),
    ],
    ids=["daily and Monday", "this checker", "Monday and Tuesday", "two daily", "three schedules"],
)
def test_several_schedules_are_judged_as_one_series(crons):
    series = job.build_series(crons)

    assert [cron.text for cron in series.crons] == list(crons)
    assert (series.grace, series.frequent) == (timedelta(hours=36), False)


def test_the_ranking_start_the_sql_assumes_is_the_ranking_schedule(real):
    """The publication SQL takes the latest Monday 12:30 UTC as the run's start. The rankings
    deadline is 30 hours later (Tuesday 18:30 UTC), and the Tuesday all-clear cron (0 19 * * 2)
    fires half an hour after that."""
    assert [cron.text for cron in real["calculate-rankings.yml"].series.crons] == ["30 12 * * 1"], (
        "calculate-rankings.yml moved: update the start in scripts/sql/rankings_publication_complete.sql "
        "and the Tuesday cron in scheduled-jobs-check.yml"
    )
    assert "interval '12 hours 30 minutes'" in job.PUBLICATION_SQL
    assert job.RANKINGS_DEADLINE == timedelta(hours=30)


def test_the_reddit_pulse_due_hour_is_the_workflow_schedule(real):
    """A week counts as due from Monday REDDIT_PULSE_DUE_HOUR_UTC:00 UTC, so the job has to start in that hour."""
    assert [cron.text for cron in real["reddit-pulse-weekly.yml"].series.crons] == ["17 13 * * 1"], (
        "reddit-pulse-weekly.yml moved: update REDDIT_PULSE_DUE_HOUR_UTC in scripts/check_scheduled_jobs.py"
    )
    assert job.REDDIT_PULSE_DUE_HOUR_UTC == 13


def test_only_the_tgs_scrape_is_a_chain(real):
    assert sorted(f for f, wf in real.items() if wf.chain) == ["tgs-event-scrape-import.yml"]


# --------------------------------------------------------------------------- #
# Provider mapping, derived from the workflow files
# --------------------------------------------------------------------------- #

# Broader than the script's own pattern, so an importer form the script misses fails here
# instead of dropping out of both.
ANY_IMPORTER = re.compile(r"(?<!\w)import_\w+\.py|-m\s*scripts\.import_\w+|process_missing_games")
SEPARATOR = re.compile(r"&&|\|\||;|\|")


def unmapped_invocations(folder: Path, root: Path) -> list[tuple[str, str]]:
    found = []
    for path in sorted(folder.glob("*.y*ml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = doc.get("on", doc.get(True))
        if not (isinstance(triggers, dict) and triggers.get("schedule")):
            continue
        for job_def in doc["jobs"].values():
            for step in job_def.get("steps") or []:
                for line in str(step.get("run") or "").splitlines():
                    if line.lstrip().startswith("#"):
                        continue
                    for invocation in SEPARATOR.split(line):
                        for _ in ANY_IMPORTER.finditer(invocation):
                            try:
                                codes = job.importer_providers(invocation, root)
                            except (job.UnmappedImporter, OSError):
                                codes = set()
                            if not codes or not all(re.fullmatch(r"[a-z0-9_]+", c) for c in codes):
                                found.append((path.name, invocation.strip()))
    return found


def importer_count(folder: Path) -> int:
    count = 0
    for path in folder.glob("*.y*ml"):
        text = path.read_text(encoding="utf-8")
        if "schedule:" in text:
            live = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
            count += sum(len(ANY_IMPORTER.findall(line)) for line in live)
    return count


def test_every_scheduled_importer_invocation_maps_to_a_provider_code():
    assert importer_count(WORKFLOWS) >= 10
    assert unmapped_invocations(WORKFLOWS, ROOT) == []


@pytest.mark.parametrize(
    "file, code",
    [
        ("yssl-scraper.yml", "yssl"),
        ("process-missing-games.yml", "gotsport"),
        ("or-scraper.yml", "affinity_or"),
        ("ea-scraper.yml", "modular11_ea"),
        ("demosphere-scraper.yml", "demosphere"),
        ("tgs-event-scrape-import.yml", "tgs"),
    ],
)
def test_the_scan_finds_known_importers(real, file, code):
    assert code in {c for _, codes in real[file].importer_steps for c in codes}


def _scheduled_run(tmp_path, file, run):
    write_workflow(tmp_path, file, ["0 6 * * 1"], [{"name": "Import", "run": run}])


def test_an_importer_form_the_script_misses_fails_the_coverage_scan(tmp_path):
    _scheduled_run(tmp_path, "lines.yml", "python scripts/import_yssl.py\npython -m scripts.import_newthing\n")
    _scheduled_run(tmp_path, "joined.yml", "python scripts/import_yssl.py && python -m scripts.import_newthing\n")

    assert unmapped_invocations(tmp_path / ".github" / "workflows", ROOT) == [
        ("joined.yml", "python -m scripts.import_newthing"),
        ("lines.yml", "python -m scripts.import_newthing"),
    ]


def test_a_templated_provider_argument_is_unmapped_rather_than_truncated():
    with pytest.raises(job.UnmappedImporter):
        job.importer_providers('python scripts/import_games_enhanced.py "$F" affinity_${STATE}', ROOT)


def test_an_import_script_with_no_provider_code_is_unmapped(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "import_newthing.py").write_text("PROVIDER = 'x'\n", encoding="utf-8")

    with pytest.raises(job.UnmappedImporter):
        job.importer_providers("python scripts/import_newthing.py --days 7", tmp_path)


def test_the_tgs_team_extractor_is_not_an_importer():
    assert job.importer_providers("python scripts/extract_and_import_tgs_teams.py a.csv tgs", ROOT) == set()


def test_a_yaml_extension_reaches_the_loader_and_the_scan(tmp_path):
    _scheduled_run(tmp_path, "mapped.yaml", "python scripts/import_games_enhanced.py f.csv tgs")
    _scheduled_run(tmp_path, "other.yaml", "python -m scripts.import_x")

    workflows, broken = job.load_workflows(tmp_path)

    assert broken == {}
    assert {wf.file: wf.importer_steps for wf in workflows}["mapped.yaml"] == (("Import", frozenset({"tgs"})),)
    assert unmapped_invocations(tmp_path / ".github" / "workflows", tmp_path) == [
        ("other.yaml", "python -m scripts.import_x")
    ]


def test_each_unreadable_workflow_file_gets_its_own_reason(tmp_path):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)

    def raw(file, schedule, jobs=None):
        doc = {"on": {"schedule": schedule}, "jobs": {} if jobs is None else jobs}
        (folder / file).write_text(yaml.safe_dump(doc), encoding="utf-8")

    (folder / "bad-yaml.yml").write_text("on: [\n", encoding="utf-8")
    (folder / "bare-schedule.yml").write_text("on:\n  schedule:\njobs: {}\n", encoding="utf-8")
    raw("empty-schedule.yml", {})
    raw("empty-list.yml", [])
    (folder / "listed-trigger.yml").write_text("on: [workflow_dispatch, schedule]\njobs: {}\n", encoding="utf-8")
    (folder / "bare-trigger.yml").write_text("on: schedule\njobs: {}\n", encoding="utf-8")
    (folder / "push-only.yml").write_text("on: [push]\njobs: {}\n", encoding="utf-8")
    (folder / "not-utf8.yml").write_bytes(b"name: caf\xe9\non:\n  schedule:\n    - cron: '0 6 * * 1'\njobs: {}\n")
    raw("not-a-list.yml", 5)
    raw("string-entry.yml", ["0 6 * * 1"])
    raw("numeric-cron.yml", [{"cron": 600}])
    raw("no-cron.yml", [{"timezone": "UTC"}])
    raw("phoenix.yml", [{"cron": "0 6 * * 1", "timezone": "America/Phoenix"}])
    raw("jobs-list.yml", [{"cron": "0 6 * * 1"}], jobs=["build"])
    write_workflow(tmp_path, "monthly.yml", ["0 6 1 * *"], WORK_STEPS)
    write_workflow(tmp_path, "hourly-and-weekly.yml", ["5 * * * *", "0 12 * * 1"], WORK_STEPS)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "import_newthing.py").write_text("PROVIDER = 'x'\n", encoding="utf-8")
    _scheduled_run(tmp_path, "unmapped.yml", "python scripts/import_newthing.py")
    raw("utc.yml", [{"cron": "0 6 * * 1", "timezone": "UTC"}])
    raw("etc-utc.yml", [{"cron": "0 6 * * 1", "timezone": "Etc/UTC"}])
    manual = {"on": {"workflow_dispatch": None}, "jobs": {}}
    (folder / "manual.yml").write_text(yaml.safe_dump(manual), encoding="utf-8")

    workflows, broken = job.load_workflows(tmp_path)

    assert [wf.file for wf in workflows] == ["etc-utc.yml", "utc.yml"]
    assert broken == {
        "bad-yaml.yml": "YAML that could not be read",
        "bare-schedule.yml": "a cron this check cannot read",
        "empty-schedule.yml": "a cron this check cannot read",
        "empty-list.yml": "a cron this check cannot read",
        "listed-trigger.yml": "a cron this check cannot read",
        "bare-trigger.yml": "a cron this check cannot read",
        "not-utf8.yml": "a workflow or importer file that is not UTF-8 text",
        "not-a-list.yml": "a cron this check cannot read",
        "string-entry.yml": "a cron this check cannot read",
        "numeric-cron.yml": "a cron this check cannot read",
        "no-cron.yml": "a cron this check cannot read",
        "phoenix.yml": "a schedule timezone other than UTC",
        "jobs-list.yml": "a layout this check cannot read",
        "monthly.yml": "a cron this check cannot read",
        "hourly-and-weekly.yml": "schedules this check cannot judge as one",
        "unmapped.yml": "an importer with no provider code",
    }


def test_every_guarded_step_has_a_literal_name():
    guarded = 0
    for path in sorted(WORKFLOWS.glob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        steps = [s for j in doc["jobs"].values() for s in j.get("steps") or []]
        if not any(s.get("id") == "guard" for s in steps):
            continue
        guarded += 1
        gated = [s for s in steps if "steps.guard.outputs" in str(s.get("if") or "")]
        assert gated, path.name
        assert all(isinstance(s.get("name"), str) and "${{" not in s["name"] for s in gated), path.name
    assert guarded >= 3


@pytest.mark.parametrize("file", ["calculate-rankings.yml", "tgs-score-reconcile.yml", "yssl-scraper.yml"])
def test_install_steps_from_real_files_are_setup(real, file):
    assert "Install dependencies" in real[file].setup_names


def test_unnamed_setup_commands_and_actions_are_setup(real):
    setup = real["compare-live-monitoring.yml"].setup_names

    assert {"Run actions/checkout@v5", "Run pip install -r requirements.lock", "Run npm ci --ignore-scripts"} <= setup


# --------------------------------------------------------------------------- #
# Counted runs
# --------------------------------------------------------------------------- #


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def cached(jobs_by_run_id):
    """A jobs cache for runs that carry no run_attempt, keyed as `run_jobs` keys it."""
    return {(run_id, None): jobs for run_id, jobs in jobs_by_run_id.items()}


def test_the_inactive_daylight_saving_run_is_not_counted(real, monkeypatch):
    run = fixture("run_inactive_guard.json")
    gh = FakeGh({jobs_path(run["id"]): fixture("jobs_inactive_guard.json")})
    monkeypatch.setattr(job.subprocess, "run", gh)

    assert job.is_counted(run, real["ut-scraper.yml"], {}) is False
    assert gh.calls == [jobs_path(run["id"])]


def test_the_same_run_with_its_import_done_is_counted(real):
    run, jobs = fixture("run_inactive_guard.json"), fixture("jobs_inactive_guard.json")
    jobs["jobs"][0]["steps"][7]["conclusion"] = "success"

    assert jobs["jobs"][0]["steps"][7]["name"] == "Import scraped UT games"
    assert job.is_counted(run, real["ut-scraper.yml"], cached({run["id"]: jobs["jobs"]})) is True


def test_a_green_ranking_run_whose_real_steps_were_skipped_is_not_counted(real):
    names = [
        ("Set up job", "success"),
        ("Checkout repository", "success"),
        ("Verify branch", "skipped"),
        ("Show commit hash", "skipped"),
        ("Set up Python", "success"),
        ("Install dependencies", "success"),
        ("Check for active scrape workflows", "skipped"),
        ("Calculate Rankings", "skipped"),
        ("Preserve verified prediction inputs privately", "skipped"),
        ("Report results", "skipped"),
        ("Post Set up Python", "success"),
        ("Post Checkout repository", "success"),
        ("Complete job", "success"),
    ]
    run = gh_run(7, "2026-11-24T00:08:00Z")

    assert job.is_counted(run, real["calculate-rankings.yml"], cached({7: jobs_payload(*names)["jobs"]})) is False


def test_a_failed_job_is_not_counted(real):
    jobs = jobs_payload(("Calculate Rankings", "success"), conclusion="failure")["jobs"]

    assert job.is_counted(gh_run(8, "2026-11-24T00:08:00Z"), real["calculate-rankings.yml"], cached({8: jobs})) is False


def test_a_matrix_run_with_one_productive_job_is_counted(real):
    jobs = [
        jobs_payload(("Import EA games", "failure"), conclusion="failure", name="scrape-ea (u11)")["jobs"][0],
        jobs_payload(("Import EA games", "success"), name="scrape-ea (u12)")["jobs"][0],
    ]

    run = gh_run(9, "2026-11-23T12:00:00Z", "failure")

    assert job.is_counted(run, real["ea-scraper.yml"], cached({9: jobs})) is True


def test_a_partly_failed_matrix_run_stays_flagged_although_it_counts(real):
    jobs = [
        jobs_payload(("Import EA games", "failure"), conclusion="failure", name="scrape-ea (u11)")["jobs"][0],
        jobs_payload(("Import EA games", "success"), name="scrape-ea (u12)", job_id=2)["jobs"][0],
    ]
    run = gh_run(9, "2026-11-23T12:00:00Z", "failure")

    (line,) = problems(job.evaluate_workflow(real["ea-scraper.yml"], CREATED, [run], [], NOW, cached({9: jobs})))

    assert line.text == "EA Scraper: the scheduled run started 2026-11-23 ended failure"


def test_an_unfinished_chain_link_does_not_count_once_its_first_job_succeeds(real):
    prepare = jobs_payload(("Compute shard gate", "success"), name="prepare")["jobs"]
    run = gh_run(10, "2026-11-23T13:00:00Z", None, status="in_progress", event="workflow_dispatch")

    chain = real["tgs-event-scrape-import.yml"]

    assert job.is_counted(run, chain, cached({10: prepare})) is False
    assert job.is_counted({**run, "status": "completed", "conclusion": "success"}, chain, cached({10: prepare})) is True


@pytest.mark.parametrize(
    "jobs",
    [
        [{"id": 1, "name": "run", "conclusion": "success", "steps": [{"name": None, "conclusion": "success"}]}],
        [{"id": 1, "name": "run", "conclusion": "success", "steps": [{"name": "", "conclusion": "success"}]}],
        [{"id": 1, "name": "run", "conclusion": "success", "steps": None}],
        [{"id": 1, "name": "run", "conclusion": "success", "steps": {}}],
        [None],
    ],
    ids=["no name", "blank name", "no steps list", "steps mapping", "null job"],
)
def test_a_malformed_job_record_is_unreadable_rather_than_productive(real, jobs):
    with pytest.raises(job.CHECK_ERRORS):
        job.is_counted(gh_run(11, "2026-11-24T00:08:00Z"), real["calculate-rankings.yml"], cached({11: jobs}))


def test_a_provider_count_that_is_not_a_count_is_unreadable():
    windows = {"demosphere": {"last_week": 0, "week_before": 0, "week_before_that": 100, "baseline_4_weeks": True}}
    expected = {"demosphere": [synthetic(["23 5 * * 1"], name="Demosphere Scraper")]}

    with pytest.raises(TypeError):
        job.quiet_findings(expected, windows, NOW)


# --------------------------------------------------------------------------- #
# Cadence
# --------------------------------------------------------------------------- #

WORK = jobs_payload(("Do the work", "success"))["jobs"]
SKIPPED_WORK = jobs_payload(("Checkout repository", "success"), ("Do the work", "skipped"))["jobs"]
CREATED = at("2026-10-01 00:00")


def jobs_ending(conclusion):
    """A run's jobs: one that did the work when the run succeeded, else one ending as the run did."""
    if conclusion == "success":
        return WORK
    return jobs_payload(("Do the work", conclusion), conclusion=conclusion)["jobs"]


def evaluate(wf, runs, now, *, created=CREATED, cache=None, links=()):
    if cache is None:
        cache = {r["id"]: jobs_ending(r["conclusion"]) for r in [*runs, *links]}
    return job.evaluate_workflow(wf, created, runs, list(links), now, cached(cache))


def problems(findings):
    return [f for f in findings[0] if f.kind == "problem"]


WEEKLY = synthetic(["0 6 * * 1"], name="Weekly job")


def test_a_run_twelve_hours_late_satisfies_its_due_time():
    findings = evaluate(WEEKLY, [gh_run(1, "2026-11-23T18:00:00Z")], at("2026-11-25 12:00"))

    assert problems(findings) == []
    assert findings[1] == 1


def test_no_counted_run_a_day_and_a_half_after_the_due_time_is_flagged_with_the_last_counted_run():
    runs = [gh_run(1, "2026-11-16T13:00:00Z")]

    assert problems(evaluate(WEEKLY, runs, at("2026-11-24 17:59"))) == []
    (line,) = problems(evaluate(WEEKLY, runs, at("2026-11-24 18:00")))

    assert line.text == (
        "Weekly job: no counted run since the one due 2026-11-22; last counted run 2026-11-16"
    )
    assert line.date_label == "due 2026-11-22"


def test_a_run_starting_at_its_due_time_counts():
    runs = [gh_run(1, "2026-11-23T06:00:00Z")]

    assert problems(evaluate(WEEKLY, runs, at("2026-11-24 18:00"))) == []


def test_a_daily_run_not_yet_started_a_day_late_is_not_called_missed():
    """Enqueue Yesterday-Game Teams as the 2026-12-03 08:14 check saw it: the run due 12-01 07:13
    started 21 hours late, and no later run had started by the check."""
    wf = synthetic(["13 7 * * *"], name="Enqueue Yesterday-Game Teams")
    runs = [gh_run(1, "2026-11-30T20:10:47Z"), gh_run(2, "2026-12-02T04:20:58Z")]

    assert problems(evaluate(wf, runs, at("2026-12-03 08:14"))) == []


def test_a_missing_friday_run_is_flagged_on_saturday():
    wf = synthetic(["23 5 * * 2,5"], name="Twice weekly")
    runs = [gh_run(1, "2026-11-24T11:00:00Z")]

    assert len(problems(evaluate(wf, runs, at("2026-11-28 18:00")))) == 1
    assert problems(evaluate(wf, runs, at("2026-11-26 12:00"))) == []


def test_a_frequent_series_is_never_flagged_on_timing():
    findings, on_time = evaluate(synthetic(["0 */6 * * *"], name="Six-hourly"), [], NOW)

    assert [f.kind for f in findings] == ["ok"]
    assert on_time == 0


def test_a_new_workflow_is_not_flagged_before_its_first_slot_has_had_its_grace():
    created = at("2026-11-23 10:00")

    awaiting, on_time = evaluate(WEEKLY, [], at("2026-11-24 05:00"), created=created)
    assert [f.kind for f in awaiting] == ["awaiting"] and on_time == 0
    assert [f.kind for f in evaluate(WEEKLY, [], at("2026-12-01 17:59"), created=created)[0]] == ["awaiting"]
    assert len(problems(evaluate(WEEKLY, [], at("2026-12-01 18:00"), created=created))) == 1


def test_a_daylight_saving_pair_waits_thirty_seven_hours():
    wf = synthetic(["30 6 * * 1", "30 7 * * 1"], name="Pair")
    created = at("2026-11-18 00:00")

    assert problems(evaluate(wf, [], at("2026-11-24 19:29"), created=created)) == []
    assert len(problems(evaluate(wf, [], at("2026-11-24 19:30"), created=created))) == 1


def test_a_cancelled_run_gets_the_failure_text_not_skipped_its_work():
    (line,) = problems(evaluate(WEEKLY, [gh_run(1, "2026-11-23T13:00:00Z", "cancelled")], NOW))

    assert line.text.startswith("Weekly job: the scheduled run started 2026-11-23 ended cancelled; no counted run")
    assert "skipped its work" not in line.text
    assert line.link == "https://github.com/example/PitchRank/actions/runs/1"


def test_a_green_run_that_skipped_its_work_says_so():
    runs = [gh_run(1, "2026-11-23T13:00:00Z")]

    (line,) = problems(evaluate(WEEKLY, runs, NOW, cache={1: SKIPPED_WORK}))

    assert line.text.endswith("; ran on 2026-11-23 but skipped its work")


def test_a_run_whose_only_job_was_switched_off_says_it_skipped_its_work():
    (line,) = problems(evaluate(WEEKLY, [gh_run(1, "2026-11-23T13:00:00Z", "skipped")], NOW))

    assert line.text.endswith("; ran on 2026-11-23 but skipped its work")


def test_frequent_counts_start_at_the_workflow_creation():
    series = job.build_series(("7,22,37,52 * * * *",))
    runs = [gh_run(1, "2026-11-25T10:07:00Z"), gh_run(2, "2026-11-25T11:07:00Z", "cancelled")]

    fired, expected, succeeded = job.frequent_counts(series, runs, at("2026-11-24 10:30"), NOW)

    assert (fired, expected, succeeded) == (2, 114, 1)


def test_run_queries_encode_the_utc_date_and_the_bot_actor():
    since = datetime(2026, 11, 10, 22, 30, tzinfo=job.ARIZONA)

    assert parse_qs(job.runs_query("schedule", since)) == {
        "branch": ["main"],
        "event": ["schedule"],
        "created": [">=2026-11-11"],
    }
    assert parse_qs(job.runs_query("workflow_dispatch", since, bot=True))["actor"] == ["github-actions[bot]"]
    assert "%3E%3D2026-11-11" in job.runs_query("schedule", since)


# --------------------------------------------------------------------------- #
# A workflow with two schedules
# --------------------------------------------------------------------------- #

CAPTURE_STEP = "Capture current Compare and frozen SOS arms"
REVIEW_STEP = "Review eligible results privately"
PRESERVE_STEP = "Preserve detailed reports in private storage"
CAPTURE = jobs_payload((CAPTURE_STEP, "success"), (REVIEW_STEP, "skipped"))["jobs"]
CAPTURE_SKIPPED = jobs_payload((CAPTURE_STEP, "skipped"), (REVIEW_STEP, "skipped"))["jobs"]
CAPTURE_FAILED = jobs_payload((CAPTURE_STEP, "failure"), (REVIEW_STEP, "skipped"), conclusion="failure")["jobs"]
REVIEW_DONE = jobs_payload((CAPTURE_STEP, "skipped"), (REVIEW_STEP, "success"))["jobs"]


def review_ending(conclusion):
    return jobs_payload((CAPTURE_STEP, "skipped"), (REVIEW_STEP, conclusion), conclusion=conclusion)["jobs"]


def monitor(real, runs, now, cache=None):
    """Compare Live Monitoring's findings and on-time count; every run is a capture unless `cache` says otherwise."""
    cache = cache or {r["id"]: CAPTURE for r in runs}
    return evaluate(real["compare-live-monitoring.yml"], runs, now, cache=cache)


# Compare Live Monitoring's scheduled runs as GitHub started them around the Monday review of
# 2026-11-30, hours to most of a day after their due times.
LATE_STARTS = [
    "2026-11-27 16:43",
    "2026-11-28 15:36",
    "2026-11-29 15:37",
    "2026-11-30 19:21",
    "2026-12-01 07:50",
    "2026-12-02 02:45",
    "2026-12-03 07:33",
]


@pytest.mark.parametrize("check", ["2026-11-30 19:43", "2026-12-01 06:41", "2026-12-03 08:14"])
def test_runs_started_most_of_a_day_late_raise_no_line(real, check):
    """The checks that ran among those runs."""
    runs = [gh_run(i, at(start).isoformat()) for i, start in enumerate(LATE_STARTS, 1) if at(start) < at(check)]

    findings = monitor(real, runs, at(check))

    assert problems(findings) == []
    assert findings[1] == 1


def test_a_run_more_than_a_day_after_the_due_time_still_clears_it(real):
    runs = [gh_run(1, "2026-11-23T18:17:00Z"), gh_run(2, "2026-11-24T03:25:00Z")]

    assert problems(monitor(real, runs, at("2026-11-24 15:00"))) == []


def test_a_missed_monday_review_is_not_reported_while_the_daily_runs_work(real):
    runs = [gh_run(1, "2026-11-23T07:00:00Z"), gh_run(2, "2026-11-24T07:00:00Z")]

    assert problems(monitor(real, runs, at("2026-11-25 07:00"))) == []


def test_the_monday_review_due_time_needs_a_run_after_it(real):
    """By Wednesday 06:00 the Monday review is past its grace and Tuesday's capture is not, so
    Monday morning's capture alone does not answer the workflow."""
    runs = [gh_run(1, "2026-11-23T07:00:00Z")]

    assert [f.text for f in problems(monitor(real, runs, at("2026-11-25 06:00")))] == [
        "Compare Live Monitoring: no counted run since the one due 2026-11-23; last counted run 2026-11-23"
    ]


def test_a_workflow_whose_runs_stopped_gets_one_line_for_both_schedules(real):
    runs = [gh_run(1, "2026-11-23T07:00:00Z"), gh_run(2, "2026-11-23T18:00:00Z")]

    assert [f.text for f in problems(monitor(real, runs, at("2026-11-26 12:00")))] == [
        "Compare Live Monitoring: no counted run since the one due 2026-11-23; last counted run 2026-11-23"
    ]


def test_a_run_since_the_due_time_that_did_no_work_is_flagged(real):
    runs = [gh_run(1, "2026-11-23T07:00:00Z"), gh_run(2, "2026-11-23T18:00:00Z"), gh_run(3, "2026-11-24T07:00:00Z")]
    cache = {1: CAPTURE, 2: CAPTURE, 3: CAPTURE_SKIPPED}

    (line,) = problems(monitor(real, runs, at("2026-11-25 19:00"), cache=cache))

    assert line.text == (
        "Compare Live Monitoring: no counted run since the one due 2026-11-23; "
        "last counted run 2026-11-23; ran on 2026-11-24 but skipped its work"
    )


@pytest.mark.parametrize("conclusion", ["failure", "cancelled"])
def test_a_failed_monday_review_stays_reported_until_a_review_works(real, conclusion):
    runs = [
        gh_run(1, "2026-11-23T07:00:00Z"),
        gh_run(2, "2026-11-23T17:40:00Z", conclusion),
        gh_run(3, "2026-11-24T07:00:00Z"),
    ]
    cache = {1: CAPTURE, 2: review_ending(conclusion), 3: CAPTURE}

    (line,) = problems(monitor(real, runs, at("2026-11-25 06:00"), cache=cache))
    assert line.text == f"Compare Live Monitoring: the scheduled run started 2026-11-23 ended {conclusion}"
    assert line.link == "https://github.com/example/PitchRank/actions/runs/2"

    runs.append(gh_run(4, "2026-11-30T17:40:00Z"))
    assert problems(monitor(real, runs, at("2026-12-01 06:00"), cache={**cache, 4: REVIEW_DONE})) == []


def test_a_cancelled_run_that_started_no_step_is_cleared_by_any_run_that_did_its_work(real):
    runs = [gh_run(1, "2026-11-23T17:40:00Z", "cancelled"), gh_run(2, "2026-11-24T07:00:00Z")]
    cache = {1: jobs_payload(conclusion="cancelled")["jobs"], 2: CAPTURE}

    assert problems(monitor(real, runs, at("2026-11-25 06:00"), cache=cache)) == []


def test_a_cancelled_run_that_started_no_step_stays_reported_past_a_run_that_skipped_its_work(real):
    runs = [
        gh_run(1, "2026-11-23T07:00:00Z"),
        gh_run(2, "2026-11-24T05:00:00Z", "cancelled"),
        gh_run(3, "2026-11-24T07:00:00Z"),
    ]
    cache = {1: CAPTURE, 2: jobs_payload(conclusion="cancelled")["jobs"], 3: CAPTURE_SKIPPED}

    assert [f.text for f in problems(monitor(real, runs, at("2026-11-24 12:00"), cache=cache))] == [
        "Compare Live Monitoring: the scheduled run started 2026-11-23 ended cancelled"
    ]


def test_a_cleared_newer_failure_does_not_hide_an_older_failed_review(real):
    """Tuesday's failed capture is cleared by Wednesday's; Monday's failed review is not."""
    runs = [
        gh_run(1, "2026-11-23T07:00:00Z"),
        gh_run(2, "2026-11-23T17:40:00Z", "failure"),
        gh_run(3, "2026-11-24T07:00:00Z", "failure"),
        gh_run(4, "2026-11-25T07:00:00Z"),
    ]
    cache = {1: CAPTURE, 2: review_ending("failure"), 3: CAPTURE_FAILED, 4: CAPTURE}

    (line,) = problems(monitor(real, runs, at("2026-11-25 12:00"), cache=cache))

    assert line.link == "https://github.com/example/PitchRank/actions/runs/2"


def test_a_failure_stays_reported_until_every_step_that_failed_succeeds(real):
    both_failed = jobs_payload((REVIEW_STEP, "failure"), (PRESERVE_STEP, "failure"), conclusion="failure")["jobs"]
    review_only = jobs_payload((REVIEW_STEP, "success"), (PRESERVE_STEP, "skipped"))["jobs"]
    both_done = jobs_payload((REVIEW_STEP, "success"), (PRESERVE_STEP, "success"))["jobs"]
    runs = [gh_run(1, "2026-11-23T17:40:00Z", "failure"), gh_run(2, "2026-11-30T17:40:00Z")]
    cache = {1: both_failed, 2: review_only}

    (line,) = problems(monitor(real, runs, at("2026-12-01 06:00"), cache=cache))
    assert line.link == "https://github.com/example/PitchRank/actions/runs/1"

    runs.append(gh_run(3, "2026-12-07T17:40:00Z"))
    assert problems(monitor(real, runs, at("2026-12-08 06:00"), cache={**cache, 3: both_done})) == []


# --------------------------------------------------------------------------- #
# Failures
# --------------------------------------------------------------------------- #


def test_a_failed_active_run_stays_flagged_past_the_inactive_green_run(real):
    inactive_jobs = fixture("jobs_inactive_guard.json")["jobs"]
    done = json.loads(json.dumps(inactive_jobs))
    done[0]["steps"][7]["conclusion"] = "success"
    failed = gh_run(1, "2026-11-23T12:30:00Z", "failure")
    inactive = gh_run(2, "2026-11-23T16:21:00Z")
    cache = cached({1: jobs_ending("failure"), 2: inactive_jobs, 3: done})
    wf = real["ut-scraper.yml"]

    (line,) = problems(job.evaluate_workflow(wf, CREATED, [failed, inactive], [], NOW, cache))
    assert line.text.startswith("Affinity UT Scraper: the scheduled run started 2026-11-23 ended failure")

    later = gh_run(3, "2026-11-23T18:38:00Z")
    assert problems(job.evaluate_workflow(wf, CREATED, [failed, inactive, later], [], NOW, cache)) == []


def test_a_frequent_series_flags_failure_but_not_cancelled():
    wf = synthetic(["0 */6 * * *"], name="Six-hourly")

    assert problems(evaluate(wf, [gh_run(1, "2026-11-25T06:10:00Z", "cancelled")], NOW)) == []
    (line,) = problems(evaluate(wf, [gh_run(1, "2026-11-25T06:10:00Z", "failure")], NOW))
    assert "ended failure" in line.text


def test_a_quarter_hour_workflow_is_read_for_its_last_week_only(world):
    """Fifteen days of a quarter-hour cron is 1,440 runs, past the ten pages the pager reads, so
    a healthy job would read as unreadable; its last week, 672 at most, fits."""
    write_workflow(world.root, "drain.yml", ["7,22,37,52 * * * *"], WORK_STEPS, name="Drain")
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("drain.yml"))
    week = [
        gh_run(300 + i, f"2026-11-{18 + i // 96:02d}T{i % 96 // 4:02d}:{7 + i % 4 * 15:02d}:00Z") for i in range(672)
    ]
    for page in range(1, 8):
        world.gh.routes[runs_path("drain.yml", "schedule", "2026-11-18", page=page)] = runs_page(
            *week[(page - 1) * 100 : page * 100], total=672
        )

    findings = job.collect(NOW)

    assert runs_path("drain.yml", "schedule", "2026-11-18") in world.gh.calls
    assert incomplete_lines(findings) == []
    assert any(f.text.startswith("Drain: fired") for f in findings)


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out"])
def test_the_newest_failed_chain_link_is_flagged_until_a_later_link_does_its_work(conclusion):
    wf = synthetic(["30 6 * * 1"], name="Chain", chain=True)
    seed = gh_run(1, "2026-11-23T13:00:00Z")
    failed = gh_run(2, "2026-11-23T15:00:00Z", conclusion, event="workflow_dispatch")

    (line,) = problems(evaluate(wf, [seed], NOW, links=[failed]))
    assert line.text == f"Chain (chained runs): the chained run started 2026-11-23 ended {conclusion}"

    later = gh_run(3, "2026-11-23T17:00:00Z", event="workflow_dispatch")
    assert problems(evaluate(wf, [seed], NOW, links=[failed, later])) == []


def test_a_switched_off_scheduled_workflow_has_no_finding_and_is_listed(world):
    write_workflow(world.root, "off.yml", ["0 6 * * 1"], WORK_STEPS)
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("off.yml", "disabled_manually"))

    findings = job.collect(NOW)

    assert [f.text for f in findings if f.kind == "problem"] == []
    assert "Switched off in GitHub: off.yml" in [f.text for f in findings]
    assert not any(c.startswith("workflows/off.yml") for c in world.gh.calls)


def test_a_switched_off_workflow_with_no_schedule_is_listed(world):
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("manual.yml", "disabled_manually"))

    assert "Switched off in GitHub: manual.yml" in [f.text for f in job.collect(NOW)]


def test_a_workflow_state_that_is_not_text_is_unreadable_rather_than_switched_off(world):
    world.gh.routes[INVENTORY] = inventory({**state_row("weekly.yml"), "state": None})

    findings = job.collect(NOW)

    assert incomplete_lines(findings) == [
        "Check incomplete: GitHub's workflow list could not be read, so the schedule, import, quiet-import and "
        "unscored-game checks did not run (checked 2026-11-25)"
    ]


IMPORT_STEPS = [{"name": "Import", "run": "python scripts/import_games_enhanced.py f.csv tgs"}]
OFF_IMPORT_STEPS = [{"name": "Import", "run": "python scripts/import_games_enhanced.py f.csv affinity_wa"}]


def importing_world(world):
    """An active TGS importer whose last run failed, and a switched-off WA importer, with TGS's
    and WA's imports late and both of them gone quiet."""
    write_workflow(world.root, "tgs.yml", ["30 6 * * 1"], IMPORT_STEPS, name="TGS import")
    write_workflow(world.root, "wa.yml", ["0 6 * * 1"], OFF_IMPORT_STEPS, name="WA import")
    world.gh.routes[INVENTORY] = inventory(
        state_row("weekly.yml"), state_row("tgs.yml"), state_row("wa.yml", "disabled_manually")
    )
    world.gh.routes[runs_path("tgs.yml", "schedule", SINCE_DATE)] = runs_page(
        gh_run(201, "2026-11-23T13:00:00Z", "failure")
    )
    world.gh.routes[jobs_path(201)] = jobs_payload(("Import", "failure"), conclusion="failure")
    world.post.answers[job.BUILD_HEARTBEAT_QUERY] = row(
        heartbeats=[
            {"code": "tgs", "last_logged": "2026-11-18T20:57:37.5+00:00"},
            {"code": "affinity_wa", "last_logged": "2026-11-16T18:52:48+00:00"},
        ]
    )
    world.post.answers[job.GAME_WINDOWS_QUERY] = row(
        game_windows=[
            {"code": "affinity_wa", "last_week": 4, "week_before": 4, "week_before_that": 100, "baseline_4_weeks": 400},
            {"code": "tgs", "last_week": 4, "week_before": 4, "week_before_that": 100, "baseline_4_weeks": 400},
        ]
    )


def test_the_import_checks_read_the_importing_workflows_and_skip_switched_off_ones(world):
    importing_world(world)

    findings = job.collect(NOW)

    assert [(f.check, f.text) for f in findings if f.check in ("imports", "quiet")] == [
        (
            "imports",
            "tgs (TGS import): no import logged and no run did its work since it was due; "
            "last import logged 2026-11-18",
        ),
        (
            "quiet",
            "tgs (TGS import): 4 new games in the last 7 days and 4 the week before, against a usual "
            "100 a week, in the two weeks to 2026-11-25",
        ),
    ]
    assert incomplete_lines(findings) == []


def test_a_present_provider_row_missing_a_count_is_incomplete(world):
    importing_world(world)
    world.post.answers[job.GAME_WINDOWS_QUERY] = row(game_windows=[{"code": "tgs", "last_week": 4, "week_before": 4}])

    findings = job.collect(NOW)

    assert "Check incomplete: the new-game counts could not be read (checked 2026-11-25)" in incomplete_lines(findings)
    assert not [f for f in findings if f.check == "quiet"]


def test_a_game_windows_value_that_is_not_a_list_is_incomplete(world):
    world.post.answers[job.GAME_WINDOWS_QUERY] = row(game_windows={})

    assert incomplete_lines(job.collect(NOW)) == [
        "Check incomplete: the new-game counts could not be read (checked 2026-11-25)"
    ]


def queue_row(**overrides):
    values = dict(
        stuck_processing=0,
        oldest_stuck_claimed="2026-10-05 21:33:19+00",
        oldest_pending_requested="2026-11-25 14:30:00+00",
        completed_recently=True,
    )
    return row(**{**values, **overrides})


def publication_row(**overrides):
    return [{**healthy_answers()[job.PUBLICATION_SQL][0], **overrides}]


SHORT_PUBLICATION = dict(row_count=90000, previous_snapshot_rows=150000, complete=False)


@pytest.mark.parametrize(
    "query, answer, what",
    [
        (
            job.GAME_WINDOWS_QUERY,
            row(
                game_windows=[
                    {"code": None, "last_week": 0, "week_before": 0, "week_before_that": 0, "baseline_4_weeks": 0}
                ]
            ),
            "the new-game counts",
        ),
        (
            job.UNSCORED_GAMES_QUERY,
            row(unscored_games=[{"code": "", "played": 30, "unscored": 30}]),
            "the unscored-game counts",
        ),
        (job.UNSCORED_GAMES_QUERY, row(unscored_games={}), "the unscored-game counts"),
        (
            job.BUILD_HEARTBEAT_QUERY,
            row(heartbeats=[{"code": "", "last_logged": "2026-11-23T09:00:00+00:00"}]),
            "the import log",
        ),
        (job.BUILD_HEARTBEAT_QUERY, row(heartbeats={}), "the import log"),
        (job.SCRAPE_QUEUE_QUERY, queue_row(stuck_processing=True), "the scrape queue"),
        (job.SCRAPE_QUEUE_QUERY, queue_row(stuck_processing=-1), "the scrape queue"),
        (job.SCRAPE_QUEUE_QUERY, queue_row(stuck_processing=1.5), "the scrape queue"),
        (job.SCRAPE_QUEUE_QUERY, queue_row(completed_recently="true"), "the scrape queue"),
        (job.PUBLICATION_SQL, publication_row(row_count=True), "the rankings publication"),
        (job.PUBLICATION_SQL, publication_row(stale_rows=True), "the rankings publication"),
        (job.PUBLICATION_SQL, publication_row(previous_snapshot_rows=False), "the rankings publication"),
        (job.PUBLICATION_SQL, publication_row(complete="true"), "the rankings publication"),
        (
            job.PUBLICATION_SQL,
            publication_row(**SHORT_PUBLICATION, previous_snapshot_date=None),
            "the rankings publication",
        ),
    ],
    ids=[
        "blank provider code",
        "blank unscored code",
        "unscored mapping",
        "blank heartbeat code",
        "heartbeats mapping",
        "boolean stuck count",
        "negative stuck count",
        "fractional stuck count",
        "text progress flag",
        "boolean row count",
        "boolean stale rows",
        "boolean snapshot rows",
        "text complete flag",
        "no snapshot date",
    ],
)
def test_a_malformed_database_value_is_incomplete(world, query, answer, what):
    world.post.answers[query] = answer

    assert incomplete_lines(job.collect(NOW)) == [f"Check incomplete: {what} could not be read (checked 2026-11-25)"]


def test_an_unreadable_run_history_keeps_the_other_providers_lines(world):
    """The TGS workflow's history is read; the YSSL one fails, and with it every later GitHub read.
    The late YSSL provider is incomplete on its own line, the TGS line still shows, and no
    "N daily-or-weekly workflows on time" line appears."""
    importing_world(world)
    yssl_step = {"name": "Run", "run": "python scripts/import_games_enhanced.py f.csv yssl"}
    write_workflow(world.root, "z-yssl.yml", ["15 8 * * 1"], [yssl_step])
    world.gh.routes[INVENTORY] = inventory(
        state_row("weekly.yml"),
        state_row("tgs.yml"),
        state_row("wa.yml", "disabled_manually"),
        state_row("z-yssl.yml"),
    )
    world.gh.fail = lambda path, calls: path.startswith("workflows/z-yssl.yml")

    findings = job.collect(NOW)

    assert incomplete_lines(findings) == [
        "Check incomplete: the run history of z-yssl.yml could not be read (checked 2026-11-25)",
        "Check incomplete: the yssl import check could not be read (checked 2026-11-25)",
    ]
    assert any(f.text.startswith("tgs (TGS import): no import logged") for f in findings)
    assert not any(f.check == "schedules" and f.text.endswith("on time") for f in findings)


def test_an_unreadable_workflow_list_still_checks_the_rankings_and_the_queue(world, caplog):
    world.gh.fail = lambda path, calls: path == INVENTORY

    assert run_main(caplog=caplog) == 1
    assert world.gh.calls == [INVENTORY] * 3
    body = world.post.calls["api.resend.com"][0]["html"]
    assert html.escape("Check incomplete: GitHub's workflow list could not be read") in body
    assert world.post.calls["api.supabase.com"] == [200, 200, 200]


def test_an_empty_run_list_is_read_again_before_a_run_is_called_missed(world):
    first = runs_path("weekly.yml", "schedule", SINCE_DATE)
    world.gh.then(first, runs_page(), world.gh.routes[first])

    findings = job.collect(NOW)

    assert [f for f in findings if f.kind == "problem"] == []
    assert world.gh.calls.count(first) == 2


def test_a_failure_the_first_read_saw_survives_a_stale_second_read(world):
    first = runs_path("weekly.yml", "schedule", SINCE_DATE)
    failed = gh_run(102, "2026-11-23T20:00:00Z", "failure")
    world.gh.routes[jobs_path(102)] = jobs_payload(("Do the work", "failure"), conclusion="failure")
    stale = world.gh.routes[first]
    world.gh.then(first, runs_page(failed, *stale["workflow_runs"]), stale)

    problems_found = [f.text for f in job.collect(NOW) if f.kind == "problem"]

    assert problems_found == ["Weekly job: the scheduled run started 2026-11-23 ended failure"]
    assert world.gh.calls.count(first) == 2


def test_the_import_check_reads_the_runs_the_second_read_found(world):
    """The first read comes back empty; the second holds a counted run, so the late import log
    is a quiet week, not a missed import."""
    import_step = {"name": "Import", "run": "python scripts/import_games_enhanced.py f.csv yssl"}
    write_workflow(world.root, "yssl.yml", ["15 8 * * 1"], [import_step], name="YSSL")
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("yssl.yml"))
    yssl_runs = runs_path("yssl.yml", "schedule", SINCE_DATE)
    world.gh.then(yssl_runs, runs_page(), runs_page(gh_run(301, "2026-11-23T15:00:00Z")))
    world.gh.routes[jobs_path(301)] = jobs_payload(("Import", "success"))
    logged = {"code": "yssl", "last_logged": "2026-11-18T15:56:47+00:00"}
    world.post.answers[job.BUILD_HEARTBEAT_QUERY] = row(heartbeats=[logged])

    findings = job.collect(NOW)

    assert [f.text for f in findings if f.kind == "problem"] == []


def test_the_import_check_keeps_a_run_only_the_first_read_saw(world):
    """The first read holds a counted run and a later failure, so the workflow is read again; the
    stale second read is empty. The import check must still see the counted run."""
    import_step = {"name": "Import", "run": "python scripts/import_games_enhanced.py f.csv yssl"}
    write_workflow(world.root, "yssl.yml", ["15 8 * * 1"], [import_step], name="YSSL")
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("yssl.yml"))
    yssl_runs = runs_path("yssl.yml", "schedule", SINCE_DATE)
    first = runs_page(gh_run(302, "2026-11-23T20:00:00Z", "failure"), gh_run(301, "2026-11-23T15:00:00Z"))
    world.gh.then(yssl_runs, first, runs_page())
    world.gh.routes[jobs_path(301)] = jobs_payload(("Import", "success"))
    world.gh.routes[jobs_path(302)] = jobs_payload(("Import", "failure"), conclusion="failure")
    logged = {"code": "yssl", "last_logged": "2026-11-18T15:56:47+00:00"}
    world.post.answers[job.BUILD_HEARTBEAT_QUERY] = row(heartbeats=[logged])

    findings = job.collect(NOW)

    assert [f.check for f in findings if f.kind == "problem"] == ["schedules"]
    assert world.gh.calls.count(yssl_runs) == 2


def add_chain(world, scheduled_run, scheduled_jobs):
    """A chain workflow beside the weekly one, with one scheduled run; returns its bot-link path."""
    chain_steps = [{"name": "Do the work", "run": "echo work"}, {"name": "Next", "run": "gh workflow run chain.yml"}]
    write_workflow(world.root, "chain.yml", ["30 6 * * 1"], chain_steps, name="Chain")
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("chain.yml"))
    world.gh.routes[runs_path("chain.yml", "schedule", SINCE_DATE)] = runs_page(scheduled_run)
    world.gh.routes[jobs_path(scheduled_run["id"])] = scheduled_jobs
    return runs_path("chain.yml", "workflow_dispatch", SINCE_DATE, bot=True)


def test_a_chain_link_the_second_read_found_is_judged(world):
    """The scheduled run failed, so the first read reports a problem and the links are read again;
    the first link list is empty and the second holds a cancelled link. The scheduled run's own
    line is also a problem, hence `in`."""
    failed_jobs = jobs_payload(("Do the work", "failure"), conclusion="failure")
    links = add_chain(world, gh_run(401, "2026-11-23T13:00:00Z", "failure"), failed_jobs)
    cancelled = gh_run(402, "2026-11-23T15:00:00Z", "cancelled", event="workflow_dispatch")
    world.gh.then(links, runs_page(), runs_page(cancelled))
    world.gh.routes[jobs_path(402)] = jobs_payload(("Do the work", "cancelled"), conclusion="cancelled")

    texts = [f.text for f in job.collect(NOW) if f.kind == "problem"]

    assert "Chain (chained runs): the chained run started 2026-11-23 ended cancelled" in texts


def test_a_failed_chain_link_the_first_read_saw_survives_a_stale_second_read(world):
    links = add_chain(world, gh_run(501, "2026-11-23T13:00:00Z"), DID_WORK)
    failed = gh_run(502, "2026-11-23T15:00:00Z", "failure", event="workflow_dispatch")
    world.gh.then(links, runs_page(failed), runs_page())
    world.gh.routes[jobs_path(502)] = jobs_payload(("Do the work", "failure"), conclusion="failure")

    texts = [f.text for f in job.collect(NOW) if f.kind == "problem"]

    assert texts == ["Chain (chained runs): the chained run started 2026-11-23 ended failure"]
    assert world.gh.calls.count(links) == 2


def test_a_stale_unfinished_copy_cannot_reopen_a_failed_chain_link(world):
    """The second read carries an older copy of the same attempt, still in progress."""
    links = add_chain(world, gh_run(501, "2026-11-23T13:00:00Z"), DID_WORK)
    failed = {**gh_run(502, "2026-11-23T15:00:00Z", "failure", event="workflow_dispatch"), "run_attempt": 1}
    stale = {**failed, "status": "in_progress", "conclusion": None}
    world.gh.then(links, runs_page(failed), runs_page(stale))
    world.gh.routes[attempt_jobs_path(502, 1)] = jobs_payload(("Do the work", "failure"), conclusion="failure")

    texts = [f.text for f in job.collect(NOW) if f.kind == "problem"]

    assert texts == ["Chain (chained runs): the chained run started 2026-11-23 ended failure"]


def test_a_rerun_copy_replaces_the_finished_attempt():
    finished = {**gh_run(1, "2026-11-23T15:00:00Z", "failure"), "run_attempt": 1}
    rerun = {**finished, "status": "in_progress", "conclusion": None, "run_attempt": 2}
    seen = {}

    job._merge(seen, [finished])
    job._merge(seen, [rerun])

    assert seen == {1: rerun}


def test_a_stale_copy_of_an_earlier_attempt_cannot_replace_a_rerun():
    rerun = {**gh_run(1, "2026-11-23T15:00:00Z", "failure"), "run_attempt": 2}
    stale = {**rerun, "conclusion": "success", "run_attempt": 1}
    seen = {}

    job._merge(seen, [rerun])
    job._merge(seen, [stale])

    assert seen == {1: rerun}


# --------------------------------------------------------------------------- #
# Catch-up runs, and the drainer judged by its drain job
# --------------------------------------------------------------------------- #

CATCH_UP_TARGET = "enqueue-yesterday-games.yml"
DRAINER = "process-missing-games.yml"
DRAIN_SINCE = "2026-11-18"


def caught_up_target(world):
    write_workflow(world.root, CATCH_UP_TARGET, ["13 7 * * *"], WORK_STEPS, name="Yesterday games")
    world.gh.routes[runs_path(CATCH_UP_TARGET, "schedule", SINCE_DATE)] = runs_page(gh_run(601, "2026-11-20T15:00:00Z"))
    world.gh.routes[jobs_path(601)] = DID_WORK
    return job._load_workflow(world.root / ".github" / "workflows" / CATCH_UP_TARGET, world.root)


def test_a_bot_started_catch_up_run_satisfies_a_slot_github_skipped(world):
    wf = caught_up_target(world)
    world.gh.routes[runs_path(CATCH_UP_TARGET, "workflow_dispatch", SINCE_DATE, bot=True)] = runs_page(
        gh_run(602, "2026-11-23T07:45:00Z", event="workflow_dispatch")
    )
    world.gh.routes[jobs_path(602)] = DID_WORK

    _, findings, on_time = job.read_and_evaluate(wf, CREATED, NOW, {})

    assert wf.caught_up is True
    assert [f for f in findings if f.kind == "problem"] == []
    assert on_time == 1


def test_a_catch_up_target_with_no_run_since_its_slot_is_still_missed(world):
    wf = caught_up_target(world)
    world.gh.routes[runs_path(CATCH_UP_TARGET, "workflow_dispatch", SINCE_DATE, bot=True)] = runs_page()

    _, findings, _ = job.read_and_evaluate(wf, CREATED, NOW, {})

    (line,) = [f for f in findings if f.kind == "problem"]
    assert line.text.startswith("Yesterday games: no counted run since the one due 2026-11-23")


def test_a_bot_dispatched_run_of_another_workflow_is_not_read(world):
    write_workflow(world.root, "daily.yml", ["13 7 * * *"], WORK_STEPS, name="Daily job")
    wf = job._load_workflow(world.root / ".github" / "workflows" / "daily.yml", world.root)
    world.gh.routes[runs_path("daily.yml", "schedule", SINCE_DATE)] = runs_page(gh_run(603, "2026-11-20T15:00:00Z"))
    world.gh.routes[jobs_path(603)] = DID_WORK

    _, findings, _ = job.read_and_evaluate(wf, CREATED, NOW, {})

    assert wf.caught_up is False
    assert runs_path("daily.yml", "workflow_dispatch", SINCE_DATE, bot=True) not in world.gh.calls
    assert [f.text for f in findings if f.kind == "problem"] == [
        "Daily job: no counted run since the one due 2026-11-23; last counted run 2026-11-20"
    ]


def drainer(world):
    folder = world.root / ".github" / "workflows"
    folder.mkdir(parents=True, exist_ok=True)
    doc = {
        "name": "Process Missing Games",
        "on": {"schedule": [{"cron": "7,22,37,52 * * * *"}], "workflow_dispatch": None},
        "jobs": {
            "process": {"runs-on": "ubuntu-latest", "steps": [{"name": "Process missing games", "run": "echo drain"}]},
            job.CATCH_UP_JOB: {
                "runs-on": "ubuntu-latest",
                "steps": [{"name": "Start late daily queue jobs", "run": "python -u -m scripts.catch_up_daily_jobs"}],
            },
        },
    }
    (folder / DRAINER).write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return job._load_workflow(folder / DRAINER, world.root)


def drain_jobs(process, catch_up):
    return {
        "total_count": 2,
        "jobs": [
            {
                "id": 1,
                "name": "process",
                "conclusion": process,
                "steps": [{"name": "Process missing games", "conclusion": process}],
            },
            {
                "id": 2,
                "name": job.CATCH_UP_JOB,
                "conclusion": catch_up,
                "steps": [{"name": "Start late daily queue jobs", "conclusion": catch_up}],
            },
        ],
    }


def drain_findings(world, wf, *runs):
    world.gh.routes[runs_path(DRAINER, "schedule", DRAIN_SINCE)] = runs_page(*runs)
    _, findings, _ = job.read_and_evaluate(wf, CREATED, NOW, {})
    problems_found = [f.text for f in findings if f.kind == "problem"]
    (fired,) = [f.text for f in findings if f.kind == "ok"]
    return problems_found, fired


def test_only_the_drainer_has_a_catch_up_job(real, world):
    assert sorted(file for file, wf in real.items() if wf.has_catch_up_job) == [DRAINER]
    assert drainer(world).has_catch_up_job is True


def test_a_drain_that_worked_beside_a_failed_catch_up_is_a_drain_that_succeeded(world):
    wf = drainer(world)
    world.gh.routes[jobs_path(701)] = drain_jobs("success", "failure")

    problems_found, fired = drain_findings(world, wf, gh_run(701, "2026-11-25T14:07:00Z", "failure"))

    assert problems_found == []
    assert fired.endswith("(1 succeeded)")


def test_a_failed_drain_beside_a_catch_up_that_worked_is_reported(world):
    wf = drainer(world)
    world.gh.routes[jobs_path(702)] = drain_jobs("failure", "success")

    problems_found, fired = drain_findings(world, wf, gh_run(702, "2026-11-25T14:07:00Z", "failure"))

    assert problems_found == ["Process Missing Games: the scheduled run started 2026-11-25 ended failure"]
    assert fired.endswith("(0 succeeded)")


def test_a_later_drain_that_worked_clears_a_failed_one(world):
    wf = drainer(world)
    world.gh.routes[jobs_path(703)] = drain_jobs("failure", "success")
    world.gh.routes[jobs_path(704)] = drain_jobs("success", "success")

    problems_found, fired = drain_findings(
        world, wf, gh_run(703, "2026-11-25T14:07:00Z", "failure"), gh_run(704, "2026-11-25T14:37:00Z")
    )

    assert problems_found == []
    assert fired.endswith("(1 succeeded)")


def test_a_later_run_whose_drain_was_skipped_does_not_clear_a_failed_drain(world):
    """Only the catch-up job did work in the later run, and that does not count as a drain."""
    wf = drainer(world)
    world.gh.routes[jobs_path(706)] = drain_jobs("failure", "success")
    world.gh.routes[jobs_path(707)] = drain_jobs("skipped", "success")

    problems_found, _ = drain_findings(
        world, wf, gh_run(706, "2026-11-25T14:07:00Z", "failure"), gh_run(707, "2026-11-25T14:37:00Z", "failure")
    )

    assert problems_found == ["Process Missing Games: the scheduled run started 2026-11-25 ended failure"]

def test_a_workflow_whose_only_job_is_named_like_the_catch_up_is_judged_whole(real, world):
    """compare-forecast-catchup.yml's only job is `catch-up`; a lone job carrying the catch-up's own
    id is not skipped either, so a failure in it is still a failure."""
    write_workflow(world.root, "lone.yml", ["0 */6 * * *"], WORK_STEPS, name="Lone")
    path = world.root / ".github" / "workflows" / "lone.yml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    doc["jobs"] = {job.CATCH_UP_JOB: doc["jobs"]["run"]}
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    lone = job._load_workflow(path, world.root)
    failed = gh_run(801, "2026-11-25T12:10:00Z", "failure")
    world.gh.routes[jobs_path(801)] = jobs_payload(
        ("Do the work", "failure"), conclusion="failure", name=job.CATCH_UP_JOB
    )

    assert real["compare-forecast-catchup.yml"].has_catch_up_job is False
    assert lone.has_catch_up_job is False
    (line,) = problems(evaluate(real["compare-forecast-catchup.yml"], [failed], NOW))
    assert "ended failure" in line.text
    (line,) = problems(evaluate(lone, [failed], NOW))
    assert "ended failure" in line.text


def test_a_rerun_is_judged_by_its_latest_attempt_jobs(world):
    """The first read sees attempt 1, whose drain failed; the second sees attempt 2, whose drain
    worked and whose catch-up failed. Each attempt is judged by its own jobs."""
    wf = drainer(world)
    attempt_1 = {**gh_run(705, "2026-11-25T14:07:00Z", "failure"), "run_attempt": 1}
    attempt_2 = {**attempt_1, "run_attempt": 2}
    world.gh.then(runs_path(DRAINER, "schedule", DRAIN_SINCE), runs_page(attempt_1), runs_page(attempt_2))
    world.gh.routes[attempt_jobs_path(705, 1)] = drain_jobs("failure", "success")
    world.gh.routes[attempt_jobs_path(705, 2)] = drain_jobs("success", "failure")

    _, findings, _ = job.read_and_evaluate(wf, CREATED, NOW, {})

    assert [f for f in findings if f.kind == "problem"] == []
    assert world.gh.calls.count(attempt_jobs_path(705, 2)) == 1


def test_a_failed_attempt_is_not_judged_by_a_rerun_still_in_progress(world):
    """The run list still shows attempt 1, which failed, while attempt 2 has started: the run's
    latest jobs are attempt 2's, unfinished. Attempt 1 must be judged by its own jobs."""
    wf = drainer(world)
    attempt_1 = {**gh_run(708, "2026-11-25T14:07:00Z", "failure"), "run_attempt": 1}
    world.gh.routes[attempt_jobs_path(708, 1)] = drain_jobs("failure", "success")
    world.gh.routes[jobs_path(708)] = drain_jobs(None, None)

    problems_found, _ = drain_findings(world, wf, attempt_1)

    assert problems_found == ["Process Missing Games: the scheduled run started 2026-11-25 ended failure"]


def test_a_failed_drainer_run_whose_only_job_is_the_catch_up_keeps_its_own_conclusion(world):
    wf = drainer(world)
    catch_up_only = drain_jobs("failure", "failure")
    catch_up_only["jobs"] = catch_up_only["jobs"][1:]
    catch_up_only["total_count"] = 1
    world.gh.routes[jobs_path(711)] = catch_up_only

    problems_found, fired = drain_findings(world, wf, gh_run(711, "2026-11-25T14:07:00Z", "failure"))

    assert problems_found == ["Process Missing Games: the scheduled run started 2026-11-25 ended failure"]
    assert fired.endswith("(0 succeeded)")


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "startup_failure"])
def test_a_drainer_run_with_no_jobs_keeps_its_own_conclusion(world, conclusion):
    wf = drainer(world)
    world.gh.routes[jobs_path(709)] = {"total_count": 0, "jobs": []}

    problems_found, fired = drain_findings(world, wf, gh_run(709, "2026-11-25T14:07:00Z", conclusion))

    assert fired.endswith("(0 succeeded)")
    expected = ["Process Missing Games: the scheduled run started 2026-11-25 ended failure"]
    assert problems_found == (expected if conclusion == "failure" else [])


def test_an_unfinished_drainer_run_keeps_its_own_conclusion(world):
    """Its drain has succeeded and its catch-up is still running; it has not succeeded yet."""
    wf = drainer(world)
    world.gh.routes[jobs_path(710)] = drain_jobs("success", None)
    unfinished = gh_run(710, "2026-11-25T14:07:00Z", None, status="in_progress")

    _, fired = drain_findings(world, wf, unfinished)

    assert fired.endswith("(0 succeeded)")


def test_a_second_read_that_fails_leaves_its_workflow_incomplete(world, caplog):
    first = runs_path("weekly.yml", "schedule", SINCE_DATE)
    world.gh.routes[first] = runs_page(gh_run(103, "2026-11-23T20:00:00Z", "failure"))
    world.gh.routes[jobs_path(103)] = jobs_payload(("Do the work", "failure"), conclusion="failure")
    world.gh.fail = lambda path, calls: path == first and calls.count(first) > 1

    assert run_main(caplog=caplog) == 1
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: the run history of Weekly job could not be read" in body
    assert "ended failure" not in body


def test_ten_full_pages_of_runs_are_unreadable_rather_than_truncated(monkeypatch):
    page = "workflows/w.yml/runs?q=1&per_page=100&page={}".format
    routes = {
        page(n): runs_page(*(gh_run(n * 1000 + i, "2026-11-20T00:00:00Z") for i in range(100)), total=1000)
        for n in range(1, 11)
    }
    monkeypatch.setattr(job.subprocess, "run", FakeGh(routes))

    with pytest.raises(job.SourceUnreadable):
        job.list_runs("w.yml", "q=1")


@pytest.mark.parametrize(
    "payload",
    [
        {"total_count": False, "workflow_runs": []},
        {"total_count": 0, "workflow_runs": {}},
        {"total_count": 1, "workflow_runs": [{**gh_run(1, "2026-11-23T13:00:00Z"), "id": None}]},
    ],
    ids=["boolean total", "mapping of runs", "null id"],
)
def test_a_malformed_page_is_unreadable_rather_than_empty(monkeypatch, payload):
    monkeypatch.setattr(job.subprocess, "run", FakeGh({"workflows/w.yml/runs?q=1&per_page=100&page=1": payload}))

    with pytest.raises(job.CHECK_ERRORS):
        job.list_runs("w.yml", "q=1")


@pytest.mark.parametrize("state", ["", "  "], ids=["empty", "blank"])
def test_a_blank_workflow_state_is_unreadable_rather_than_switched_off(world, state):
    world.gh.routes[INVENTORY] = inventory({**state_row("weekly.yml"), "state": state})

    assert incomplete_lines(job.collect(NOW)) == [
        "Check incomplete: GitHub's workflow list could not be read, so the schedule, import, quiet-import and "
        "unscored-game checks did not run (checked 2026-11-25)"
    ]


def test_a_run_list_shorter_than_its_total_is_unreadable(world):
    first = runs_path("weekly.yml", "schedule", SINCE_DATE)
    world.gh.routes[first] = runs_page(gh_run(101, "2026-11-23T13:00:00Z"), total=2)

    assert incomplete_lines(job.collect(NOW)) == [
        "Check incomplete: the run history of Weekly job could not be read (checked 2026-11-25)"
    ]


def test_a_second_page_of_runs_is_read_and_a_repeated_record_kept_once(monkeypatch):
    full = [gh_run(1000 + n, f"2026-11-{24 - n // 50:02d}T{n % 24:02d}:00:00Z") for n in range(100)]
    repeated = full[-1]
    page = "workflows/w.yml/runs?q=1&per_page=100&page={}".format
    gh = FakeGh(
        {
            page(1): runs_page(*full, total=101),
            page(2): runs_page(repeated, gh_run(2000, "2026-11-10T01:00:00Z"), total=102),
        }
    )
    monkeypatch.setattr(job.subprocess, "run", gh)

    runs = job.list_runs("w.yml", "q=1")

    assert sorted(r["id"] for r in runs) == [*range(1000, 1100), 2000]
    assert gh.calls == [page(1), page(2)]


def test_a_jobs_list_that_ends_before_its_total_is_unreadable(monkeypatch):
    one_of_two = {**jobs_payload(("Do the work", "success")), "total_count": 2}
    gh = FakeGh({jobs_path(5): one_of_two})
    monkeypatch.setattr(job.subprocess, "run", gh)

    with pytest.raises(job.SourceUnreadable):
        job.run_jobs({"id": 5}, {})


@pytest.mark.parametrize("state, incomplete", [("disabled_manually", 0), ("active", 1)])
def test_an_unreadable_cron_counts_only_while_its_workflow_is_on(world, state, incomplete):
    write_workflow(world.root, "monday.yml", ["0 6 * * MON"], WORK_STEPS)
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("monday.yml", state))

    findings = job.collect(NOW)

    line = "Check incomplete: monday.yml has a cron this check cannot read (checked 2026-11-25)"
    assert incomplete_lines(findings) == [line][:incomplete]
    assert ("Switched off in GitHub: monday.yml" in [f.text for f in findings]) is (state != "active")


def test_a_scheduled_file_github_does_not_list_is_incomplete(world):
    write_workflow(world.root, "unlisted.yml", ["0 6 * * 1"], WORK_STEPS)

    assert incomplete_lines(job.collect(NOW)) == [
        "Check incomplete: unlisted.yml is not in GitHub's workflow list (checked 2026-11-25)"
    ]


# --------------------------------------------------------------------------- #
# Data rules
# --------------------------------------------------------------------------- #

START = "2026-11-23 12:30:00+00"


def publication(**overrides):
    values = dict(
        read_only="on",
        ranking_start=START,
        row_count=150056,
        stale_rows=0,
        newest_calculated="2026-11-24 03:56:00+00",
        previous_snapshot_date="2026-11-19",
        previous_snapshot_rows=150562,
        complete=True,
    )
    return {**values, **overrides}


LATE = at("2026-11-23 12:30") + timedelta(hours=31)

RANKING_PROBLEMS = {
    "empty": publication(row_count=0, stale_rows=0, newest_calculated=None, complete=False),
    "no refresh time": publication(stale_rows=150056, newest_calculated=None, complete=False),
    "stale": publication(stale_rows=3, complete=False),
    "no snapshot": publication(previous_snapshot_date=None, previous_snapshot_rows=None, complete=False),
    "short": publication(row_count=90000, previous_snapshot_rows=150000, complete=False),
}


def test_a_complete_publication_passes_and_an_early_one_is_awaiting():
    assert job.rankings_finding(publication(), LATE).kind == "ok"
    unrefreshed = publication(complete=False, stale_rows=150056)
    assert job.rankings_finding(unrefreshed, at("2026-11-23 12:30") + timedelta(hours=29)).kind == "awaiting"


def test_each_incomplete_publication_names_its_own_cause():
    texts = {case: job.rankings_finding(r, LATE).text for case, r in RANKING_PROBLEMS.items()}

    assert texts == {
        "empty": "Rankings: the published table is empty; expected from the run starting 2026-11-23",
        "no refresh time": "Rankings: no row has a refresh time; expected from the run starting 2026-11-23",
        "stale": "Rankings: 3 of 150,056 rows were not refreshed by the run starting 2026-11-23 (newest refresh "
        "2026-11-23): this week's run did not refresh every row, or teams it removed were not cleaned up",
        "no snapshot": "Rankings: no ranking snapshot before the run starting 2026-11-23 to compare with",
        "short": "Rankings: 90,000 rows published, under 95% of the 150,000 in the snapshot of 2026-11-19",
    }
    assert {job.rankings_finding(r, LATE).kind for r in RANKING_PROBLEMS.values()} == {"problem"}


YSSL = synthetic(["15 8 * * 1"], name="YSSL Scraper", file="yssl-scraper.yml")
YSSL_STATES = {"yssl-scraper.yml": job.WorkflowState("active", CREATED)}


def heartbeat(logged, runs, cache):
    expected = {"yssl": [YSSL]}
    beats = {"yssl": at(logged)} if logged else {}
    return job.heartbeat_findings(expected, beats, YSSL_STATES, {"yssl-scraper.yml": runs}, cached(cache), NOW)


def test_an_import_logged_since_it_was_due_clears():
    assert heartbeat("2026-11-23 09:00", [], {}) == []


def test_a_counted_run_with_nothing_to_import_clears():
    run = gh_run(1, "2026-11-23T15:00:00Z")

    assert heartbeat("2026-11-18 15:56", [run], {1: jobs_payload(("Scrape YSSL", "success"))["jobs"]}) == []


def test_no_import_and_no_counted_run_since_it_was_due_flags():
    run = gh_run(1, "2026-11-23T15:00:00Z", "failure")

    (line,) = heartbeat("2026-11-18 15:56", [run], {1: jobs_ending("failure")})

    assert line.text == (
        "yssl (YSSL Scraper): no import logged and no run did its work since it was due; last import logged 2026-11-18"
    )


def quiet(last, before, before_that, baseline):
    windows = {
        "demosphere": {
            "last_week": last,
            "week_before": before,
            "week_before_that": before_that,
            "baseline_4_weeks": baseline,
        }
    }
    return job.quiet_findings({"demosphere": [synthetic(["23 5 * * 1"], name="Demosphere Scraper")]}, windows, NOW)


@pytest.mark.parametrize(
    "last, before, before_that, baseline, flagged",
    [
        (4, 4, 5, 200, True),
        (5, 4, 5, 200, False),
        (4, 5, 5, 200, False),
        (4, 4, 5, 196, False),
        (4, 4, 4, 200, False),
    ],
    ids=["drop", "last week not quiet", "week before not quiet", "baseline under 50 a week", "quiet a week earlier"],
)
def test_the_quiet_rule_needs_a_busy_baseline_and_two_quiet_weeks_after_one_that_was_not(
    last, before, before_that, baseline, flagged
):
    assert bool(quiet(last, before, before_that, baseline)) is flagged


def test_a_season_that_ended_is_reported_for_one_week_only():
    """A league busy until two weeks ago, then the same league a week later, when the week before
    its quiet fortnight is quiet too."""
    (line,) = quiet(0, 1, 120, 398)

    assert line.text == (
        "demosphere (Demosphere Scraper): 0 new games in the last 7 days and 1 the week before, "
        "against a usual 99.5 a week, in the two weeks to 2026-11-25"
    )
    assert quiet(0, 0, 1, 398) == []


HI = synthetic(["30 9 * * 1"], name="Affinity HI Scraper", file="hi-scraper.yml")


def unscored(played, missing):
    counts = {"affinity_hi": {"code": "affinity_hi", "played": played, "unscored": missing}}
    return job.unscored_findings({"affinity_hi": [HI]}, counts, NOW)


@pytest.mark.parametrize(
    "played, missing, flagged",
    [(168, 168, True), (20, 11, True), (20, 10, False), (19, 19, False), (80412, 13839, False)],
    ids=["every score missing", "just over half", "exactly half", "too few games", "a usual share"],
)
def test_the_unscored_rule_needs_enough_games_and_more_than_half_missing(played, missing, flagged):
    assert bool(unscored(played, missing)) is flagged


def test_an_unscored_line_names_the_counts_and_the_workflow():
    (line,) = unscored(169, 162)

    assert line.text == (
        "affinity_hi (Affinity HI Scraper): 162 of 169 games played 8 to 28 days ago have no score, checked 2026-11-25"
    )
    assert line.link == f"https://github.com/{job.REPO}/actions/workflows/hi-scraper.yml"


@pytest.mark.parametrize("played, missing", [(True, 30), (30, True)], ids=["played", "unscored"])
def test_an_unscored_count_that_is_not_a_count_is_unreadable(played, missing):
    with pytest.raises(TypeError):
        unscored(played, missing)


def test_the_unscored_check_reads_the_importing_workflows(world):
    importing_world(world)
    world.post.answers[job.UNSCORED_GAMES_QUERY] = row(
        unscored_games=[
            {"code": "affinity_wa", "played": 60, "unscored": 60},
            {"code": "tgs", "played": 60, "unscored": 45},
        ]
    )

    findings = job.collect(NOW)

    assert [f.text for f in findings if f.check == "unscored"] == [
        "tgs (TGS import): 45 of 60 games played 8 to 28 days ago have no score, checked 2026-11-25"
    ]


def queue(**overrides):
    values = dict(
        stuck_processing=0, oldest_stuck_claimed=None, oldest_pending_requested=None, completed_recently=False
    )
    return job.queue_findings({**values, **overrides}, NOW)


def iso(moment):
    return moment.isoformat()


@pytest.mark.parametrize(
    "age, completed_recently, flagged",
    [
        (timedelta(hours=2, minutes=1), False, True),
        (timedelta(hours=2, minutes=1), True, False),
        (timedelta(hours=1, minutes=59), False, False),
    ],
)
def test_the_drainer_is_stalled_only_when_old_work_waits_and_nothing_completes(age, completed_recently, flagged):
    findings = queue(oldest_pending_requested=iso(NOW - age), completed_recently=completed_recently)

    assert bool(findings) is flagged


def test_a_stuck_processing_request_flags():
    (line,) = queue(stuck_processing=1, oldest_stuck_claimed="2026-10-05 21:33:19.465996+00", completed_recently=True)

    assert line.text == "1 scrape request stuck in processing for over 6 hours; oldest stuck request claimed 2026-10-05"


def pulse(now=NOW, **overrides):
    values = dict(
        latest_week="2026-W48",
        latest_run_at=iso(NOW - timedelta(days=1)),
        latest_status="complete",
        latest_failed=0,
        latest_total=12,
        latest_balance=3.5,
        role_config="idle_in_transaction_session_timeout=60s;statement_timeout=30s",
        role_conn_limit=3,
        role_can_login=True,
        role_password_expired=False,
        role_db_overrides=0,
    )
    return job.reddit_pulse_findings({**values, **overrides}, now)


def test_a_complete_funded_recent_week_with_its_login_intact_has_nothing_to_report():
    assert pulse() == []


def test_the_alert_address_is_still_the_owners():
    assert job.DEFAULT_ALERT_EMAIL == "pitchrankio@gmail.com"


def test_an_empty_history_means_it_has_never_run():
    findings = pulse(
        latest_week=None, latest_run_at=None, latest_status=None, latest_failed=None, latest_total=None,
        latest_balance=None,
    )

    assert [(f.kind, f.text) for f in findings] == [("problem", "Reddit Pulse has never run")]


def test_the_age_limit_is_a_week_and_the_due_weeks_grace():
    assert job.REDDIT_PULSE_MAX_AGE == timedelta(days=8, hours=12)


@pytest.mark.parametrize(
    "age, flagged",
    [
        (timedelta(days=8, hours=12, minutes=1), True),
        (timedelta(days=8, hours=12), False),
        (timedelta(days=8, minutes=1), False),
    ],
)
def test_a_readout_older_than_a_week_and_its_grace_is_missed(age, flagged):
    findings = pulse(latest_run_at=iso(NOW - age))

    assert any(f.kind == "problem" for f in findings) is flagged


# The last readout came from Monday 2026-11-16's run (2026-W47). Monday 2026-11-23's run (W48) is due
# until its grace ends at Wednesday 2026-11-25 01:00 UTC; until then nothing is missed, even though
# the last readout is over eight days old by Tuesday evening.
@pytest.mark.parametrize(
    "now, expected",
    [
        (datetime(2026, 11, 24, 19, 0, tzinfo=UTC), []),
        (datetime(2026, 11, 25, 0, 59, tzinfo=UTC), []),
        (datetime(2026, 11, 25, 1, 0, tzinfo=UTC), ["Reddit Pulse missed week 2026-W48: last readout 2026-11-16"]),
    ],
)
def test_last_weeks_readout_is_not_missed_before_this_weeks_grace_ends(now, expected):
    findings = pulse(now=now, latest_week="2026-W47", latest_run_at="2026-11-16 13:15:00+00")

    assert [f.text for f in findings] == expected


def test_a_missed_week_names_the_last_readout_date():
    (line,) = pulse(latest_run_at="2026-11-10 02:00:00+00")

    assert line.text == "Reddit Pulse missed this week: last readout 2026-11-09"


# Monday 2026-11-23 13:00 UTC (06:00 Arizona) is 2026-W48's run, and its day and a half of grace ended at
# 2026-11-25 01:00 UTC.
@pytest.mark.parametrize(
    "now, due",
    [
        (datetime(2026, 11, 25, 1, 0, tzinfo=UTC), "2026-W48"),
        (datetime(2026, 11, 25, 0, 59, tzinfo=UTC), "2026-W47"),
        (NOW, "2026-W48"),
        (datetime(2026, 12, 2, 0, 59, tzinfo=UTC), "2026-W48"),
        (datetime(2026, 12, 2, 1, 0, tzinfo=UTC), "2026-W49"),
        (datetime(2027, 1, 6, 1, 0, tzinfo=UTC), "2027-W01"),
        (datetime(2026, 12, 30, 1, 0, tzinfo=UTC), "2026-W53"),
    ],
)
def test_the_due_week_is_the_latest_monday_run_past_its_grace(now, due):
    assert job.reddit_pulse_due_week(now) == due


def test_a_midweek_run_does_not_hide_a_missed_monday():
    (line,) = pulse(latest_week="2026-W47", latest_run_at="2026-11-20 17:00:00+00")

    assert (line.kind, line.text) == ("problem", "Reddit Pulse missed week 2026-W48: last readout 2026-11-20")


@pytest.mark.parametrize(
    "now, flagged",
    [(datetime(2026, 11, 25, 1, 0, tzinfo=UTC), True), (datetime(2026, 11, 25, 0, 59, tzinfo=UTC), False)],
)
def test_a_missed_monday_is_reported_once_its_grace_ends(now, flagged):
    findings = pulse(now=now, latest_week="2026-W47", latest_run_at="2026-11-20 17:00:00+00")

    expected = ["Reddit Pulse missed week 2026-W48: last readout 2026-11-20"] if flagged else []
    assert [f.text for f in findings] == expected


def test_a_missed_week_that_is_also_old_is_one_line():
    findings = pulse(latest_week="2026-W46", latest_run_at="2026-11-10 02:00:00+00")

    assert [f.text for f in findings] == ["Reddit Pulse missed week 2026-W48: last readout 2026-11-09"]


def test_a_malformed_week_makes_the_check_incomplete():
    with pytest.raises(job.CHECK_ERRORS):
        pulse(latest_week="next week")


def test_an_incomplete_week_says_how_many_calls_failed():
    (line,) = pulse(latest_status="incomplete", latest_failed=3, latest_total=12)

    assert line.text == "Reddit Pulse 2026-W48 was incomplete: 3 of 12 calls failed"
    assert line.link == job.own_run_link()


def test_a_balance_below_a_quarter_dollar_asks_for_a_top_up():
    (line,) = pulse(latest_balance=0.1)

    assert line.text == "Monid balance is $0.10; top up at app.monid.ai"
    assert line.link == "https://app.monid.ai"


def test_a_balance_of_exactly_a_quarter_dollar_is_not_low():
    assert pulse(latest_balance=0.25) == []


def test_a_balance_postgres_sends_as_text_is_read():
    (line,) = pulse(latest_balance="0.1000")

    assert line.text == "Monid balance is $0.10; top up at app.monid.ai"


def test_a_balance_that_was_not_read_is_reported():
    (line,) = pulse(latest_balance=None)

    assert (line.kind, line.text, line.link) == (
        "problem",
        "Monid balance was not read for 2026-W48",
        "https://app.monid.ai",
    )


@pytest.mark.parametrize("balance", ["NaN", "inf", "-Infinity", "abc", True, [1], {"value": 1}])
def test_a_balance_that_is_not_a_finite_amount_makes_the_check_incomplete(balance):
    with pytest.raises(job.CHECK_ERRORS):
        pulse(latest_balance=balance)


@pytest.mark.parametrize("value, amount", [(3, 3.0), (0.25, 0.25), ("1.5", 1.5), (" 2 ", 2.0), ("1e1", 10.0)])
def test_amount_of_accepts_numbers_and_numeric_text(value, amount):
    assert job.amount_of(value) == amount


@pytest.mark.parametrize("value", [None, False, "nan", float("inf"), "", "1,5", object()])
def test_amount_of_refuses_anything_else(value):
    with pytest.raises(TypeError):
        job.amount_of(value)


def test_a_missing_login_is_reported():
    findings = pulse(
        role_config=None, role_conn_limit=None, role_can_login=None, role_password_expired=None, role_db_overrides=None
    )

    assert [f.text for f in findings] == ["The Reddit Pulse database login is missing"]


@pytest.mark.parametrize(
    "role_config, role_conn_limit, role_db_overrides",
    [
        ("idle_in_transaction_session_timeout=60s", 3, 0),
        ("idle_in_transaction_session_timeout=60s;statement_timeout=0", 3, 0),
        ("idle_in_transaction_session_timeout=60s;statement_timeout=30s;work_mem=1GB", 3, 0),
        ("", 3, 0),
        ("idle_in_transaction_session_timeout=60s;statement_timeout=30s", -1, 0),
        ("idle_in_transaction_session_timeout=60s;statement_timeout=30s", 4, 0),
        ("idle_in_transaction_session_timeout=60s;statement_timeout=30s", 3, 1),
    ],
)
def test_a_login_whose_limits_changed_is_reported(role_config, role_conn_limit, role_db_overrides):
    findings = pulse(role_config=role_config, role_conn_limit=role_conn_limit, role_db_overrides=role_db_overrides)

    assert [f.text for f in findings] == ["The Reddit Pulse database login's limits were changed"]


def test_a_login_that_cannot_log_in_is_reported():
    findings = pulse(role_can_login=False)

    assert [(f.kind, f.text) for f in findings] == [("problem", "The Reddit Pulse database login cannot log in")]


def test_a_login_whose_password_has_expired_is_reported():
    findings = pulse(role_password_expired=True)

    assert [(f.kind, f.text, f.link) for f in findings] == [
        ("problem", "The Reddit Pulse database login's password has expired", job.own_run_link())
    ]


@pytest.mark.parametrize(
    "overrides",
    [{"role_can_login": None}, {"role_can_login": "t"}, {"role_db_overrides": None}, {"role_db_overrides": -1},
     {"role_db_overrides": True}, {"role_password_expired": None}, {"role_password_expired": "true"}],
)
def test_unreadable_login_columns_make_the_check_incomplete(overrides):
    with pytest.raises(job.CHECK_ERRORS):
        pulse(**overrides)


def test_the_login_settings_compare_as_a_set():
    assert pulse(role_config="statement_timeout=30s;idle_in_transaction_session_timeout=60s") == []


def test_a_login_check_runs_even_before_the_first_week():
    findings = pulse(
        latest_week=None, latest_run_at=None, latest_status=None, latest_failed=None, latest_total=None,
        latest_balance=None, role_conn_limit=4,
    )

    assert [f.text for f in findings] == [
        "Reddit Pulse has never run",
        "The Reddit Pulse database login's limits were changed",
    ]


def test_the_weekly_email_says_the_pulse_ran(world, caplog, monkeypatch):
    monkeypatch.setenv("WEEKLY", "true")

    assert run_main(caplog=caplog) == 0
    (email,) = world.post.calls["api.resend.com"]
    assert "Reddit Pulse ran 2026-W48" in email["html"]


def test_a_pulse_problem_reaches_the_daily_email(world, caplog):
    world.post.answers[job.REDDIT_PULSE_QUERY] = row(
        latest_week="2026-W48", latest_run_at="2026-11-24 15:00:00+00", latest_status="incomplete",
        latest_failed=3, latest_total=12, latest_balance=None, role_config="statement_timeout=30s",
        role_conn_limit=3, role_can_login=False, role_password_expired=True, role_db_overrides=0,
    )

    assert run_main(caplog=caplog) == 0
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Reddit Pulse" in body and "3 of 12 calls failed" in body
    assert "Monid balance was not read for 2026-W48" in body
    assert "The Reddit Pulse database login cannot log in" in body
    assert "The Reddit Pulse database login&#x27;s password has expired" in body
    assert "The Reddit Pulse database login&#x27;s limits were changed" in body


@pytest.mark.parametrize("missing", ["role_can_login", "role_password_expired", "role_db_overrides"])
def test_a_pulse_answer_without_the_login_columns_is_incomplete(world, caplog, missing):
    answer = dict(healthy_answers()[job.REDDIT_PULSE_QUERY][0])
    del answer[missing]
    world.post.answers[job.REDDIT_PULSE_QUERY] = [answer]

    assert run_main(caplog=caplog) == 1
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: Reddit Pulse history could not be read" in body


def test_an_unreadable_pulse_table_is_incomplete(world, caplog):
    world.post.answers[job.REDDIT_PULSE_QUERY] = (500, {"message": "boom"})

    assert run_main(caplog=caplog) == 1
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: Reddit Pulse history could not be read" in body
    assert body.count("Check incomplete") == 1


# --------------------------------------------------------------------------- #
# Unreadable sources make a check incomplete, never a pass
# --------------------------------------------------------------------------- #


def test_an_http_500_makes_only_its_check_incomplete(world, caplog):
    world.post.answers[job.SCRAPE_QUEUE_QUERY] = (500, {"message": "boom"})

    assert run_main(caplog=caplog) == 1
    assert len(world.post.calls["api.resend.com"]) == 1
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: the scrape queue could not be read" in body
    assert body.count("Check incomplete") == 1


@pytest.mark.parametrize(
    "answer",
    [
        row(stuck_processing=0, oldest_stuck_claimed=None, oldest_pending_requested=None),
        [{"read_only": "off", "stuck_processing": 0, "oldest_stuck_claimed": None,
          "oldest_pending_requested": None, "completed_recently": True}],
        requests.ConnectionError("reset"),
        (200, row(stuck_processing=0) * 2),
    ],
    ids=["missing column", "not read-only", "connection error", "two rows"],
)
def test_an_unusable_answer_makes_only_its_check_incomplete(world, caplog, answer):
    world.post.answers[job.SCRAPE_QUEUE_QUERY] = answer

    assert run_main(caplog=caplog) == 1
    assert len(world.post.calls["api.resend.com"]) == 1
    assert world.post.calls["api.resend.com"][0]["html"].count("Check incomplete") == 1
    assert messages(caplog) == ["checks 7, problems 0, incomplete 1, email accepted"]


def test_a_publication_that_is_not_read_only_is_incomplete(world, caplog):
    world.post.answers[job.PUBLICATION_SQL] = [{**healthy_answers()[job.PUBLICATION_SQL][0], "read_only": "off"}]

    assert run_main(caplog=caplog) == 1
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: the rankings publication could not be read" in body


def test_a_missing_access_token_makes_every_database_check_incomplete(world, caplog, monkeypatch):
    monkeypatch.delenv("SUPABASE_ACCESS_TOKEN")

    assert run_main(caplog=caplog) == 1
    assert world.post.calls["api.supabase.com"] == []
    assert len(world.post.calls["api.resend.com"]) == 1
    assert messages(caplog) == ["checks 7, problems 0, incomplete 6, email accepted, missing SUPABASE_ACCESS_TOKEN"]


def test_a_missing_mail_key_fails_even_a_quiet_day(world, caplog, monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY")

    assert run_main(caplog=caplog) == 1
    assert world.post.calls["api.resend.com"] == []
    assert messages(caplog) == ["checks 7, problems 0, incomplete 0, email not needed, missing RESEND_API_KEY"]


def test_one_github_outage_stops_every_later_github_read(world, caplog):
    write_workflow(world.root, "second.yml", ["0 7 * * 1"], WORK_STEPS)
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("second.yml"))
    world.gh.fail = lambda path, calls: path != INVENTORY

    assert run_main(caplog=caplog) == 1
    assert len(world.gh.calls) == 4
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: the run history of Weekly job could not be read" in body
    assert "Check incomplete: the run history of second.yml could not be read" in body


def test_one_failed_attempt_leaves_later_reads_enabled(world, caplog):
    first = runs_path("weekly.yml", "schedule", SINCE_DATE)
    world.gh.fail = lambda path, calls: path == first and calls.count(first) == 1

    assert run_main(caplog=caplog) == 0
    assert world.gh.calls.count(first) == 2
    assert messages(caplog) == ["checks 7, problems 0, incomplete 0, email not needed"]


def test_an_unreadable_cron_beside_a_valid_workflow(world, caplog):
    write_workflow(world.root, "monday.yml", ["0 6 * * MON"], WORK_STEPS)
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("monday.yml"))

    assert run_main(caplog=caplog) == 1
    assert runs_path("weekly.yml", "schedule", SINCE_DATE) in world.gh.calls
    body = world.post.calls["api.resend.com"][0]["html"]
    assert "Check incomplete: monday.yml has a cron this check cannot read" in body


def test_a_missing_importer_script_is_incomplete_beside_a_valid_workflow(world, caplog):
    write_workflow(world.root, "gone.yml", ["0 6 * * 1"], [{"name": "Import", "run": "python scripts/import_gone.py"}])
    world.gh.routes[INVENTORY] = inventory(state_row("weekly.yml"), state_row("gone.yml"))

    assert run_main(caplog=caplog) == 1
    assert runs_path("weekly.yml", "schedule", SINCE_DATE) in world.gh.calls
    body = world.post.calls["api.resend.com"][0]["html"]
    assert body.count("Check incomplete") == 1
    assert "gone.yml has an importer script that could not be read" in body


def test_a_refused_email_fails_the_run(world, caplog, monkeypatch):
    make_problem(world)
    monkeypatch.setattr(job, "send_email", lambda to, subject, body: False)

    assert run_main(caplog=caplog) == 1
    assert messages(caplog) == ["checks 7, problems 1, incomplete 0, email refused"]


def test_a_quiet_day_sends_nothing(world, caplog):
    assert run_main(caplog=caplog) == 0
    assert world.post.calls["api.resend.com"] == []


def test_the_tuesday_run_always_sends_an_all_clear(world, caplog, monkeypatch):
    monkeypatch.setenv("WEEKLY", "true")

    assert run_main(caplog=caplog) == 0
    (email,) = world.post.calls["api.resend.com"]
    assert email["subject"] == "PitchRank weekly job check: all clear"
    assert email["to"] == ["pitchrankio@gmail.com"]


# --------------------------------------------------------------------------- #
# Public logs
# --------------------------------------------------------------------------- #


def test_a_dry_run_prints_the_email_and_sends_nothing(world, caplog, capsys, monkeypatch):
    make_problem(world)

    def refuse(*args):
        raise AssertionError("a dry run sent an email")

    monkeypatch.setattr(job, "send_email", refuse)

    assert run_main(["--dry-run"], caplog=caplog) == 0
    out = capsys.readouterr().out
    assert "PitchRank job check: 1 problem" in out
    assert "under 95% of the 150,000 in the snapshot of 2026-11-19" in out


def test_a_dry_run_with_an_incomplete_check_exits_1(world, caplog, capsys):
    world.post.answers[job.SCRAPE_QUEUE_QUERY] = (500, {"message": "boom"})

    assert run_main(["--dry-run"], caplog=caplog) == 1
    assert "Check incomplete: the scrape queue could not be read" in capsys.readouterr().out


def test_a_dry_run_is_refused_on_actions(world, caplog, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    assert run_main(["--dry-run"], caplog=caplog) == 2
    assert world.gh.calls == [] and world.post.calls["api.supabase.com"] == []


def test_a_healthy_live_run_logs_only_its_count_line(world, caplog, capsys):
    assert run_main(caplog=caplog) == 0
    assert capsys.readouterr().out == ""
    assert messages(caplog) == ["checks 7, problems 0, incomplete 0, email not needed"]


def test_a_refused_email_on_actions_never_logs_the_response_body(world, caplog, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    world.post.resend_status = 422
    world.post.resend_body = b'{"message": "BODY-MARKER"}'

    assert run_main(["--weekly"], caplog=caplog) == 1
    assert world.post.calls["api.supabase.com"] == [200, 200, 200, 200, 200, 200]
    assert messages(caplog) == [
        "Resend answered 422: (body hidden on Actions)",
        "checks 7, problems 0, incomplete 0, email refused",
    ]
    assert "BODY-MARKER" not in caplog.text + capsys.readouterr().out


# --------------------------------------------------------------------------- #
# The email
# --------------------------------------------------------------------------- #


def problem_findings(real):
    """One problem line from each builder, built from fixtures through the builder itself."""
    built = [job.rankings_finding(r, LATE) for r in RANKING_PROBLEMS.values()]
    built += problems(evaluate(WEEKLY, [gh_run(1, "2026-11-23T13:00:00Z", "failure")], NOW))
    built += heartbeat("2026-11-18 15:56", [gh_run(1, "2026-11-23T15:00:00Z", "failure")], {1: jobs_ending("failure")})
    built += quiet(4, 4, 5, 200)
    built += unscored(169, 162)
    built += queue(
        stuck_processing=1,
        oldest_stuck_claimed="2026-10-05 21:33:19+00",
        oldest_pending_requested=iso(NOW - timedelta(hours=3)),
    )
    built.append(job.incomplete_finding("the scrape queue could not be read", NOW))
    return built


def test_every_problem_line_carries_a_labelled_date_and_a_link(real):
    findings = problem_findings(real)
    _, body = job.render_html(findings, False, NOW)

    assert len(findings) == 12
    for f in findings:
        assert DATED_LABEL.fullmatch(f.date_label), f
        assert f.date_label in f.text and html.escape(f.date_label) in body
        assert f.link.startswith("https://"), f
        assert f"href='{html.escape(f.link, quote=True)}'" in body
    assert findings[-1].link == f"https://github.com/{job.REPO}/actions/workflows/scheduled-jobs-check.yml"


def test_the_daily_email_lists_only_problems_and_the_weekly_one_everything():
    findings = [
        job.Finding("rankings", "Rankings: fine", kind="ok"),
        job.Finding("queue", "1 stuck; oldest stuck request claimed 2026-10-05", "claimed 2026-10-05", "https://x"),
    ]

    daily_subject, daily = job.render_html(findings, False, NOW)
    weekly_subject, weekly = job.render_html(findings, True, NOW)

    assert daily_subject == "PitchRank job check: 1 problem"
    assert "Rankings: fine" not in daily and "Rankings: fine" in weekly
    assert weekly_subject == "PitchRank weekly job check: 1 problem"


def test_settings_load_from_the_env_files(tmp_path, world, caplog, monkeypatch):
    monkeypatch.setattr(job, "load_dotenv", load_dotenv)
    for name in ("SUPABASE_URL", "ALERT_EMAIL"):
        # setenv records the variable's absence, so teardown also removes what load_dotenv writes;
        # delenv then makes it absent, because load_dotenv skips a key already present.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    (world.root / ".env").write_text(f"SUPABASE_URL={PROJECT_URL}\nALERT_EMAIL=env@example.com\n", encoding="utf-8")
    (world.root / ".env.local").write_text("ALERT_EMAIL=local@example.com\n", encoding="utf-8")
    make_problem(world)

    assert run_main(caplog=caplog) == 0
    assert world.post.calls["api.supabase.com"] == [200, 200, 200, 200, 200, 200]
    assert [email["to"] for email in world.post.calls["api.resend.com"]] == [["local@example.com"]]


# --------------------------------------------------------------------------- #
# The workflow file
# --------------------------------------------------------------------------- #


def test_the_workflow_runs_the_check_with_read_only_permissions():
    doc = yaml.safe_load((WORKFLOWS / "scheduled-jobs-check.yml").read_text(encoding="utf-8"))
    triggers = doc.get("on", doc.get(True))
    (check,) = [s for s in doc["jobs"]["check"]["steps"] if s.get("name") == "Check scheduled jobs"]

    assert [entry["cron"] for entry in triggers["schedule"]] == ["41 6 * * *", "0 19 * * 2"]
    assert not (triggers["workflow_dispatch"] or {}).get("inputs")
    assert doc["permissions"] == {"contents": "read", "actions": "read"}
    assert check["run"].strip() == "python scripts/check_scheduled_jobs.py"
    assert check["env"]["WEEKLY"] == "${{ github.event.schedule == '0 19 * * 2' }}"
    assert {"GH_TOKEN", "SUPABASE_URL", "SUPABASE_ACCESS_TOKEN", "RESEND_API_KEY"} <= set(check["env"])
