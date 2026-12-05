---
name: github-actions-debug
description: Debug GitHub Actions workflow failures for PitchRank. Use when investigating CI/CD errors, workflow timeouts, runner issues, scheduled runs that never started or ran late, runs a concurrency group cancelled, a required PR check stuck pending after its run finished, or profiling where a slow multi-hour run spends its time.
---

# GitHub Actions Debug

## Quick Diagnosis

### List Recent Runs
```bash
gh run list --repo dallasheidt14/PitchRank --limit 10 --json status,conclusion,name,databaseId
```

### View Failed Run
```bash
gh run view <run-id> --repo dallasheidt14/PitchRank
```

### Get Failed Logs
```bash
gh run view <run-id> --repo dallasheidt14/PitchRank --log-failed
```

## Reading Run Lists

- `--user 'github-actions[bot]'` returns every run GitHub credits to the bot, some scheduled runs
  included. Add `--event workflow_dispatch` to keep only dispatched runs, such as a chain's links.
- A workflow that dispatches its own next run queues its successor before the current run
  finishes, so a link can go red after a newer link exists. Judge a chain over a time window, not
  by its newest run; gh's built-in jq has `now` and `todate`:
  ```bash
  gh run list --repo dallasheidt14/PitchRank --workflow <file> --branch main \
    --user 'github-actions[bot]' --event workflow_dispatch --limit 30 --json conclusion,name,createdAt \
    -q '.[] | select(.createdAt > (now - 8 * 86400 | todate)) | select(.conclusion != "" and .conclusion != "success") | .name + " (" + .conclusion + ")"'
  ```
  This lists dispatched links only. A seed that fails dispatches none, so before reading an empty
  result as a clean week, check the seed's own run (`--event schedule --limit 1` for a scheduled chain).
- A recovery run a person dispatches is credited to that person, so a bot-filtered list keeps
  showing the red link until it ages out of the window. Drop `--user` to see the recovery before
  calling the chain broken.
- A filtered list now and then comes back empty or out of date: one call can come back empty and
  the next correct. Re-run a surprising answer before acting on it.

## Runs GitHub Never Started

- GitHub skips scheduled runs here, often most of them, and a skipped run leaves nothing in
  `gh run list`; many that do fire start hours after their slot. Daily crons can run most of a day
  late: `enqueue-yesterday-games` (`13 7 * * *`) started 8-13 hours after its slot from 2026-11-18
  to 11-30, and on 2026-12-02 at 04:20 UTC, before that day's slot, so 21 hours after the
  previous one. A run that starts an hour or two after a slot can be that slot's, or the
  previous slot's a day late: the run list cannot tell which. The daily job check allows a day
  and a half after a due time for this.
  `investigate-missing-game-requests.yml` (`50 */3 * * *`) ran 16 of about 42 scheduled runs from
  2026-11-18 to 11-23, every one green. Before trusting a green "nothing to do" from a job that
  covers only the window just before it, count its runs against the cron's slots over a stretch of
  days rather than matching each run to a slot:
  ```bash
  gh run list --repo dallasheidt14/PitchRank --workflow <file> --event schedule \
    --created <from>..<to> --limit 1000 --json createdAt -q '.[].createdAt'
  ```
  Such a job loses every skipped window, and the window of a run late enough to reach the next
  boundary; have it work from a per-row marker (a `reported_at`-style column) rather than its start time.
  The five daily queue jobs in `CATCH_UP_TARGETS` (`scripts/check_scheduled_jobs.py`) are also started
  by `scripts/catch_up_daily_jobs.py`, from the drainer, when no run of theirs exists 30 minutes after
  a slot. Count those bot dispatches alongside the scheduled runs, as the daily job check does.
  Dropping `--event schedule` instead would also count manual runs (dry runs included) and other
  branches:
  ```bash
  gh run list --repo dallasheidt14/PitchRank --workflow <file> --branch main --event workflow_dispatch \
    --user 'github-actions[bot]' --created <from>..<to> --limit 1000 --json createdAt -q '.[].createdAt'
  ```
- A `concurrency:` group without `cancel-in-progress: true` holds one pending run, and each newly
  queued run cancels the one waiting, so a burst of `gh workflow run` dispatches runs only the first
  and the last; the rest end `cancelled`. Dispatch one at a time, or set `queue: max` on the group
  (up to 100 pending, roughly first-in first-out; refused alongside `cancel-in-progress: true`).

## Common Failure Patterns

### 1. Runner Not Acquired
**Error:** "The job was not acquired by Runner of type hosted"
**Cause:** GitHub infrastructure issue
**Fix:** Wait and retry, or check https://githubstatus.com
**Not a code issue!**

### 2. Timeout
**Error:** Job cancelled after X hours
**Cause:** Workflow exceeds timeout limit
**Fix:** Increase timeout in workflow YAML or optimize script
```yaml
jobs:
  process:
    timeout-minutes: 360  # 6 hours max for GitHub
```

### 3. Rate Limit
**Error:** API rate limit exceeded
**Cause:** Too many API calls to external service
**Fix:** Add delays, reduce concurrency, or batch requests

### 4. Out of Memory
**Error:** Process killed / OOM
**Cause:** Large dataset processing
**Fix:** Use streaming, pagination, or smaller batches

### 5. Missing Secrets
**Error:** Secret not found / empty variable
**Cause:** Secret not configured in repo settings
**Fix:** Add secret via GitHub UI: Settings → Secrets → Actions

### 6. Statement Timeout From a Database Call
**Error:** `canceling statement due to statement timeout` (code `57014`) raised from `.execute()`
**Cause:** The call outran the 8 seconds a service-role PostgREST request gets
**Fix:** A write or page-sized call that grew past the budget needs a smaller batch. A read that returns one page yet sorts or filters every candidate row first needs a different plan, and re-running or shrinking batches changes nothing there; diagnose it with the `supabase-pitchrank` skill's "A LIMIT stops no work below a full sort" section.

### 7. Ranking Completed, but Its Input Archive Failed
**Error:** `Ranking completed, but its input archive failed: query_execution:APIError, ...` after the Run Summary (other kinds include `query_failure:`, `source_integrity:` and `initialization:`)
**Cause:** `rankings_full` is fully published (confirm with `max(last_calculated)`); the provenance archive in `src/rankings/input_archive.py` failed, so "Preserve verified prediction inputs privately" was skipped. A `query_execution` entry is a database call that raised and was not recovered: the archive retires one only when the same asyncio task's very next request is the identical one, or when `save_rankings_to_supabase` confirms every `rankings_full` row landed.
**Fix:** Pair each listed error with its call in the log (`failed (attempt`, `Retrying in`, `Retriable`, `missing optional`). An error whose call later succeeded is a false red and needs no rerun: end-of-run `failed_batches` retries (`saved on retry`) and the `prediction_feature_history` column-strip fallback are the known ones (backlog: "Tell the ranking archive when a save recovers by a later or altered resend"). An error with no later success is a read or write the run skipped (`failed after all retries`, a tolerated `current_rankings` or RPC batch); a skipped merge-map page (`No team merges loaded (version: error)`) means the rankings were built without merges and need a rerun. Those skipped failures fail the run deliberately, as `tests/unit/test_ranking_input_archive.py` pins; read those tests before relaxing the rule.

### 8. A Required Check Stays Pending After Its Run Succeeded
**Error:** `gh pr checks` shows a required check (seen with the ci.yml aggregate "Python Tests") pending long after its run reads `completed success` in `gh run list`, and the PR's `mergeStateStatus` stays `UNKNOWN`.
**Cause:** GitHub left the job's status stale: it reads `in_progress` with `conclusion: success` and a `completed_at`. Not a code problem; waiting does not clear it.
**Fix:** Find the stale job, then rerun only it:
```bash
gh api repos/dallasheidt14/PitchRank/actions/runs/<run-id>/jobs -q '.jobs[] | select(.status == "in_progress" and .conclusion == "success") | [.id, .name] | @tsv'
gh run rerun --repo dallasheidt14/PitchRank --job <job-id>
```
An aggregate job reruns in seconds, reusing the results of the jobs it needs (rerunning an upstream job reruns its whole suite). The merge state then turns `CLEAN`, and `scripts/pr_wait.py` can merge.

### 9. Ranking Run Red With the "Calculate Rankings" Step Green
**Error:** `calculate-rankings.yml` ends `failure` or `cancelled`, but its steps (`gh api repos/dallasheidt14/PitchRank/actions/runs/<run-id>/jobs --jq '.jobs[].steps[] | "\(.name) \(.conclusion)"'`) show "Calculate Rankings" `success` and "Preserve verified prediction inputs privately" `failure` or `cancelled`.
**Cause:** The rankings are saved; only the private input archive (`scripts/publish_ranking_input_archive.py` → `publish_archive` in `src/rankings/archive_storage.py`) did not publish. A `cancelled` step there is usually the job's 6-hour cap.
**Fix:** For a `failure`, read the step's traceback; a `cancelled` step's log just stops. For either, measure what reached Storage: `storage.objects` counts per hour for `bucket_id = 'prediction-input-archives'` show the upload's pace. A completed ranking archive registers a `prediction_input_archives` row whose `capture_started_at` falls near the start of the run's "Calculate Rankings" step and whose `object_count` is in the thousands; the daily forecast captures also register rows there, of a few hundred objects each, so match on both. Connection errors and Storage replies with status 5xx or 429 are retried, up to four attempts; any other error, or an integrity mismatch, stops the step at once. The manifest and index row are written only after every object is verified, so a stopped run leaves no partial index row to clean up.

### 10. Importer Run Red With "linked team is on the uNN board"
**Error:** A provider importer's log names teams that errored, and the team report in the run artifact (`*_teams.csv`) gives the reason `linked team is on the uNN board, this team is uMM`.
**Cause:** `off_board_links` refuses a link whose stored team sits on another board than the one this run files the team on. When the same link passed the week before, check first whether the stored team moved: a lone birth year fits two boards, and an operator band-cohort batch can move a team to the other one.
**Fix:** Compare the team's current `teams.age_group` with its newest `ranking_history` rows (`age_group` by `snapshot_date` for its `team_id`; a move since the last ranking run shows only in `teams`), and look for the move in the operator batches under `data/exports/fix_band_cohorts_apply_*.csv`, which are gitignored and live in the main `C:\PitchRank` checkout. Settle which board is right from opponents whose names carry a U-age or a two-year band, since an opponent named by a bare year repeats the question (CLAUDE.md, "A stored birth year does not pick out one cohort"), before changing the team or the link; the driver's held list in the artifact, where it writes one, names those opponents. Heartland files such a team on the other board a lone birth year fits (`file_on_stored_board` in `scripts/import_heartland.py`); every other driver refuses a link off the board its own reading gives.

## PitchRank Workflows

Schedules live in CLAUDE.md's workflow table; check the yml when it matters. Durations
and timeouts for the heavy jobs:

| Workflow | Typical Duration | Timeout |
|----------|------------------|---------|
| Scrape Games (manual dispatch) | 2-4h | 120min per shard |
| Process Missing Games | 5-15min | none set (360min GitHub default) |
| Calculate Rankings | 2.5-3.7h | none set (360min GitHub default) |
| TGS Event Scrape + Import | 1-3h | 120min |

## Workflow Files
Location: `.github/workflows/`

- `scrape-games.yml` - Team game scraping
- `process-missing-games.yml` - Missing games backfill
- `calculate-rankings.yml` - Weekly rankings
- `tgs-event-scrape-import.yml` - TGS tournament scraping

## Profile a Slow Run

Locate where a multi-hour run spends its wall clock before proposing fixes.

1. Download the full log: `gh run view <run-id> --repo dallasheidt14/PitchRank --log > run.log`.
   Lines are `job<TAB>step<TAB>2026-01-01T00:00:00.0000000Z message`, but the step column
   can read `UNKNOWN STEP` on every line, so select lines by content, never by step name.
2. Parse each line's timestamp, then build three views:
   - **Silent gaps** — deltas between consecutive lines, sorted descending. The top
     entries are the silent single operations (a batched DB write, a row-wise pandas apply).
   - **10-minute buckets** — first message plus line count per bucket. Shows which phase
     owns each stretch even when it logs constantly (iteration spam hides in gap analysis).
   - **Phase timeline** — dedup non-progress lines by their digit-stripped pattern, keep
     the first-seen offset. Yields one line per pipeline stage.
3. Attribute minutes to phases, not log volume: a phase logging every 200 ms can still own an hour.

While the run is still going, `gh run view --log` refuses it (`run <id> is still in progress; logs will be
available when it is complete`, and `--job` does the same). The REST job log can come sooner:
`gh api repos/dallasheidt14/PitchRank/actions/jobs/<job-id>/logs`, with the running job's id from
`gh run view <run-id> --repo dallasheidt14/PitchRank --json jobs --jq '.jobs[] | select(.status == "in_progress") | [.databaseId, .name] | @tsv'`.
Until GitHub has stored part of the job's log it answers 404 `BlobNotFound`; that does not mean the id is wrong, so
retry later. Its lines are `<timestamp> message`, with no job or step columns, and the first starts with a byte-order
mark. On 2026-12-04 (run 47389051058) it showed an MLS NEXT import step spending its time on one database request
per row, well before the step ended.

Known decomposition of the `Calculate Rankings` step of `calculate-rankings.yml`
(~150 min; run 32033951303, 2026-08-17): games fetch ~14m, Glicko-2 Pass 1 ~28m, Pass 2 + ML residual/explainability
persistence ~55m (mostly DB writes, not math), same-age evidence gates ~17m silent,
snapshot/rankings saves ~24m with statement-timeout retries.

## Re-run Commands
```bash
# Re-run failed jobs only
gh run rerun <run-id> --repo dallasheidt14/PitchRank --failed

# Re-run one job (and the jobs that need it)
gh run rerun --repo dallasheidt14/PitchRank --job <job-id>

# Re-run entire workflow
gh run rerun <run-id> --repo dallasheidt14/PitchRank

# Manually trigger workflow
gh workflow run "Workflow Name" --repo dallasheidt14/PitchRank

# With inputs. Confirm with the operator before dispatching scrape or ranking jobs:
# they run for hours against production and spend the ZenRows budget. Probe small first.
gh workflow run "Scrape Games" --repo dallasheidt14/PitchRank -f limit_teams=50
```

## When to Escalate
- Same workflow fails 3+ times consecutively
- Failure is in core logic (not infra)
- Multiple workflows failing simultaneously
- Need to modify workflow YAML significantly
