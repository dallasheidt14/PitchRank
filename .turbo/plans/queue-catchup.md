---
status: done
---

# Plan: Scrape-queue catch-up — 3-day look-back, catch-up starts, daily unknown-opponent cleanup, top-up by own scrapes

## Context

On 2026-12-04 the owner asked whether a team with a known upcoming game gets queued the day after it.
It does, through `Enqueue Yesterday-Game Teams`. Measuring that job turned up four gaps, and the owner
approved fixing all four that day:

1. **GitHub starts the daily queue jobs late, and skips some days.**
   - Every daily queue job started 8–14 hours after its cron slot from 2026-11-20 to 12-04. On 2026-12-01,
     none ran on its own day.
   - `enqueue_yesterday_games.py` works out "yesterday" from when it actually starts. So the late run on
     12-02 at 04:20 UTC read 12-01, and **2026-11-30 was never read**: 43 of its 50 GotSport games still
     have no score.
   - Meanwhile an outside trigger dispatches `process-missing-games.yml` reliably, 48 times a day, as a
     `workflow_dispatch` under the owner's account. Its own cron fires about 5% of the time (memory note
     *drainer-runs-on-external-30-minute-dispatch*).
2. **New teams are the best scrape source, and they are created once a week.** A `new_team` scrape finds
   new games 87% of the time, 2.82 per scrape (2026-11-24..30 review). Those teams come from
   `unknown-opponent-hygiene-weekly.yml`, which runs only on Tuesdays at 18:00 UTC.
3. **An unscored game gets one try.** If a game's score isn't posted when the team is scraped, nothing
   retries. 102 of the 1,104 GotSport games played on 2026-11-29 still have no score.
4. **The top-up's best group runs dry.**
   - `find_topup_teams` tier 0 holds teams sighted in another team's game since our own last scrape. It
     finds 1.30 new games per scrape, against 0.46 for tier 1.
   - It empties because the importer stamps `last_scraped_at` on both teams of every game it saves. So
     the game that sights a team also holds it out of the top-up for 14 days.
   - Measured 2026-12-04 against `teams` alone, before the function's other filters: 13,128 sighted teams
     are held only by an opponent's stamp, against 1,439 eligible.

A limit on the work: GotSport has returned no upcoming fixtures since 2026-10-01 (a login wall; PR #1242).
So the yesterday-game job only sees fixtures saved before 2026-10-02, and it will mostly run out of them
after 2026-12-19. The owner declined a logged-in route.

**Owner decisions (2026-12-04):**
- **All four, after seeing the measured costs.**
  - #2 roughly doubles the cleanup's GotSport lookups, from about 2,000 to about 4,000 a week. They are
    free and direct, 17% of unknown ids repeat week to week, and the cleanup still creates the same
    ~1,000 teams a week, each about 3 days sooner.
  - #4's yield is unmeasured, so it is re-measured a week after it goes live.
- **The cleanup comes off the team-cleanup autopilot's wait list** (`WRITER_WORKFLOWS` → `EXEMPT_WRITERS`),
  rather than skipping the Wednesday–Sunday apply window.
- **Shape:**
  - The yesterday-game job reads the last 3 days.
  - A catch-up starts any of the **five** daily queue jobs (viewed, yesterday-game, opponent-frontier,
    active-team, activity refresh) that GitHub has not started 30 minutes after its slot. GitHub's own
    late run may follow; for these five it is a no-op or a useful retry.
  - The cleanup runs daily at 11:17 AM Arizona (`17 18 * * *` UTC).
  - The top-up admits a team we last scraped ourselves 14+ days ago once an opponent's scrape sights it.
    It never admits a team with any own scrape attempt logged since the nightly refresh last recorded our
    own scrapes.
  - Teams we have never scraped keep today's rule (the opponent-frontier job covers them).
  - The migration is applied only on the owner's OK; then the PR merges.
- **The cleanup is not a catch-up target.** A second same-day run repeats about 340–430 GotSport lookups,
  so the cleanup stays on GitHub's daily cron alone. It re-reads every outstanding unknown each run, so a
  skipped day delays those teams by a day.
- **One finding goes to the backlog.** The cleanup can write a link to a team the autopilot merged away
  in the ~1–20 minutes between checking a match and writing it. Step 5 adds the entry.
- **The drainer logs, in one line per run, which top-up picks only the new rule admitted.** The week-later
  measure of #4 can then name them exactly.

**Deliberately out of scope:**
- The backlog entry "Count only our own scrapes in the viewed-team and yesterday-game cooldowns"
  (`.turbo/improvements.md:3704-3710`). The 3-day look-back turns that skip into a retry the next day.
- The entry about filling a drainer run that finds 1–39 queued teams (`.turbo/improvements.md` ~3680-3686).
- The drainer's real cadence: CLAUDE.md says every 15 minutes; it runs every 30.
- Making `bulk_update_last_scraped_at` monotonic. Step 6's guard does not read `last_scraped_at`.

## Pattern Survey

Surveyed 2026-12-04 at `0a9a1a5e0`. Line numbers are at that commit.

### Analogous Features
- **[1] Lookbacks longer than their cadence:**
  - `find_recently_active_teams(p_active_window_days DEFAULT 3)` (`supabase/migrations/20261201120100_…sql:124-185`).
  - `enqueue_opponent_frontier.py:75` `DEFAULT_WINDOW_DAYS=7`. Its workflow comment
    (`enqueue-opponent-frontier.yml:9-13`) reads "the 7-day window covers a late or skipped run".
  - `enqueue_viewed_teams.py:71` `DEFAULT_WINDOW_HOURS=36`, pinned at ≥34 h by
    `tests/unit/test_enqueue_viewed_teams.py:224-229`.
- **[1] `enqueue_scrape_request`.** The newest definition is in `20261020020000_atomic_matchbalance_refresh.sql:102-138`,
  wrapping `enqueue_scrape_request_once` (`:21-97`).
  - **Compatible active row:** same provider and registration, `sr.game_date <= p_game_date`, within
    ±90 days (`:65-69`).
  - **Pending row:** adopted by promoting its priority (`:78-84`).
  - **Raises:** 23505 for a conflicting or later-dated row (`:116-121`); 55000 for a processing row stuck
    more than 24 h (`:125-128`).
- **[2] Dispatching another workflow:**
  - `scripts/catch_up_compare_forecasts.py` `github(path, payload=None)` (`:93-108`): `gh api -H
    "X-GitHub-Api-Version: 2026-03-10"`, reads retried 3×, **a POST never retried**.
  - `.github/workflows/compare-forecast-catchup.yml:17-45`:
    - job `catch-up`, its only job, already using that id;
    - `runs-on: ubuntu-latest`;
    - job-level `if: github.ref == 'refs/heads/main' && …`;
    - `permissions: {contents: read, actions: write}`;
    - `persist-credentials: false`;
    - `GH_TOKEN: ${{ github.token }}`;
    - `python -u -m scripts.catch_up_compare_forecasts`.
- **[2] Schedules and run history** — `scripts/check_scheduled_jobs.py`:
  - **Loading workflows:** `load_workflows(root)` (`:521`), giving `Workflow.series` and
    `Series.due_times(start, end)`; `_load_workflow(path, root)` (`:481`) builds each `Workflow` from its
    YAML.
  - **Reading GitHub:** `github(path)` (`:559`, GET with retries and a process-wide failure flag);
    `workflow_states()` (`:579`, keyed by file basename); `runs_query` (`:587`);
    `run_jobs(run_id, jobs_cache)` (`:622`, cache keyed by run id, called at `:648` and `:680`).
  - **Re-reading:** `read_and_evaluate` (`:979`) reads twice when a filtered list may be stale, and
    `_merge` (`:964-977`) keeps a newer `run_attempt`.
  - **Where a run's outcome is read:** `failure_flag` (`:672`), `frequent_counts` (`:690`),
    `_skipped_its_work` (`:701-702`), the series line (`:721`).
  - **The module docstring** (`:25-27`) says only scheduled runs count, plus a chain's bot links.
- **[3] Daily writers inside the apply window:** `refresh-team-scrape-activity.yml` and
  `process-missing-games.yml` are in `EXEMPT_WRITERS` (`tests/unit/test_team_cleanup_apply_stage.py:898-910`).
- **[4] Own scrapes from the log:** the `recent_own` CTE (`20261201120100:164-171`) reads `team_scrape_log`.
  `team_scrape_log` has `idx_scrape_team (team_id)`, read live 2026-12-04.
  - Both drainers log a GotSport 404 (`TeamNotFoundError`) as `error` **and** stamp `last_scraped_at`
    (`process_missing_games.py:666-669`; `drain_queue.py:503-519`).
  - A WAF block or other failure logs `error` without stamping it.

### Reusable Utilities
- `scripts/enqueue_helpers.py`: `PAGE_SIZE`, `_keyset`, `_chunks`, `resolve_merges`, `expand_to_aliases`,
  `load_team_rows`.
- `src/scrapers/gotsport.py:91` `scrape_start_date`. One request dated yesterday covers every game in a
  3-day window (`process_missing_games.py:197-207`).
- Test harnesses:
  - `tests/unit/test_check_scheduled_jobs.py:47-113`: an autouse fixture refusing real `gh`/network, and
    a `FakeGh`.
  - `tests/unit/test_compare_forecast_catchup.py:161-169`: YAML via `yaml.BaseLoader`.
- `tests/unit/test_scrape_activity_predicate.py`:
  - `_newest_definition` (`:94`);
  - `test_topup_signature_takes_an_absolute_cutoff_and_an_offset` (`:360`);
  - `test_topup_filters_and_sorts_candidates_before_the_predicate_reads_them` (`:368`, pins the body);
  - lockdown guards (`:690`, `:707`).
- `tests/integration/test_scrape_selection_sql.py`:
  - Every case runs in one transaction, so `now()` is fixed (module docstring `:1-9`).
  - Helpers:
    - `team(cursor, provider, provider_team_id, **columns)` (`:117`), where column values are SQL
      expressions and top-up candidates need `last_played_at`;
    - `scrape(cursor, team_id, provider, status, ago)` (`:158`);
    - `topup(cursor, gotsport, …)` (`:405`), which passes `p_cutoff => now() - interval '14 days'`.
  - The "inside the cutoff" case (`:415-433`) shows the `last_played_at` pattern.
  - Runs in CI on `postgres:17`.
- `tests/unit/test_drain_queue_topup.py:67-98`: drives `_fetch_topup_teams` with a fake RPC and pins
  the naive 14-day cutoff, computed once.

### Convention Anchors
- **The yesterday-game double refuses what production refuses** (`tests/unit/test_enqueue_yesterday_games.py:78-222`):
  - `_check` (`:96-98`) rejects columns not in the table's `TABLE_COLUMNS`;
  - `in_` is capped at 100;
  - paging requires `order()`;
  - RPC params are `json.dumps`'d and recorded at `execute()`, and `_RpcBuilder` changes no queue rows.
  - Pins: the dry-run line (`:856-863`) and the live params (`:868-886`). `_FrozenDatetime` is at
    `:819-826`.
- **Workflows:**
  - Permissions are job-scoped.
  - Crons use offset minutes.
  - A concurrency group without `cancel-in-progress` holds one pending run.
  - A `scripts.*` module that imports siblings runs as `python -m scripts.<name>`.
  - A filtered run list now and then comes back empty or stale (`github-actions-debug` skill; the
    `read_and_evaluate` docstring).
- **Migration guards:**
  - Every parameter is consumed.
  - No `NOW() - 14 days` is computed inside the function.
  - Benchmark a `SECURITY DEFINER` body as a `PREPARE`d statement under `force_generic_plan`.
  - The rollback precedent removes its own ledger version (`.turbo/plans/smarter-scrape-selection.md:667-673`).
- **Stale comments to ignore:** `enqueue_active_teams.py:98-106` and `enqueue-viewed-teams.yml:9-12`.

### Proposed Alignment
- **[1]** Widen the read only: `p_game_date = yesterday`, and the verdict rules are unchanged.
- **[2]** The catch-up's constants live in `check_scheduled_jobs`, and the catch-up imports that module;
  the reverse import breaks `python scripts/check_scheduled_jobs.py`, as reproduced in review.
  - The catch-up job's id is unique across all workflows.
  - The checker credits its runs, and judges the drainer by its drain job.
- **[3]** Change the cron, name and concurrency only.
- **[4]** One `OR` arm, whose freshness guard reads `team_scrape_log` for any own attempt.

## Implementation Steps

0. **Baseline and branch**
   - **Where to work:** the worktree `C:\pitchrank-queue-catchup`, branch `feat/queue-catchup`, upstream
     unset. Do not use `C:\PitchRank`: it is on an unrelated branch, holds someone else's staged work,
     and is ~80 commits behind.
   - **Before editing:**
     - `git -C C:/pitchrank-queue-catchup status --short` must show only
       `.turbo/plans/queue-catchup.md` as untracked.
     - `origin/main` moved after planning to `d13989454` (#1520). That commit touches `CLAUDE.md`,
       `.turbo/improvements.md` and `.claude/skills/github-actions-debug/SKILL.md`. Run
       `git -C C:/pitchrank-queue-catchup fetch` and then
       `git -C C:/pitchrank-queue-catchup merge --ff-only origin/main`; the branch has no commits, so
       this fast-forwards.
     - If main moved further, check `git log --oneline HEAD..origin/main --name-only` against the edit
       set and fast-forward again first.
   - **The edit set:**
     - Scripts: `scripts/enqueue_yesterday_games.py`, `scripts/catch_up_daily_jobs.py` (new),
       `scripts/check_scheduled_jobs.py`, `scripts/team_cleanup/apply_stage.py`, `scripts/drain_queue.py`.
     - Workflows: `process-missing-games.yml`, `refresh-team-scrape-activity.yml`,
       `unknown-opponent-hygiene-weekly.yml`, `enqueue-yesterday-games.yml`, `fill-team-states-weekly.yml`
       (comment), `clear-queue.yml` (input description).
     - The new migration, and the tests named below.
     - Docs and backlog: `CLAUDE.md`, `.claude/skills/supabase-pitchrank/SKILL.md`,
       `scripts/rename_placeholder_team_names.py` (docstring), `.turbo/improvements.md`,
       `.turbo/improvements-archive.md`.
   - **Run tests in the worktree.** It has no `frontend/node_modules`, so the five Compare/tsx tests that
     need it fail for environmental reasons.

1. **The yesterday-game job reads the last 3 days.** Edit `scripts/enqueue_yesterday_games.py`.
   - Add `LOOKBACK_DAYS = 3` beside `REQUEST_WINDOW_DAYS` (`:67`). The module docstring says the job
     reads unscored games from the last three days, so a late or skipped run catches up and each game gets
     up to three tries.
   - `fetch_unscored_games(supabase, provider_id, game_date)` (`:86`) becomes
     `fetch_unscored_games(supabase, provider_id, first_date, last_date)`:
     - it reads with `.gte("game_date", first).lte("game_date", last)` instead of `.eq`;
     - keep the id keyset and `home_score IS NULL`;
     - update the docstring.
   - `find_teams_to_enqueue(supabase, gotsport_provider_id, yesterday, today)` (`:229`):
     - set `first = yesterday - timedelta(days=LOOKBACK_DAYS - 1)` and read `first..yesterday`;
     - record `first` in `stats["first_date"]` (an ISO string);
     - downstream is unchanged: merges, `scraped_today`, `pick_cover`, `active_request_verdict(…, yesterday)`,
       and `old_rule_teams` over the window's games;
     - `_reusable` and `active_request_verdict` stay unchanged.
   - `main` (`:308`):
     - still sends `p_game_date = yesterday.isoformat()`;
     - the summary line `"{n} unscored games on {yesterday}; …"` becomes
       `"{n} unscored games from {stats['first_date']} to {yesterday}; …"`.
   - `.github/workflows/enqueue-yesterday-games.yml`: update the cron comment (`:9-17`) to say the look-back
     absorbs a late or skipped start. Nothing else changes.
   - Tests in `tests/unit/test_enqueue_yesterday_games.py`:
     - **The double:** teach it `gte`/`lte`/`gt`/`lt`.
       - Each calls `_check(column)` and compares ISO strings. `game_date` is a `games` column even
         though `GAME_COLUMNS` does not select it.
       - `lt`/`gt` exist so the `lte`→`lt` mutation fails on a missing game rather than a missing method.
     - **Replace `test_only_yesterdays_unscored_gotsport_games_are_read` (`:400`).** Its `2026-10-31` game
       now falls inside the window: TODAY is 11-02, YESTERDAY 11-01, and the window starts 10-30.
       - Rename the test, and seed games on 10-29, 10-30, 10-31, 11-01 and 11-02.
       - Through `select`, which calls `find_teams_to_enqueue`, assert that the picks are exactly the
         10-30, 10-31 and 11-01 games (literal ids), and that `stats["games"] == 3`.
       - Keep the scored and other-provider exclusions.
     - **Reuse case:** give the cover team a pending `yesterday_game` row dated 10-30. Assert that
       `active_request_verdict` returns `"reuse"`, and that `main`'s recorded RPC call for that team has
       exactly the existing live params, with `p_game_date` `"2026-11-01"`.
     - **Later-dated row:** a pending row dated 11-02 → `already_queued`, and no RPC call for that team.
     - **Scraped today:** a team scraped today is skipped, and its opponent covers the game.
     - **Pins:** update the pinned dry-run line (`:856-863`); keep the pinned live params (`:868-886`).
     - **Mutations, one at a time:** `gte`→`gt`, `lte`→`lt`, `LOOKBACK_DAYS` 3→1. For each, collect the
       failing test names and confirm the new boundary test is among them.

2. **The catch-up script.** New file `scripts/catch_up_daily_jobs.py`; its constants go in
   `scripts/check_scheduled_jobs.py`.
   - **In `check_scheduled_jobs.py`, beside `REPO`/`ROOT`:**
     - `CATCH_UP_TARGETS = ("enqueue-viewed-teams.yml", "enqueue-yesterday-games.yml",
       "enqueue-opponent-frontier.yml", "enqueue-active-teams.yml", "refresh-team-scrape-activity.yml")`.
     - `CATCH_UP_JOB = "start-late-daily-jobs"`.
     - Do not use `catch-up` as the id: `compare-forecast-catchup.yml:18` already uses it for its only job,
       and step 4 changes how jobs are judged.
     - `check_scheduled_jobs` imports nothing from the catch-up script.
   - **The script:**
     - It runs as `python -m scripts.catch_up_daily_jobs`.
     - It imports `from scripts import check_scheduled_jobs as csj`.
     - It takes `argparse` with `--dry-run`, so `--help` works.
     - `GRACE_AFTER_SLOT = timedelta(minutes=30)`.
   - **`due_slot(series, now)`:** the latest `d` in `series.due_times(now - 24 h, now)` with
     `d + GRACE_AFTER_SLOT <= now`, or `None`.
   - **`runs_since(file, slot)`** returns the `total_count` of runs of `file` on `main` created at or after
     `slot`, whatever their event or status.
     - The read is `csj.github(f"workflows/{file}/runs?branch=main&created=>={slot:%Y-%m-%dT%H:%M:%SZ}&per_page=1")`.
       A raw `>=…Z` filter was verified live on 2026-12-04.
     - A `total_count` that is not a non-negative `int` is a read failure, and so is a JSON `bool`.
     - A cancelled or manual run counts.
   - **`dispatch(file)`:**
     - It POSTs `workflows/{file}/dispatches` with exactly `{"ref": "main"}`.
     - Mirror the POST branch of `catch_up_compare_forecasts.github`: `gh api --method POST --input -`, the
       same API-version header, and **never retry**.
     - Every target's `workflow_dispatch` inputs default to live; confirm this per target at implementation.
   - **`main(argv)`:**
     - Load `csj.load_workflows(csj.ROOT)` and `csj.workflow_states()` (one call each).
     - Then decide each target, in this order:
       1. **Missing locally:** the file is absent, has no cron, or cannot be read. Print a problem and count
          a failure.
       2. **Absent from `workflow_states()`:** an incomplete read, which counts as a failure, as the checker
          treats it (`:1024-1035`).
       3. **State not `active`:** print `switched off` and skip. This is not a failure.
       4. **No due slot:** print `not due`.
       5. **`runs_since` > 0:** print `already ran`.
       6. **`runs_since` == 0:** read it **once more**, since a filtered list can come back empty when it
          isn't. Dispatch only if the second read is also 0; print `started <name> (due <slot UTC>)`. Under
          `--dry-run`, print `would start …` and POST nothing.
     - A failed read never leads to a POST.
     - Exit non-zero only when a read or a dispatch failed, after every target was attempted.
     - `csj.github`'s process-wide failure flag is accepted: a GitHub outage fails the remaining reads at
       once, and the next drainer tick retries.
   - **Tests** — new `tests/unit/test_catch_up_daily_jobs.py`:
     - An autouse fixture refuses real `gh`/network (mirror `test_check_scheduled_jobs.py:47-77`). A fake
       decodes each GET path and POST body.
     - **Real YAML targets, fixed `now`:**
       - slot 31 min ago, both reads empty → one POST, body exactly `{"ref": "main"}`;
       - slot 29 min ago → not due;
       - an empty first read and a populated second read → zero POSTs;
       - a run after the slot (schedule, bot dispatch, manual or cancelled) → zero POSTs;
       - a state that is not active → skipped, exit 0;
       - a target absent from the states → no POST, exit non-zero;
       - a failed or malformed (`false`) runs read → no POST for that target, exit non-zero;
       - a failed POST → not retried, later targets still read and dispatched, exit non-zero;
       - `--dry-run` → zero POSTs.
     - **Synthetic weekly `Series`:** a slot 25 h old → nothing. (Every real target fires daily, so a real
       target always has a newer slot.)
     - **Literals:**
       - `CATCH_UP_TARGETS` equals the tuple above;
       - each target file exists with a cron and a `workflow_dispatch` trigger;
       - scanning every `.github/workflows/*.yml`, `CATCH_UP_JOB` appears as a job id only in
         `process-missing-games.yml`.

3. **Workflows: the drainer runs the catch-up, and the refresh is serialized.**
   - **`.github/workflows/process-missing-games.yml`:** add a job with id `start-late-daily-jobs` and **no
     `name:` key**, so its API name equals `CATCH_UP_JOB`. It sits beside `process`, and neither job can
     stop the other. It has:
     - `runs-on: ubuntu-latest`;
     - `if: github.ref == 'refs/heads/main'`;
     - `permissions: {contents: read, actions: write}`;
     - `timeout-minutes: 10`;
     - checkout with `persist-credentials: false`;
     - Python 3.11;
     - `pip install requests pyyaml python-dotenv`;
     - `GH_TOKEN: ${{ github.token }}`;
     - `run: python -u -m scripts.catch_up_daily_jobs`.
   - **Preserve the `process` job exactly:**
     - its steps, `python scripts/process_missing_games.py --limit 40 || exit 1` and the `export PYTHONPATH`
       line;
     - env `SUPABASE_SERVICE_KEY: ${{ secrets.SUPABASE_SERVICE_KEY }}`;
     - the `if: always()` "Report results" step;
     - the workflow-level concurrency (`process-missing-games`, `cancel-in-progress: false`);
     - both triggers and the cron.
     - Add no workflow-level `permissions:`.
   - **`.github/workflows/refresh-team-scrape-activity.yml`:** add a workflow-level
     `concurrency: {group: refresh-team-scrape-activity, cancel-in-progress: false}`. Nothing else changes.
   - **YAML tests** (`yaml.BaseLoader`), asserting literals:
     - for the new job: `runs-on`, the exact permissions, the `main` guard, `GH_TOKEN`, the `run` text, no
       `name` key, and that its id equals `check_scheduled_jobs.CATCH_UP_JOB`;
     - for the `process` job: its run text contains `python scripts/process_missing_games.py --limit 40`,
       the env binding, and "Report results" `if` equal to `always()`;
     - for the refresh workflow: its concurrency group.

4. **The daily job-check email credits catch-up runs and judges the drainer by its drain job.** Edit
   `scripts/check_scheduled_jobs.py`.
   - **Module docstring** (`:25-27`): bot-dispatched runs count for the catch-up targets, as well as a
     chain's links.
   - **New `Workflow` fields**, set in `_load_workflow` (`:481`):
     - `caught_up: bool` — `path.name in CATCH_UP_TARGETS`;
     - `has_catch_up_job: bool` — the YAML's `jobs` contain `CATCH_UP_JOB` **and** at least one other job.
       Only `process-missing-games.yml` qualifies.
   - **Credit catch-up runs.** In `read_and_evaluate` (`:979`), for a `caught_up` workflow, merge
     `list_runs(wf.file, runs_query("workflow_dispatch", since, bot=True))` into `runs`, so `missed_due`
     counts a catch-up run that did its work.
   - **Judge the drainer by its drain job.** In `read_and_evaluate`, for a `has_catch_up_job` workflow
     only, and only for runs whose `conclusion` is not `success`:
     - take the run's jobs, skip the `CATCH_UP_JOB` job, and replace the run's `conclusion` with the outcome
       of the rest: `success` when all of them succeeded, otherwise the first non-success conclusion. A
       successful run needs no jobs call.
     - Every outcome read then sees the drain job's result. For a frequent workflow those reads are
       `failure_flag` (`:672`), `frequent_counts` (`:690`) and the series line (`:721`);
       `_skipped_its_work` (`:701`) is reachable only for a daily workflow.
   - **`is_counted`** (`:635`): for a `has_catch_up_job` workflow, skip the job named `CATCH_UP_JOB`.
   - **The jobs cache.** Change `run_jobs(run_id, jobs_cache)` (`:622`) to `run_jobs(run, jobs_cache)`,
     keyed by `(run["id"], run.get("run_attempt"))`, so a re-run is never judged by its earlier attempt's
     jobs. Update its two callers (`:648`, `:680`) and the test at
     `tests/unit/test_check_scheduled_jobs.py:1531`.
   - **A catch-up failure** never reads as a drainer failure. It surfaces as a missed slot on the target,
     which this check already reports.
   - **Tests** (`tests/unit/test_check_scheduled_jobs.py`, through `read_and_evaluate`):
     - Crediting:
       - a target with no scheduled run in its slot but a successful bot dispatch → no miss;
       - the same with no run → a miss;
       - a non-target's bot dispatch → ignored.
     - The drainer, as a frequent workflow, with each of these asserted separately (the failure text and
       the "fired N … (M succeeded)" count):
       - `process` succeeded, catch-up job failed → no failure line, and the run counts as succeeded;
       - `process` failed, catch-up job succeeded → a failure line, and the run is not counted;
       - a failed drain followed by a later run whose `process` succeeded → the failure is cleared.
     - **The collision guard:** a failed `compare-forecast-catchup.yml` run, whose only job is `catch-up`,
       is still reported failed.
     - **Re-runs:** across the two reads, a run whose first read shows attempt 1 failed and second read
       shows attempt 2 is judged on attempt 2's jobs.
     - `test_only_the_tgs_scrape_is_a_chain` (`:464`) still passes.

5. **The unknown-opponent cleanup runs daily.** Edit `.github/workflows/unknown-opponent-hygiene-weekly.yml`.
   - **Name and schedule:**
     - `name: Unknown Opponent Hygiene`;
     - cron `'17 18 * * *'`, with the comment "Daily at 18:17 UTC (11:17 AM Arizona). Not a catch-up target:
       a skipped day waits for the next run, which re-reads every outstanding unknown."
   - **Concurrency:** add a workflow-level `concurrency: {group: unknown-opponent-hygiene,
     cancel-in-progress: false}`.
   - **Summary wording:** the heading (`:302`) and "left for next week" (`:317`) read per run.
   - **Keep unchanged:**
     - the file name;
     - the artifact `unknown-opponent-weekly-${{ github.run_number }}`;
     - the `weekly_` prefixes (`:99, :124, :147, :219`);
     - every input;
     - `AGE_ROLLOVER_FREEZE` (`:59`) and its gates `:179`, `:188` (the inverse skip note) and `:210`;
     - `timeout-minutes: 360`;
     - every step.
   - **Team-cleanup autopilot** (owner decision):
     - Remove the workflow from `WRITER_WORKFLOWS` (`scripts/team_cleanup/apply_stage.py:207`).
     - Add it to `EXEMPT_WRITERS` (`tests/unit/test_team_cleanup_apply_stage.py:898`) with this reason:
       "creates teams for unknown opponents, writes their aliases and team_ranking_exclusions rows, and
       fills NULL game sides; it never changes an existing team's club, state or age; its daily cron fires
       inside every apply window".
       - Writes verified 2026-12-04: `auto_match_unknown_opponents.py:371,391,403`,
         `apply_unknown_opponent_matches.py:126,161,165`, `discover_teams_from_opponents.py:325,401,434,450,510,522`.
     - In `test_every_checked_writer_is_one_the_freeze_guard_finds_or_one_pinned_by_name`, the expected
       set becomes the literal `{"auto-merge-queue.yml", "unknown-opponent-hygiene-weekly.yml"}`.
     - The hard-stop test passes unchanged.
   - **Pin the literals.** In `tests/unit/test_unknown_opponent_resolvers.py`, which reads this workflow by
     file name (`:313`): the cron `17 18 * * *`, the concurrency group with `cancel-in-progress` false,
     and `name`.
   - **Docs** (re-find each line after step 0):
     - `CLAUDE.md` workflow row (`:731` at `0a9a1a5e0`) → "Daily 6:17 PM UTC";
     - `CLAUDE.md` producer row (`:954`) → "Daily";
     - the `.github/workflows/fill-team-states-weekly.yml:5-11` comment;
     - `.claude/skills/supabase-pitchrank/SKILL.md:253` → "before the next daily run";
     - in the same skill's `games` section, after the `scraped_at` paragraph (`:100`), add: "To measure
       when scores arrive, limit the cohort to rows created before the cutoff. A row first saved late
       carries its insert time in `scraped_at`, so 'scored after day 4' is mostly 'saved after day 4': in
       the 2026-11-20..26 GotSport cohort, 7,988 of the 8,171 games with `scraped_at` after day 4 were
       created after day 4.";
     - `scripts/rename_placeholder_team_names.py:17-19`, if it says weekly.
   - **Backlog:**
     - **Close** "Create teams for unmatched GotSport opponents more often than weekly"
       (`.turbo/improvements.md:3688-3694` at `0a9a1a5e0`). Its precondition is met: the 12-02 run made
       4,071 lookups with 0 failures, and the 11-10 block predated `TeamDetailsPacer` (#1425).
       - Cut it into `.turbo/improvements-archive.md` by hand, with `- **Status**: done` and
         `- **Refs**: <PR>`.
       - First check `tests/unit/test_improvements_backlog.py` for whether an archived entry needs an `ID`,
         and copy how an earlier un-ID'd entry was archived. Do not run `scripts/sweep_improvements.py`.
     - **Append** to `.turbo/improvements.md`, shaped like its neighbours, with no ID or Status:
       - **Title:** "Follow a merge before the unknown-opponent cleanup writes a link".
       - **Type** `direct`; **Category** `reliability`.
       - **Where:** `scripts/apply_unknown_opponent_matches.py`, and the alias writes in
         `auto_match_unknown_opponents.py` and `discover_teams_from_opponents.py`.
       - **Why:** the cleanup now runs daily, including while the team-cleanup autopilot applies merges
         (Wed–Sun). Between due diligence reading a match and the apply step writing it (about 1–20 minutes
         in run 46908591918), a merge can retire the target team. The link then stays on the retired id,
         and later imports through it put games there, because none of these writers reads
         `team_merge_map`. Rankings resolve merges, so the effect is small. Resolve the target through
         `team_merge_map` before writing.
       - **Noted** 2026-12-04.
     - **Append a second entry**, in the same shape:
       - **Title:** "Stop an older import moving a team's last_scraped_at backward".
       - **Type** `direct`; **Category** `reliability`.
       - **Where:** `bulk_update_last_scraped_at` (`supabase/migrations/20260422000000_add_bulk_update_last_scraped_at.sql`)
         and `_update_team_scrape_dates` (`src/etl/enhanced_pipeline.py`).
       - **Why:**
         - The RPC assigns the batch's newest `scraped_at`, which comes straight from the CSV rows. It
           never takes the `GREATEST` with the stored value, so re-importing an earlier scrape moves a
           team's `last_scraped_at` backward.
         - The team then looks stale and is re-selected sooner by every selector that gates on it. The
           top-up's own-scrape arm deliberately does not read it.
         - Use `GREATEST(t.last_scraped_at, u.last_scraped_at)`.
       - **Noted** 2026-12-04.

6. **The top-up admits a sighted team by our own scrapes.** New migration
   `supabase/migrations/20261205120000_topup_gates_sighted_teams_on_own_scrapes.sql`.
   - **Signature:** `CREATE OR REPLACE FUNCTION public.find_topup_teams(p_provider_id uuid, p_cutoff timestamptz,
     p_row_limit integer DEFAULT 1000, p_offset integer DEFAULT 0)`, with the signature, `RETURNS TABLE` and
     attributes identical (`LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''`).
   - **Body:** copy `20261201120100:60-111` and change only the gate at `:77`. It reads
     `AND tm.last_scraped_at < find_topup_teams.p_cutoff` today, and becomes:
     ```
     AND ( tm.last_scraped_at < find_topup_teams.p_cutoff
        OR ( tm.own_scraped_at < find_topup_teams.p_cutoff
         AND tm.sighted_at > tm.own_scraped_at + interval '1 day'
         AND NOT EXISTS (SELECT 1 FROM public.team_scrape_log l
                          WHERE l.team_id = tm.team_id_master
                            AND l.provider_id = find_topup_teams.p_provider_id
                            AND l.scraped_at > tm.own_scraped_at) ) )
     ```
   - **What the arm admits:** a team we last scraped ourselves before the cutoff, sighted more than a day
     after that scrape.
     - That margin is the tier `CASE`'s tier-0 condition, so the arm's rows are tier 0 by construction.
     - A NULL `own_scraped_at` or `sighted_at` makes the arm NULL, so the team falls back to the first arm
       (today's rule).
   - **The `NOT EXISTS` guard holds a team with any own attempt logged after `own_scraped_at`.**
     `own_scraped_at` is the `MAX` of our successful and partial log rows as of the last daily refresh. So
     any newer row for this provider, whatever its status, is an attempt the refresh has not absorbed, and
     the team falls back to the first arm.
     - **Why every status, not only success:**
       - a GotSport 404 logs `error` and stamps `last_scraped_at`, so filtering to success/partial would
         re-admit a dead page on every tick, sorted first in tier 0 by `last_scraped_at DESC`. Three live
         teams fit that shape on 2026-12-04;
       - a WAF error stamps nothing, and holding that team until a later success costs nothing.
     - The guard does not read `last_scraped_at`. Refresh gaps of 28–33 h were measured, and an older
       import can move `last_scraped_at` backward.
     - It probes `idx_scrape_team`.
     - **Accepted gap:** a scrape logged under a merged-away id of the team is unseen until the refresh.
       That can only happen in the day after a merge.
   - **Other rules:**
     - `p_cutoff` stays the only time input.
     - Unchanged: the tiers (`:68-73`), the floor, the age filters, both `ORDER BY`s, the canonical
       predicate, `LIMIT`/`OFFSET`.
     - Re-issue the REVOKE (`PUBLIC, anon, authenticated`) and the GRANT (`service_role`).
     - Restate the `COMMENT`, adding: "a sighted team is admitted by our own last scrape rather than the
       opponent's stamp, but never while any own attempt since the last refresh is logged".
     - No `NOTIFY pgrst`.
     - Put the explanation in a header comment.
   - **Selection log in the drainers' shared top-up** — `scripts/drain_queue.py` `_fetch_topup_teams`:
     - After building `topup`, log one line at INFO. Only the new arm can return a row whose
       `last_scraped_at` is on or after `cutoff`, so those are exactly its admits:
       `Top-up picks admitted by the own-scrape rule: N of M: <team_id_master, …>`.
     - Compare as aware UTC values: the cutoff is naive local time (`:313`), and PostgREST returns
       `last_scraped_at` with an offset.
     - Process Missing Games and Clear Queue both reach the line. Actions keeps run logs for the
       week-later measure.
     - Test in `tests/unit/test_drain_queue_topup.py`: a fake page with one row inside the cutoff and one
       outside → `caplog` holds exactly one line naming only the inside row; with none inside → `N` is 0.
   - **Docs that state the 14-day rule unconditionally:**
     - the `scripts/drain_queue.py` docstring at `:265` and `:280-282`, and its Clear Queue print at
       `:690-693`;
     - `CLAUDE.md:981-986` (re-find after step 0);
     - the `clear-queue.yml:13` input description.
     - `CLAUDE.md` § "`team_scrape_log` writers" (`:1057` at `0a9a1a5e0`): after "a WAF block or an
       unexpected failure logs `error` and **must not** advance it", add: "The exception is a GotSport 404
       (`TeamNotFoundError`), which logs `error` **and** stamps `last_scraped_at` in both drainers. A
       selector that ignores `error` rows will therefore re-pick a dead page on every run; the top-up's
       own-scrape guard counts every status for this reason."
     - Each should say: "not marked scraped in the last 14 days, except a team sighted since our own last
       scrape, which waits only until that own scrape is 14 days old".
   - **Tests:**
     - In `test_topup_filters_and_sorts_candidates_before_the_predicate_reads_them` (`:368`), update the
       pinned body.
     - Integration fixtures in `tests/integration/test_scrape_selection_sql.py`, built with
       `team(...)`:
       - Every fixture has `last_played_at` 5 days ago (as `:415-425` does) and `last_scraped_at` 2 days
         ago, so the first arm fails and the second arm decides.
       - The cutoff is the helper's `now() - interval '14 days'`, and `now()` is fixed per transaction.

       | Fixture | Setup | Expected |
       |---|---|---|
       | A | `own_scraped_at` 20 d ago, with a GotSport `success` log row (via `scrape(...)`) at exactly that time; `sighted_at` 2 d ago | returned |
       | B | as A, plus a GotSport log row 2 h ago; parametrized over `success`, `partial` and `error` | excluded (all three) |
       | C | as A, but `own_scraped_at` exactly `now() - interval '14 days'` | excluded (`<` is strict) |
       | D | as A, but `sighted_at` exactly `own_scraped_at + interval '1 day'` | excluded (`>` is strict) |
       | G | as A, plus a **different** team's GotSport `success` log row 2 h ago | returned (guard is per team) |
       | H | as A, plus a log row 2 h ago for another provider | returned (provider filter) |
       | E | `own_scraped_at` NULL | excluded (falls back to the old rule) |
       | F | `sighted_at` NULL | excluded |

     - **Mutate one predicate at a time,** and confirm the named fixture's test is among the failures:
       - `<` → `<=` on the cutoff → C;
       - `>` → `>=` on the margin → D;
       - drop the `NOT EXISTS` → B;
       - drop `l.team_id = tm.team_id_master` → G;
       - drop the provider filter → H;
       - `>` → `>=` in the guard → A.
     - Existing cases keep passing: "inside the cutoff" (`:415-433`), tier ordering, Clear Queue same-run
       (`:477-504`) and paging (`:507-514`). The new arm admits none of their fixtures.
   - **Backlog:** close "Let the drainers' top-up take a freshly sighted team without the 14-day wait"
     (`.turbo/improvements.md:3696-3702` at `0a9a1a5e0`), the same way as in step 5.

7. **Queue docs** (`CLAUDE.md`, each edit kept to the line it corrects):
   - The `process-missing-games.yml` row gains "and starts any of the five daily queue jobs GitHub's
     scheduler has not started 30 min after its slot (`catch_up_daily_jobs.py`)".
   - The `enqueue-yesterday-games.yml` row and the `enqueue_yesterday_games.py` producer row become "one team
     per unscored game from the last 3 days".

8. **Rollout** — production; every write needs the owner's OK.
   1. **Benchmark the new body before the PR.**
      - Run it read-only through `mcp__supabase__execute_sql` as a `PREPARE`d statement under
        `SET plan_cache_mode = force_generic_plan`, with `EXPLAIN (ANALYZE, BUFFERS)` twice, at `p_offset`
        0 and 20000.
      - Budget: the 8 s RPC cap. The 2026-12-01 baseline was 1.47 s at offset 20000.
      - Count rows per tier against today's function, and the teams only the new arm admits. Put the
        figures in the PR.
   2. **Open the PR**, then hold it with `python scripts/pr_wait.py --no-merge`.
   3. **Write the rollback.** Write
      `C:\PitchRank\data\backups\queue_catchup_rollout_2026-12\rollback.sql`: one `BEGIN … COMMIT` that
      re-runs the `CREATE OR REPLACE` through `COMMENT` of `20261201120100:42-122` and
      `DELETE FROM supabase_migrations.schema_migrations WHERE version = '20261205120000';`.
   4. **Apply, on the owner's OK.** Apply the migration through the `supabase-write` MCP `execute_sql`, as
      #1503 was, and record ledger version `20261205120000`.
   5. **Check the catalog.** `pg_proc` should show `prosecdef`, `proconfig` containing `search_path=""`,
      and `proacl` holding only `service_role` and the owner. The live body should contain
      `l.scraped_at > tm.own_scraped_at`.
   6. **Real calls through the drainers' path.**
      - A scratchpad script loads `C:\PitchRank\.env` and calls `supabase.rpc("find_topup_teams", {...}).execute()`
        with the service key, building `p_cutoff` the way `drain_queue._fetch_topup_teams` does (`:313`).
      - Time `p_row_limit` 1000 at offsets 0 and 20000. Each must finish well under 8 s.
      - Then check the guard on what came back: for every returned row whose `last_scraped_at` is inside
        the cutoff (a new-arm admit), there must be no `team_scrape_log` row for that team and provider
        newer than its `own_scraped_at`.
      - At least one new-arm admit must be returned.
      - **If any check fails:** run `rollback.sql`, then confirm the old body is live and the ledger
        version is gone. Stop there.
   7. **Merge on the owner's word.** The catch-up job, the selection log and the daily cleanup cron go live
      with the merge.

## Verification

- **Gate, in the worktree:**
  - `python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py`
  - `python -m pytest tests/unit/test_enqueue_yesterday_games.py tests/unit/test_catch_up_daily_jobs.py tests/unit/test_check_scheduled_jobs.py tests/unit/test_team_cleanup_apply_stage.py tests/unit/test_scrape_activity_predicate.py tests/unit/test_drain_queue_topup.py tests/unit/test_unknown_opponent_resolvers.py tests/unit/test_age_rollover_freeze_coverage.py tests/unit/test_improvements_backlog.py tests/unit/test_compare_forecast_catchup.py`
  - CI runs the full suite and `tests/integration/test_scrape_selection_sql.py`. Locally, that integration
    test can run against a scratch PG17 cluster (`supabase-pitchrank` skill).
- **Entry points (import smoke).** Each must print usage and exit 0:
  - `python scripts/check_scheduled_jobs.py --help` — the form `scheduled-jobs-check.yml:52` uses, which a
    reverse import would break;
  - `python -m scripts.catch_up_daily_jobs --help`.
- **Yesterday-game dry run** (read-only):
  - Run `python -m dotenv -f C:/PitchRank/.env run -- python scripts/enqueue_yesterday_games.py --dry-run`.
    Expect "N unscored games from <today-3> to <today-1>".
  - Check N against an independent `mcp__supabase__execute_sql` count: `games` joined to `providers`
    (`code = 'gotsport'`), with `game_date` between the same two dates and `home_score IS NULL`.
- **Catch-up dry run** (GitHub reads only):
  - Run `python -m scripts.catch_up_daily_jobs --dry-run`; it uses the logged-in `gh`.
  - Expect one line per target, each `not due`, `switched off`, `already ran` or `would start`.
  - `gh run list --workflow <target> -L 3` should show no new run.
- **After merge, the catch-up.** For each of the five targets and each UTC day:
  - compare the cron slot with the `created_at` of the first `main` run after it, of any event. On days the
    drainer trigger runs, expect it within about 1 h;
  - on a day with a bot dispatch, open that run and confirm its productive job succeeded;
  - a day GitHub was on time has no dispatch to check;
  - the next job-check email should report no missed slot for a day GitHub skipped.
- **After merge, the cleanup:**
  - It runs on a Wednesday inside the apply window, and the autopilot's next apply is not refused for it.
  - **Export failures:** in each run's "Export unknown opponents" step log (`gh run view <id> --log`), the
    line `GotSport lookups failed (ids left unread):` must be present and read 0. The export pipes through
    `tee` without `pipefail`, so a missing line means the export died.
  - **Created teams reconcile.** On a run whose discovery report has `created` rows, the report's created
    ids must match `teams` rows and `new_team` rows in `scrape_requests` for the eligible GotSport teams.
    Record a run with no eligible candidates separately.
- **After merge, the top-up guard:**
  - Repeat step 8.6's guard check 24–48 h after the migration: no returned new-arm admit may have an own
    log row newer than its `own_scraped_at`.
  - Confirm that drainer run logs show the "admitted by the own-scrape rule" line, with N > 0 on some runs.
- **One-week measurements:**
  - **Method:** new games are credited to a scrape through `games.source_url`, as in
    `C:\PitchRank\data\backups\scrape_queue_review_2026-11-30\REPORT.md`.
  - Design the exact counting rules against the real post-change data when this runs.
  - **#4, about 2026-12-12:**
    - Parse the week's Process Missing Games and Clear Queue run logs for "admitted by the own-scrape rule"
      ids.
    - Match each id to its `team_scrape_log` row in that run, and credit its new games.
    - Compare games per scrape against 1.30 (sighted tier, 2026-12-01) and 0.46 (tier 1). Under ~0.46 means
      the old 14-day wait was worth keeping.
  - **#2:** new teams created per day, and the `new_team` hit rate against 87% / 2.82.
  - **#1/#3, score recovery, on or after 2026-12-17,** once the 12-12 games reach day 4 plus the one-day
    naive-time margin:
    - Compare GotSport game-date cohorts 2026-11-20..26 and 2026-12-06..12.
    - Restrict each to games created by day 4: `created_at <= game_date + 4 days`.
    - A game counts as unscored at day 4 when `home_score IS NULL OR scraped_at > game_date + 4 days`, with
      the one-day margin (`supabase-pitchrank` skill).
    - Report numerators and denominators.
    - Without the `created_at` restriction the measure is about 98% "when the game was first saved",
      which #2 and #4 also move: of the November cohort's 18,913 games, 8,171 scored games have `scraped_at`
      after day 4, and 7,988 of those were created after day 4 (measured 2026-12-04).

## As built (2026-12-04)

Steps 1-7 built as written, in `feat/queue-catchup`; step 8 (benchmark, migration apply, merge) follows the PR.

- **Verified:** the plan's test list passes (796), and every unit test that reads workflow files (2,230).
  `tests/integration/test_scrape_selection_sql.py` passes on a scratch PostgreSQL 17 (63). Each planned
  mutation was killed by its named test: three in step 1, five in step 4, six in step 6.
- **Dry runs against production (read-only):** the yesterday-game job read 89 unscored games for 12-02..12-04,
  matching an independent SQL count. The catch-up read all five targets as "already ran" and started nothing.
- **Deviations:**
  - The selection log compares the naive cutoff as UTC, as the database reads it, not as local time. On
    Actions the two are the same; on a machine in Arizona the local reading would misname picks.
  - `run_jobs` is keyed by `(id, run_attempt)`. Existing checker tests seeded the cache by bare id, so a
    `cached()` helper re-keys them rather than rewriting each.
  - One more test: a later drainer run whose drain was skipped does not clear a failed drain. Without it
    no test failed when `is_counted` stopped skipping the catch-up job.
  - Comment-only rewording in `unknown-opponent-hygiene-weekly.yml` (the timeout note said "a week") and
    `fill-team-states-weekly.yml` (it reasoned from a Tuesday-only cleanup).
  - Step 5's skill paragraph says a late row "carries its insert time in `scraped_at`". The importer
    passes through the scrape's own `scraped_at`, so the shipped paragraph says a late-saved row was
    usually scraped late too.
  - Review round 1 (2026-12-04) also changed:
    - `run_jobs` fetches `runs/{id}/attempts/{n}/jobs` when the run names its attempt.
    - A drainer run with no non-catch-up jobs keeps its own conclusion.
    - The selection log reads a stamp with no offset as UTC. Before, the comparison raised and took the
      top-up down with it.
    - The cleanup scripts' "next week" wording now reads "the next run".
    - `github-actions-debug` notes that catch-up runs are bot dispatches.
  - **The top-up guard changed (owner, 2026-12-04).** Production EXPLAIN ANALYZE of step 6's
    `NOT EXISTS` probe took 7.6 s cold (reviewer) and 1.3 s warm, against the 8 s statement timeout:
    one index probe plus heap reads per candidate, about 15,700 candidates. The guard now holds a team
    with any own `team_scrape_log` row for the provider dated at or after `p_cutoff`. It reads those
    rows once through `idx_scrape_date`. A team whose only own attempt after its last success is
    older than the cutoff now gets in, which is what the old 14-day rule did. The guard bounds only
    the sighting arm: a team with a stale `last_scraped_at` is still admitted by the first arm
    whatever its recent attempts.
    - First form: a hashed `NOT (team_id_master IN (...))`. On a count query with literal values it
      measured 175 ms warm and admitted 23,656 teams against 23,655.
    - Review round 2 showed the function never gets that plan. It is planned generically, with
      `p_cutoff` unknown, so the window is sized as a third of the log: 535,890 rows estimated against
      74,541 real. That estimate used about 85% of `work_mem` x `hash_mem_multiplier`; once log growth
      passes the limit, the plan becomes a re-scan per candidate.
    - Shipped form: a `LEFT JOIN` to `SELECT DISTINCT team_id` over the window, with
      `recent.team_id IS NULL` in the arm. Measured as a `PREPARE`d count under
      `force_generic_plan` on production, 2026-12-04: 1.1 s warm, of which the log read was 1,677
      buffers; most of the time is the `teams` scan the old function also does. With
      `work_mem = 1MB` the plan stayed a hash join, spilling 3.3 MB, at 398 ms.
    - The whole function body, `PREPARE`d under `force_generic_plan` at offset 0, warm:
      - the old body took 317 ms and read 105,163 buffers. It reaches `teams` through
        `teams_provider_scrape_priority_idx` with `last_scraped_at < $2` as an index condition;
      - the new body took 604 ms and read 202,767 buffers. Its `OR` arm rules that index condition
        out, so it reads every GotSport team through `idx_teams_provider_lookup`.
    - In the round 2 smoke test one run took 6.8 s with 119 disk reads, which points to server load
      rather than a cold cache. The owner accepted the doubled cost on 2026-12-04, and the 8.1 and 8.6
      timings decide it at rollout.
    - New integration cases: an attempt exactly at the cutoff holds the team; an error 15 days ago
      does not.
  - **Step 8's checks, as built.** These replace the step 8 text that names the first guard:
    - 8.1: benchmark the shipped body exactly as written (offsets 0 and 20000).
    - 8.5: the live body should contain `recent.team_id IS NULL` and `SELECT DISTINCT l.team_id`, not
      `l.scraped_at > tm.own_scraped_at`.
    - 8.6, and the 24–48 h follow-up: a returned row whose `last_scraped_at` is on or after the
      cutoff (an own-scrape admit) must have no `team_scrape_log` row for that team and provider
      dated on or after the cutoff the call used. An older error row is allowed.
    - At least one admit is still required.

## Context Files

- `scripts/enqueue_yesterday_games.py` — the whole job.
- `tests/unit/test_enqueue_yesterday_games.py` — the strict double, the day-boundary test, the pins.
- `scripts/check_scheduled_jobs.py` — the helpers, `read_and_evaluate`, `is_counted`, `run_jobs`, and the
  outcome reads.
- `scripts/catch_up_compare_forecasts.py` and `.github/workflows/compare-forecast-catchup.yml` — the dispatch
  pattern, and the existing `catch-up` job id.
- `.github/workflows/process-missing-games.yml`, `.github/workflows/unknown-opponent-hygiene-weekly.yml`,
  `.github/workflows/refresh-team-scrape-activity.yml`.
- `scripts/team_cleanup/apply_stage.py` and `tests/unit/test_team_cleanup_apply_stage.py`.
- `supabase/migrations/20261201120100_scrape_selectors_read_own_scrapes_and_sightings.sql` and
  `supabase/migrations/20261201120000_add_own_scrape_and_sighting_columns.sql`.
- `scripts/drain_queue.py` (`_fetch_topup_teams`, the 404 path at `:503-519`) and
  `scripts/process_missing_games.py` (`process_topup_teams`, `:647-692`).
- `tests/unit/test_scrape_activity_predicate.py`, `tests/integration/test_scrape_selection_sql.py`,
  `tests/unit/test_drain_queue_topup.py`.
- `.turbo/plans/smarter-scrape-selection.md` — the benchmark, timed-call and rollback method (`:667-730`).
