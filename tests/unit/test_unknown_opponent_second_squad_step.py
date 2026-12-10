"""The unknown-opponent run ends red when its match step could not check a link, or did not finish.

The match step pipes its script into ``tee`` with no pipefail, so a script that crashes leaves
the step green. Its last two lines are the second-squad counts; the job's last step reads them
from the log and fails the run when the check could not run or the lines are missing. These run
that step's own script, as Actions runs a step with no ``shell:``.
"""

from pathlib import Path

import pytest
import yaml

from tests.unit.test_tgs_workflow_chain import _bash_sees_the_callers_environment, _run

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "unknown-opponent-hygiene-weekly.yml"
STEP = "Fail the run when the second-squad check could not run"
MATCH_STEP = "Auto-match unknown opponents (dry run)"
MATCH_LOG = "logs/unknown_match.log"

needs_bash = pytest.mark.skipif(
    not _bash_sees_the_callers_environment(), reason="needs a bash that sees the caller's environment"
)


def _steps():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["unknown-opponent-hygiene"]["steps"]


def _step(name):
    return next(step for step in _steps() if step.get("name") == name)


def _run_step(tmp_path, log):
    """The step's exit status, run-summary text and stdout, for one match log."""
    if log is not None:
        (tmp_path / "logs").mkdir()
        (tmp_path / MATCH_LOG).write_text(log, encoding="utf-8", newline="\n")
    summary = tmp_path / "summary.md"
    result = _run(_step(STEP)["run"], {"GITHUB_STEP_SUMMARY": str(summary)}, tmp_path)
    return result.returncode, summary.read_text(encoding="utf-8") if summary.exists() else "", result.stdout


def test_the_step_runs_last_whatever_happened_before_it_unless_the_run_was_cancelled():
    """Last, because the write and discovery steps are skipped once an earlier step has failed;
    not on a cancelled run, whose match step may never have started."""
    steps = _steps()

    assert steps[-1]["name"] == STEP
    assert steps[-1]["if"] == "${{ !cancelled() }}"
    assert steps[-2]["name"] == "Workflow summary"


def test_the_step_reads_the_log_the_match_step_writes():
    assert f"| tee {MATCH_LOG}" in _step(MATCH_STEP)["run"]
    assert MATCH_LOG in _step(STEP)["run"]


@needs_bash
def test_a_run_whose_every_check_ran_passes_and_reports_both_counts(tmp_path):
    log = "Report CSV: report.csv\nSECOND_SQUAD_BLOCKED=7\nSECOND_SQUAD_CHECK_FAILED=0\n"

    code, summary, _ = _run_step(tmp_path, log)

    assert code == 0
    assert "**7**" in summary and "**0**" in summary


@needs_bash
def test_one_id_whose_check_could_not_run_fails_the_run_and_reports_both_counts(tmp_path):
    log = "SECOND_SQUAD_BLOCKED=7\nSECOND_SQUAD_CHECK_FAILED=1\n"

    code, summary, out = _run_step(tmp_path, log)

    assert code == 1
    assert "**7**" in summary and "**1**" in summary
    assert any(line.startswith("::error::") for line in out.splitlines())


@needs_bash
@pytest.mark.parametrize(
    "log",
    [
        "Processed 200/900 rows...\nTraceback (most recent call last):\n",
        "SECOND_SQUAD_BLOCKED=7\n",
        "SECOND_SQUAD_CHECK_FAILED=0\n",
        "SECOND_SQUAD_BLOCKED=7\nSECOND_SQUAD_CHECK_FAILED=\n",
        "SECOND_SQUAD_BLOCKED=7\nSECOND_SQUAD_CHECK_FAILED=two\n",
        "SECOND_SQUAD_BLOCKED=7\nSECOND_SQUAD_CHECK_FAILED=1 row\n",
        "SECOND_SQUAD_BLOCKED=7\nSECOND_SQUAD_CHECK_FAILED=0=1\n",
        "SECOND_SQUAD_BLOCKED=seven\nSECOND_SQUAD_CHECK_FAILED=0\n",
        None,
    ],
    ids=[
        "crashed",
        "blocked-line-only",
        "failed-line-only",
        "empty-count",
        "not-a-number",
        "number-and-word",
        "second-equals-sign",
        "blocked-not-a-number",
        "no-log",
    ],
)
def test_a_match_step_that_did_not_report_its_counts_fails_the_run(tmp_path, log):
    code, summary, out = _run_step(tmp_path, log)

    assert code == 1
    assert "did not finish" in summary
    assert any(line.startswith("::error::") for line in out.splitlines())


@needs_bash
def test_the_last_reported_counts_are_the_ones_read(tmp_path):
    """The script prints its counts last, so the last line of each kind is the run's own."""
    log = "SECOND_SQUAD_BLOCKED=1\nSECOND_SQUAD_CHECK_FAILED=4\nSECOND_SQUAD_BLOCKED=2\nSECOND_SQUAD_CHECK_FAILED=0\n"

    code, summary, _ = _run_step(tmp_path, log)

    assert code == 0
    assert "**2**" in summary and "**0**" in summary
