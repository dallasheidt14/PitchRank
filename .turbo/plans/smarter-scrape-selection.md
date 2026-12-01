---
status: done
---

# Plan: Smarter scrape selection — active-team cooldown on our own scrapes, top-up skips dead teams and goes to sighted, then recent teams

## As built (2026-11-30)

Built on branch `feat/smarter-scrape-selection`. Rollout steps 1–5 run before the PR merges (step 6),
each with the owner's go-ahead. What review changed from the steps further down:

- **Active-team cooldown is 6 days (144 h), not 7.** Owner decision, 2026-11-30. A queued team is
  scraped a median 9.4 hours after the daily run (18,320 active-team scrapes over 15 days, read-only),
  so a 168-hour window still covered the run a week later, and a team that plays every weekend slid a
  day later each week. The rollout and verification steps below now say 144.
- **A sighting must be more than a day newer than our own scrape to reach tier 0.** `drain_queue.py`
  logs a batch's scrapes before importing it, so when two teams in one Clear Queue batch played each
  other, the game was saved minutes after both log rows and one of them read as sighted. Review counted
  271 teams over 14 days, about 5% of tier 0. This replaces the "False sightings within one Clear-Queue
  batch" entry under "Reviewed and left as is".
- **The 14-day `last_scraped_at` gate stays** (owner, 2026-11-30). The importer stamps it on both teams
  of every saved game, so a sighted team usually waits 14 days; this is now written down in migration B,
  `_fetch_topup_teams`, `clear-queue.yml` and CLAUDE.md. Gating on our own scrapes is a backlog entry.
- **`own_scraped_at` is a FILTERed MAX inside `log_agg`**, not a separate `own_scrape` CTE. Same rows;
  its status condition is redundant with `log_agg`'s `status <> 'error'` while the log holds only
  success, partial and error, so no mutation fails it alone. It is kept to match the column's rule.
- Migration A sets `SET LOCAL lock_timeout = '1s'` before its two `ALTER TABLE`s.
- Migration B restates `find_topup_teams`' `COMMENT ON FUNCTION`, which still described the old order.
- **Grant guards.** `test_no_browser_role_can_execute_a_server_only_rpc` replays every migration through
  `_function_grantees`; `test_the_newest_definition_restates_the_lockdown` counts the exact REVOKE and
  GRANT; `test_no_later_migration_touches_a_server_only_rpc` fails on any later file naming one of the
  three functions. The integration fixture models Supabase's default function grants.
- **Integration test** (`tests/integration/test_scrape_selection_sql.py`): sightings on both sides of a
  game, migrations applied twice, the refresh's keyset walk (resume, end, an unchanged page), the default
  and an overridden cooldown, named-argument calls matching the PostgREST payloads, and the Clear Queue
  same-run case.
- **Docs beyond step 8:** the `drain_queue.py` module docstring and console line, the refresh script's
  and `process_missing_games.py`'s docstrings, an update on IMP-195, the ZenRows spec (R1, and line
  numbers replaced by names) and shell 02, the supabase-pitchrank skill's merge-resolved anti-join
  section and its note on modelling default function grants in database tests, and CLAUDE.md's
  rollover-gap paragraph, supply-limited-producer note and cooldown-length rule. Six backlog entries:
  topping up a partly filled drainer batch, creating teams for unmatched opponents more often, the
  faster sighting gate, own-scrape cooldowns for the viewed-team and yesterday-game jobs, reading every
  grant form in the shared function-grant replay, and the one-day sighting margin for the
  opponent-frontier rescrape list.
- **Verified locally:** full Python suite, 15,389 passed (the 5 failures need `frontend/node_modules`,
  which the worktree lacks); 49 of 50 mutations each failed the test written for them (the miss is the
  redundant status condition above); a smoke run on PostgreSQL 17 applied A and B twice over the previous
  definitions and checked the refresh values, top-up order, the cooldown and the anon refusal.

## Context

On a normal day the GotSport scrape budget is about 2,000 scrapes, and the queue is usually empty. When it
is, `process_missing_games` fills its batch with a "top-up" from the teams table, so a scrape a producer
wastes usually takes the place of a top-up.

The scrapes reviewed are the 22,615 GotSport scrapes logged 2026-11-24..30. Each new game was credited to
the scrape whose page it came from: `games.source_url` names the scraped team's GotSport id. 15,615 of the
15,616 new games could be credited this way. The report is gitignored and local to the main checkout, at
`data/backups/scrape_queue_review_2026-11-30/REPORT.md`. It found two kinds of waste:

1. **The active-team job re-queues the same teams.** `find_recently_active_teams` picks teams that
   played in the last 3 days, with a 20-hour cooldown on `teams.last_scraped_at`. A team that played
   Saturday is therefore queued Sunday, Monday and Tuesday, and 1,679 teams were queued 2-5 times in the
   week. Yield by gap since the team's own previous GotSport scrape:

   | Gap | Share of active-team scrapes | New games per scrape |
   |---|---|---|
   | Under 3 days | 61% (4,551) | 0.08 |
   | 3-7 days | — | 0.29 |
   | 7-14 days | — | 1.07 |

   `last_scraped_at` is not "our own scrape": `_update_team_scrape_dates` (`src/etl/enhanced_pipeline.py`)
   stamps it on both teams of every imported game.

2. **Top-up wastes slots on teams with little to find.** The 10,263 top-up scrapes split as below. The
   signals are as defined in this plan's "Decisions"; merges were not resolved in this measurement.

   | Group | Scrapes | Hit | Games per scrape |
   |---|---|---|---|
   | Deprecated (merged-away) rows | 154 | 14% | 0.29 |
   | Sighted: a GotSport game naming this row's own registration, saved from another team's page since our own last scrape | 1,458 | 66% | **1.49** |
   | Not sighted, a scored game within 30 days | 5,352 | 28% | 0.58 |
   | Not sighted, older | 2,392 | 14% | 0.29 |
   | No scored game this season | 907 | 2% | **0.06** |

   The no-season teams loop. An empty scrape re-stamps `last_scraped_at`, so 14 days later the team is
   back at the front of `find_topup_teams`' `last_scraped_at DESC` order. 867 of the 943 checked had a
   previous scrape that found nothing, and they averaged 5 scrapes since Aug 1.

**Eligible pool on 2026-11-30.** These are GotSport U10–U19 rows that are not deprecated and are past the
14-day gate; GotSport games only, merges not resolved:

| Group | Teams |
|---|---|
| Sighted | 3,865 |
| Played within 30 days | 12,022 |
| Older | 8,191 |
| No season game | 87,044 |

The first two groups together exceed a week of top-ups, about 10,000.

**Intended outcome:** the same number of scrapes, with more new games per scrape.

- **Active-team** skips a team we scraped ourselves in the last 6 days (7 when planned; see As built).
- **Top-up** skips teams with no recent scored game and merged-away rows. It takes sighted teams first,
  then teams that played in the last 30 days, then the rest.

**Expected gain, about +1,200 games a week.** The weak groups (deprecated, older, no season game) took
3,453 scrapes for about 830 games. At the played-within-30-days rate of 0.58, those slots yield about
2,000. Sighted teams come first, so the gain is higher while that pool lasts. The active-team slots freed
(about 0.08 games each) also become top-ups.

**Owner decisions (2026-11-30):**

- Plan all four changes together.
- The active-team cooldown is **7 days, counted from our own GotSport scrapes** (`team_scrape_log`), not
  from `last_scraped_at`. Changed to **6 days** by the owner later on 2026-11-30, after review (As built).
- Count **"a scored game this season, or within the last 75 days, whichever reaches further back"**, so
  that top-up does not run dry each August. This rule is identical to "this season" from Oct 15 through
  Jul 31. On 2025-08-01, "this season" alone would have admitted nobody. Last season only 4,982 teams had
  a scored game by Aug 8 and 36,260 by Aug 31. The 75-day bridge keeps 56,509 teams eligible on Aug 1.

## Pattern Survey

### Analogous Features

- **The selectors.** Newest definitions, resolved by function name across `supabase/migrations/`.
  - **`find_recently_active_teams`** is at
    `20261121000400_scrape_eligibility_reads_placeholder_team_name.sql:111-161`.
    - Signature: `(p_provider_id uuid, p_active_window_days integer DEFAULT 3, p_cooldown_hours integer DEFAULT 20, p_row_limit integer DEFAULT 2000)`.
    - Returns `TABLE(team_id_master uuid, team_name text, provider_team_id text)`.
    - `LANGUAGE sql STABLE`, security invoker, no `search_path`.
    - Games-first. CTEs `active_masters` (`:122`) and `resolved_masters` (`:141`) resolve merges with
      `LEFT JOIN team_merge_map` + `COALESCE`.
    - It returns the provider id carried on the game, not `teams.provider_team_id`. The reason is in
      `20260822000000:19-24`: of 295 merge survivors, 243 held more than one GotSport registration.
    - The cooldown is on `t.last_scraped_at` (`:152-153`).
    - Ends `ORDER BY t.team_id_master LIMIT p_row_limit`.
    - Granted to `authenticated, service_role` (`20260822000000:135`). PUBLIC is never revoked.
  - **`find_topup_teams`** is in the same file, `:254-313`.
    - Signature: `(p_provider_id uuid, p_cutoff timestamptz, p_row_limit integer DEFAULT 1000, p_offset integer DEFAULT 0)`.
    - Returns 7 columns, tied to `drain_queue._TEAM_KEYS`.
    - `STABLE SECURITY DEFINER SET search_path = ''`.
    - WHERE, in order: provider, `last_scraped_at < p_cutoff`, age, birth year, placeholder, then the
      canonical-eligibility-v1 block (`:286-301`).
    - Ends `ORDER BY t.last_scraped_at DESC NULLS LAST, t.team_id_master LIMIT find_topup_teams.p_row_limit OFFSET find_topup_teams.p_offset`.
    - REVOKE from `PUBLIC, anon, authenticated`; GRANT to `service_role`.
    - No `is_deprecated` filter. That was carried over from the PostgREST query it replaced
      (`20260827100200:10-11`).
  - **`find_stale_teams`** (`:163-200`) and **`find_discovery_teams`** (`:202-252`).
    `find_discovery_teams` is the model for a computed leading sort key:
    - an inner subquery over `public.teams tm` filters on cheap columns and sorts;
    - the outer query over alias `t` puts the placeholder clause first in its WHERE, then
      `AND ( -- canonical-eligibility-v1 …)`;
    - the outer query then repeats the same ORDER BY before the LIMIT.

    See `20260915130000:1-12` and the `supabase-pitchrank` skill section "A LIMIT stops no work below a
    full sort".
- **The canonical-eligibility-v1 predicate.** It is pasted byte-identically into stale (`:182-197`),
  discovery (`:232-247`) and topup (`:286-301`).
  - Its convention is `20260827100300:8-25`.
  - The guard tests find each copy with `ANCHORED_OPEN = re.compile(r"AND\s*\(\s*" + re.escape(ANCHOR))`
    (`tests/unit/test_scrape_activity_predicate.py:40`). A copy that is not preceded by `AND (` is
    therefore invisible to them.
  - The active-teams and yesterday-games selectors do not carry the predicate, by design.
- **`refresh_team_scrape_activity`**, at `20260827100100_refresh_team_scrape_activity.sql`. The
  `CREATE` is at `:32`, `RETURN QUERY SELECT v_changed, v_last;` at `:135`, `END;` at `:136` and `$$;` at
  `:137`; the REVOKE/GRANT is at `:140-141`.
  - Signature: `(p_after uuid DEFAULT NULL, p_batch_size integer DEFAULT 2000, p_dry_run boolean DEFAULT false) RETURNS TABLE (rows_changed integer, last_team_id uuid)`.
  - plpgsql, `SECURITY DEFINER SET search_path = ''`.
  - Keyset page over `teams`. The `sources` CTE gathers every deprecated id merged into each batch team
    (`:56-63`), only when that batch team is itself the canonical.
  - `game_rows` is a UNION of home and away rows carrying `g.id` (`:67-75`). When a merge pulls both
    endpoints of one game onto the same canonical team, the two arms are identical rows and the
    `UNION` collapses them. That is the only reason `game_row_count`'s `COUNT(*)` counts such a game
    once (comment `:64-66`; guard
    `test_refresh_counts_a_game_once_when_a_merge_pulls_both_endpoints_together`, `:490-496`).
  - `game_agg` computes `last_played_at`, `last_fixture_at` and `game_row_count`. `last_played_at` is
    the max scored `game_date` from any provider, excluded games included, with no upper bound. There are
    89 scored games dated after today in production on 2026-11-30.
  - `log_agg` counts non-error log rows.
  - The UPDATE is guarded by an `IS DISTINCT FROM` over a 4-tuple (`:121-130`).
  - The temp table is created `ON COMMIT DROP`, so it allows one call per transaction.
  - Script: `scripts/refresh_team_scrape_activity.py`. It prints exactly one `Updated: N` /
    `Would update: N` line.
  - Workflow cron: `19 12 * * 0` (weekly). The last four runs took about 1.5 minutes each.
- **The opponent-frontier logic lives only in Python** (`scripts/enqueue_opponent_frontier.py`):
  - `SOURCE_ID_RE` (`:84`);
  - `_sighting` (`:208-236`): the side `source_url` does not name is the revealed opponent;
  - `_game_skip` (`:192-205`): scored, not excluded, dated from the season start through today;
  - `own_scrape_status` (`:272-298`).

  Nothing in SQL parses `source_url` yet.
- **Callers.**
  - `scripts/drain_queue.py:258-338`, `_fetch_topup_teams`:
    - computes `cutoff` once from `_TOPUP_STALE_DAYS = 14` (`:245`);
    - pages with **`_TOPUP_PAGE_SIZE = 1000`** (`:246`) and OFFSET until the shortfall is filled or a
      page comes back empty;
    - skips ids it has seen or excluded, and re-filters with `_is_scrapeable_team`;
    - treats the RPC's order as final.
  - Clear Queue shortfall: `:667-683`.
  - `scripts/process_missing_games.py:647-693`, `process_topup_teams`: runs only when no pending row
    exists (`:613`), limit 40, and still requests a 1,000-row page.
  - `scripts/enqueue_active_teams.py`:
    - `DEFAULT_COOLDOWN_HOURS = 20` (`:52`);
    - payload at `:71-79`;
    - `--cooldown-hours` flag at `:128-133`;
    - its key is `SUPABASE_SERVICE_ROLE_KEY or SUPABASE_KEY` (`:137`). The workflow passes the service
      key.
  - `.github/workflows/enqueue-active-teams.yml:35-39`: the `cooldown_hours` input reads "(blank = 20)".
- **Writers of `team_scrape_log`.**
  - `process_missing_games` flushes imports (`:640`) before the log (`:641`).
  - `drain_queue` logs (`:784-786`) before its import subprocess (`:811-825`). A Clear-Queue team's own
    games therefore carry a `created_at` later than its own log row. Comparing the source page with the
    row's own registration excludes games read from the team's own page. For games read from another
    team scraped in the same batch, see "Reviewed and left as is".
  - A definitive 404 (`TeamNotFoundError`) logs `error` and advances `last_scraped_at`
    (`process_missing_games.py:529-542`).

### Reusable Utilities

- **SQL merge idioms:** forward via `LEFT JOIN team_merge_map … COALESCE`
  (`20261121000400:141-146`); reverse via refresh's `sources` CTE.
- **SQL season year:** `extract(year from (now() - interval '7 months'))::int`. All six selectors use it
  for the birth-year filter.
- **Test helpers** in `tests/unit/test_scrape_activity_predicate.py`:
  - `_newest_definition` (`:90-97`), which returns the path and the body;
  - `_create_statement` (`:79-87`), which returns header through closing `$$` and no REVOKE/GRANT;
  - `_predicate_blocks`;
  - `_executable`;
  - `_flat`.
- **SQL execution in CI:**
  - `tests/integration/conftest.py`, fixture `postgres_database` (stubs `anon`, `authenticated` and
    `service_role`);
  - `tests/integration/test_scheduled_jobs_check_sql.py`: one BEGIN/ROLLBACK per case, minimal stub
    tables;
  - `ci.yml` runs postgres:17 with `PROSPECTIVE_TEST_DATABASE_URL`.

### Convention Anchors

- **Replacing a function.**
  - Keep the identical argument list under `CREATE OR REPLACE` and restate every attribute.
  - Changing `SECURITY`, `SET search_path`, or a default's value (same type) is allowed.
  - Renaming an input parameter is refused, so `p_cooldown_hours` stays in hours.
  - Restate REVOKE/GRANT for locked-down functions.
- **Applying.** Migrations are hand-applied before the code that needs them merges, and recorded in
  `supabase_migrations.schema_migrations` under the **filename's version**. Every recent ledger row
  matches its filename (e.g. `20261124120100`). `.claude/agents/migration-reviewer.md` reviews migration
  PRs.
- **Guard tests to edit deliberately.** In `tests/unit/test_scrape_activity_predicate.py`:
  - `test_topup_consumes_every_parameter_it_declares` (`:357-370`) asserts
    `LIMIT find_topup_teams.p_row_limit`, `OFFSET find_topup_teams.p_offset` and
    `t.last_scraped_at < find_topup_teams.p_cutoff`;
  - `test_topup_orders_by_a_unique_tiebreaker` (`:373-376`);
  - `test_topup_order_is_the_scrape_index_walked_backwards` (`:379-402`);
  - `test_topup_returns_exactly_the_columns_the_scrape_path_reads` (`:405-412`);
  - `test_topup_is_locked_down_to_service_role` (`:415-421`);
  - the refresh tests (`:463-568`, exact 4-tuple at `:547`);
  - `GATED_FUNCTIONS` / `REVIVAL_FUNCTIONS` (`:31-32`);
  - the placeholder clause, exactly once per function (`:264-286`).

  Elsewhere:
  - `tests/unit/test_enqueue_active_teams.py:28-30` pins `20`;
  - `tests/unit/test_team_cleanup_apply_stage.py:907-909` prose names four refresh columns and "its
    Sunday cron".
- **Docs that state the current rules:**
  - `CLAUDE.md:722`, `:952` and `:976-981`;
  - `.github/workflows/clear-queue.yml:13`, which is already stale;
  - the `drain_queue.py` docstring (`:264-295`) and console text (`:677-680`);
  - `process_missing_games.py:647-653`;
  - `enqueue_active_teams.py:10-13,126-133,154`.

### Proposed Alignment

- **Active-teams:** keep the games-first shape and the signature, and compute the cooldown live from
  `team_scrape_log` resolved through `team_merge_map`. Measured against production 2026-11-30:

  | Query shape | Time |
  |---|---|
  | CTE + hash anti-join | 83 ms (a reviewer's re-run: 174 ms) |
  | Correlated `OR … IN (subquery)` | 41 s |

- **Top-up:** precompute the two new per-team signals in `refresh_team_scrape_activity` and run it daily.
  Reorder with `find_discovery_teams`' sorted-subquery shape, and keep the absolute-cutoff and
  unique-tiebreaker paging contract.

  | Prototype (read-only, production) | Time |
  |---|---|
  | Extended refresh, one 2,000-team page | about 0.92 s |
  | New top-up sort at OFFSET 20000, about 21.5K candidates | 3.3 s cold, 0.31 s warm |

## Decisions Made in Planning

Technical calls. The owner approved the plan's direction, the 7-day cooldown and the 75-day bridge.

- **Two new `teams` columns, written only by the refresh RPC**, with no index (consistent with
  `20260827100000`):
  - **`own_scraped_at timestamptz`**: the newest GotSport `success`/`partial` scrape of any id in the
    row's merge group (the row plus every id merged into it), from `team_scrape_log`.
    - Counting the whole group can only make it too new. That errs toward *not* calling a team sighted,
      never toward re-scraping a team just read.
  - **`sighted_at timestamptz`**: the newest `games.created_at` over the row's merge group among
    games that meet all of these:
    - `games.provider_id` is GotSport;
    - the game is scored on both sides and not excluded;
    - `game_date` runs from the season start through `CURRENT_DATE`, so future-dated scores are
      excluded;
    - **the team's side of the game carries this row's own registration**: `home_provider_id` when the
      team is home, `away_provider_id` when away, equal to the row's `provider_team_id`;
    - the GotSport id parsed from `source_url` `IS DISTINCT FROM` that registration, so the game came
      from another team's page, or from a page with no GotSport id.

    Keying the sighting to the row's own registration means top-up scrapes the registration that was
    actually sighted. It also excludes the team's own Clear-Queue imports without an alias lookup. For
    rows that are not GotSport, `sighted_at` stays NULL.
- **Tier 0 ("sighted")** is `sighted_at IS NOT NULL AND (own_scraped_at IS NULL OR sighted_at > own_scraped_at)`.
- **"Played" reads the existing `last_played_at`** (any provider, merge-resolved). It is unchanged and
  now refreshed daily. 89 future-dated scored games exist; capping the stored maximum would wrongly
  exclude a team that also has valid earlier results, so `last_played_at` is left as it is.
  - **Recent-play floor:** `last_played_at >= LEAST(make_date(c.yr, 8, 1), CURRENT_DATE - 75)`, which is
    the owner's 75-day bridge.
  - **Tier 1:** `last_played_at >= CURRENT_DATE - 30`.
  - **Tier 2:** everything else above the floor.
- **Deprecated rows leave top-up** (`is_deprecated = false`). They were 154 of 10,263 top-ups last week,
  at 0.29 games each. Their merge-group signals are not computed consistently, and their registrations
  are still reached by the active-team job, which returns the game's registration, and by the queue
  producers.
- **Two migrations.** Migration A adds the columns and extends the refresh. Migration B replaces the two
  selectors. Applying A changes no selector's behaviour, so the refresh can fill the columns and be
  checked before B switches the live drainers.
- **The refresh moves from weekly to daily** (`19 12 * * *`). Stale columns can only mis-order top-up;
  the 14-day `last_scraped_at` gate still keeps a just-scraped team out.
- **`find_recently_active_teams` becomes `SECURITY DEFINER SET search_path = ''`, locked to
  `service_role`.** `team_scrape_log` RLS denies `anon`/`authenticated`. Under the script's anon-key
  fallback (`enqueue_active_teams.py:137`), an invoker call would read no log rows and silently drop the
  cooldown; locking the function makes that call fail loudly instead. Only `scripts/enqueue_active_teams.py`
  calls it (grep-confirmed).
- **Tier boundaries use `CURRENT_DATE`, not `p_cutoff`.** A Clear-Queue walk that crosses midnight UTC,
  or overlaps the daily refresh, can shift teams between tiers. `_fetch_topup_teams` keeps paging until
  the batch is full and dedupes repeats, so the effect is that some teams are skipped for that one run.
  The batch is never short while candidates remain.
- **Within a tier, keep the existing order:** `last_scraped_at DESC NULLS LAST, team_id_master`.
- **IMP-229 is folded in and closed.** The lockdown tests are rewritten for three functions anyway.

### Reviewed and left as is (2026-11-30, round 1)

- **Decimal-form GotSport ids:** none are stored in `teams` or `team_alias_map` (0 and 0). The 6
  non-numeric `teams` ids are suffixed "merged"/"retired" markers or event-bracket labels. They match no
  game's side registration, so those rows keep `sighted_at` NULL.
- **404 teams re-queued by active-team:** today's 20-hour cooldown already admits a 404 team again the
  next day, and the job runs once a day, so the new rule is no more frequent.
- **Scrape-log insert failures:** a log outage makes active teams look unscraped. That is capped at the
  existing 2,000-row limit and loses no data.
- **An older-file import moving `last_scraped_at` backward:** the stamp writer already does this today,
  and this plan neither adds nor widens it.
- **Paging across a reorder:** see the tier-boundary decision above.

### Reviewed and left as is (2026-11-30, round 2)

- **False sightings within one Clear-Queue batch.** `drain_queue` logs each scrape before importing,
  so take two opponents, X and Y, scraped in the same batch. A game between them imported from Y's page
  is saved after X's log row, and X reads as sighted although its own scrape already returned that
  game. The cost is mis-ordering only: X can come back in tier 0 once its 14-day gate clears.
  `process_missing_games` logs after its imports and is not affected.

### Out of scope (mention, do not build)

- topping up a partly filled drainer batch;
- skipping ranking-excluded teams in active-team (backlog, `.turbo/improvements.md:2867-2872`);
- creating teams for unmatched opponents more often than weekly;
- cooldowns for `viewed_team` / `yesterday_game`;
- IMP-130.

## Setup

- **Where to work:** the worktree `C:\pitchrank-scrape-selection`, branch `feat/smarter-scrape-selection`,
  cut from `origin/main` at `ca74cc6a5`. This plan file is the only change on it.
- **Do not work in `C:\PitchRank`.** It is on an unrelated branch with staged work and far behind.
- **Before editing:**
  1. Run `git fetch`, then
     `git log --oneline HEAD..origin/main -- supabase/migrations scripts/drain_queue.py scripts/process_missing_games.py scripts/enqueue_active_teams.py scripts/refresh_team_scrape_activity.py tests/unit/test_scrape_activity_predicate.py tests/integration .github/workflows`.
  2. If anything is listed, run `git merge origin/main` (no rebase), then re-resolve each function's
     newest definition by name before copying it.
  3. `git status --short` must show nothing but this plan file.
- **Integration tests** need `PROSPECTIVE_TEST_DATABASE_URL` pointing at a local PostgreSQL. 16 and 17 are
  installed under `C:\Program Files\PostgreSQL\<v>\bin`; see the `supabase-pitchrank` skill, "Smoke a
  migration locally".

## Implementation Steps

1. **Migration A: `supabase/migrations/20261201120000_add_own_scrape_and_sighting_columns.sql`.**
   Both timestamps must sort after the newest existing migration at implementation time; adjust if
   needed. A's must sort before B's.
   - **Header.** What changes and why, citing Context. State that the signature is unchanged so no
     overload is created, and that A changes no selector, so it is safe to apply on its own.
   - **Columns.** `ALTER TABLE public.teams ADD COLUMN IF NOT EXISTS own_scraped_at timestamptz;` and the
     same for `sighted_at`. Each is nullable with no default, gets a `COMMENT ON COLUMN` stating its rule
     from "Decisions", and has no index.
   - **`public.refresh_team_scrape_activity`.** `CREATE OR REPLACE` with the identical signature and
     `RETURNS TABLE`, `LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''`. Copy the whole newest
     definition, `20260827100100:32-137`, through `RETURN QUERY SELECT v_changed, v_last;`, `END;` and
     `$$;`. Change only the following.
     - **New variables.** Declare `v_gotsport uuid`, set from `public.providers WHERE code = 'gotsport'`.
       Declare `v_season_start date := make_date(extract(year from (now() - interval '7 months'))::int, 8, 1)`.
     - **`batch`** also selects `t.provider_id` and `t.provider_team_id`.
     - **`game_rows`** also carries the following. Keep the `UNION`:
       - `g.provider_id`;
       - `g.created_at`;
       - `g.is_excluded`;
       - `g.source_url`;
       - the team's side registration: `g.home_provider_id::text` in the home arm and
         `g.away_provider_id::text` in the away arm, both as `side_pid`.
     - **`side_pid` makes the two arms of one game differ.** When both endpoints resolve to the same
       canonical team, the `UNION` no longer collapses them. So `game_agg` must compute `game_row_count`
       as **`COUNT(DISTINCT gr.game_id)`**. The `MAX(...)` aggregates are unaffected by the duplicate
       arm.
     - **Rewrite the comment at `:64-66`** to say the `DISTINCT` now does the counting.
     - `last_played_at`, `last_fixture_at` and `game_row_count` keep their current meaning: excluded
       games still count, and each game counts once.
     - **New CTE `own_scrape`:** per `canonical_id`, `MAX(l.scraped_at)` over `sources ⋈ public.team_scrape_log l`
       where `l.provider_id = v_gotsport AND l.status IN ('success','partial')`.
     - **New CTE `sighted`:** per `canonical_id`, `MAX(gr.created_at)` over `game_rows gr ⋈ batch b`
       (on `b.team_id_master = gr.canonical_id`) where all of these hold:
       - `b.provider_id = v_gotsport`;
       - `gr.provider_id = v_gotsport`;
       - `gr.home_score IS NOT NULL AND gr.away_score IS NOT NULL`;
       - `NOT gr.is_excluded`;
       - `gr.game_date BETWEEN v_season_start AND CURRENT_DATE`;
       - `gr.side_pid = b.provider_team_id`;
       - `substring(gr.source_url from 'gotsport\.com/teams/([0-9]+)') IS DISTINCT FROM b.provider_team_id`.
     - **The temp-table select** adds `own_scraped_at` and `sighted_at` through LEFT JOINs.
     - **Dry-run count and UPDATE** compare and SET the 6-tuple
       `(t.last_played_at, t.last_fixture_at, t.game_row_count, t.scrape_attempts, t.own_scraped_at, t.sighted_at)`
       with `IS DISTINCT FROM`, in today's form.
     - **Restate** the REVOKE/GRANT, and update the `COMMENT ON FUNCTION` to name six columns.
2. **Migration B: `supabase/migrations/20261201120100_scrape_selectors_read_own_scrapes_and_sightings.sql`.**
   - **Header.** What changes against `20261121000400`, and why. State that `find_recently_active_teams`
     changes security and grants on purpose, and that B must be applied only after A is applied and the
     refresh has run.
   - **`public.find_topup_teams`.** `CREATE OR REPLACE` with the identical signature, the same 7-column
     `RETURNS TABLE`, and `LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''`. Use the
     `find_discovery_teams` shape (`20261121000400:202-252`).
     - **Inner subquery** over `public.teams tm`, joined with the existing `c` year row source.
       - Filters, unchanged in text but with the alias `tm`: provider; `tm.last_scraped_at < find_topup_teams.p_cutoff`;
         age; birth year.
       - **New filters:** `tm.is_deprecated = false` and
         `tm.last_played_at >= LEAST(make_date(c.yr, 8, 1), CURRENT_DATE - 75)`.
       - **Projects** every column the outer query and the canonical block read: `team_id_master`,
         `team_name`, `provider_id`, `provider_team_id`, `age_group`, `birth_year`, `last_scraped_at`,
         `last_fixture_at`, `last_played_at`, `game_row_count`, `scrape_attempts`.
       - **Projects `scrape_tier`:**
         `CASE WHEN tm.sighted_at IS NOT NULL AND (tm.own_scraped_at IS NULL OR tm.sighted_at > tm.own_scraped_at) THEN 0 WHEN tm.last_played_at >= CURRENT_DATE - 30 THEN 1 ELSE 2 END`.
       - Ends `ORDER BY scrape_tier, tm.last_scraped_at DESC NULLS LAST, tm.team_id_master`.
     - **Outer query** over `) t`:
       - `WHERE NOT (t.team_name = 'Unknown team' OR t.team_name = 'unknown_' || t.provider_team_id)`.
         The placeholder clause moves here from the inner query, so it still appears exactly once.
       - Then `AND ( -- canonical-eligibility-v1 … )`, byte-identical to the other two copies. The
         `AND (` before it is what `ANCHORED_OPEN` needs.
       - Then `ORDER BY t.scrape_tier, t.last_scraped_at DESC NULLS LAST, t.team_id_master`.
       - Then `LIMIT find_topup_teams.p_row_limit OFFSET find_topup_teams.p_offset`.
       - Select only the 7 return columns.
     - **Comments.** Explain why the order no longer comes from `teams_provider_scrape_priority_idx`: the
       candidate set is about 25K, so sorting it is cheap. Explain the `CURRENT_DATE` boundaries and the
       75-day bridge (owner, 2026-11-30).
     - **Restate** the REVOKE/GRANT.
   - **`public.find_recently_active_teams`.** `CREATE OR REPLACE` with the identical argument list; only
     the `p_cooldown_hours` default changes, to `144` (planned as `168`; see As built). Use
     `LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''`.
     - Keep `active_masters` and `resolved_masters`, the age, birth-year and placeholder clauses (still
       exactly once), the returned game registration, and `ORDER BY t.team_id_master LIMIT find_recently_active_teams.p_row_limit`.
       Change only `public.`-qualification.
     - Replace the `t.last_scraped_at` cooldown (`:152-153`) with a CTE `recent_own`:
       `SELECT DISTINCT COALESCE(mm.canonical_team_id, l.team_id) AS master_id FROM public.team_scrape_log l LEFT JOIN public.team_merge_map mm ON mm.deprecated_team_id = l.team_id`,
       where `l.provider_id = find_recently_active_teams.p_provider_id`,
       `l.status IN ('success','partial')` and
       `l.scraped_at >= NOW() - make_interval(hours => find_recently_active_teams.p_cooldown_hours)`.
     - Add `AND NOT EXISTS (SELECT 1 FROM recent_own r WHERE r.master_id = t.team_id_master)`. Never
       write it as an `OR … IN (subquery)` join filter: that took 41 s.
     - Add `REVOKE EXECUTE ON FUNCTION public.find_recently_active_teams(uuid, integer, integer, integer) FROM PUBLIC, anon, authenticated;`
       and `GRANT EXECUTE ON FUNCTION public.find_recently_active_teams(uuid, integer, integer, integer) TO service_role;`.
3. **Active-team script and workflow.**
   - **`scripts/enqueue_active_teams.py`:**
     - set `DEFAULT_COOLDOWN_HOURS = 144` (`:52`);
     - update the module docstring (`:10-13`): the drainer takes 40 per run, and the cooldown counts only
       our own GotSport scrapes;
     - update the `--cooldown-hours` help (`:128-133`);
     - change the summary line (`:154`) to "not scraped by us in the last {h}h".

     Keep the flag in hours.
   - **`.github/workflows/enqueue-active-teams.yml:35-39`:** the input description becomes "(blank = 144,
     i.e. 6 days; counts only our own GotSport scrapes)". Preserve every other key, step and env var.
4. **Refresh cadence.**
   - **`.github/workflows/refresh-team-scrape-activity.yml:9`:** change `'19 12 * * 0'` to
     `'19 12 * * *'`, and update any "weekly" or "Sunday" wording in that file. Preserve
     `timeout-minutes`, env and steps.
   - **`scripts/refresh_team_scrape_activity.py`:** docstring only (six columns, daily). The output line
     is unchanged.
5. **Caller text.** No logic changes here.
   - **`scripts/drain_queue.py`, `_fetch_topup_teams` docstring (`:264-295`):** add the recent-play
     floor with the August bridge, the deprecated exclusion and the tier order. Drop the claim that the
     order is the index walked backwards. Keep the absolute-cutoff and tiebreaker paragraphs.
   - **Also update** `drain_queue.py`'s console text (`:677-680`) and `process_missing_games.py:647-653`.
   - **`.github/workflows/clear-queue.yml:13`:** replace the stale "oldest-scraped first, skipping teams
     scraped in the last 7 days" with the real rule.
6. **Unit guard tests: `tests/unit/test_scrape_activity_predicate.py`.** Rewrite these deliberately.
   - **Replace** `test_topup_orders_by_a_unique_tiebreaker` and
     `test_topup_order_is_the_scrape_index_walked_backwards` with assertions on the `_executable`/`_flat`
     body:
     - the inner ORDER BY and the outer ORDER BY name the same keys in the same order. Inner:
       `scrape_tier, tm.last_scraped_at DESC NULLS LAST, tm.team_id_master`. Outer: the `t.` form;
     - the inner query carries `tm.is_deprecated = false`, the `LEAST(make_date(c.yr, 8, 1), CURRENT_DATE - 75)`
       floor, and the tier `CASE` reading `sighted_at`, `own_scraped_at` and `last_played_at`.
   - **`test_topup_consumes_every_parameter_it_declares` (`:357-370`):** change only its cutoff assertion
     to `tm.last_scraped_at < find_topup_teams.p_cutoff`, matching the inner query. Keep its
     `LIMIT find_topup_teams.p_row_limit` and `OFFSET find_topup_teams.p_offset` assertions.
   - **Keep unchanged and passing:** the column-tie test, the canonical-copy tests (three copies,
     identical, OR-joined) and the placeholder-once test.
   - **Refresh tests:**
     - `test_refresh_counts_a_game_once_when_a_merge_pulls_both_endpoints_together` (`:490-496`) also
       asserts `COUNT(DISTINCT gr.game_id)`;
     - the 6-tuple in both comparisons and in the SET list (`:547`);
     - `own_scrape` filtered to the GotSport provider and `('success','partial')`;
     - `sighted` keyed on `side_pid = b.provider_team_id` and on the source id
       `IS DISTINCT FROM b.provider_team_id`;
     - `sighted` bounded by `CURRENT_DATE`.
   - **IMP-229, for `find_topup_teams`, `refresh_team_scrape_activity` and `find_recently_active_teams`:**
     - In the newest defining migration, after its `CREATE`, assert exactly one full-signature
       `REVOKE EXECUTE … FROM PUBLIC, anon, authenticated;` and exactly one
       `GRANT EXECUTE … TO service_role;`, each matched through its closing `;` against `_executable`
       text.
     - Assert that no other GRANT naming the function appears **in the rest of that file or in any
       later file**.
     - Parse every `GRANT`/`REVOKE … ON FUNCTION` statement through its terminating `;` and check
       **every** function it lists. The repo groups targets across lines (`20261116000000:270-275`), so
       a protected function can appear second in a list.
   - **Active-team assertions:** `find_recently_active_teams` no longer reads `t.last_scraped_at` and does
     read `public.team_scrape_log`. `REVIVAL_FUNCTIONS` still rejects the canonical predicate in it.
   - **`tests/unit/test_enqueue_active_teams.py:28-30`:** expect `144`.
   - **`tests/unit/test_team_cleanup_apply_stage.py:907-909`:** the prose becomes "daily cron, six
     columns". First check whether any test there parses that workflow's cron or its timing against the
     apply week, and keep it true for a daily cron.
7. **New integration test: `tests/integration/test_scrape_selection_sql.py`.** Mirror
   `test_scheduled_jobs_check_sql.py` (fixture `postgres_database`, one BEGIN/ROLLBACK per case).
   - **Setup per module:**
     - Create minimal stub tables for what migrations A and B read: `providers`, `teams` (pre-A columns
       only, so A's `ALTER` runs), `games`, `team_merge_map`, `team_scrape_log` and `ranking_history`.
     - Resolve each of the three functions' newest defining migration by name, the way
       `_newest_definition` does; import or factor it rather than naming files.
     - Execute each distinct file **whole**, so its own REVOKE and GRANT run.
   - **Dates come from the database:** read `SELECT CURRENT_DATE` and derive the season start and the
     75-day floor from it with the migration's rule. Do not use the Python clock.
   - **One refresh call per case.** Its temp table is `ON COMMIT DROP`.
   - **Fixtures:** one row per conjunct, each violating exactly one.
     - **Refresh, `own_scraped_at`:**
       - an `error` row is ignored;
       - a log row for another provider is ignored;
       - a merged-away id's GotSport row counts for the survivor;
       - the newest wins.
     - **Refresh, `sighted_at`.** Each of these is ignored:
       - a game whose `source_url` is the row's own registration;
       - a game where the team's side carries another registration;
       - a game for another provider;
       - an unscored game;
       - a game with one side's score NULL;
       - an excluded game;
       - a game before the season start;
       - a game after `CURRENT_DATE`.

       These count:
       - a game from another team's page whose team side equals the row's registration;
       - a game whose `source_url` is an event-schedule URL with no `/teams/<id>`
         (`src/scrapers/gotsport.py:3109`), so its parsed id is NULL;
       - a game stored under a merged-away id of the survivor whose team side carries the
         **survivor's** `provider_team_id`.

       Also ignored: a game for a **non-GotSport team row** whose `provider_team_id` equals a GotSport
       game's side registration. This fixture is what fails if the `b.provider_id = v_gotsport` filter is
       dropped.
     - **Refresh, `game_row_count`:** one game whose home and away ids both resolve to the same survivor,
       with different side registrations, gives `game_row_count = 1`.
     - **Top-up.** These are absent:
       - a row whose last game is before the floor (dated floor − 1);
       - a deprecated row;
       - a row inside the 14-day cutoff.

       Present: a row whose last game is **exactly on the floor**. The test computes the floor itself
       from the database date: `min(Aug 1 of that date's season, date − 75 days)`, where the season
       starts Aug 1 of `date.year` from August on, otherwise of `date.year − 1`.

       Ordering:
       - tiers come back 0, then 1 (a game at `CURRENT_DATE − 2`), then 2 (`CURRENT_DATE − 40`, which is
         always above the 75-day floor);
       - NULL `sighted_at` is not tier 0;
       - `sighted_at` older than `own_scraped_at` is not tier 0;
       - NULL `own_scraped_at` with `sighted_at` set is tier 0.

       Paging: two OFFSET pages are disjoint and together equal one large page.
     - **Active-team:**
       - an own GotSport scrape 6 days ago excludes the team;
       - 8 days ago includes it;
       - an `error` scrape does not block;
       - another provider's row does not block;
       - a scrape under a merged-away id blocks the survivor;
       - a fresh `last_scraped_at` with no log row does not block;
       - an eligible survivor whose recent game is stored under a merged-away id with a different
         registration comes back with the survivor's UUID **and the game-side registration**, not the
         survivor's `provider_team_id`.
     - **Grants**, for all three functions:
       - `has_function_privilege` is false for `anon` and `authenticated`, and true for `service_role`;
       - a call under `SET ROLE service_role` succeeds;
       - a call under `SET ROLE anon` raises a permission error.
8. **Docs.**
   - **`CLAUDE.md:722`:** the refresh runs "Daily 12:19 UTC" and recomputes six columns, including our
     own last GotSport scrape and the newest sighting.
   - **`CLAUDE.md:952`:** "Teams that played in the last 3 days and that we have not scraped ourselves in
     6 days".
   - **`CLAUDE.md:976-981`:** the top-up rule, covering:
     - the recent-play floor with the August bridge;
     - no deprecated rows;
     - the order: sighted, then played within 30 days, then the rest, all past the 14-day gate.
   - **`.claude/skills/merging-duplicate-teams/SKILL.md:947-953` and `references/pipeline-gotchas.md:63-75`:**
     their merge claims stay true. Add that the active-team cooldown also resolves merges.
9. **Backlog.** Close IMP-229:
   - set `- **Status**: done` and add `- **Refs**: feat/smarter-scrape-selection`;
   - cut the entry by hand into `.turbo/improvements-archive.md`, without the sweep script.

## Verification

- **Unit tests:**
  `python -m pytest tests/unit/test_scrape_activity_predicate.py tests/unit/test_enqueue_active_teams.py tests/unit/test_drain_queue_topup.py tests/unit/test_process_missing_games_topup.py tests/unit/test_team_cleanup_apply_stage.py`.
- **Integration test.** With `PROSPECTIVE_TEST_DATABASE_URL` set to a local server, run
  `python -m pytest tests/integration/test_scrape_selection_sql.py`. It must run, not skip.
- **Full gate:** then the full CI gate from `CLAUDE.md`, "Reproducing the CI gate locally".
- **Mutation checks.** Revert each conjunct on its own and confirm the named new test fails, by test
  name:
  - the recent-play floor, including `>=` changed to `>`;
  - `is_deprecated`;
  - each tier condition;
  - `side_pid = provider_team_id`;
  - the source-page comparison, including `IS DISTINCT FROM` changed to `<>`;
  - the `CURRENT_DATE` bound;
  - `COUNT(DISTINCT …)`;
  - the `status IN` filter;
  - each of the GotSport provider filters (`b.provider_id`, `gr.provider_id`, the log's);
  - the `COALESCE` in `recent_own`;
  - the active-team returned registration (`rm.provider_team_id` changed to `t.provider_team_id`);
  - each REVOKE.

  Confirm the IMP-229 guard fails for each of these:
  - an extra `GRANT … TO authenticated` added to migration B;
  - a new later migration whose grouped `GRANT EXECUTE ON FUNCTION <other>(…), public.find_topup_teams(…) TO authenticated;`
    lists the protected function second.
- **Local migration smoke.** On a throwaway cluster (see the `supabase-pitchrank` skill), apply the
  migrations the three functions build on, then A and B, twice. Both must be idempotent, and the default
  change from 20 to 144 must be accepted. Check `has_function_privilege` for all three functions.
- **Production rollout.** Do this only after every review that can change the SQL. Each step must pass
  before the next.
  0. **Before anything is applied.** In the scratchpad:
     - record `proacl` for all three functions;
     - write **rollback A**: the refresh statement from `20260827100100:32-149` (CREATE, REVOKE/GRANT,
       COMMENT), plus
       `DELETE FROM supabase_migrations.schema_migrations WHERE version = '<A version>';`.

       Restoring the old writer leaves the two new columns in place and unread. The next scheduled
       refresh rewrites the four existing columns with the old logic.
     - write **rollback B**: the `find_recently_active_teams` statement from `20261121000400:111-161` and
       the `find_topup_teams` statement with its REVOKE/GRANT from `:254-313`, and its
       `COMMENT ON FUNCTION` from `20260827100200:70-73` (B replaces the comment), plus
       `DELETE FROM supabase_migrations.schema_migrations WHERE version = '<B version>';`.
       - `CREATE OR REPLACE` keeps the ACL that B left, so `service_role` keeps EXECUTE and PUBLIC is
         not reopened. The pre-B invoker body works for `service_role`, which bypasses RLS.
       - After any rollback, compare `proacl` with what B left.
  1. **Apply migration A.**
     - Run the file through `mcp__supabase-write__execute_sql`, then insert its ledger row:
       `INSERT INTO supabase_migrations.schema_migrations (version, name) VALUES ('<filename version>', '<filename name>')`.
     - Confirm with `mcp__supabase__list_migrations` that the version equals the filename's.
     - Confirm both columns exist and are nullable, and that the refresh's `prosecdef`, `proconfig` and
       `proacl` match the step-0 record.
  2. **Run the refresh.**
     - Just before dispatching, note the time `T0`.
     - Dispatch `refresh-team-scrape-activity.yml` on main. The script is unchanged and the signature is
       the same. It must print one `Updated: N` line, and each page must stay well inside 8 s (the
       prototype took about 0.92 s). If it fails partway, run rollback A.
     - Check from the data, not from the run status.
       - **Tier counts.** Count the candidates by tier, using the inner query and tier `CASE` from
         migration B (`20261201120100`), which adds the one-day sighting margin (As built): provider,
         cutoff `now() - 14 days`, age, birth year, not deprecated, the recent-play floor, and the
         placeholder clause. Expect about 3,865 / 12,022 / 8,191, the 2026-11-30 measurement, which had
         no margin, did not resolve merges and used GotSport games only; tier 0 should come out a few
         percent lower.
       - **`own_scraped_at`.** It must be non-NULL for every team holding a GotSport success/partial log
         row with `scraped_at < T0`. Rows logged after `T0` belong to the next refresh.
       - **`game_row_count`.** For teams with a game whose two endpoints resolve to the same survivor, it
         must equal the number of distinct game ids.
  3. **Benchmark before switching.**
     - Run B's two selector bodies through `mcp__supabase__execute_sql` the way the `supabase-pitchrank`
       skill prescribes for a `SECURITY DEFINER`/`SET` function: as a `PREPARE`d statement under
       `SET plan_cache_mode = force_generic_plan`, then `EXPLAIN (ANALYZE, BUFFERS) EXECUTE …`, twice
       each.
       - Pass the GotSport provider id as a literal; `EXECUTE` refuses subquery arguments.
       - Use cutoff `now() - interval '14 days'` and **`p_row_limit` 1000** (the drainers' real page
         size), at OFFSET 0 and OFFSET 20000, and the active-team body at 144 hours.
     - Reviewer measurements on 2026-11-30, with the two new columns stubbed NULL: active-team 143 ms,
       top-up at OFFSET 20000 1.47 s. A cold run near 8 s is a stop.
  4. **Apply migration B the same way**, with its ledger row and a version check.
     - **Catalog:** `prosecdef = true` and `proconfig = {search_path=""}` for both selectors, and `proacl`
       holds only `postgres` and `service_role` for all three functions.
     - **Full-list check.** Through `mcp__supabase-write__execute_sql`, run
       `SELECT … FROM public.find_topup_teams(<gotsport id>, <cutoff>, 100000, 0) WITH ORDINALITY AS r(…, pos)`,
       joined to `teams` in the same statement. Require:
       - at least one row;
       - every row not deprecated, past the cutoff, and above the floor;
       - tiers non-decreasing by `pos`;
       - tier counts close to the step-2 counts. The canonical block removes nothing once the floor
         holds (B's header), so a gap comes from scrapes and the 14-day cutoff moving between steps.
     - **First page.** The `p_row_limit 1000, p_offset 0` page must equal the first 1,000 rows by `pos`.
     - **Timed calls through the drainers' path.** From a scratchpad script that loads `C:\PitchRank\.env`
       and calls `supabase.rpc("find_topup_teams", {...}).execute()` with the service key, time
       `p_row_limit` 1000 at offsets 0 and 20000. Each must return well under 8 s. This exercises the
       PostgREST session and its 8 s limit, which the management connection does not have.
     - If any check fails, run rollback B.
  5. **Dry run the active-team script.** Run `python scripts/enqueue_active_teams.py --dry-run` from the
     branch with the service key. On 2026-11-30 the 7-day version of the own-scrape rule cut 1,975 candidates to
     599; expect a few more at 6 days. Spot-check that none has a GotSport success/partial log row in the
     last 144 hours.
  6. **Merge the PR** (default, cron, text, tests) only after steps 1–5. Until it merges, main passes
     `p_cooldown_hours = 20`, which now means a 20-hour own-scrape cooldown. That is harmless. Main
     also still runs the refresh only on Sundays, so merge soon after step 4; if the merge slips more
     than a couple of days, dispatch `refresh-team-scrape-activity.yml` by hand in the meantime.
- **One week after ship.** Re-run the 2026-11-30 report's attribution method on scrapes from the ship
  date. Report each of these:
  - GotSport scrapes per day;
  - top-up scrapes per day;
  - drainer runs that scraped fewer than 40;
  - new GotSport games per day;
  - top-up games per scrape, against 0.60;
  - the share of active-team scrapes under 3 days after the team's own previous scrape, against 61%;
    expect about 0.

  These show whether the gain came from yield or from volume. The counting rules will be designed against
  the real post-change data when the comparison runs.

## Context Files

- `supabase/migrations/20261121000400_scrape_eligibility_reads_placeholder_team_name.sql`: the newest
  `find_recently_active_teams`, `find_topup_teams` and `find_discovery_teams` (the sorted-subquery and
  outer-WHERE shape).
- `supabase/migrations/20260827100100_refresh_team_scrape_activity.sql`: the body to extend, with its
  `sources` CTE and `ON COMMIT DROP` temp table.
- `supabase/migrations/20260822000000_resolve_merges_in_scrape_enqueue_rpcs.sql:15-30`: why a scrape must
  use the registration that was actually seen.
- `scripts/drain_queue.py` (`_fetch_topup_teams`, `_TEAM_KEYS`, `_TOPUP_PAGE_SIZE`, `_is_scrapeable_team`)
  and `scripts/process_missing_games.py` (`process_topup_teams`): the top-up callers.
- `scripts/enqueue_active_teams.py`: the cooldown caller.
- `scripts/enqueue_opponent_frontier.py` (`_sighting`, `_game_skip`, `own_scrape_status`): the Python
  statement of the rules this SQL mirrors.
- `tests/unit/test_scrape_activity_predicate.py`: every guard to edit, plus `ANCHORED_OPEN` at `:40`.
- `tests/integration/test_scheduled_jobs_check_sql.py` and `tests/integration/conftest.py`: the
  SQL-execution test pattern.
- `.claude/skills/supabase-pitchrank/SKILL.md`: the 8 s budget, LIMIT below sort, local smoke, and
  applying migrations.
