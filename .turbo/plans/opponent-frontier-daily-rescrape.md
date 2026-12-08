---
status: done
---

# Plan: Re-scrape recent opponents every day, under a 1,000-a-day cap

## Context

`scripts/enqueue_opponent_frontier.py` (#1489) queues GotSport teams that just appeared as someone's
opponent. Its main list is teams we have never scraped ourselves this season; its fallback list
(`opponent_frontier_rescrape`) is teams last own-scraped 14+ days ago and sighted since. The fallback runs
only when the main list is **empty**, and the main list is almost never empty: 99.9% of the ~15K weekly
opponents are already scraped, but 1-40 new ones appear most days. So the fallback ran on 2 of the 12
days from 11-25 to 12-07 (11-30, 12-04). The 11-30 queue review saw the same thing ("count small, not 0")
and nothing changed.

The fallback is the best-yielding scrape we can still buy at volume. New own-page games per completed
GotSport scrape, 11-25 to 12-07 (measured 12-07 from `scrape_requests` + `games.source_url`):

| request_type | scrapes | hit | new games / scrape |
|---|---|---|---|
| opponent_frontier | 274 | 88% | 2.83 |
| opponent_frontier_rescrape | 2,040 | 78% | 1.89 |
| discovery | 12,909 | 24% | 0.58 |
| active_team | 9,057 | 27% | 0.57 |

On 12-04 the fallback queued 1,000 and left `over_limit` 7,390 eligible teams behind.

**Owner decisions (2026-12-07):** run the re-scrape list every day after the main list; keep the 14-day
wait, priority 2, the separate request_type, and no change to any other producer. The 1,000 is a cap
**per day**, not per run: the job now runs 2-4 times a day (catch-up dispatch, GitHub's late cron,
manual), and each run must count the re-scrape rows already created today. The daily cap is its own
constant, not `--limit`: a manual dispatch with a larger `--limit` must not lift it.

**One-time catch-up done 2026-12-07 Arizona time / 2026-12-08 UTC (owner's request, before this
change):** a temporary copy of the script with the `if primary:` gate switched off queued 7,734 teams
(7,442 new `opponent_frontier_rescrape` rows at p2; the rest reused rows other jobs already held, which keep
their own request_type). All 7,442 have `requested_at` on **2026-12-08 UTC** (checked live: 0 on 12-07).
So 12-08 UTC's 1,000-row allowance is already used: every run that UTC day, including the scheduled
08:43 UTC run, queues 0 re-scrapes. The first full day the change can add re-scrapes is **2026-12-09 UTC**.
Read every "today" in this plan as the UTC date, not Arizona time.

## Blast radius (measured 2026-12-07)

- **Extra queue rows:** at most 1,000 `opponent_frontier_rescrape` rows per UTC day at p2. Never-scraped
  targets (1-40 most days; 535 on Sunday 12-07) use up a run's room, not the daily allowance: with 40 of
  them on each of two runs, the first run can add 960 re-scrapes and the second the remaining 40. Today: ~2,000 in 12 days. After: up to ~12,000 in 12 days.
- **Pool:** ~8,400 eligible on 12-04 (1,000 queued + 7,390 over limit), plus 5,312 too recent that age
  in over the next two weeks. At 1,000/day the 35+-day backlog drains in about a week; after that the
  list is mostly teams last scraped 14-34 days ago, whose yield is **unmeasured** (every re-scrape so far
  was 35+ days). Expect the 1.89 to fall; the follow-up measurement below checks it.
- **Expected gain:** ~1,890 gross own-page games/day while the backlog lasts (1,000 x 1.89), and only if
  those 1,000 scrapes complete; less afterwards. The net gain (after the work these rows displace) is
  unmeasured.
- **Scrape volume / ZenRows:** up to +1,000 GotSport scrapes a day, each one ZenRows request at least.
  Completed scrapes ran 600-10,000 a day over the last two weeks (median ~2,000), so this is up to
  ~50% more scraping on a typical day.
- **Drainer capacity:** `process-missing-games.yml` takes 40 a run. Counting its external half-hourly
  dispatch alone gives ~1,920/day; that is a dispatch-based estimate, not measured throughput (the file
  also carries a 15-minute cron, `:8`, that fires less reliably). Shared by all p1/p2 work. 1,000 more p2
  rows a day will not clear on the drainer alone; on days without a Help Clear Queue run, p2 work from
  `active_team`, `yesterday_game` and `viewed_team` waits longer. A drainer run that finds the queue empty
  scrapes top-up teams instead (`scripts/process_missing_games.py:609-612`), so a non-empty queue also
  displaces those top-up scrapes. The owner has been running Clear Queue most days.
- **Gross vs incremental:** the 1.89 is new own-page games inserted per completed scrape, not
  `games_found` (which counts games already stored too). Each scrape costs at least one ZenRows request.
- **Other producers:** none change. Re-scrape candidates already holding an active row (any producer)
  are skipped by this job, so they neither take a slot nor get a second row.
- **Rankings:** none directly; more games reach the next ranking run.

## Pattern Survey

### Analogous Features
- `scripts/enqueue_opponent_frontier.py:366-477` `select_targets`: early returns for no games
  (`:376-378`), no sightings (`:399-400`), no candidates (`:412-413`); empty-log guard (`:418-420`);
  `usable` filter (`:424-437`); primary list (`:439-447`, ordered by first sighting); rescrape list only
  when primary is empty (`:452-470`, sets `list_name = "rescrape"`, `rescrape_too_recent`,
  `rescrape_no_new_sighting`, `order_key = newest` so oldest-scraped first); one shared sort + cap
  (`:472-475`). `scraped_this_season` is added only on the primary branch (`:450`).
- `_pick` (`:351-363`) shared by both lists; `Selection.list_name` default `"primary"` (`:126`);
  `summary_line` (`:524-535`) prints "ran the {list_name} list" and an exact-sum Candidates line over
  `CANDIDATE_SKIPS` (`:110-119`).
- `scripts/drain_queue.py:707-724` + `_fetch_topup_teams` (`:257-356`): the repo's top-up pattern,
  `shortfall = limit - len(first list)`, fill from a second source.

### Reusable Utilities
- `scripts/enqueue_helpers.py`: `_keyset` (`:41`), `_chunks` (`:62`), `expand_to_aliases` (`:87`), already imported.
- `scripts/enqueue_yesterday_games.py:115-135` `load_active_requests`: pending/processing rows keyed by surviving team id; used in Step 2 to skip already-queued re-scrape candidates.

### Convention Anchors
- Workflow `.github/workflows/enqueue-opponent-frontier.yml`: cron `43 8 * * *`, no `--limit`; input text at `:37`.
- Catch-up: `scripts/check_scheduled_jobs.py:82-88` `CATCH_UP_TARGETS`, `scripts/catch_up_daily_jobs.py:78-123`.
- RPC `enqueue_scrape_request`, newest definition `supabase/migrations/20261020020000_atomic_matchbalance_refresh.sql:21-138`:
  reuses an active compatible row (counted as `enqueued` by `enqueue_team` `:480-517`), 23505 = `already_queued`.
- Public-log rule: Actions logs carry counts only, never GotSport ids.
- Tests: `tests/unit/test_enqueue_opponent_frontier.py`, through `select()` (`:394`) and its supabase fake.

### Proposed Alignment
Build primary first, then fill the remaining slots from the rescrape list, each list sorted by its own key
(never one shared sort: first-sighting times and last-scrape times are different clocks). Every usable
already-scraped candidate lands in exactly one of target / `rescrape_too_recent` /
`rescrape_no_new_sighting` / `already_in_queue` / `placeholder_name` / `rescrape_daily_cap` / `over_limit`.

## Implementation Steps

0. **Setup.** Work in worktree `C:\pitchrank-frontier-rescrape`, branch `feat/opponent-frontier-daily-rescrape`
   off `origin/main` d2062f338. `C:\PitchRank` is on an unrelated branch with staged work: do not edit
   there. Before editing, `git -C C:/pitchrank-frontier-rescrape status --short` must show only this plan
   file; if `origin/main` has moved, `git merge origin/main` (no rebase).

1. **Count today's re-scrape rows.** New helper in `scripts/enqueue_opponent_frontier.py`,
   `rescrape_rows_today(supabase, provider_id, day_start)`: count `scrape_requests` rows with
   `request_type = RESCRAPE_REQUEST_TYPE`, the GotSport `provider_id`, `requested_at >= day_start`
   (UTC midnight of `now`), any status, using a PostgREST exact-count head request. Read-only, so it runs
   in a dry run too. A read failure raises (a guessed 0 would let a later run queue another 1,000).
   - Why rows: `requested_at` defaults to `NOW()` on insert (`20251113150557_add_scrape_requests.sql:13`)
     and the RPC's reuse path only lowers `priority`, keeping `requested_at` and `request_type`. So the
     count is exactly the rows this job created today. A reused row (team queued by another job) adds no
     scrape and does not count.
   - New constant `DAILY_RESCRAPE_CAP = 1000` (grep first: no such name exists in the script today).

2. **Restructure the list building in `select_targets`** (`:439-475`). The count read and the active-row
   read both happen **inside** `select_targets`, after every existing early return and guard
   (`no_games_read` `:376-378`, no sightings `:399-400`, no candidates `:412-413`, the empty-log guard
   `:418-420`) and after `usable` is built, and only when at least one rescrape candidate passed the
   14-day and new-sighting rules (so a run with none makes neither read). `select_targets` already
   receives the client.
   - Build the primary list exactly as today, sorted by its own `order_key`, capped at `limit`
     (overflow -> `over_limit`).
   - Build the rescrape candidate list from the usable teams in `newest_scrape`, with today's rules
     (`rescrape_too_recent`, `rescrape_no_new_sighting`), sorted by its own `order_key` (oldest own scrape
     first, then `team_id_master`). Never one shared sort with primary: the keys are different clocks.
   - Skip rescrape candidates that already hold an active (`pending`/`processing`) queue row from any
     producer, counted in a new skip bucket `already_in_queue`. Read them with `load_active_requests`
     (`scripts/enqueue_yesterday_games.py:115-135`, keyed by surviving team id through
     `expand_to_aliases`), imported packaged: `from scripts.enqueue_yesterday_games import load_active_requests`.
     Without this, a later run the same day re-picks the still-pending oldest teams, the RPC reuses their
     rows, and the day's remaining slots go unused.
   - Then `_pick` each remaining candidate with `RESCRAPE_REQUEST_TYPE` (placeholder names ->
     `placeholder_name`, as today).
   - Slots: `room = max(0, limit - len(primary))` (this run), `allowance = max(0, DAILY_RESCRAPE_CAP - rows_today)`
     (this day), `take = min(room, allowance)`. Take the first `take` picks. Of the rest, those inside
     `room` but beyond `allowance` count as `rescrape_daily_cap`; those beyond `room` count as `over_limit`.
   - Targets = primary, then rescrape (that order is also the write order).
   - Remove the `scraped_this_season` increment at `:450` and remove the key from `CANDIDATE_SKIPS`:
     every usable already-scraped team now lands in exactly one of target / `rescrape_too_recent` /
     `rescrape_no_new_sighting` / `already_in_queue` / `placeholder_name` / `rescrape_daily_cap` /
     `over_limit`. Add `already_in_queue` and `rescrape_daily_cap` to `CANDIDATE_SKIPS`. The Candidates
     line must still sum exactly.
   - Record `rows_today` and the per-list target counts on `Selection`. `rows_today` defaults to `None`,
     meaning "not read" (no re-scrape candidate reached the slot math); it is never defaulted to 0.

3. **Summary line** (`summary_line`, `:524-535`). Replace the "ran the {list_name} list" opening with
   per-list selection counts: "Opponent frontier selected N targets: P never scraped + R re-scrape
   (T re-scrape rows already today, daily cap 1000)." When `rows_today` is `None`, the parenthesis reads
   "(daily re-scrape count not checked)" instead. Then the existing Game rows / Teams / Candidates
   / Writer sections, unchanged in form; the Writer section stays the only report of what was actually
   enqueued. Counts only, no ids. Remove `Selection.list_name` if nothing else reads it (grep first).

4. **Docs and help text.** Reword:
   - script docstring `:8-11` and `--rescrape-after-days` help `:562-563`;
   - add help text to `--limit` (`:551`): "Most targets one run queues. Re-scrapes are also capped at
     1,000 rows per UTC day, whatever this is.";
   - workflow inputs: `limit` description (`.github/workflows/enqueue-opponent-frontier.yml:27`) to the
     same meaning, and `rescrape_after_days` (`:37`);
   - `CLAUDE.md:718` (workflow table), `:951` (producer table), `:1025-1027` (supply-limited note: the
     job now fills its re-scrape allowance most days).
   Do not edit the shipped plan `.turbo/plans/opponent-frontier-daily-enqueue.md`; this plan supersedes it.

5. **Tests** in `tests/unit/test_enqueue_opponent_frontier.py`:
   - **Fake first.** `_Table.select(self, columns)` (`:127`) takes one positional argument and `_Result`
     (`:106-108`) has no `.count`. Make `select` accept `count` and `head` and record them; have
     `execute()` (where the call log is already appended) return an exact `.count` computed from the
     filtered fixture rows, independent of any row-return limit, and return an **empty body** for a
     `head=True` read (as PostgREST does), so a helper that used `len(response.data)` would read 0. Add a `request_type` parameter to the
     `request()` fixture (`:332-353`, which always writes `"active_team"`). Give the `select()` helper
     (`:394`) nothing new: it drives `select_targets`, which now reads the count itself through the fake.
     The fake must refuse a count read missing the `request_type`, `provider_id` or `requested_at`
     filter.
   - Update the tests that pin the old rule, with literal expected values: `:617-635`, `:714-748`,
     `:1053-1064`; the `list_name` assertions at `:638-649`, `:1019-1036`, `:1099-1152`; the summary text
     at `:1522-1567` and `:1676-1709`.
   - Two paging tests change meaning because their scraped team becomes a re-scrape target:
     `test_the_scrape_log_read_reads_past_its_first_page` (`:1209`, expects `[CONTROL]`; `x-scraped`'s
     11-01 success makes it eligible) and `test_each_100_id_batch_pages_from_its_own_start` (`:1266`,
     expects 98 and excludes `t-100`). Update each to expect the team **with `request_type`
     `opponent_frontier_rescrape`**, not just its id: if pagination missed the decisive log row, the team
     would be selected as never scraped instead, and an id-only assertion would still pass.
   - The two negative assertions `"ran the primary list" not in caplog.text` at `:1316` and `:1354` would
     pass whatever the code does once the phrase is gone: change both to `"Opponent frontier selected"`.
   - New selector tests (one fixture row per rule, literal expectations):
     - limit 4, 2 primary, 5 eligible re-scrape teams, no rows today: targets = the 2 primary then the 2
       oldest-scraped re-scrape teams; `over_limit` 3;
     - same with 999 re-scrape rows already today: 1 re-scrape target, `rescrape_daily_cap` 1, `over_limit` 3;
     - 1,000 rows already today: 0 re-scrape targets, primary still queued in full;
     - `--limit` larger than the cap with 1,000 rows today: still 0 re-scrape targets;
     - primary alone exceeds limit: no re-scrape targets, primary overflow in `over_limit`;
     - an eligible re-scrape team holding a pending row (any request_type, including one stored under a
       merged id) is `already_in_queue` and does not take a slot from the next eligible team;
     - a no-games run and an empty-scrape-log run make no count read and no active-row read;
     - for every successful selection above, the Candidates line sums exactly and
       `"scraped_this_season" not in selection.stats`;
     - a primary-only run (no re-scrape candidate passes the rules) with 1,000 re-scrape rows already today:
       no count read, no active-row read, and the summary says "daily re-scrape count not checked".
   - New `run_main` test (live, mixed): 2 primary, 3 eligible re-scrape teams, 999 re-scrape rows already
     today (one of them `completed`): the executed count query filters `requested_at >= 2026-11-24T00:00:00+00:00`
     (UTC midnight of `NOW`) with `count="exact"` and `head=True`, the fake's `max_rows` is set below 999
     (e.g. 100) so only an exact count gives the right answer, and the executed RPC calls are the 2 primary with
     `p_request_type="opponent_frontier"` followed by exactly 1 with `p_request_type="opponent_frontier_rescrape"`.
   - New `run_main` test (live): the count read raises while both primary and re-scrape candidates exist;
     the error propagates and `rpc_calls` is empty (primary targets are not written either).
   - The guard exits (`no_games_read`, empty scrape log) keep their existing no-summary assertions and add
     that neither the count nor the active-row query was executed.
   - Mutation check: revert each part on its own and confirm a **new** test, by name, fails: subtracting
     `rows_today`; using `DAILY_RESCRAPE_CAP` instead of `limit`; primary-first order; the active-row skip;
     removal of the `:450` increment; the `requested_at` filter; the request_type passed for re-scrapes.

## Verification

- `python -m pytest tests/unit/test_enqueue_opponent_frontier.py` green;
  `python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py` clean.
- The no-write guarantee is proven by the fake-client tests (dry run executes no RPC). The production
  command below is a **selection smoke test** only, against the real database:
  `python scripts/enqueue_opponent_frontier.py --dry-run` from the worktree. Expect P never scraped + R
  re-scrape with R = min(eligible re-scrape teams not already queued, 1,000 - P, 1,000 - rows already
  today), floored at 0, and a Candidates line that sums. Use the UTC date. On 2026-12-08 UTC expect R = 0
  with every otherwise-eligible team in `rescrape_daily_cap` or `over_limit` (allowance used by the
  catch-up). From 2026-12-09 UTC, R can be anything up to the formula's value even while catch-up rows are
  pending: those teams are `already_in_queue`, but newly eligible teams are not.
- After merge, on the first full UTC day: the summary shows both lists, and a count of
  `opponent_frontier_rescrape` rows by `requested_at` day shows at most 1,000 for that day across all of
  that day's runs. Judge each run by that UTC day's measured row count before it and its own room: e.g.
  allowance used up, 40 primary, limit 1,000 and 1,500 otherwise-eligible re-scrape teams gives R = 0,
  `rescrape_daily_cap` 960, `over_limit` 540.
- Follow-up measurement about a week after merge: new own-page games per completed scrape by
  request_type (the method of the 12-07 measurement), split by days since the team's previous own scrape
  (14-20, 21-34, 35+), against 1.89 and the discovery/active baselines. Its exact counting rules get
  designed against the real post-change data when it runs.

## Context Files

- `scripts/enqueue_opponent_frontier.py` — the whole change.
- `tests/unit/test_enqueue_opponent_frontier.py` — its fake and the tests that pin the old rule.
- `scripts/drain_queue.py:707-724` — the top-up shape to mirror.
- `supabase/migrations/20261020020000_atomic_matchbalance_refresh.sql:21-138` — what a repeat enqueue does.
- `.github/workflows/enqueue-opponent-frontier.yml` — input text to reword.

## As built

- Built as planned; `Selection.list_name` removed. The active-row skip reuses `load_active_requests` from
  `scripts/enqueue_yesterday_games.py`.
- Mutation check: each of the seven listed reverts, plus counting from `now` instead of UTC midnight, fails at
  least one new test by name.
- Production dry run 2026-12-08 01:04 UTC: 0 targets, 7,442 re-scrape rows already today (the catch-up),
  `already_in_queue` 7,442, `rescrape_too_recent` 7,249, `rescrape_daily_cap` 229, Candidates line sums to 14,922.
