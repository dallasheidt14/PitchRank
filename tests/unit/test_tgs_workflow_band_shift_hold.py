"""The band-shift hold step sits between finding a shard's CSV and importing it.

Import Games must read only the file the hold step hands it, a failing hold step must stop the
import, and the chain's end-of-range warning must still count the games the scrape found, whatever
the hold step passed on. These run the workflow's own step scripts with a recording `python` and
`gh` in place of the real commands.
"""

import fnmatch
import re
import shutil

import pytest

from scripts.hold_band_shifted_tgs_games import ARTIFACT_NAME, ARTIFACT_PATTERN
from scripts.summarize_tgs_band_shift_holds import HOLD_STEP, IMPORT_STEP
from tests.unit.test_tgs_workflow_chain import _bash_sees_the_callers_environment, _outputs, _run, _step, _workflow

needs_bash = pytest.mark.skipif(
    not _bash_sees_the_callers_environment(), reason="needs a bash that sees the caller's environment"
)
FIND, HOLD, IMPORT = "Find scraped CSV file", "Hold band-shifted games", "Import Games"
STATUS_FUNCTIONS = ("always()", "failure()", "cancelled()", "success()")


def _import_steps():
    return _workflow()["jobs"]["import"]["steps"]


def _names():
    return [step.get("name") for step in _import_steps()]


def _place_raw_csv(tmp_path):
    folder = tmp_path / "data" / "raw" / "tgs"
    folder.mkdir(parents=True)
    raw = folder / "tgs_events_4151_4180_20261215.csv"
    raw.write_text("game_date,team_id\n2026-09-12,501\n", newline="\n")
    return raw


def test_the_hold_step_runs_after_the_csv_is_found_and_before_the_import():
    names = _names()

    assert names.index(FIND) < names.index(HOLD) < names.index(IMPORT)


def test_the_hold_step_runs_on_import_games_own_conditions_and_its_failure_stops_the_import():
    hold, importing = _step("import", HOLD), _step("import", IMPORT)

    assert hold["if"] == importing["if"] == (
        "${{ steps.find_csv.outputs.has_games == 'true' && env.TGS_SKIP_IMPORT != 'true' "
        "&& env.AGE_ROLLOVER_FREEZE == 'false' }}"
    )
    # With no status function an `if` carries an implicit success(), so a failed step before it skips it.
    assert not any(function in importing["if"] for function in STATUS_FUNCTIONS)
    assert "continue-on-error" not in hold and "continue-on-error" not in importing


def test_import_games_reads_only_the_file_the_hold_step_names():
    hold = _step("import", HOLD)

    assert hold["id"] == "hold_games"
    assert hold["env"]["CSV_FILE"] == "${{ steps.find_csv.outputs.csv_file }}"
    assert _step("import", IMPORT)["env"]["CSV_FILE"] == "${{ steps.hold_games.outputs.filtered_csv }}"
    after_hold = _import_steps()[_names().index(HOLD) + 1 :]
    readers = [
        step["name"]
        for step in after_hold
        if "steps.find_csv.outputs.csv_file" in str(step.get("env", {})) + str(step.get("run", ""))
    ]
    assert readers == ["Report shard results"]


def test_the_switch_defaults_to_report_only():
    assert _workflow()["env"]["BAND_SHIFT_HOLD_MODE"] == "report"


@needs_bash
def test_the_import_reads_the_path_the_hold_step_actually_emits(tmp_path):
    raw = _place_raw_csv(tmp_path)
    output = tmp_path / "hold-output"
    emitting_python = (
        'python() { local out="" prev=""; for a in "$@"; do [ "$prev" = "--github-output" ] && out="$a"; '
        'prev="$a"; done; [ -n "$out" ] || return 3; mkdir -p band-shift-hold; : > band-shift-hold/import.csv; '
        'echo "filtered_csv=band-shift-hold/import.csv" >> "$out"; }\n'
    )
    env = {
        "CSV_FILE": str(raw.relative_to(tmp_path)),
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "TGS_SHARD_INDEX": "4",
    }
    held = _run(emitting_python + _step("import", HOLD)["run"], env, tmp_path)
    assert held.returncode == 0, held.stdout + held.stderr
    emitted = _outputs(output)["filtered_csv"]
    assert (tmp_path / emitted).is_file()

    binding = _step("import", IMPORT)["env"]["CSV_FILE"]
    assert re.fullmatch(r"\$\{\{ steps\.(\w+)\.outputs\.filtered_csv \}\}", binding)[1] == _step("import", HOLD)["id"]
    importing = _run(
        _step("import", IMPORT)["run"], {"CSV_FILE": emitted, "TGS_SHARD_COUNT": "5"}, tmp_path, ("python",)
    )
    assert importing.returncode == 0, importing.stdout + importing.stderr
    calls = [line for line in importing.stdout.splitlines() if line.startswith("python ")]
    assert calls == [f"python scripts/import_games_enhanced.py {emitted} tgs --stream --concurrency 12 --checkpoint"]


@needs_bash
def test_a_failing_hold_script_fails_the_hold_step(tmp_path):
    raw = _place_raw_csv(tmp_path)
    failing_python = 'python() { printf "python %s\\n" "$*"; return 1; }\n'
    env = {"CSV_FILE": str(raw), "GITHUB_OUTPUT": str(tmp_path / "o"), "GITHUB_STEP_SUMMARY": str(tmp_path / "s")}

    held = _run(failing_python + _step("import", HOLD)["run"], env, tmp_path)

    assert held.returncode != 0
    assert any(line.startswith("python scripts/hold_band_shifted_tgs_games.py ") for line in held.stdout.splitlines())


@needs_bash
@pytest.mark.parametrize("mode", ["report", None], ids=["workflow-env", "unset"])
def test_the_hold_step_runs_in_report_mode_unless_switched(tmp_path, mode):
    raw = _place_raw_csv(tmp_path)
    env = {
        "CSV_FILE": str(raw),
        "GITHUB_OUTPUT": str(tmp_path / "o"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "s"),
        "TGS_SHARD_INDEX": "2",
    }
    if mode is not None:
        env["BAND_SHIFT_HOLD_MODE"] = _workflow()["env"]["BAND_SHIFT_HOLD_MODE"]

    held = _run(_step("import", HOLD)["run"], env, tmp_path, ("python",))

    assert held.returncode == 0, held.stdout + held.stderr
    calls = [line for line in held.stdout.splitlines() if line.startswith("python ")]
    assert calls == [
        f"python scripts/hold_band_shifted_tgs_games.py {raw} --mode report --out-dir band-shift-hold --shard 2 "
        f"--summary-file {tmp_path / 's'} --github-output {tmp_path / 'o'}"
    ]


@needs_bash
def test_the_end_of_range_warning_still_counts_a_shard_whose_games_were_all_held(tmp_path):
    """The marker reads what the scrape found, so a hold-mode shard that passes no game still counts."""
    drop = _step("import", "Drop import marker")
    upload = _step("import", "Upload import marker")["with"]
    check = _step("finalize", "Check for any imported shard")
    assert drop["if"] == (
        "${{ steps.find_csv.outputs.has_games == 'true' && env.TGS_SKIP_IMPORT != 'true' }}"
    )
    assert drop["env"]["GAME_COUNT"] == "${{ steps.find_csv.outputs.game_count }}"

    shard = tmp_path / "shard"
    shard.mkdir()
    (shard / "band-shift-hold").mkdir()
    (shard / "band-shift-hold" / "import.csv").write_text("game_date,team_id\n", newline="\n")
    assert _run(drop["run"], {"TGS_SHARD_INDEX": "4", "GAME_COUNT": "12"}, shard).returncode == 0
    marker = shard / upload["path"].replace("${{ matrix.shard }}", "4")
    landed = tmp_path / _step("finalize", "Download import markers")["with"]["path"]
    landed.mkdir()
    shutil.copy(marker, landed / marker.name)
    output = tmp_path / "check-output"

    assert _run(check["run"], {"GITHUB_OUTPUT": str(output)}, tmp_path).returncode == 0
    assert _outputs(output)["any_imported"] == "true"


def test_the_hold_report_uploads_under_the_name_the_weekly_summary_downloads():
    upload = _step("import", "Upload band-shift hold report")

    assert upload["if"] == "${{ always() && steps.hold_games.outcome == 'success' }}"
    expressions = {"run_number": "${{ github.run_number }}", "shard": "${{ matrix.shard }}"}
    assert upload["with"]["name"] == ARTIFACT_NAME.format(**expressions)
    name = upload["with"]["name"].replace("${{ github.run_number }}", "7").replace("${{ matrix.shard }}", "4")
    assert fnmatch.fnmatchcase(name, ARTIFACT_PATTERN)
    assert upload["with"]["path"].split() == [
        "band-shift-hold/shard.json",
        "band-shift-hold/held_games.csv",
        "band-shift-hold/id_report.csv",
    ]
    assert upload["with"]["if-no-files-found"] == "error"


def test_the_weekly_summary_judges_shards_by_steps_the_import_job_has():
    assert {HOLD_STEP, IMPORT_STEP} <= set(_names())

