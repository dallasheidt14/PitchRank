"""Tests for the daily queue job catch-up.

No test reaches the real `gh`: an autouse fixture refuses `subprocess.run`, the only path to it,
unless a test installs the fake, which answers the workflow list and each run-count read by path and records
every POST with its decoded body. The targets' schedules are read from the real workflow files.
"""

import json
import re
import subprocess
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT))

from scripts import catch_up_daily_jobs as cu  # noqa: E402
from scripts import check_scheduled_jobs as csj  # noqa: E402

UTC = timezone.utc
# The yesterday-game job's 07:13 slot is 31 minutes old; every other target's latest
# slot is older still.
NOW = datetime(2026, 12, 3, 7, 44, tzinfo=UTC)
YESTERDAY_GAMES = "enqueue-yesterday-games.yml"
VIEWED = "enqueue-viewed-teams.yml"
INVENTORY = "workflows?per_page=100&page=1"
RUNS = re.compile(r"workflows/([^/]+)/runs\?branch=main&created=>=(\S+)&per_page=1")
DISPATCH = re.compile(r"workflows/([^/]+)/dispatches")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse_gh(*args, **kwargs):
        raise AssertionError("a test reached the real gh")

    monkeypatch.setattr(subprocess, "run", refuse_gh)
    monkeypatch.setattr(csj, "_github_failed", False)
    monkeypatch.setattr(csj.time, "sleep", lambda seconds: None)


def freeze(monkeypatch, moment=NOW):
    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment if tz else moment.replace(tzinfo=None)

    monkeypatch.setattr(cu, "datetime", _Clock)


def state_row(file, state="active"):
    return {
        "id": zlib.crc32(file.encode()),
        "path": f".github/workflows/{file}",
        "state": state,
        "created_at": "2026-10-01T09:00:00Z",
    }


class FakeGh:
    """Answers the workflow list, and each target's run count from `counts` (a list is answered in
    turn, then its last value repeats); records reads by path and POSTs by file and body."""

    def __init__(self, counts=None, states=None, fail_post=(), fail_read=(), hang_post=()):
        self.counts = {file: 1 for file in csj.CATCH_UP_TARGETS}
        self.counts.update(counts or {})
        self.states = states if states is not None else [state_row(file) for file in csj.CATCH_UP_TARGETS]
        self.fail_post = set(fail_post)
        self.hang_post = set(hang_post)
        self.fail_read = set(fail_read)
        self.reads: list[str] = []
        self.posts: list[tuple[str, dict]] = []

    def __call__(self, command, **kwargs):
        assert command[:4] == ["gh", "api", "-H", "X-GitHub-Api-Version: 2026-03-10"]
        prefix = f"repos/{csj.REPO}/actions/"
        assert command[4].startswith(prefix)
        path = command[4][len(prefix) :]
        if command[5:] == ["--method", "POST", "--input", "-"]:
            file = DISPATCH.fullmatch(path)[1]
            self.posts.append((file, json.loads(kwargs["input"])))
            if file in self.hang_post:
                assert 0 < kwargs["timeout"] < float("inf"), "a start must carry a finite timeout"
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            if file in self.fail_post:
                return self._exited(command, kwargs, "HTTP 403")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        assert len(command) == 5 and "input" not in kwargs
        self.reads.append(path)
        if path == INVENTORY:
            payload = {"total_count": len(self.states), "workflows": self.states}
        else:
            file = RUNS.fullmatch(path)[1]
            if file in self.fail_read:
                return self._exited(command, kwargs, "HTTP 502")
            answers = self.counts[file]
            if isinstance(answers, list):
                count = answers.pop(0) if len(answers) > 1 else answers[0]
            else:
                count = answers
            payload = {"total_count": count, "workflow_runs": []}
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(payload), stderr="")

    @staticmethod
    def _exited(command, kwargs, stderr):
        """`gh` exits 1 on an HTTP error; like subprocess.run, only check=True turns that into an exception."""
        if kwargs.get("check"):
            raise subprocess.CalledProcessError(1, command, output="", stderr=stderr)
        return subprocess.CompletedProcess(command, 1, stdout="", stderr=stderr)

    def reads_of(self, file):
        return [path for path in self.reads if path.startswith(f"workflows/{file}/")]


def run(monkeypatch, gh, argv=(), moment=NOW):
    monkeypatch.setattr(subprocess, "run", gh)
    freeze(monkeypatch, moment)
    return cu.main(list(argv))


def test_a_target_not_started_31_minutes_after_its_slot_is_started_once_on_main(monkeypatch, capsys):
    gh = FakeGh(counts={YESTERDAY_GAMES: 0})

    assert run(monkeypatch, gh) == 0

    assert gh.posts == [(YESTERDAY_GAMES, {"ref": "main"})]
    assert (
        gh.reads_of(YESTERDAY_GAMES)
        == ["workflows/enqueue-yesterday-games.yml/runs?branch=main&created=>=2026-12-03T07:13:00Z&per_page=1"] * 2
    )
    assert "started Enqueue Yesterday-Game Teams (due 2026-12-03 07:13 UTC)" in capsys.readouterr().out


def test_a_slot_29_minutes_old_is_not_due(monkeypatch, capsys):
    gh = FakeGh(counts={YESTERDAY_GAMES: 0})

    assert run(monkeypatch, gh, moment=datetime(2026, 12, 3, 7, 42, tzinfo=UTC)) == 0

    assert gh.posts == []
    assert gh.reads_of(YESTERDAY_GAMES) == []
    assert "Enqueue Yesterday-Game Teams: not due" in capsys.readouterr().out


def test_an_empty_first_read_that_a_second_read_contradicts_starts_nothing(monkeypatch):
    gh = FakeGh(counts={YESTERDAY_GAMES: [0, 1]})

    assert run(monkeypatch, gh) == 0

    assert gh.posts == []
    assert len(gh.reads_of(YESTERDAY_GAMES)) == 2


def test_any_run_since_the_slot_counts_whatever_its_event_or_status(monkeypatch):
    """The read filters on branch and creation time only, so a scheduled run, a bot or manual
    dispatch and a cancelled run all count."""
    gh = FakeGh()

    assert run(monkeypatch, gh) == 0

    assert gh.posts == []
    runs_reads = [path for path in gh.reads if path != INVENTORY]
    assert len(runs_reads) == len(csj.CATCH_UP_TARGETS)
    assert not [path for path in runs_reads if "event=" in path or "status=" in path or "actor=" in path]


def test_a_switched_off_target_is_skipped_without_failing(monkeypatch, capsys):
    states = [
        state_row(file, "disabled_manually" if file == YESTERDAY_GAMES else "active") for file in csj.CATCH_UP_TARGETS
    ]
    gh = FakeGh(counts={YESTERDAY_GAMES: 0}, states=states)

    assert run(monkeypatch, gh) == 0

    assert gh.posts == []
    assert gh.reads_of(YESTERDAY_GAMES) == []
    assert "Enqueue Yesterday-Game Teams: switched off" in capsys.readouterr().out


def test_a_target_github_does_not_list_is_a_failure_and_starts_nothing(monkeypatch):
    states = [state_row(file) for file in csj.CATCH_UP_TARGETS if file != YESTERDAY_GAMES]
    gh = FakeGh(counts={YESTERDAY_GAMES: 0}, states=states)

    assert run(monkeypatch, gh) == 1

    assert gh.posts == []


@pytest.mark.parametrize("answer", [False, -1, "0", None])
def test_a_malformed_run_count_is_a_failure_and_the_other_targets_still_run(monkeypatch, answer):
    gh = FakeGh(counts={YESTERDAY_GAMES: answer, VIEWED: 0})

    assert run(monkeypatch, gh) == 1

    assert gh.posts == [(VIEWED, {"ref": "main"})]


def test_an_unreadable_run_list_starts_nothing(monkeypatch):
    gh = FakeGh(counts={YESTERDAY_GAMES: 0}, fail_read={YESTERDAY_GAMES})

    assert run(monkeypatch, gh) == 1

    assert gh.posts == []


def test_a_failed_start_is_not_retried_and_later_targets_still_start(monkeypatch, capsys):
    gh = FakeGh(counts={VIEWED: 0, YESTERDAY_GAMES: 0}, fail_post={VIEWED})

    assert run(monkeypatch, gh) == 1

    assert gh.posts == [(VIEWED, {"ref": "main"}), (YESTERDAY_GAMES, {"ref": "main"})]
    out = capsys.readouterr().out
    assert "Enqueue Viewed Teams: could not be started (due 2026-12-03 05:47 UTC)" in out
    assert "started Enqueue Yesterday-Game Teams" in out


def test_a_start_that_times_out_is_a_failure_and_later_targets_still_start(monkeypatch, capsys):
    gh = FakeGh(counts={VIEWED: 0, YESTERDAY_GAMES: 0}, hang_post={VIEWED})

    assert run(monkeypatch, gh) == 1

    assert gh.posts == [(VIEWED, {"ref": "main"}), (YESTERDAY_GAMES, {"ref": "main"})]
    assert "Enqueue Viewed Teams: could not be started (due 2026-12-03 05:47 UTC)" in capsys.readouterr().out


def test_a_target_whose_workflow_has_no_schedule_is_a_failure(monkeypatch, tmp_path, capsys):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    for file in csj.CATCH_UP_TARGETS:
        text = (ROOT / ".github" / "workflows" / file).read_text(encoding="utf-8")
        if file == YESTERDAY_GAMES:
            text = re.sub(r"(?m)^  schedule:\n(?:    .*\n)+", "", text)
        (folder / file).write_text(text, encoding="utf-8")
    monkeypatch.setattr(csj, "ROOT", tmp_path)
    gh = FakeGh(counts={YESTERDAY_GAMES: 0})

    assert run(monkeypatch, gh) == 1

    assert gh.posts == []
    assert gh.reads_of(YESTERDAY_GAMES) == []
    assert f"{YESTERDAY_GAMES}: not checked, it has no file or no schedule" in capsys.readouterr().out


def test_a_dry_run_starts_nothing(monkeypatch, capsys):
    gh = FakeGh(counts={YESTERDAY_GAMES: 0})

    assert run(monkeypatch, gh, ["--dry-run"]) == 0

    assert gh.posts == []
    assert "would start Enqueue Yesterday-Game Teams (due 2026-12-03 07:13 UTC)" in capsys.readouterr().out


def test_an_unreadable_workflow_list_starts_nothing(monkeypatch):
    def broken_list(command, **kwargs):
        raise subprocess.CalledProcessError(1, command, output="", stderr="HTTP 502")

    assert run(monkeypatch, broken_list) == 1


def test_a_weekly_slot_more_than_a_day_old_is_not_due():
    weekly = csj.build_series(("0 6 * * 1",))

    assert cu.due_slot(weekly, datetime(2026, 11, 30, 6, 31, tzinfo=UTC)) == datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
    assert cu.due_slot(weekly, datetime(2026, 12, 1, 7, 0, tzinfo=UTC)) is None


# --------------------------------------------------------------------------- #
# The targets and the job, read from the workflow files
# --------------------------------------------------------------------------- #


def _workflow(file):
    return yaml.load((ROOT / ".github" / "workflows" / file).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_the_targets_are_the_five_daily_queue_jobs():
    assert csj.CATCH_UP_TARGETS == (
        "enqueue-viewed-teams.yml",
        "enqueue-yesterday-games.yml",
        "enqueue-opponent-frontier.yml",
        "enqueue-active-teams.yml",
        "refresh-team-scrape-activity.yml",
    )


@pytest.mark.parametrize("file", csj.CATCH_UP_TARGETS)
def test_every_target_has_a_schedule_and_can_be_dispatched(file):
    triggers = _workflow(file)["on"]

    assert triggers["schedule"][0]["cron"]
    assert "workflow_dispatch" in triggers


def test_the_catch_up_job_id_is_used_only_by_the_drainer():
    users = sorted(
        path.name
        for path in (ROOT / ".github" / "workflows").glob("*.y*ml")
        if csj.CATCH_UP_JOB in (_workflow(path.name).get("jobs") or {})
    )

    assert users == ["process-missing-games.yml"]


def test_the_drainer_runs_the_catch_up_in_a_job_of_its_own_on_main():
    jobs = _workflow("process-missing-games.yml")["jobs"]
    catch_up = jobs[csj.CATCH_UP_JOB]

    assert csj.CATCH_UP_JOB == "start-late-daily-jobs"
    assert "name" not in catch_up
    assert catch_up["runs-on"] == "ubuntu-latest"
    assert catch_up["if"] == "github.ref == 'refs/heads/main'"
    assert catch_up["permissions"] == {"contents": "read", "actions": "write"}
    (step,) = [step for step in catch_up["steps"] if "run" in step and "catch_up" in step["run"]]
    assert step["run"] == "python -u -m scripts.catch_up_daily_jobs"
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}


def test_the_drain_job_is_unchanged_beside_it():
    workflow = _workflow("process-missing-games.yml")
    steps = {step.get("name"): step for step in workflow["jobs"]["process"]["steps"]}

    assert "python scripts/process_missing_games.py --limit 40 || exit 1" in steps["Process missing games"]["run"]
    assert steps["Process missing games"]["env"]["SUPABASE_SERVICE_KEY"] == "${{ secrets.SUPABASE_SERVICE_KEY }}"
    assert steps["Report results"]["if"] == "always()"
    assert workflow["concurrency"] == {"group": "process-missing-games", "cancel-in-progress": "false"}
    assert "permissions" not in workflow


def test_the_activity_refresh_runs_one_at_a_time():
    assert _workflow("refresh-team-scrape-activity.yml")["concurrency"] == {
        "group": "refresh-team-scrape-activity",
        "cancel-in-progress": "false",
    }
