---
name: supabase-pitchrank
description: Safe Supabase patterns for PitchRank - table schemas, query limits, timeouts, grants, and what NOT to do. Use when writing or reviewing a Supabase query, RPC, migration or a test double for supabase-py, tracing where a team_alias_map row came from, reading quarantine_games or build_logs import counts, bulk-updating games (including is_excluded), diagnosing a statement timeout, answering a Supabase security-advisor email such as "table publicly accessible", connecting a dedicated Postgres login role through the pooler or guarding a table an automated session writes, or uploading to or downloading from Supabase Storage (storage3) in Python, including threaded transfers and deciding which storage errors to retry.
---

# Supabase Safety Skill for PitchRank

You are working with PitchRank's Supabase PostgreSQL database. This skill teaches safe patterns.

## Connection

```python
from supabase import create_client
import os

supabase = create_client(
    os.getenv('SUPABASE_URL'),
    os.getenv('SUPABASE_SERVICE_ROLE_KEY')
)
```

The service-role key bypasses RLS entirely. It is correct for server-side scripts that must
write, but prefer `SUPABASE_KEY` (anon) for read-only lookups, and never let it reach a
browser or a log line. The browser roles (`anon`, and `authenticated` for a signed-in user's
client) read `teams` and `games` through column grants that leave out the provider-id columns
(`teams.provider_team_id`; `games.home_provider_id`, `away_provider_id`, `source_url`, `game_uid`),
so a read that names one, or selects `*`, needs the service key. A column added to either table
stays unreadable to them until a migration grants it. `team_social_profiles` fails quietly
instead: RLS shows them approved handles only, so a count of `needs_review`
or `rejected` rows reads 0 with no error. `team_instagram_review_queue` refuses them outright.
Read both with the service key. Keys live in root `.env` (or its `.env.local`
override), both gitignored.

Connect a dedicated Postgres login role (one with `LOGIN` and a password, such as `reddit_pulse`)
through the transaction pooler as user `<role>.<project-ref>` at
`aws-1-us-west-1.pooler.supabase.com:6543`; the `aws-0-*` pooler hosts answer "tenant or user not
found" for this project.

## Core Tables

### `teams`
```sql
id                UUID PRIMARY KEY  -- Row id; NOT what games join on
team_id_master    UUID NOT NULL UNIQUE  -- Canonical id; games.home/away_team_master_id join THIS
team_name         TEXT              -- Display name
club_name         TEXT              -- Parent club
age_group         TEXT              -- stored lowercase u-form: "u12". Normalize before comparing
gender            TEXT              -- "Male" or "Female"
state_code        CHAR(2)           -- a 1-char value reads back 'G '; strip in Python (SQL = ignores the pad)
provider_id       UUID              -- FK to providers(id); there is no provider_code column
league            TEXT              -- guessed by a manual backfill; NOT current membership
is_deprecated     BOOLEAN           -- TRUE if merged into another team
last_scraped_at   TIMESTAMPTZ       -- set by the team's own scrapes AND on both teams of every imported game
created_at        TIMESTAMPTZ       -- Table-rebuild artifact, NOT when the team appeared
```

`created_at` is unusable as an age signal: the minimum across the whole table is
2025-11-03, because the rows were rebuilt then. Every team looks equally new.
`team_scrape_log` begins the same day and carries the same limitation. Derive age from
game dates instead — a team's first and last `games.game_date` are real.

`league` is written only by `scripts/backfill_team_leagues.py`, which no workflow runs. It
guesses from `team_name` patterns and `team_alias_map.division`, never clears a label, and
leaves teams created since its last run NULL. A label survives a club's promotion or a
retired league, such as NPL and NL after both merged into the National 1 League. Confirm
any "club X plays in league Y this season" claim against that league's own member list.

`last_scraped_at` has two writers, so a recent value does not show the team's own page was read: the
team's own scrape stamps `now()` after a success, partial or not-found attempt, and
`EnhancedETLPipeline._update_team_scrape_dates` stamps each imported game's `scraped_at` onto both of
its teams, from any provider, through the unconditional `bulk_update_last_scraped_at` RPC. A team's
own scrapes are `team_scrape_log` rows (`team_id` holds the `team_id_master`; `provider_id`; `status`
`success`/`partial`/`error`). Even a success or partial row is an attempt, not proof of coverage: it
records no provider team id, so it cannot say which registration was read; `process_missing_games.py`
reads only `scrape_start_date(request date)` to the request date + 90 days; and the status comes from
what the scrape returned and is not revised if the import then fails. A GotSport scrape's start date
comes from `scrape_start_date` in `src/scrapers/gotsport.py` unless `scrape_games.py --since-date`
overrides it.

### `games`
```sql
id                UUID PRIMARY KEY
game_uid          TEXT UNIQUE       -- Deterministic dedup key (IMMUTABLE)
home_team_master_id UUID
away_team_master_id UUID
home_score        INT
away_score        INT
game_date         DATE
provider_id       UUID              -- FK to providers(id), not a code string
event_name        TEXT              -- NULL on SincSports rows, and on GotSport rows from 2026-08-01
competition       TEXT              -- GotSport: competition name, else division, else event; often a generic label ("League", "State Cup")
-- Never UPDATE game data; team links and corrections only (see below)
```

`created_at` is a table-rebuild artifact for older games, as on `teams`: its minimum is 2025-11-06
(read 2026-11-04) while `game_date` reaches back to 2020-08-29, so older games carry the rebuild's
stamp, not when they were first saved. Treat `created_at` as a save time, and compare two games by it, only when both
values are later than 2025-11-06.

`result` (`W`/`L`/`D`/`U`) is from the **scraping team's** side, not the home side: a `W` row can be
a home loss. When filling scores onto an unscored fixture (the `batch_backfill_null_scores` RPC)
whose home and away are the other way round from the incoming result, swap the scores and keep
`result` unchanged.

`scraped_at` is the scrape time of the row's data: an insert carries it, and when
`batch_backfill_null_scores` scores a fixture it writes the incoming scrape's `scraped_at`
(`now()` only when that is missing). A score correction (`apply_score_correction` →
`apply_game_correction`) changes the scores and leaves `scraped_at` alone. Take the time a score
last changed as the later of `scraped_at` and the newest `game_corrections.approved_at` with
`status = 'approved'` and `correction_type = 'score'`, matched on `original_game_uid = game_uid`.
Scrapers write a naive local `datetime.now()` that the database reads as UTC, so allow a day's
margin when comparing `scraped_at` with a UTC time.

To measure when scores arrive, limit the cohort to rows created before the cutoff (day 4 after
`game_date`, say). A row first saved late was usually scraped late too, so both its `scraped_at` and
its `created_at` fall after the cutoff, and "scored after day 4" is then mostly "saved after day 4":
in the 2026-11-20..26 GotSport cohort,
7,988 of the 8,171 scored games with `scraped_at` after day 4 were created after day 4 (measured
2026-12-04).

`source_url` on a GotSport row saved by a team scrape is the game-history page of the team whose scrape
saved it (`rankings.gotsport.com/teams/<GotSport id>/game-history`); event scrapes write the event's
schedule page. Credit a newly saved game to a team scrape by that id and the game's `scraped_at`, and
match a `team_scrape_log` row within the same run rather than exactly: the log row is stamped when the
run's log is written. `team_scrape_log.games_found` counts every game the scrape returned, stored ones
included, so it is not a hit rate.

**What one scrape request added.** A `scrape_requests` row's `processed_at` and `completed_at`
bracket its import: `process_missing_games.py` stamps both from the runner's UTC clock, sets each
request `processing`, imports the whole run's games in one batch (`_flush_pending_imports`), then
sets each request that found games `completed` (one that found none is completed at once). The
team's games, merged ids included, whose `created_at` falls in `[processed_at, completed_at + 1
minute]` are the rows saved while it ran, which in practice is what it added; another request's or
writer's game for the team can rarely land in the window too. The minute covers the runner's clock
against the database's `now()`. A score it filled onto a stored fixture is a game saved before
`processed_at`, with both scores set and `scraped_at` inside the window; that needs no day's margin
only because the Actions runners' local clock is UTC. `drain_queue.py` (Help Clear Queue) stamps
`completed_at` once for its whole bulk run, so its window spans the run, and writes it as naive
local time: from a machine in another zone it lands hours off and the window reads nothing. A
completed row can lack `processed_at` (2 of about 158,000 in 30 days, measured 2026-11-19); report
it as uncountable. `scrape_result` in `scripts/investigate_missing_game_requests.py` is the worked
example.

To correct one stored game, insert a `game_corrections` row (`correction_type` `score`, with
`original_values` and `corrected_values`) and call the `apply_game_correction(correction_id,
approver_name)` RPC; the immutability trigger rejects a direct `.update()` on scores. Put `result`
in `corrected_values` beside both scores: the RPC writes `result` from it and clears it when
absent. Keep the side the stored `result` already describes, which its own scores show unless the
game was a draw; a filled score can describe a different side from its siblings. A later score
fill leaves `source_url` as it was, so it does not say which team's page supplied the score.

The same trigger (`enforce_game_immutability`, running `prevent_game_updates()`) allows one change to
team links in a direct UPDATE: `home_team_master_id` and/or `away_team_master_id` may go from NULL to
a team, or a single side from a team to NULL, while every other checked column stays the same. A
direct UPDATE never turns one team id into another (only `apply_game_correction` with
`correction_type` `teams` does), so moving a side takes two writes: clear it in SQL, then let a
filling step write it. CLAUDE.md's "never UPDATE a game row" still governs: clearing a side yourself
is an exception that needs the owner's OK on the exact plan first. The link-opponent and create-team routes, and the unknown-opponent apply and
discovery steps, fill only NULL sides. Clear both sides of one game with one UPDATE per side. The
admin route `frontend/app/api/unlink-opponent/route.ts` is not a one-side clear: it also deletes the
alias and, by default, clears every game of that provider id on the team. The only other trigger on
`games` fires `AFTER UPDATE OF is_excluded`.

### `rankings_full`

> Canonical: the `rankings-algorithm` skill, § Output Tables → "`rankings_full` (Primary)".
> It lists the columns with the meaning the pipeline gives each one, which is what you need
> the moment a value looks wrong. Invoke that skill rather than reading a thinner copy here.

Three traps bite anyone writing a query against it, whichever skill is loaded: there is no
`powerscore` column (the chain is `powerscore_core` → `powerscore_adj` → `powerscore_ml` →
`power_score_true` → `power_score_final`); `national_rank` and `state_rank` are **always
NULL** here, because the views compute display ranks; and `sos` is raw and 1500-centred,
so every threshold reads `sos_norm` instead.

### The rankings views

`rankings_view` carries no state rank: a `select('*')` row from it has no `rank_in_state_final`, so
reading that field yields `undefined` with no error, and the free report card printed a blank state
rank that way. Read
`state_rankings_view.rank_in_state_final` instead. Its `ROW_NUMBER` window ranks every Active row,
so even a single-team lookup costs 0.45–0.9 s (measured 2026-11-11) and can time out; when it
returns no row, fall back to `get_team_state_rank(p_team_id)`, as `api.getTeam` does. That RPC:

- `RETURNS TABLE`, so an awaited call yields an array; take the row with `.maybeSingle()`.
- reads the state from `rankings_full.state_code` and counts Active rows without joining `teams`, so
  a deprecated team still holding an Active rank counts above the team. A team with no state is
  ranked among its cohort's other stateless teams, because the ranking run stores their state as
  `'UNKNOWN'`. The view reads `teams.state_code` and excludes both, so show a state rank only when
  `teams.state_code` is set.

Take a cohort's Active (ranked) count from `get_national_active_count(p_age, p_gender)` /
`get_state_active_count(p_state, p_age, p_gender)`, which `api.getActiveRankingsCount` wraps and the
rankings boards display, rather than a head count over `rankings_view`. The anon role's
`statement_timeout` is 3 s (`pg_db_role_setting`), and under it that head count for U13 Boys ran
3.2 s and failed with HTTP 500, against 276 ms for the RPC (measured 2026-11-11). Their `bigint`
result arrives as a JSON number.

`get_*_rankings_count` counts 'Not Enough Ranked Games' rows as well as Active ones. Calls that each
finish well inside that limit still fail with 57014 when many run at once: 18 concurrent
`get_national_rankings_count` calls (nine ages × two genders) timed out on every try and took the
page's other RPCs down with them, while 2 counts beside 6 preview calls succeeded (measured
2026-11-16). Count a region across ages in one call where the function allows it: the national counts
take `p_age = ''` for all ages. The `get_state_*` counts cast `p_age` to an integer (an empty string
raises 22P02) and match `p_gender` exactly (an empty one returns 0), so they need one call per age and
gender; 18 of them run concurrently for one state finished in under 0.5 s.

### `team_alias_map`
```sql
provider_team_id  TEXT              -- Provider's ID for the team
team_id_master    UUID              -- Our canonical ID
provider_id       UUID              -- FK to providers(id)
match_method      TEXT              -- not provenance (see below)
match_confidence  FLOAT             -- not provenance either
review_status     TEXT              -- only 'approved' rows are matched
created_at        TIMESTAMPTZ
-- Multiple aliases can point to same master
```

Infer nothing about an alias's origin from `match_method` or `match_confidence`.
`scripts/maintain_gotsport_direct_id_aliases.py` rewrites every approved GotSport alias with a
truthy `provider_team_id` to `direct_id` at confidence 1.0, the string `'None'` included. A weekly
step did the same for TGS until it was retired in November 2026; a TGS alias linked by name since
then keeps `fuzzy_auto`.

Read provenance from `team_link_audit` instead:
- link-opponent rows carry `notes` of `Home: n, Away: m`
- create-team rows carry `Created new team "…" … Home: n, Away: m`
- unlink rows have `reverted_at` set, and their `games_updated` counts games unlinked

`linked_by` is `'frontend_user'` on every row and names no one. A link or create also fills every
still-NULL master-id slot carrying that provider id under the same provider, so an alias's games
can predate its `created_at`.

Neither `scripts/apply_unknown_opponent_matches.py` nor the dashboard's Due Diligence "Approve & Link"
button writes `team_link_audit`, but for aliases created from March 2026 one pair of values narrows the
origin to them: both set `match_method = 'fuzzy_auto'` at `match_confidence = 1.0` by design. The
capped writers (`GameHistoryMatcher._create_alias`, `src/tournaments/alias_writer.py`) stop at 0.99,
and `execute_auto_link` (`scripts/auto_match_unknown_opponents.py`) writes its match score, which
reaches 1.0 only on an exact name and only in a manual `--execute` run, since the workflow runs it
without that flag; the dashboard's Add Alias form can also store 1.0 by hand. Older 1.0 rows predate
the cap. To tell the job from the button, check whether an alias's `created_at` falls inside a run's
start-to-finish window (`gh run list --workflow unknown-opponent-hygiene-weekly.yml --limit 200`).

Treat `''`, `'None'` and `'null'` (any case, any padding; `src/utils/provider_ids.py` defines the
set) in `provider_team_id` and `games.home_provider_id`/`away_provider_id` as placeholders, never
teams, and exclude them from joins and counts.

A `provider_team_id` means nothing without its `provider_id`: the table is unique on the pair, and
one canonical team holds games from several providers. When acting on the games an alias attached,
filter `games.provider_id` to the alias's provider as well as the side's provider team id and master
id. Leave unfiltered any check that must see every copy of a fixture — `trg_propagate_game_exclusion`
matches date, team pair and scores whatever the provider.

**Undoing a wrong unknown-opponent auto-link.** Rejecting the alias does not undo it:
`discover_teams_from_opponents.py` skips any provider id holding an alias of any status
(`_alias_exists`), so the squad never gets its own team, and the conflict guard in
`apply_unknown_opponent_matches.py` lets a rejected alias that points at the same team flip back to
approved. The fix clears game sides, so it needs the owner's OK on the exact plan (ids, sides and
counts) before it runs, as for any game UPDATE. With that OK, delete the alias in one transaction that
aborts unless every alias still exists and still points at the wrong team:
- clear only the wrong side of their games (filtered as above), `RETURNING` into a temp table, with a
  guard on the count cleared;
- delete the aliases;
- insert one `team_link_audit` row per alias with `games_updated` set to the sides it cleared,
  `reverted_at` and `reverted_by` set, and `notes` listing the cleared `side:game_id`s;
- end on a SELECT that reads as success.

Then run `discover_teams_from_opponents.py --match-report <csv> --execute`, where the CSV has one row
per id with `unknown_provider_team_id`, `action` = `no_match` and `provider_code` = `gotsport`; a row
missing any of the three is skipped without a message. It creates each squad's team and `direct_id`
alias, fills the cleared sides and queues a scrape. Its dry run reports every row "already exists"
until the transaction has committed. Check that every row of the execute report reads `created`:
`exists_team` and `skipped_api_empty` fill nothing, so those sides stay NULL. Fix whatever made the
link before the next daily run, which otherwise makes it again.

### `team_merge_map`
```sql
deprecated_team_id UUID UNIQUE      -- Team that was merged away
canonical_team_id  UUID             -- Team it was merged into
merged_at         TIMESTAMPTZ
merged_by         TEXT
```

**Any per-team aggregate over `games` must resolve merges first.** `execute_team_merge`
cascades `teams` and `team_alias_map`, but `games.home_team_master_id` /
`away_team_master_id` keep pointing at the **pre-merge** id. **Nothing repoints them and
no view resolves them for you** — `20260210000000` added merge resolution to
`rankings_view` and `20260211000000_rollback_rankings_view_to_20260204.sql` reverted it
for performance; the live views exclude deprecated teams instead. 119,791 game rows
currently sit on deprecated ids.

Use `MergeResolver` (`src/utils/merge_resolver.py`) from Python — root CLAUDE.md makes it
the canonical path for any team-id lookup. When querying SQL directly:

```sql
LEFT JOIN team_merge_map m ON m.deprecated_team_id = <tid>
-- then group on:
COALESCE(m.canonical_team_id, <tid>)
```

Skipping this understates activity, silently. A 2026-08-27 audit that omitted it
mislabelled ~772 active teams as dormant. `team_scrape_log.team_id` is not repointed by a
merge either, so counts over that table need the same treatment.

One hop suffices, by design rather than by luck: `execute_team_merge` step 4
(`20251230000000_add_cascade_merge_support.sql:68-78`) repoints any incoming
`team_merge_map` rows at the new canonical, flattening chains as it goes. A chain can only
appear from a direct insert that bypasses the RPC.

`scrape_requests` rows stay under pre-merge ids too, and `enqueue_scrape_request` treats them as
the survivor's: through `enqueue_scrape_request_once` (`20261020020000`) it resolves its input to
the canonical id, then matches active rows on `coalesce(canonical_team_id, team_id_master)`. Code that reads or updates a team's queue rows
must cover the same set — resolve the id it was given to the survivor, then add every id merged
into it: `resolveMergedTeamIds` (`frontend/lib/team-merge.ts`) on the website, `resolve_merges`
then `expand_to_aliases` (`scripts/enqueue_helpers.py`) in Python. Filtering on the raw id alone
missed this twice on 2026-11-02, with 43 pending rows sitting under merged-away ids.

**Matching one incoming game to a stored row needs one rule more than an aggregate.** Resolve
merges on both sides as above; that also gathers the copies a merge left under other ids onto the
real row's pair. Wherever several stored rows share the resolved pair, let the rows saved under the
incoming game's own team ids decide which fixture to fill and which scored row to correct, and let
a blank block a correction only when it sits under the game's own ids or a scored row's. Resolving
alone, without that rule, broke all three. `_check_duplicates_by_master_ids` in
`src/etl/enhanced_pipeline.py` carries the rule through `UnscoredFixture.own_pair` and its
`_own_pair` helper.

### `quarantine_games`
```sql
id             UUID PRIMARY KEY
raw_data       JSONB             -- the rejected source game, including its "provider"
reason_code    TEXT              -- 'validation_failed' for validator rejections
error_details  TEXT              -- validator messages joined with '; '
created_at     TIMESTAMPTZ
```

Every provider's rejected games land here under the same messages. TGS logs
`Missing required field: opponent_id` routinely, for instance. Filter
`raw_data->>'provider'` before reading a count as evidence about one provider's import.

### `build_logs`

One row per game-import process (two started in the same second share one, IMP-445):
`EnhancedETLPipeline._log_build_metrics` finds it by `build_id` (`BUILD_ID`, the process start to the
second) and `stage = 'game_import'` and rewrites it in place, so `started_at` holds the last write's time.
`records_succeeded` counts new games inserted; `records_failed` is quarantined plus duplicates found
(games already stored). It writes after batch 1, every 50th batch and a failed batch.

A row whose `parameters` has a `github_workflow` key (null outside Actions) comes from code that also
writes once when the import finishes, unless it is a dry run or the run died first; `github_workflow` is
the workflow file (`clear-queue.yml`) and `github_run_id` the run, so filter with
`.eq('parameters->>github_workflow', ...)`. That filter is indexed, with `started_at`
(`idx_build_logs_github_workflow_started_at`); no other `parameters` key is, so a filter on another key,
the `dry_run` one below included, reads the whole table unless it carries a `started_at` bound. A row
without the key holds the last checkpoint, not the
total, for any import over one batch (Help Clear Queue streams 1,000 a batch): the 2026-12-11 Clear
Queue run added 260 games and its row said 12. Read such a run's total from the `IMPORT_RESULT:` line of
`gh run view <id> --log`. Dry runs write rows too (IMP-393); select them with
`.eq('parameters->>dry_run', 'true')`.

### `team_match_review_queue`
```sql
id                        SERIAL PRIMARY KEY
provider_id               VARCHAR(50) NOT NULL   -- provider CODE ('gotsport'), not the UUID
provider_team_id          VARCHAR(255) NOT NULL
provider_team_name        VARCHAR(255) NOT NULL
suggested_master_team_id  UUID
confidence_score          DECIMAL(3,2) NOT NULL  -- CHECK >= 0.75 AND < 0.90
match_details             JSONB
priority_score            DOUBLE PRECISION
status                    VARCHAR(20)            -- 'pending', 'approved', 'rejected'
```

A failed matcher write here is silent: both matcher writers catch the exception and only log
`Error creating review queue entry`. Three traps:
- a NULL `provider_team_id`. `GameHistoryMatcher._create_review_queue_entry` refuses placeholder
  provider ids before queueing; `Modular11GameMatcher._enqueue_modular11_review_with_suggestions`
  does not, and sends NULL for a falsy id.
- a `confidence_score` that rounds to 0.90 at two decimals, so anything from 0.895, which
  `confidence_range` rejects. Cap at 0.89, as `src/tournaments/alias_writer.py` does.
- a payload value JSON cannot encode, which httpx raises on inside `execute()`, before any request
  is sent. A `MagicMock`-backed test double that falls through on a read it does not model (an
  `.eq` on a column it was not told about) puts a `MagicMock` into the payload, and the test passes
  on a write the real client could never send. Have the double return explicit rows for every read
  the path makes.

Before planning a write of NULL, or of a new value range, into any column, read its nullability
and checks live: `information_schema.columns.is_nullable` and `pg_get_constraintdef` over
`pg_constraint` both answer under the MCP role, unlike `role_table_grants` and
`constraint_column_usage` below.

## Safe Query Patterns

### Testing against PostgREST

A Python double for supabase-py must return only the columns `select()` asked for, and record
calls at `execute()`. A double that hands back whole fixture rows lets a column missing from the
select list pass every test while production raises `KeyError`, or reads `None` through `.get()`.
The frontend's `filteringClientMock` (`frontend/test/supabase-mock.ts`) applies the filters it
models but does not project columns either, so do not treat it as covering this.

Check every column a filter names when the double builds the query, `.or_()` terms included, as
`_Query` in `tests/unit/test_team_cleanup_run_store.py` does: PostgREST refuses an unknown filter
column before reading any row. A check made while evaluating rows at `execute()` is skipped when
`any()` short-circuits on an earlier term or no row reaches it, and a `row.get(column)` lookup reads
the misspelled column as NULL, so `typo.is.null` matches every row.

Cap the rows `execute()` answers at a small max-rows, so a read that does not page comes back
short, and refuse a `range()` or `limit()` with no `order()`. Store fixture rows out of id order,
so a scan ordered by anything but its cursor skips or repeats rows. `_Query` in
`tests/unit/test_team_cleanup_health.py` does all three; `_Supabase` in
`tests/unit/test_find_cross_provider_duplicates.py` caps reads and refuses an unordered `range()`.
When a test shrinks a page size to force paging, patch every module that reads it:
`from scripts.enqueue_helpers import PAGE_SIZE` copies the value, so patching one copy leaves a
pager that reads the other fetching the whole fixture in one request, and its paging never runs.
Seed a paging test with more matching rows than max-rows, and place the row that decides the
assertion outside the first max-rows of them in both the double's stored order and the query's
sort order. Seeded with exactly max-rows matching rows, or with the deciding row first in storage,
the test passes with paging removed, because an unpaged or unordered read still returns that row.
The paging tests in `tests/unit/test_enqueue_opponent_frontier.py` follow both rules (2026-11-24).

A small row cap also cuts short any pager that stops on a short page instead of an empty one.
`MergeResolver` (`src/utils/merge_resolver.py`) ends its scan when a page holds fewer than its
1,000-row page size, so under a double capped at 2 it reads two merges and stops, silently; a pager
that advances by what came back, such as `page` in `scripts/find_cross_provider_duplicates.py`, is
unaffected. Keep such a table's fixture within the cap, or exempt the table from it, and say which
in the double.

A strict double that refuses unmodelled attributes defeats `getattr(obj, name, default)` and
`hasattr` unless it raises `AttributeError`, the only error either catches. In a subclass of the
`AssertionError`-raising `_Query` in `tests/unit/test_second_squad_guard.py`,
`getattr(self, "_limit", None)` raises instead of defaulting. Raise `AttributeError` from a new
strict double; when subclassing that `_Query`, set such attributes in `__init__`.

supabase-py sends RPC params through httpx `json=`, which raises `TypeError` on a `date` or
`datetime`, and a job that catches its per-call exceptions then exits green having written
nothing. Pass `.isoformat()` strings, have the double `json.dumps` its RPC params before
recording the call, and seed date columns as ISO strings, which is how PostgREST returns them.
`_RpcBuilder` in `tests/unit/test_enqueue_yesterday_games.py` does this.

**A zero-row `.single()` raises; it does not come back empty.** PostgREST answers
`APIError({"code": "PGRST116", ...})`, and that is the *normal* path for an existence check on a
row that does not exist yet — which is why a provider matcher wraps its pre-create lookup in a
try/except (`SoccerEventsGroupGameMatcher._create_new_soccereventsgroup_team`).

Most doubles here model that correctly; **three do not**, and return `None` instead —
the `_Query.execute` doubles in `tests/unit/test_soccereventsgroup_matcher.py` and
`tests/unit/test_provider_matcher_dry_run.py`, and `tests/unit/test_alias_writer.py`.
IMP-239 tracks consolidating them. The second of the three matters most: it is the double the
dry-run guard uses for *every* autocreating matcher, so it is the widest hole, not the narrowest.

Each is more permissive than production on exactly the path team creation takes, so an implementer
who drops that try/except crashes on every new team carrying a provider id while the suite stays
green. When copying a double for a matcher that creates teams, take the raising behaviour — from
`tests/unit/test_playmetrics_matcher_row_state.py` or `tests/unit/test_athletes2events_matcher.py` — even when the rest of the double comes
from elsewhere.

A double whose `range()` returns a fresh clone is more permissive than postgrest, which mutates
the builder, and it hid the reused-builder defect described under Pagination. Have a double refuse
a second `range()`, `limit()` or same-column `gt()` on one builder, since postgrest-py appends each
to the builder's params (`_Table` in `tests/unit/test_enqueue_opponent_frontier.py`; `_Query.range`
in `tests/unit/test_extract_and_import_tgs_teams.py` covers `range()` only), or, to test paging
fully, run the real client offline:
`SyncPostgrestClient(base_url, http_client=httpx.Client(transport=httpx.MockTransport(handler)))`,
with the handler answering by table, projecting each row to the `select` param as the first rule
above requires, and recording each request's query params. `_PostgrestServer` in
`tests/unit/test_rankings_data_adapter_fetch.py` shows the wiring, though it returns whole rows.
`maybe_single()` asks for the single-object media type (application/vnd.pgrst.object+json), so
answer it with a JSON object rather than a list. When nothing matches, answer 406 with
`"code": "PGRST116"` and `"details": "The result contains 0 rows"`, which `maybe_single()` turns
into `None`; a 200 with a `null` body comes back as `data == []` instead.

### Pagination (REQUIRED for large tables)
```python
# PostgREST caps a response at max-rows: 200,000 on the hosted project (measured
# 2026-09-09), but 1,000 under a local `supabase start` (supabase/config.toml).
# Paginate regardless -- for memory, and for scans that could exceed either cap.
# Order by a unique column: without .order() PostgREST promises no row order, so
# successive pages can skip or repeat rows (a matcher paging candidates that way can
# miss an existing team and create a duplicate).

def fetch_all_teams(client):
    all_teams = []
    offset = 0
    batch_size = 1000

    while True:
        result = client.table('teams') \
            .select('*') \
            .order('team_id_master') \
            .range(offset, offset + batch_size - 1) \
            .execute()

        if not result.data:
            break

        all_teams.extend(result.data)
        offset += batch_size

    return all_teams
```

Build the query inside the loop, as above. postgrest-py's `range()` (1.1.1, which the locked
`supabase==2.18.1` pins) appends `offset` and `limit` to the builder it is called on and returns
that same builder, so a builder built once and paged with `.range()` sends one more pair on every
page. The ranking games fetch reached a query string of about 25 KB at page 991, and the gateway
answered a plain-text 400 that the client reports as `JSON could not be generated` (#1243). Give a
pager helper a zero-argument function that builds the query, as `_paged` in
`scripts/enqueue_helpers.py` does; a helper handed a built query repeats the defect.

When a range on an indexed column is a scan's only selective filter, order it by that column, then `id`,
not by `id` alone. A read that another filter narrows first, such as a 100-id `in_`, can keep `_paged`'s
or `_keyset`'s `id` order.
A read of one provider's `games` created in the last 7 days, paged `ORDER BY id`, plans
`Index Scan using games_pkey` with the window as a `Filter`: about 2 million rows read for 16,000 kept,
and one of three runs hit the 8-second timeout (57014) on a cold cache (measured 2026-11-24 UTC).
Ordered `created_at, id`, the same read uses
`idx_games_created_at` (75 ms at offset 15,000). Offset paging works there once the window start is
computed before the first page, because the filter columns never change. `created_at` is the import
transaction's start time, though, so an import that commits mid-read can land behind the read position:
later pages shift and repeat a few rows (de-duplicate by `id`), and the late rows are missed unless the
next read's window overlaps this one. Keyset on `created_at` alone skips or loops, since an import stamps
one `now()` on a whole batch. Confirm with `EXPLAIN` that the window is an `Index Cond`, not a `Filter`:
a warm-cache probe of the slow form took 1 s.

### Batch Insert/Upsert
```python
# Max recommended batch size: 1000 rows
BATCH_SIZE = 1000

for i in range(0, len(records), BATCH_SIZE):
    batch = records[i:i + BATCH_SIZE]
    client.table('table_name').upsert(batch).execute()
    time.sleep(0.5)  # Small delay between batches
```

### Safe Filtering
```python
# Filter by exact match
.eq('state_code', 'CA')

# Filter by list
.in_('team_id_master', team_ids[:100])  # Keep lists at 100 or fewer (URI length)

# Filter by null
.is_('resolved_at', 'null')

# Filter not null
.not_.is_('resolved_at', 'null')

# Case-insensitive exact match: escape \ % _ and * so the value cannot widen the pattern
.ilike('club_name', re.sub(r'([\\%_*])', r'\\\1', value))
```

PostgREST turns every `*` in a like/ilike pattern into `%`, escaped or not, so an escaped `*`
reaches Postgres as `\%` and matches a literal percent sign. An exact-match ilike therefore never
finds a value containing a literal `*`; compare such a value with `.eq()` (case-sensitive).

Select one provider's games with `.eq('provider_id', ...)` (`idx_games_provider`), never a
`game_uid` prefix such as `.like('game_uid', 'affinity_or:*')`. The database collation is
`en_US.UTF-8` and the `game_uid` indexes use the default operator class, so a prefix `LIKE`
cannot seek on them and scans all of `games`. Paged reads filtered that way hit the 8-second
PostgREST statement timeout (57014) twice while a ranking run was loading the database.

## Rate Limits

| Limit | Value |
|-------|-------|
| Requests/second | 100 |
| Batch size | 1000 rows max |
| URL length | ~8KB (limits .in_() list size) |
| PostgREST client timeout | 120 seconds by default — **overridable, see below** |

### Long-running RPCs are NOT supported here — batch from the caller

**An RPC gets 8 seconds. A function cannot raise its own limit.**

PostgreSQL arms `statement_timeout` once, at the start of each top-level client command.
Statements run inside a function never re-arm it, so `SET LOCAL statement_timeout` in a
function body changes the GUC and nothing else — the timer already counting for the
`SELECT my_function(...)` that PostgREST issued is untouched. A function-level
`SET statement_timeout = '300s'` in the `CREATE FUNCTION` header has the same defect.

Verified 2026-08-27 against production:

```sql
DO $$ BEGIN SET LOCAL statement_timeout='1s'; PERFORM pg_sleep(3); END $$;  -- succeeds
SET LOCAL statement_timeout='1s'; SELECT pg_sleep(3);                        -- 57014
```

What is in force is the session's value. `pg_db_role_setting` on this project carries
`statement_timeout=8s` for `authenticator` and has **no `service_role` entry**; PostgREST
logs in as `authenticator` and then `SET ROLE service_role`, which does not re-apply
per-role settings. So a service-role RPC gets 8 seconds no matter what the body says.

**Raising the client timeout does not help** — it only stops the *client* hanging up early.
`postgrest_client_timeout=360` is still worth setting when a call may legitimately take
minutes, but it cannot extend the server's budget.

The pattern that works is caller-driven batching: the RPC does one page and returns a
cursor, and the script loops.

### Raw SQL through the Supabase MCP server runs under its own limit

`mcp__supabase__execute_sql` runs as `supabase_read_only_user` with a 2-minute `statement_timeout`,
not as PostgREST's `authenticator` with its 8 seconds (read 2026-12-14; re-check with
`SELECT current_user, current_setting('statement_timeout');`). A query over the cap fails with
`ERROR: 57014: canceling statement due to statement timeout`. Write analysis queries so they would
also fit a production RPC's 8 seconds.

Write the aggregate so one pass answers it. A per-row correlated subquery over `teams`
times out; the same result computed as a single `GROUP BY` plus a `row_number()` window
to pick the top row per group returns well inside the limit.

```sql
CREATE OR REPLACE FUNCTION public.refresh_x(p_after uuid DEFAULT NULL, p_batch_size int DEFAULT 2000)
RETURNS TABLE (rows_changed integer, last_id uuid) ...
  -- SELECT ... WHERE p_after IS NULL OR id > p_after ORDER BY id LIMIT p_batch_size
```

```python
after = None
while True:
    rows = sb.rpc("refresh_x", {"p_after": after, "p_batch_size": 2000}).execute().data or []
    if not rows or rows[0]["last_id"] is None:
        break
    after = rows[0]["last_id"]
```

See `scripts/refresh_team_scrape_activity.py` and its migration for a worked example —
2,000 teams per call, measured at 289 ms against production.

**`backfill_total_game_stats` (`20260325100000`) is the counter-example, not a model.** It
carries `SET LOCAL statement_timeout = '300s'` and is cancelled on every production run;
`.turbo/backfill-review-2026-07-27.md` records `calculate_rankings.py`'s Python fallback
taking over weekly, and that fallback has never written a row. Do not copy its shape.

### Long read-only scans: retry transport errors, and tell slow from stuck

The API gateway closes an HTTP/2 connection after about 10,000 requests on it and fails the request in
flight (`httpx.RemoteProtocolError: ... ConnectionTerminated`, `last_stream_id:19999`; client stream ids
are odd, so that is the 10,000th). A scan that long must retry httpx transport errors on its reads;
`WriteError` and `PoolTimeout` have been seen too. Reuse `_execute_with_retry` in
`src/tournaments/event_team_matcher.py`, which retries exactly these around a paged PostgREST read,
match on the exception class rather than its message, and retry only reads or idempotent writes,
since a lost response can follow a committed write.

To tell a scan that has gone quiet from a stuck one, sample the process's CPU time: unchanged CPU
means it is waiting on the network. Then bucket its GETs per minute with `mcp__supabase__query_logs`
(`source = 'edge_logs'`) and read the `offset` from a sample URL: offset paging slows as the offset
grows, so a falling rate at a high offset is slow, not stuck.

### Finding which statement timed out

Query `mcp__supabase__query_logs` with `source = 'postgres_logs'` and
`event_message ilike '%statement timeout%'`. `log_attributes['parsed.query']` holds the exact SQL
PostgREST ran, with its parameters as `$n`, and `log_attributes['parsed.user_name']` reads
`authenticator` for an API request. Group by `toStartOfHour(timestamp)` to see whether the timeouts
cluster with load, such as a ranking run, rather than with one query. `extensions.pg_stat_statements`
gives calls, mean and max time per query shape for runs that completed; a run cancelled by the timeout
is not counted, so a low max does not clear a query.

### A LIMIT stops no work below a full sort

A page-sized RPC can still do whole-table work. In a flat query with no index to supply the
sort, the planner evaluates the full WHERE for every candidate row, sorts them all, and only
then applies the LIMIT. That can fit the 8 seconds while the pages are cached and time out when they are not.

Null placement decides whether an index supplies the order. A btree built `ASC` (nulls last,
the default) serves `ASC` and plain `DESC`; one built `ASC NULLS FIRST` serves
`ASC NULLS FIRST` and `DESC NULLS LAST`, so a plain `DESC` against it sorts everything. In a
multicolumn index a column's order is usable only when every earlier column is pinned with
`=`. When the WHERE already excludes NULLs (`x < $cutoff`), write the null placement that
matches the index: rows are unchanged, and the planner can walk the index and stop once
OFFSET plus LIMIT rows are found, under an Incremental Sort when the ORDER BY adds a
tiebreaker the index lacks.

That early stop needs OFFSET plus LIMIT matching rows to exist, and comes late when they are sparse.
When few rows pass the filter, an index walk that supplies the ORDER BY reads far into the table, and
all of it when fewer match than OFFSET plus LIMIT. The dashboard's newest-50 Help Clear Queue lookup on `build_logs` matched 6 rows and walked
`idx_build_logs_started_at` end to end (84,486 rows removed by filter, 331 ms warm, measured
2026-12-14), then hit 57014 while a ranking run loaded the database. Give a rare filter its own index,
leading with the column the filter pins with `=` and ending with the sort column.

When no index can supply the order, as with a computed leading sort key, the scan and sort still
cover every candidate, but a costly per-row check can stop early. Filter and sort the candidates
on cheap columns in a subquery, apply the check in the outer WHERE, and repeat the same ORDER BY
before the LIMIT; any other outer order puts a sort above the check that drains it. The check
must stay a filter: a correlated `EXISTS` inside an `OR` does, but a top-level `AND [NOT] EXISTS`
becomes a join the planner may hash and re-sort, so confirm `EXPLAIN` shows it as a `SubPlan` in
the Subquery Scan's `Filter`. No `OFFSET 0` fence is needed: the inner ORDER BY stops PG17
flattening the subquery, and PG17 never pushes a filter holding a correlated subquery down into
one. `find_discovery_teams` (`20260915130000`) is the worked example.

Confirm with `EXPLAIN (ANALYZE, BUFFERS)` run twice; a plain `EXPLAIN` shows estimates and can
blame the wrong node. A first run that times out or shows a large `read=`, followed by a much
faster one, is a whole-candidate sort meeting a cold cache; two slow runs are the same shape with
nothing cached to hide it. A SQL function with `SECURITY DEFINER` or a `SET` clause is never
inlined, nor is a scalar one whose body is anything beyond a single `SELECT <expression>` (a
`FROM`, a CTE, a subquery, an aggregate), and PG17 plans such a
body generically, so test the body as a `PREPARE`d statement under
`SET plan_cache_mode = force_generic_plan`, as was done for `find_topup_teams`
(`20260915120000`). Time that form or the function call itself, never a copy with literal values,
before quoting a speed-up: a literal query, even a bare count, estimates every range filter from the
real value, which the function's generic plan never sees. That overstated the
`get_national_rankings_count` rewrite about threefold (2026-12-04).

To pin in a PostgreSQL integration test which plan a SQL function really runs, `LOAD 'auto_explain'`
(superuser; CI connects as `postgres`), then `SET LOCAL` `auto_explain.log_nested_statements = on`,
`auto_explain.log_min_duration = 0`, `client_min_messages = log` and `enable_seqscan = off` (a
small fixture is otherwise scanned whole), call the function, and assert on the plan text in
psycopg2's `connection.notices`, such as an `Index Cond:` on the expected column. A text check on
the function body passes for every other spelling of the shape it forbids.
`tests/integration/test_national_count_sql.py` is the worked example.

A PostgREST table or view filter on a JSON path, `.eq('col->>key', v)`, reaches Postgres as
`"col"->>$n = $m`: the key itself is a bind parameter. An expression index on `(col->>'key')` still
serves it under a custom plan, which folds the key into a constant before index matching; a generic
plan cannot match the index. Production runs `plan_cache_mode = auto`, with no setting on
`authenticator` (read 2026-12-14), and takes the generic plan only when it costs no more than the
custom ones. For the `build_logs` workflow lookup it cost 15 to 370 times more in tests on 2026-12-14,
so it was never taken, but that is decided per query. Verify a new expression index by `PREPARE`-ing
the logged PostgREST SQL with untyped parameters and running `EXECUTE` six or more times, checking
`pg_prepared_statements.generic_plans` and the plan's `Index Cond`, not with a copy that writes the
values in; `idx_build_logs_github_workflow_started_at` (`20261214120000`) was verified that way. A SQL
function body is planned generically regardless (above), so in an RPC write the key as a literal.

When the check must run on every candidate because it decides eligibility before the sort, so the
early stop above cannot help, a check against a recent window of a large log (`team_scrape_log` rows
since a cutoff, say) costs
a heap read per candidate when it is a correlated probe, since each probe reads that team's whole
history. That ran near the 8 s limit cold on 2026-12-04. Read the window once instead, as a
`SELECT DISTINCT` subquery LEFT JOINed to the candidates, and test the joined column for NULL.
Avoid `NOT IN` (subquery) for this. Under a generic plan the window's bound is unknown, so the
planner sizes it as a third of the whole table, and a hashed `NOT IN` turns into a re-scan per
candidate once that estimate outgrows `work_mem`. A hash join spills to disk instead.
`find_topup_teams` (`20261205120000`) is the worked example.

To plan a query under a browser role's privileges and policies, run it through the `supabase-write`
server's `execute_sql` after `SET LOCAL ROLE anon;` (the call is one transaction, so `SET LOCAL`
holds). It does not apply that role's 3 s `statement_timeout`. The same `EXPLAIN (ANALYZE)` as `anon`
and as `postgres`, which owns the tables and so bypasses RLS, isolates what a policy costs.

### A merge-resolved anti-join: resolve the log once

When a query reads every candidate anyway, resolve the `team_scrape_log` rows to canonical ids once
in a CTE (`DISTINCT COALESCE(mm.canonical_team_id, l.team_id)`, with the log's provider, `status`
and time filters inside it), then `NOT EXISTS` against that CTE. Matching
`l.team_id = t.team_id_master OR l.team_id IN (SELECT deprecated_team_id …)` instead becomes a
Hash Anti Join keyed on the provider id, which every log row shares, so its `Join Filter` runs the
`IN` once per (team, log row) pair: in `find_recently_active_teams` (`20261201120100`, measured
2026-11-30) that was 31 million loops and 41 s, against 83 ms for the CTE. A `SubPlan` in a scan's `Filter` runs once per candidate (the early-stop shape above); one in
a `Join Filter` runs once per row pair, so millions of loops there is this trap.

### Bulk `is_excluded` updates pay a scan per row

Each row that flips to `is_excluded = true` fires `trg_propagate_game_exclusion`. The trigger
scans that whole `game_date`, because no index serves its `LEAST`/`GREATEST` key. It also flips
every other non-excluded game with the same team pair and aligned scores, so count those before
excluding. Scores compare with `IS NOT DISTINCT FROM`, so two blank scores align: hiding an
unscored fixture also hides every other unscored row saved under that pair on that date. A row
hidden that way is not in the run's rollback log, so skip any fixture whose twin you are not also
hiding; `cascade_collisions` in `scripts/exclude_none_opponent_games.py` finds them.

At about 13 ms per row on a typical date (measured 2026-09-14), a 100-id `.in_()` batch takes
roughly 1.5 s warm, inside the 8-second budget.

Nothing in the import path clears `is_excluded` again. `_check_duplicates`
(`src/etl/enhanced_pipeline.py`) finds an existing row by `game_uid` whether or not it is hidden,
and `batch_backfill_null_scores` fills its null scores without touching the flag. So if a hidden
blank's real result arrives later under the same `game_uid`, the score lands on the hidden row and
stays off the team page and out of rankings; a result under a different uid is inserted as a new
row instead. Un-hiding means setting `is_excluded = false` on the ids in the run's rollback log:
`scripts/exclude_merge_duplicate_games.py --revert` replays its own log, and the other exclude
scripts print that manual step. Before hiding unscored rows in bulk, keep that log and plan a
later re-check of its ids for rows that have gained a score.

## Storage from Python (storage3)

`client.storage` sends every request through one `httpx.Client(http2=True)`, and httpcore's sync
HTTP/2 connection is not safe to share between threads: concurrent transfers raise `KeyError`,
`AssertionError` and `LocalProtocolError` and drop upload bytes. Give threaded transfers an HTTP/1.1
client instead, rebuilt from `client.storage.session` as `_shareable_storage`
(`src/rankings/archive_storage.py`) does. `ClientOptions(httpx_client=...)` cannot supply it:
postgrest and storage3 each set `base_url` on the client they are given, so one shared client sends
the other's requests to the wrong service.

storage3 parses every error reply as JSON, so a gateway's reply surfaces as whatever that parse
raised: `JSONDecodeError` for an empty or HTML body, `KeyError` for a JSON object without
storage's fields, `TypeError` for `null` or other JSON that is not an object, `UnicodeDecodeError`
for a body that is not valid UTF-8. The `httpx.HTTPStatusError` carrying the status sits in the
exception's `__context__` chain, two links down for `JSONDecodeError` (behind a `StopIteration`),
so walk the chain. Retry a transport error or a reply whose status is 5xx or 429, as `_transient`
in the same module does, and only for a read or an immutable write; never decide from the parse
exception's type.

Neither `httpx.MockTransport`, which replaces httpcore, nor a plain-`http://` local server, where
httpx speaks HTTP/1.1 even with `http2=True`, exercises the HTTP/2 path. Assert the protocol
instead, as `test_storage3_client_is_rebuilt_on_http1_for_threads_to_share`
(`tests/unit/test_ranking_archive_storage.py`) does.

## NEVER DO

### ❌ Grant a Browser Role Write Access to a Server-Only Table

An RLS policy and a table GRANT are independent axes, and checking one reads as having
checked both. `FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id)` makes
attribution unforgeable and says nothing about who may write at all. Pair it with
`GRANT INSERT ... TO authenticated` and any signed-in account, free tier included, can take
the public `NEXT_PUBLIC_SUPABASE_ANON_KEY` plus its own session JWT and POST straight to
`/rest/v1/<table>`, skipping every check the API route performs.

When only server code should write, grant the browser roles nothing and have the route use
`createServiceSupabase()` after its own auth check:

```sql
ALTER TABLE <table> ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "<table>_deny_all" ON <table>;
CREATE POLICY "<table>_deny_all" ON <table>
    FOR ALL TO anon, authenticated USING (false) WITH CHECK (false);

DROP POLICY IF EXISTS "<table>_service_role_all" ON <table>;
CREATE POLICY "<table>_service_role_all" ON <table>
    FOR ALL TO service_role USING (true) WITH CHECK (true);

REVOKE ALL ON public.<table> FROM anon, authenticated;
REVOKE ALL ON SEQUENCE public.<table>_id_seq FROM anon, authenticated;
```

The sequence needs its own REVOKE — a table-level one does not reach it, and
`pg_default_acl` grants `rwU` on new sequences here, so a migration that revokes only the table
leaves its sequence usable by both roles. `REVOKE ALL` is also what removes TRUNCATE, which RLS
does not govern.

Check whether the table even has a sequence before copying that line: a `uuid` primary key
with `gen_random_uuid()` has none, and `REVOKE ALL ON SEQUENCE` on a non-existent sequence
errors. `SELECT pg_get_serial_sequence('public.<table>','id');` returns NULL when there is
nothing to revoke.

### The grant and the policy are independent axes — the exposure is their intersection

Neither alone tells you whether something is reachable, and checking one reads as having
checked both. Resolve both before calling a gap a hole or dismissing one:

- **`anon` holds DELETE and TRUNCATE on `user_profiles`** (live ACL `anon=rdDxtm`), which
  looks alarming. It is inert: the table's only policy is `FOR SELECT`, RLS denies a command
  with no permissive policy, and `anon` is not a login role — PostgREST is the only way to
  reach it and it never issues TRUNCATE. Defense-in-depth, not a live hole.
- **`scrape_requests` was the opposite**: `anon=arwdDxtm` *and* an `INSERT … WITH CHECK
  (true)` policy, so anonymous callers really could write. Grant plus policy is what made it
  reachable.

TRUNCATE and REFERENCES are the asymmetry to remember: RLS governs SELECT/INSERT/UPDATE/
DELETE only, so for those two the grant is the whole story.

Supabase's `rls_disabled_in_public` lint, the one behind its "Critical: table publicly accessible"
email, fires on an exposed table that `anon` or `authenticated` can SELECT while RLS is off, whatever
its write grants, so a table closed by revoking writes alone keeps firing it. Close a table on both
axes: revoke the writes and enable RLS, with a read policy where the browser roles still read. Write
that policy with no TO clause. It admits only roles the SELECT grant already admits, while
`TO anon, authenticated` hides every row from any other reader that neither owns the table nor holds
BYPASSRLS.

To test the `anon` grant from outside without changing data, send the public key requests that
cannot write a row. A refusal is 401 with `42501` and "permission denied for table"; any other
`42501` (a filter column the role cannot read, a refused sequence) proves nothing either way.
`authenticated` answers 403 instead and needs a session token.
- A PATCH or DELETE whose filter matches no row: a 2xx shows only that the grant is held. On a table
  with RLS on, a missing write policy still refuses every row silently, so resolve the policy too.
- An INSERT that omits a NOT NULL column with no default, identity or filling trigger: 400 with
  `23502` means the grant and an insert policy admit the role. Omit a column that has a default and
  the row is written.

Time public-key reads before and after a policy change over one reused HTTP session: a fresh
connection per request costs about 400-700 ms against about 60 ms reused (measured 2026-11-24),
enough to read network noise as a regression.

### Migration history cannot prove a grant EXISTS

It can only prove that nothing revoked one. `pg_default_acl` grants `anon`/`authenticated`
`arwdDxtm` on every new public relation here, so the privilege usually arrives from outside
any migration file. A tree-wide grep therefore answers "was this ever revoked?" and never
"can `anon` do this today?".

Resolve the live ACL instead:

```sql
SELECT c.relname, COALESCE(array_to_string(c.relacl, E'\n'), '(owner-only defaults)')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = '<table>';
```

Read the flags as `a`=INSERT, `r`=SELECT, `w`=UPDATE, `d`=DELETE, `D`=TRUNCATE,
`x`=REFERENCES, `t`=TRIGGER, `m`=MAINTAIN.

A column grant lives in `pg_attribute.attacl`, not `relacl`, so `teams` and `games` show no
`r` for `anon` there while it reads every granted column. Ask per column instead:
`SELECT has_column_privilege('anon', 'public.teams', 'provider_team_id', 'SELECT');`

**Do not use `information_schema.role_table_grants` for this.** Like
`constraint_column_usage` above, it is privilege-filtered: it returns **zero rows** for
`anon` and `authenticated` under the MCP server's role, which reads as "no grants exist" when
the table in fact grants everything to both.

A column grant does not limit a `SECURITY DEFINER` function or a view without
`security_invoker`: both read as their owner. To keep a column from the browser roles, revoke
`SELECT` on every such view that returns it, and `EXECUTE` on every such function that returns
it `FROM PUBLIC, anon, authenticated` — a new function grants `EXECUTE` to `PUBLIC`, which both
roles inherit. Confirm with `has_table_privilege('anon', 'public.<view>', 'SELECT')` and
`has_function_privilege('anon', 'public.<fn>(<arg types>)', 'EXECUTE')`.

### A Realtime subscription is gated by publication membership before RLS

`postgres_changes` delivers nothing for a table that is not in the `supabase_realtime`
publication, whatever its policies say — and membership is usually set in the dashboard, so
it is invisible in `supabase/migrations/`. Confirm it before concluding that a policy change
broke a live subscription, or that keeping SELECT open preserves one:

```sql
SELECT tablename FROM pg_publication_tables WHERE pubname = 'supabase_realtime';
```

As of 2026-09-08 that returns exactly one public table, `announcements`. A subscription on
`scrape_requests` (`frontend/hooks/useScrapeRequestNotifications.ts`) has therefore never
fired, and no migration adds the table. An RLS-gated UPDATE subscription may additionally
need `REPLICA IDENTITY FULL` — `relreplident` is `d` by default.

### ❌ Delete From `teams`

`teams` has **18 inbound foreign keys**, and a `DELETE` fails or destroys depending on
which team you pick:

- **9 are `ON DELETE NO ACTION`** — `games` (home + away), `team_alias_map`,
  `team_merge_map` (both columns), `scrape_requests`, `current_rankings`,
  `team_link_audit`, `user_corrections`. Any team with games **errors**.
- **7 are `ON DELETE CASCADE`** — `rankings_full`, `ranking_history`, `team_scrape_log`,
  `team_social_profiles`, `prediction_feature_history`, `game_explainability` (×2). A team
  without games deletes fine and **takes its ranking history with it**.
- 2 are `ON DELETE SET NULL` (`prospective_match_predictions`).

25 base tables carry a team-id column, so the 7 without an FK — `watchlist_items` among
them — orphan silently while the rest do not. Prefer marking a row (`is_deprecated`, a
status column) over removing it: a team is usually still an opponent in someone else's
game history, which is exactly what the `games` FK is refusing to let you break.

**To enumerate inbound FKs, use `pg_constraint`, not `information_schema`:**

```sql
SELECT src.relname, con.conname, con.confdeltype
FROM pg_constraint con
JOIN pg_class src ON src.oid = con.conrelid
WHERE con.contype = 'f' AND con.confrelid = 'public.teams'::regclass;
```

`information_schema.constraint_column_usage` and `table_constraints` are **privilege-filtered** —
a read-only role sees an empty result and concludes there are no constraints at all. That exact
mistake produced a "teams has no foreign keys" claim in this repo's docs on 2026-08-27. Read primary
and unique keys from `pg_index` (`indisprimary`, `indisunique`, `pg_get_indexdef(indexrelid)`).

### ❌ Delete Without WHERE
```python
# DANGEROUS - deletes ALL rows
client.table('teams').delete().execute()
```

### ❌ Update Without Filters
```python
# DANGEROUS - updates ALL rows
client.table('teams').update({'is_deprecated': True}).execute()
```

### ❌ Modify game_uid
```python
# game_uid is IMMUTABLE - used for deduplication
# Never update it
```

### ❌ Large IN() Clauses
```python
# BAD - URL too long, will fail
.in_('team_id', list_of_1000_ids)

# GOOD - batch the calls
for batch in chunks(ids, 100):
    .in_('team_id', batch)
```

### ❌ Skip Pagination
```python
# BAD - unbounded; truncates silently at max-rows (200,000 hosted, 1,000 local)
client.table('games').select('*').execute()

# GOOD - paginate, ordered by a unique column, building a fresh query for each page
client.table('games').select('*').order('id').range(0, 999).execute()
client.table('games').select('*').order('id').range(1000, 1999).execute()
```

## Safe Patterns

### Count Query
```python
result = client.table('teams') \
    .select('id', count='exact') \
    .eq('state_code', 'CA') \
    .execute()
count = result.count  # Use .count, not len(result.data)
```

For a rankings cohort, use the count RPCs under "The rankings views" instead: a head count over
`rankings_view` outlasts the anon role's 3 s `statement_timeout`.

### Check Before Write
```python
# Check if exists before insert
existing = client.table('teams') \
    .select('team_id_master') \
    .eq('team_id_master', team_id) \
    .execute()

if existing.data:
    # Update existing
else:
    # Insert new
```

### Matching team ids in Python

Postgres compares a uuid by value, so `.eq('team_id_master', x)` matches every spelling Postgres reads
(any case, balanced braces, a hyphen after any group of four digits), and PostgREST answers in lower
case with standard hyphens. A Python dict or set lookup matches only the exact string, so a guard keyed
on plan or log ids skips a row the write still reaches. Canonicalise with `team_key`
(`src/utils/reused_id_hold.py`) before any lookup. Python's `uuid.UUID` accepts spellings Postgres
refuses (padding, a `urn:uuid:` prefix, unbalanced braces, a hyphen anywhere), so `team_key` normalises
only Postgres's own forms and leaves any other spelling to fail at the first database read, before a
write. Test case handling with a uuid containing hex letters: an all-digit uuid is unchanged by
`upper()`.

### Compare-and-Set Update
```python
moved = client.table('teams').update({'club_name': new}) \
    .eq('team_id_master', team_id) \
    .eq('club_name', old) \
    .not_.is_('is_deprecated', 'true') \
    .execute().data
```

An empty `moved` means one of two things. Another writer changed or merged the row after it was
read, which is a correct skip; or the key cannot write: a key that holds the UPDATE grant but no
UPDATE policy matches nothing and gets an empty 200 with no error (without the grant it raises).
Re-read the row to tell them apart: a live row still holding `old` means the write did not take,
so count it and exit non-zero rather than reporting a skip. `rename_linked_teams` in
`scripts/link_mlsnext_kitman_teams.py` is the reference.

`.data` carries the updated rows only under `update()`'s default `returning='representation'`;
with `returning='minimal'` every write comes back empty, so leave the default here. When `old`
can be NULL, filter with `.is_(column, "null")`: `.eq(column, None)` matches nothing.

**Guard on the same "live" test the plan used.** `teams.is_deprecated` is nullable (`BOOLEAN DEFAULT
FALSE`, with no `NOT NULL` in any migration), and `.eq('is_deprecated', False)` matches no NULL row. A
plan that keeps rows where `is_deprecated is not True` then writes a row the guard refuses, and the
re-read reports "did not take" on every run. Guard with `.not_.is_('is_deprecated', 'true')`, which
matches false and NULL.

**Predict a guarded write with the guard's own comparison.** A dry run or audit that says whether a
compare-and-set update lands must compare exactly as the filters do: exact equality on a text column
such as `age_group`, a NULL equal to nothing (not even `''`), and the guard's own deprecation test,
whichever it is. Normalise only to name a miss, never to decide whether the write lands:
`teams.age_group` holds `u20` for 2,528 live teams (read-only count, 2026-12-15), and
`normalize_age_group` folds it into `u19`, so a normalising audit counts a `u20` to `u19` relabel as
already applied while the update writes it. In `scripts/fix_band_cohorts.py`, `write_matches`
restates the age applier's update filters for its audit (that update guards with
`.eq('is_deprecated', False)`, so it tests `is False`; a new guard still follows the paragraph above),
`miss_result` gives both their miss labels, and `test_the_audit_counts_what_an_executed_apply_writes`
keeps the two statements of the guard in step.

**An `APIError` whose `code` is an int was raised by postgrest-py, not sent by PostgREST.** It
raises one, with `code` set to the HTTP status and `message` "JSON could not be generated", for any
response it cannot read: an error body that is not PostgREST's own (a gateway's 502/504 page, a 401
`{"message": "Invalid API key"}`), and also a 2xx whose JSON object has a `message` key, which is how
every successful `execute_team_merge` below arrives. `details` holds the raw body as a bytes repr
(`b'...'`), not parsed JSON. PostgREST's own errors carry a string code (`PGRST…` or a
five-character SQLSTATE) and commit nothing. An int-coded error can follow a write that committed,
so treat it as an unknown outcome: re-check or undo, never report it as a refusal. In
`scripts/team_cleanup/run_store.py`, `_take_lease` passes such an error through and
`acquire_apply_lock` undoes the lease.

A transport failure is not an `APIError` at all. postgrest-py sends the request before the `try`
that raises `APIError`, so a read timeout or a reset connection surfaces as an `httpx` error
(`httpx.ReadTimeout`, say), and it too can follow a committed write. Catch `httpx.HTTPError` beside
`APIError` and treat it as the same unknown outcome, as `open_run` and `close_run` in
`scripts/team_cleanup/propose_week.py` do, through `_refused`.

**Log a write before sending it when the undo is guarded on the value written.** Logged after the
write, a change that committed but lost its answer goes unrecorded once the re-read fails too, and
the undo cannot restore it; logged first and flushed, a write that never committed is a no-op on
undo while the row keeps its old value. A zero-row answer with no error is not this run's write,
even when a re-read shows the new value: another writer set it. `rename_linked_teams` is the
reference here too.

### Transaction-like Pattern
```python
# Supabase doesn't have transactions in Python SDK
# Use RPC functions for atomic operations. execute_team_merge inserts one
# team_merge_map row, cascades team_alias_map/teams, and snapshots the deprecated
# row into team_merge_audit. It never writes games — it counts them — so the
# snapshot plus untouched games is what makes a merge reversible; revert_fuzzy_auto_merges.py
# restores from it. Games keeping the pre-merge id is the read-side complication
# above, not a barrier to undo. Dry-run stays the default because a wrong merge
# still has to be noticed before it can be undone.
def merge_team(client, deprecated_id: str, canonical_id: str, *, dry_run: bool = True):
    if dry_run:
        print(f"would merge {deprecated_id} -> {canonical_id}")
        return
    return client.rpc('execute_team_merge', {
        'p_deprecated_team_id': deprecated_id,
        'p_canonical_team_id': canonical_id,
        'p_merged_by': 'agent-name',
        'p_merge_reason': 'reason'
    }).execute()
```

## Read-Only Queries (SAFE)

```python
# These are always safe
.select('*')           # Read data
.select('col', count='exact')  # Count
.order('col', desc=True)       # Sort
.limit(100)            # Limit results
.range(0, 99)          # Pagination (with .order on a unique column)
```

## Write Operations (CAUTION)

```python
# These modify data - every script or method that calls them needs a --dry-run /
# dry_run guard (CLAUDE.md). Policy: games rows are immutable — quarantine bad
# data instead of updating
.insert(records)       # Add new rows
.upsert(records)       # Insert or update
.update(data)          # Modify existing (NEEDS filter!)
.delete()              # Remove rows (NEEDS filter!)
```

## Applying a Migration

No workflow applies migrations on merge. They are often run by hand in the dashboard SQL
editor without repairing the ledger, or recorded under a different version than their file, so
the ledger and `supabase/migrations/` disagree in both directions. `supabase db push` then
refuses: it lists ledger versions with no local file (suggesting
`migration repair --status reverted`) and local files older than the newest ledger entry
(suggesting `--include-all`). Take neither suggestion; both end in re-running files that are
already live.

The ledger (`supabase_migrations.schema_migrations`) starts at `20260414191101`, so an older
version missing from it proves nothing either way: check its objects in `pg_catalog` (or
`information_schema.columns` for a column). `20250123000000_add_predictive_fields.sql` was never
applied, so `rankings_full` has no `exp_margin`, `exp_win_rate`, `exp_goals_for` or
`exp_goals_against` (they exist only on `prediction_feature_history`), and neither was
`20250123000001_create_team_predictive_view.sql`, which selects them. `save_rankings_to_supabase`
treats them as optional and strips them from every publish, logging one PGRST204 retry per column;
the owner chose on 2026-11-13 to leave them off, so do not run either file to quiet those lines.

Before recommending a push, compare `mcp__supabase__list_migrations` with
`supabase/migrations/` by name as well as version, and confirm the functions, tables or indexes
the unlisted files create exist live. To ship one migration, run its SQL in the SQL editor,
then record it with `supabase migration repair --status applied <version>`. Through the
`supabase-write` server's `execute_sql`, which runs a multi-statement call as one transaction, the
file can instead end with `INSERT INTO supabase_migrations.schema_migrations (version, name) VALUES
('<version>', '<name>')`, both taken from the filename, so the ledger row commits only with the change.

The editor shows only the last statement that returned rows, so a file with a helper `SELECT`
partway through (one that loads an extension's library, say) ends by displaying that row even
when every statement ran. Tell the owner beforehand what the editor will show, then confirm from the catalog
rather than the pasted output: `pg_proc` (`proconfig`, `prosecdef`, `proacl`) for a function, and
`pg_index` (`indisvalid`) for an index.

`migration repair` must run in a checkout that is both linked and holds the migration file. The
link lives in the gitignored supabase/.temp directory, which `supabase link` writes and a new
worktree lacks, while a new migration exists only on its branch: from an unlinked worktree the
repair fails with "Cannot find project ref", and from a checkout on another branch with "file does
not exist". Copy a linked checkout's supabase/.temp into the worktree's supabase directory and run
the repair there.

When a PR's website code starts naming a column a hand-applied migration adds (in a select, filter,
order or write), merge it only after the migration is live, and run `scripts/pr_wait.py --no-merge`
until then. Vercel deploys on merge, and PostgREST fails the whole query on an unknown column, so the
page that reads it errors outright, not just the new feature. Apply first (an added column that is
nullable or has a default does not break deployed code that never names it, provided nothing else in
the migration narrows what that code writes), confirm the column from the database, record the
ledger, then merge. A PR whose Python script names the column follows the same order: the weekly
team-cleanup autopilot moves `C:\pitchrank-weekly` to `origin/main` each Wednesday and runs its
scripts from there, so a script naming a column the database lacks fails every tick of the next run
until the column exists, every stage of it when the name sits in a column list the stages share.

A migration that closes a live access hole is applied before its branch is even pushed: this repo
is public, so a part held back until after the deploy publishes the hole for the whole PR-to-deploy
window. When applying it early only breaks a rarely used path until the deploy lands (count how often
that path runs), apply everything first, then push. When it would break a busy path, ship the code
change first in a PR that leaves the migration out, apply the migration once that deploys, then push
the migration file.

Enabling RLS, CREATE POLICY and DROP POLICY take ACCESS EXCLUSIVE on the table and
hold it until the file commits, and anon's 3 s `statement_timeout` counts the time a read waits behind
it. Start such a file with `SET LOCAL lock_timeout = '1s'` and put the most-read tables last, so a lock
that is not free fails the file instead of holding the earlier tables while it waits. Check
`pg_stat_activity` and `pg_locks` for long transactions on those tables before applying.

To search a function body, use `strpos(p.prosrc, 'x')`. `pg_catalog.position('x' in p.prosrc)` is
a syntax error (42601) in any client, migrations included: only the bare keyword takes the `IN`
form.

### Smoke a migration locally before handing it over

No connection that can run DDL reaches the hosted database (the pooler logins under Connection are
limited roles), so DDL cannot be tried there. On the
owner's Windows machine PostgreSQL 16 and 17 are installed under C:\Program Files\PostgreSQL\<version>\bin
(not on PATH; no Docker, so no `supabase start`). Run a throwaway cluster in the scratchpad, never
against the hosted project:

1. `initdb -D <scratch>\data -U smoke -A trust -E UTF8`, then
   `pg_ctl -D <scratch>\data -o "-p <port>" -l <scratch>\pg.log start` on a port of its own (the
   installed servers run as Windows services, one on 5432). Pick that port outside Windows' reserved
   TCP ranges, listing them each time with `netsh interface ipv4 show excludedportrange protocol=tcp`
   since they can move after a reboot. Inside one the server does not start: `pg_ctl` says only
   "could not start server", and pg.log shows the bind refused with "Permission denied" (55433 was,
   on 2026-11-23). Run `pg_ctl ... start` with its output unpiped, since a pipe holds the shell until
   the server exits, and confirm it with `pg_isready -h localhost -p <port>`.
2. Stub what Supabase provides: roles `anon` and `authenticated` (NOLOGIN) and `service_role`
   (NOLOGIN BYPASSRLS); schema `auth` with `users (id uuid primary key)`, plus `auth.uid()` and
   `auth.role()` when a policy calls them; any function the migration's triggers call;
   `GRANT USAGE ON SCHEMA public` to the three roles. Stand in for pg_default_acl with
   `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated, service_role`
   and the same statement `ON SEQUENCES` and `ON FUNCTIONS`.
3. Apply the migrations it builds on and seed a row, then apply the new one twice with
   `psql -h localhost -p <port> -U smoke -d postgres -v ON_ERROR_STOP=1 -1 -f <file>`; `-1` runs the
   file as one transaction, as it runs live, without which a `SET LOCAL` only warns. Run each insert
   that must be refused as its own `psql` call.
4. Check `has_table_privilege`, `has_sequence_privilege` and `has_function_privilege` for `anon` and
   `authenticated`, `relrowsecurity`, and constraint counts in `pg_constraint`;
   `pg_get_constraintdef` prints `IN (...)` as `= ANY (ARRAY[...])`.
5. `pg_ctl -D <scratch>\data stop`, then delete the data directory.

Before step 5, the same cluster can run the database tests in `tests/integration/` (those using
the `postgres_database` fixture), which skip without it; step 1 alone is enough, as CI runs them on
a bare `postgres:17`. Set `PROSPECTIVE_TEST_DATABASE_URL=postgresql://smoke@localhost:<port>/postgres`.
The fixture in `tests/integration/conftest.py` refuses any host but localhost and gives each use its
own randomly named database, dropped afterward, so two runs never share one. A mutation check of
that SQL then needs no CI push.

A database test that asserts a browser role cannot EXECUTE a function must stand in for
pg_default_acl first: run `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO
anon, authenticated, service_role` in the test module's own database fixture, as the role that then
applies the migrations. Default privileges are per database, so step 2's stand-in never reaches the
fixture's fresh one. Without it a new function is executable only through PUBLIC, so a REVOKE that
names only PUBLIC still passes the test. The `database` fixture in
`tests/integration/test_scrape_selection_sql.py` is the worked example.

### Constraints on a hand-applied table

Relaxing a constraint the owner pasted by hand costs another hand-applied migration, so constrain
only what a reader relies on:

- A CHECK passes when it evaluates to NULL. Write "must be 'x' when …" as
  `col IS NOT DISTINCT FROM 'x'`, and have the guard test pin `NOT NULL` or `PRIMARY KEY` on every
  other column the CHECK reads.
- Leave out a CHECK that copies a format the code generates, and make an ordering column a plain index
  unless something reads it as a key.
- Re-add a named constraint with `ALTER TABLE … DROP CONSTRAINT IF EXISTS` as its own statement,
  then `ADD CONSTRAINT`.
- `ADD COLUMN IF NOT EXISTS` skips the column's inline CHECK when the column exists: a re-run adds no
  duplicate, and an edited inline CHECK never reaches a live table. Change one with DROP and ADD.
- Reference the user who acted (a reviewer, an approver) as
  `<x>_user_id UUID REFERENCES auth.users (id) ON DELETE SET NULL`; a user's own rows keep
  `NOT NULL … ON DELETE CASCADE`.

### Guard triggers for a login an automated session uses

When a login role goes to an unattended or AI session that reads untrusted text, assume that
session runs arbitrary SQL as the role. An ordinary role can `SET` its own session settings and
`ALTER ROLE self SET …` (including `IN DATABASE …`), so a role-level timeout is a default, not a
cap; it can also change its own password and create `pg_temp` objects through PUBLIC's TEMP grant.
Put the limits in the table's CHECKs and a trigger instead, and write that trigger so session state
cannot steer it:

- Pin the function's settings in its `SET` clause: `search_path = pg_catalog, pg_temp` (list
  `pg_temp` explicitly and last; left out, it is searched first, so a `pg_temp` type shadows an
  unqualified name such as `::date`), `"TimeZone" = 'UTC'` (a crafted POSIX zone moves any
  date → timestamptz cast, including the one inside `to_char(date, …)`), and
  `standard_conforming_strings = on` (off, a backslash in a plain literal is a string escape, so a
  regex like `'\m…'` changes meaning).
- Format a timestamp directly (`to_char(statement_timestamp() AT TIME ZONE '<zone>', …)`) rather
  than casting through `date`, and use `statement_timestamp()`, not `now()`, for "current" checks:
  `now()` is the transaction's start, which a transaction held open keeps stale.
- Bound a jsonb column by `octet_length(col::text)`. `pg_column_size` can see a compressed datum
  arriving through `INSERT … SELECT`.
- numeric `NaN` passes `>= 0`, and an unbounded `numeric` or a float also accepts `'Infinity'`; add
  `col <> 'NaN'` and bound the column above.
- To watch the role for drift, read `pg_db_role_setting` as well as `pg_roles.rolconfig` (which
  shows only role-wide settings), plus `rolcanlogin` and `rolvaliduntil`.
- A Python check meant to refuse what the table refuses must measure what Postgres stores: jsonb
  prints numbers without exponents and refuses `\u0000`.

Prove the trigger by executing it: an integration test that applies the migrations and inserts as
the role, including a crafted time zone and `standard_conforming_strings = off`. A test that pins the
function body as text passes while the trigger is bypassable.
`supabase/migrations/20261210130000_reddit_pulse_weeks_guards.sql` and
`tests/integration/test_reddit_pulse_guards_sql.py` are the worked example.

## Environment Variables

| Variable | Purpose |
|----------|---------|
| `SUPABASE_URL` | Database endpoint |
| `SUPABASE_SERVICE_ROLE_KEY` | Admin access (server-side only!) |
| `SUPABASE_KEY` | Anon key (client-side) |

**NEVER expose SERVICE_ROLE_KEY in browser code!**
