---
status: done
spec: .turbo/specs/band-shifted-provider-ids.md
---

# Plan: Report-only import hold

## As built (2026-12-15)

- Built on origin/main `d4531f519`, after #1551 had changed `src/utils/reused_provider_ids.py` and the
  audit script. The audit helpers this plan reuses kept their signatures, about 27-62 lines further
  down than the line numbers cited below.
- `scripts/summarize_tgs_band_shift_holds.py` does not set the httpx level itself. It imports the hold
  script, which sets it, so a line of its own was redundant: the mutation that removed it survived
  every test. The hold script's level is checked in a fresh interpreter
  (`test_importing_the_step_quiets_the_http_client_s_request_log`), because other scripts the suite
  imports quiet httpx too, so an in-process check passes with the line gone.
- `_read` in the hold script calls the audit's `page`, which already retries a transient failure; it
  does not wrap it in `retrying` a second time.
- Code review (seven reviewers) changed these from the steps below:
  - A merge map that keeps failing raises `ReadFailed` (one message to stderr, exit 1), not
    `SystemExit`.
  - `distance` calls a single year's reading "uncertain" only when its two possible bands fall in
    different categories (owner, 2026-12-15). A u14 team named "Club 2015 Boys" is "two or more
    younger" either way.
  - The stored-age reading is `stored_age_bands` in `src/utils/reused_provider_ids.py`, beside
    `age_group_bands`, where the next plan's cards can import it.
  - `held_games.csv`, `id_report.csv` and `shard.json` record the mode as `report` or `hold`.
  - Every column of `held_games.csv` and `id_report.csv` goes through `write_rows`'s spreadsheet
    escaping, and the weekly summary reads both back through `fix_band_cohorts.csv_unsafe`.
  - The summary checks `id_report.csv`'s header exactly, and `held_games.csv`'s by its trailing hold
    columns plus the scrape columns the step requires, since that file leads with the scrape's own
    columns.
  - Last season's evidence is read once for every mismatched team, in batches of 100, rather than
    per team. The stored copies are indexed by date and pair once.
  - The step summary escapes provider text, so a team name cannot add a link or a table row.
  - `--out-dir` defaults to `data/band-shift-hold`, which is gitignored. The workflow still passes
    `band-shift-hold`.
  - `ARTIFACT_NAME` sits beside `ARTIFACT_PATTERN` in the hold script. The workflow test pins it to
    the upload step's name, and pins the summary's step names to the import job.
  - The weekly summary refuses a shard whose id report does not list exactly the ids, with the same
    fixture counts, that its held games hold.
  - It accepts `--seed-run` only for scheduled runs from the last 60 days.
  - It tries the workflow-file read up to three times.
  - It escapes every text column of `held_fixtures.csv`.
  - The test doubles extend `tests/unit/test_second_squad_guard.py`'s `_Query`. The audit test's
    double binds its own module's tables and row cap.
- Verification:
  - The listed tests and every test file touching the changed modules or scanning workflows passed
    (1,302 before review; 297 in the four new and changed files after). The CI lint paths are clean.
  - 53 of 53 mutations were killed, each by the new test meant to catch it, using a harness kept
    outside the repo. That covers the plan's list and the coverage reviewer's survivors, including the
    three `has_switched` conditions one at a time.
- Read-only production smoke, 2026-12-15:
  - Ran on shard 0 of chain link 4301-4600, 34,195 rows, in one process behind a GET/HEAD-only guard.
    All 1,994 requests were GETs.
  - `import.csv` was byte-identical to the scrape, and `shard.json` read `report`.
  - It would hold 1,929 of 15,617 in-scope fixtures, across 231 TGS ids: 210 one band younger, 10 two
    or more younger, 11 older. It listed 72 ids as mismatch without a switch shown.
  - Three held ids were checked by hand. Each played its linked team's band last season and a
    younger band this season.

## Context

At the Aug 1 rollover some clubs hand every TGS team id to the next-younger squad. The TGS import
keeps filing the new squad's games on last season's team, because it trusts an id match without an
age check. Scorpions SC (MA) boys had 17 ids shift and 108 games land on the wrong rows before a hand
fix on 2026-12-15.

This plan adds a step to the weekly TGS workflow. The step finds games whose TGS id has switched
squads: TGS's current name for the id states a band the linked team does not hold, and the id's games
last season were against the team's band. Once switched on, the step keeps those games out of the
import. It ships report-only: it lists what it would hold and passes every game through, so the owner
can read two complete weeks of counts first. Switching holding on, and releasing ids whose card the
owner declined, belong to the next plan (`band-shifted-provider-ids-02-band-shift-cards`), because
both need the weekly cards.

Owner decisions during refinement (2026-12-15): Actions output names teams but never prints a TGS
id, as CLAUDE.md requires of a public repo, while the uploaded files keep the ids; and the weekly
10-game crossing count covers teams on a public board only.

Baseline: every path and line number below was read from origin/main `6cbb11d62` (2026-12-14). The
`C:\PitchRank` checkout was 113 commits behind it when this plan was written. Implement from a branch
cut from current `origin/main`, and re-check the cited line numbers there.

## Pattern Survey

### Analogous Features

- `scripts/build_mlsnext_kitman_games_csv.py` is the closest existing pre-import hold.
  - `hold_reason(game, squads, links, since, today, moved) -> str` (:97) returns `""` when a game
    passes.
  - `build_rows` (:116) returns `(rows, held)`, where each held row is `{**game, "hold_reason": why}`.
  - `main` (:257) writes `import.csv` and `held_games.csv`. The held file's columns are the input
    columns plus `hold_reason` (:281).
  - It ends by printing one counts line (`games_added= already_stored= held= ...`).
  - `stored_games` (:198) counts hidden games too.
- `scripts/build_modular11_ea_games_csv.py` follows the same shape.
  - `unstored_rows` (:147) keys a fixture by `(date, frozenset(teams))`.
  - `impact` (:190) and `_stored_games` (:124) count every stored row from the last 365 days, with no
    scored, excluded or metadata filter. That is not how the ranking run reads games, so neither can
    supply the R19 counts.
- `.github/workflows/mlsnext-kitman-scraper.yml` is the workflow analog.
  - Its upload and summary steps run under `if: always()`.
  - It writes its summary to `$GITHUB_STEP_SUMMARY`.
  - Any step that pipes into `tee` sets `set -euo pipefail`.
- `scripts/extract_and_import_tgs_teams.py` is the closest existing reader of the TGS CSV.
  - `SIDES` (:63-66) is `(("team_id","team_name","club_name","team_name_age"), ("opponent_id","opponent_name","opponent_club_name","opponent_name_age"))`.
  - `_game_id(value)` (:101) normalizes `501.0` to `501`, as the import's loaders do.
  - `extract_teams` (:156) keeps each id's newest name, comparing `game_date >= team.last_date`.
  - `alias_rows` (:249) reads aliases 100 at a time with `.in_("provider_team_id", ...)`.
  - `tgs_linked_teams` (:266-271) does `MergeResolver(supabase); load_merge_map(); if merges.version == MERGE_MAP_LOAD_FAILED: raise SystemExit(...)`.
  - `main` (:412) reads the TGS `providers.id` with `.eq("code", ...)`.
- `scripts/audit_reused_provider_ids.py` is a read-only measurement of the same rule.
  - `Reader.games_of` (:269) reads both master-id columns.
  - `Reader.alias_owners` (:331) reads approved aliases by `in_` on `provider_team_id`.
  - `View.family` (:440) returns the survivor and every row merged into it, through a chain resolver.
  - `fixtures_of(view, games, family, provider_id, provider_code)` (:654) keeps the side whose
    `{side}_provider_id` is the id, and takes the opponent's name from the resolved opponent's
    `teams.team_name`.
  - `build_case` (:740-743) detects a compound alias by splitting on `;`.
  - `TgsStatements.event` (:563) gives the newest name per id.
- `scripts/reconcile_tgs_scores.py` lines up a stored game regardless of which side is home.
  - `_game_key(row)` (:251) is `(game_date, provider_id, frozenset(home_provider_id, away_provider_id))`.
  - `_on_sides_of(row, other)` (:245) lines up scores whichever way round the two rows are stored.
  - Together they are the existing "same date, scores and both TGS ids, either orientation" key.
- `scripts/check_scheduled_jobs.py` already reads the TGS chain's runs from Python.
  - `github(path)` (:634) calls `gh api` with retries and raises `SourceUnreadable`.
  - Supporting helpers: `runs_query(event, since, *, bot=False)` (:662), `_paged` (:670),
    `list_runs(file, query)` (:689) and `run_jobs(run, jobs_cache)` (:697), which returns jobs with
    their `steps` and each step's `conclusion`.
  - `REPO` (:81).
  - `IMPORT_SCRIPT = scripts/(import_[a-z0-9_]+)\.py` (:253) would treat any new `scripts/import_*.py`
    as an importer, so the new script must not be named `import_*`.
- `.github/workflows/tgs-score-reconcile.yml:86-89` downloads a run's artifact with
  `gh run download <id> --name ... --dir ...`. No Python script downloads artifacts today.
- `scripts/report_double_stored_games.py:123,153-167` builds markdown in `summarize() -> str` and
  appends it through `--summary-file "$GITHUB_STEP_SUMMARY"`.

### Reusable Utilities

- `src/utils/reused_provider_ids.py`:
  - Constants: `MIN_FIXTURES = 2`, `RATIO = 3` (:33-34), `YOUTH_AGES = range(7, 20)` (:38),
    `_SPACED_U_AGE` and `_join_spaced_u_age` (:51, :341).
  - `Fixture` (:128): `row`, `provider_team_id`, `opponent`, `opponent_name`, `own_score`,
    `opponent_score`, `excluded`, and the `.scored` property.
  - Band helpers: `band_of_age(age, season) -> int` (:316); `age_group_bands(age_group, season) -> frozenset`
    (:320), where u18/u19 give two bands and an unreadable label gives an empty set; and
    `_single_u_age(name) -> Optional[int]` (:331), which returns `None` when the name holds two
    different U-ages and does not range-check.
  - `name_band(name, season, *, u_age_counts)` (:345) lets a band beat a U-age without checking that
    they agree. It stays unchanged.
  - `fixture_bands(fixtures, first, last, season) -> dict` (:363) gives one entry per
    `(day, opponent)`, played games only. A U-age counts only for days on or after `date(season, 8, 1)`.
  - Vote helpers: `count_votes(bands, for_a, for_b) -> (a, b)` (:378) and `season_band` (:385).
  - `_name_and_band_checks` (:540-559) votes T's bands against the provider band only. R4 votes them
    against every other band.
  - Imports `calculate_age_group_from_band` and `extract_band_birth_year` (:26).
- `src/utils/team_utils.py`:
  - `extract_band_birth_year(team_name, current_year=None)` (:94) returns aged-out bands too.
  - `calculate_age_group_from_band(younger_year, current_year=None)` (:125) returns `None` outside 7-19.
- `src/tournaments/cohort_labels.py:128`: `read_label(label, *, season=None) -> LabelReading`, with
  `birth_years` (a band counts as its younger year), `has_u_age` and `cohorts`. A season pair
  (`2025-26`) reads as no age (`_year_run`, :213-230).
- `src/utils/second_squad_guard.py:117`: `season_start_for(day: date) -> date`.
- `src/utils/merge_resolver.py`:
  - `MergeResolver(client)`, `load_merge_map()` (:54), which sets `version` to `"error"` on failure,
    `resolve(team_id)` and `get_deprecated_teams()` (:222).
  - `src/rankings/data_adapter.py:23` defines `MERGE_MAP_LOAD_FAILED = "error"`.
  - The ranking loader expands a team's family the same way at `data_adapter.py:578-587`:
    `{d for d in get_deprecated_teams() if resolve(d) in canonical}`.
- `src/utils/provider_ids.py`: `clean_provider_id`, `is_blank_provider_id`.
- `src/etl/enhanced_pipeline.py`:
  - `EnhancedETLPipeline._is_empty_score` (:1308).
  - The alias cache (:260-266) splits compound `;` aliases, and the first alias loaded wins.
- `scripts/find_cross_provider_duplicates.py`: `get_client()` (:146), `batched(seq, n=100)` (:169).
- `scripts/audit_reused_provider_ids.py`:
  - Read helpers: `retrying` (:206, three tries on transient httpx errors), `page` (:216),
    `keyset` (:220).
  - Ranking helpers: `eligible_counts(games, meta, merge_map, excluded)` (:1539), `team_meta(sb)` (:1563),
    `expanded_exclusions(excluded, merge_map)` (:1574), `ranking_loader(sb, today)` (:1697) and
    `ranking_exclusions(sb)` (:1711).
  - `Changes(sides, hidden, unmerged, new_teams)` (:1509) and `crossings(sb, today, loader, exclusions, changes) -> (rows, seen, disagree)`
    (:1582). `crossings` counts teams on a public board crossing `GlickoConfig.MIN_GAMES_PROVISIONAL`
    once `changes` are applied, and raises if its recount disagrees with the ranking loader.
  - Output helpers: `write_rows(path, fields, rows, text_fields)` (:1908) and `today_utc()` (:1976).
- `src/etl/glicko_config.py:291`: `GlickoConfig.MIN_GAMES_PROVISIONAL = 10`. Do not use
  `v53e.py:136`, which is 9.

### Convention Anchors

- **TGS scrape CSV** (`scripts/scrape_tgs_event.py` `REQUIRED_COLUMNS` :47-80):
  - Columns: `provider, scrape_run_id, event_id, event_name, schedule_id, age_year, age_group,
    team_name_age, opponent_name_age, gender, team_id, team_id_source, team_name, club_name,
    opponent_id, opponent_id_source, opponent_name, opponent_club_name, state, state_code, game_date,
    game_time, home_away, goals_for, goals_against, result, venue, source_url, scraped_at`.
  - `schedule_id` is the TGS flight id.
  - Each game is written twice, once from each side. Blank scores stay as `""`. Undated and future
    rows are dropped.
  - The file is `data/raw/tgs/tgs_events_<start>_<end>_<ts>.csv`.
- **Importer** (`scripts/import_games_enhanced.py`): `stream_games_csv` (:70) and `load_games_csv`
  (:146) read columns by name, so extra columns are ignored.
- **The import job** (`.github/workflows/tgs-event-scrape-import.yml`):
  - "Find scraped CSV file" (:311, `id: find_csv`). Outputs `csv_file`, `game_count` (CSV lines − 1,
    that is perspective rows) and `has_games`.
  - "Import Games" (:333):
    - `if: ${{ steps.find_csv.outputs.has_games == 'true' && env.TGS_SKIP_IMPORT != 'true' && env.AGE_ROLLOVER_FREEZE == 'false' }}`.
    - env `CSV_FILE: ${{ steps.find_csv.outputs.csv_file }}`.
    - Runs `python scripts/import_games_enhanced.py "$CSV_FILE" tgs --stream ...`.
  - "Drop import marker" (:354) and "Upload import marker" are gated on the same `find_csv` outputs.
    Those markers feed finalize's "Check for any imported shard" → `ANY_IMPORTED` → the final link's
    end-of-range `::error::`.
  - "Upload logs" and "Report shard results" run under `if: always()`.
  - The import job runs even after match-teams fails.
  - Every chain link spans ≥150 events, so it runs 5 shards.
  - Steps run as `bash -e` with no pipefail.
- **Workflow tests**:
  - `tests/unit/test_tgs_workflow_chain.py` provides `_workflow()`, `_step(job, name)`,
    `_run(script, env, cwd, record=())` (a recording `gh` both as a function and first on PATH),
    `_outputs(path)`, and the `_bash_sees_the_callers_environment` skip.
  - `tests/unit/test_tgs_workflow_match_job.py` adds a failing `python()` function and pins `if:`
    strings literally.
- **Test doubles**:
  - `tests/unit/test_second_squad_guard.py:78`, `_Query`/`_DB`: strict. An unknown column fails,
    `in_` over 100 fails, `range` without `order` fails, and an unmodelled method raises through
    `__getattr__`.
  - `tests/unit/test_audit_reused_provider_ids.py:86-160` widens it with `gt`, `lt` and `limit`,
    writes that raise, `failures` and `ROW_CAP`.
  - `tests/unit/test_extract_and_import_tgs_teams.py:585` tests that a failed merge-map read stops
    the run.
  - `tests/unit/test_check_scheduled_jobs.py:84`, `FakeGh`, stands in for `subprocess.run` on
    `gh api`.
- **Band test style**: `tests/unit/test_reused_provider_ids.py:120-180` parametrizes names with
  literal expected years.

### Proposed Alignment

- **Shared code.** The reader and switch test live in `src/utils/reused_provider_ids.py` beside
  `fixture_bands`/`count_votes`. `name_band` stays unchanged.
- **The hold script** follows the Kitman builder's shape (filtered CSV plus held file plus a counts
  summary). It reuses `SIDES`, `_game_id` and the fail-closed MergeResolver check from
  `extract_and_import_tgs_teams.py`, and the `retrying`/`page` read helpers from the audit.
- **The summarize command** reuses the audit's `crossings`, `Changes`, `eligible_counts`, `team_meta`,
  `expanded_exclusions`, `ranking_loader` and `ranking_exclusions` for the ranking counts, and
  `check_scheduled_jobs.list_runs`/`runs_query`/`run_jobs` for the runs.
- **The workflow test** builds on the chain test's helpers.

## Implementation Steps

1. **Shared band reader and switch test** (`src/utils/reused_provider_ids.py`, tests in
   `tests/unit/test_reused_provider_ids.py`)
   - Add `from src.tournaments.cohort_labels import read_label`. `cohort_labels` imports `team_utils`
     but not this module, so this creates no cycle.
   - Add a frozen dataclass `NameReading` with two fields: `bands: frozenset`, the possible bands by
     younger year (empty means no band), and `unique: bool`, which is True for a two-year band or a
     U-age and False for a single birth year (spec R3).
   - Add `read_name_bands(name, season, *, u_age_counts) -> NameReading` beside `name_band`. It first
     joins every `_SPACED_U_AGE` match whatever its number, with
     `_SPACED_U_AGE.sub(lambda m: "".join(m.groups()), ...)`. `name_band`'s `_join_spaced_u_age`
     leaves an age outside u7-u19 unjoined, so `GU 20` would read as a bare `20`. Then it applies
     `normalize_label` from `src/tournaments/cohort_labels.py`, which folds every dash to ASCII and
     joins `U 15`/`Under 15`. It calls `read_label(text, season=season)` once.
     - **U-age runs**: the `AGE_RUN` matches (`cohort_labels.AGE_RUN`, read with `RUN_NUMBER`) in that
       text whose `body` contains a `U` or that end in a `U` (`tail_u`). One grammar reads both the
       run and its numbers, so a range is never cut to one age.
     - **A U-age is readable** when `u_age_counts` is True and there is exactly one U-age run, holding
       exactly one number, in `YOUTH_AGES`.
       - Prototyped on origin/main: `Club 13/14U Black` gives one run `13/14U` (two numbers),
         `Club U13 / 14 / 15` one run of three numbers, `Club 18/19U` one of two, and `GU 18/19`
         (after the join) one of two, so none of them is readable.
       - `2013/14 U–15` gives `U-15` (one number), so its disagreement with the band is seen.
       - `Club 2013/14 GU 20` gives `GU20` and `Club GU 6` gives `GU6`. Both are out of range, so
         neither is readable, and the band in the first gives way to it.
       - `U13 B2012`, `Club U-13`, `Club BU13 Red`, `Club 14U` and `Under 15 Club` each give one
         readable run.
       - `MK MU 12` gives none.
       - `_single_u_age` and `_UAGE_TOKEN` are not used here: on origin/main they read 14 from
         `13/14U`, 13 from `U13 / 14 / 15` and 19 from `18/19U`, and miss `U–15`.
     - Then read in this order:
       1. **A two-year band.** If `extract_band_birth_year(text, current_year=season)` returns `Y`
          and `calculate_age_group_from_band(Y, current_year=season)` is not None, the band is `Y`.
          A `Y` outside u7-u19 gives no band.
          - If the text holds any U-age run while `u_age_counts` is True, the U-age must be
            readable and `band_of_age(age, season) == Y`. Otherwise there is no band (R1: a band and
            a U-age that disagree).
          - Otherwise return `NameReading(frozenset({Y}), True)`.
       2. **A U-age.** When `u_age_counts` is True and the text holds a U-age run, the U-age must be
          readable. When the label reading's `birth_years` holds exactly one year `Y`,
          `band_of_age(age, season)` must also be `Y` or `Y + 1`.
          - If both hold, return `NameReading(frozenset({band_of_age(age, season)}), True)`.
          - Anything else gives no band.
          - The single-year check keeps a play-up named `FC Stars 2013G U15` from reading as the U15
            band (2012) against a 2013 row. The existing TGS reader refuses a name with both, too
            (`scripts/scrape_tgs_event.py:244-253`).
       3. **A single birth year.** If the label reading's `birth_years` holds exactly one year `Y`,
          the possible bands are `{Y, Y + 1}` filtered by
          `calculate_age_group_from_band(b, current_year=season)` not None. Return them with
          `unique=False`, or no band if none survive.
       4. Otherwise return no band, `NameReading(frozenset(), False)`.

     Two choices made here, which no shell or spec settles:
     - (a) A U-age that does not count (its flight started before Aug 1) is not checked against a
       band, because it names last season's cohort. Step 3 then reads the name's single year, if it
       has one.
     - (b) A single year keeps only its in-range bands: a lone `2007` in 2026-27 keeps 2008 (u19) and
       drops 2007 (aged out). The reading stays non-unique.
   - Add `mismatches(reading: NameReading, team_bands: frozenset) -> bool`: True when `reading.bands`
     and `team_bands` are both non-empty and disjoint (R3).
   - Add `switch_votes(fixtures, provider_team_id, family, team_bands, season) -> tuple` returning
     `(for_team, other)`:
     - Filter to fixtures with `f.row in family` and `f.provider_team_id == provider_team_id`.
     - Take `fixture_bands(..., date(season - 1, 8, 1), date(season, 7, 31), season)`, which gives one
       entry per day and resolved opponent, played and not excluded, from opponent names, with a
       U-age not counting for last season.
     - Then `count_votes(bands, team_bands, frozenset(set(bands.values()) - team_bands))`.
   - Add `has_switched(reading, team_bands, votes) -> bool`: `mismatches(...)` and
     `for_team >= MIN_FIXTURES` and `for_team >= RATIO * other` (R4: at least 2 fixtures, at 3:1 or
     better against every other band together).
   - `name_band`, `fixture_bands` and the existing rule stay unchanged. None of the four new names is
     bound in the module today.
   - Tests use literal expected years for 2026-27:
     - Two-year bands in several spellings.
     - A two-year band with an agreeing U-age (unique), and with a disagreeing one (no band).
     - A U-age with `u_age_counts=False` (no band) and with `True`.
     - Two different U-ages; `Club 13/14U Black`; `Club U13 / 14 / 15`; `Club U13/14`; `Club 18/19U`;
       `GU 18/19` (all no band).
     - `2013/14 U–15` with an en dash (no band: the U-age disagrees with the 2014 band).
     - `Club 2013/14 GU 20` and `Club GU 6` (no band: an out-of-range U-age).
     - A U-age disagreeing with a single year: `FC Stars 2013G U15` and `U13 B2012` (no band).
     - A U-age agreeing with one: `U13 B2014` (band 2014).
     - A single year (two bands, not unique).
     - An aged-out band (`2006/07`, no band) and a lone `2007` (one band kept, not unique).
     - A u19 team's two bands.
     - A `2025-26` season pair (no band).
     - `switch_votes`:
       - counts a fixture filed on a row merged into T;
       - ignores the other side's id and a different id on T;
       - counts one vote per day and opponent;
       - drops an excluded or unscored fixture;
       - with two fixtures voting for T and one for a band held by neither T nor the name, returns
         `(2, 1)`, and `has_switched` refuses. Voting against the name's band alone would give
         `(2, 0)` and hold.
     - `has_switched`, one case per condition, each failing only that one:
       - accepted at exactly 2:0 and at 3:1;
       - rejected at 2:1 (ratio) and 1:0 (minimum);
       - rejected for an agreeing reading with passing votes (mismatch).

2. **The hold step** (new `scripts/hold_band_shifted_tgs_games.py`, tests in new
   `tests/unit/test_hold_band_shifted_tgs_games.py`)
   - **CLI**:
     - positional `csv_path`;
     - `--out-dir` (default `band-shift-hold`);
     - `--mode {report,hold}` (default `report`);
     - `--shard`;
     - `--summary-file` (appended when given);
     - `--github-output` (writes `filtered_csv=<path>` when given);
     - `--as-of YYYY-MM-DD` (default `today_utc()`).
   - **Artifact name**: a module constant `ARTIFACT_PATTERN = "tgs-band-shift-hold-*"`. Step 4's
     workflow test and Step 5's command import it from here.
   - **Database access**: it builds its client with `scripts/find_cross_provider_duplicates.get_client`
     and writes nothing to the database, so it has no `--dry-run`. The name does not start with
     `import_`, which keeps `check_scheduled_jobs.IMPORT_SCRIPT` from reading it as an importer.
   - **Public output** (owner, 2026-12-15: names, not ids):
     - Stdout and the step summary carry counts and team names only, never a TGS id. CLAUDE.md
       counts provider team ids as private, and Actions output is public.
     - Set `logging.getLogger("httpx").setLevel(logging.WARNING)`, as `scripts/calculate_rankings.py:42`
       does, so the client's request lines, whose `in.(...)` filters carry TGS ids, stay out of the
       log.
     - A failed read must not print one either. postgrest and httpx errors carry the request URL, and
       that URL holds the `in.(...)` id list.
       - `main` catches any exception from a read, prints `failed reading <table>: <ExceptionClass>`
         to stderr, and exits 1.
       - The merge-map failure prints its own fixed message.
       - No traceback or exception text reaches the log.
     - TGS ids appear only in the two uploaded files, which the weekly command needs to match games.
       The scraped CSV the run already uploads (`tgs-events-*`, 30 days) carries every one of those ids.
   - **Population**: every row of the one shard CSV, with `season_start = season_start_for(as_of)`
     and `season = season_start.year`.
     - A score reads as `None` when `EnhancedETLPipeline._is_empty_score` says it is empty, and
       otherwise through `int(float())`.
     - A row is in scope when it is dated `>= season_start` and both scores read as integers. A row
       with one score blank, or a score that is not a number, stays out of scope: the importer keeps
       such text as-is.
     - Out-of-scope rows always pass untouched (R5).
     - A missing required column (`team_id`, `opponent_id`, `team_name`, `opponent_name`,
       `schedule_id`, `game_date`, `goals_for`, `goals_against`) exits 1.
   - **Newest current-season name per id** (R1), over every row dated `>= season_start`, scored or not:
     - For each side in `SIDES`, the id is `_game_id(row[id_column])`; blank ids are skipped with
       `is_blank_provider_id`. Read the name from `team_name`/`opponent_name`, never `*_name_age`,
       which falls back to the division.
     - Keep the row with the greatest `(game_date, schedule_id, name)`. `schedule_id` is compared as an
       integer, and a non-numeric one sorts first. That row's own `schedule_id` stays with the name.
       The scraper writes flights in completion order (`scripts/scrape_tgs_event.py:871-882`), so a
       file-order tie rule would change between weeks without any source change.
     - A flight's U-age counts (`u_age_counts`) only when the minimum `game_date` across every CSV row
       with that `schedule_id` is `>= season_start`.
     - Read the name with `read_name_bands(name, season, u_age_counts=...)`.
   - **Links**: read the TGS `providers.id` (`code = 'tgs'`).
     - Read approved TGS aliases for the in-scope ids in batches of 100 (`.eq("provider_id", ...)`,
       `.eq("review_status", "approved")`, `.in_("provider_team_id", batch)`, paged with the audit's
       `page`).
     - Separately read every approved TGS alias whose `provider_team_id` contains `;`
       (`.like("provider_team_id", "%;%")`, paged). There were 0 on 2026-12-15, and `in_` can never
       return one.
     - A compound member links only when the id has no plain approved alias. This mirrors
       `TGSGameMatcher._match_by_provider_id`'s Tier 1-then-Tier 2 order (`src/models/tgs_matcher.py:472-518`).
       A plain id cannot link twice, because `team_alias_map` is `UNIQUE(provider_id, provider_team_id)`
       (`supabase/migrations/20240101000000_initial_schema.sql:116`).
     - **Merge map**:
       - Call `MergeResolver(sb).load_merge_map()`. It catches its own errors and sets `version` to
         `MERGE_MAP_LOAD_FAILED` (`src/utils/merge_resolver.py:108-111`), so `retrying` cannot retry
         it.
       - Reload on a fresh resolver up to the audit's `READ_TRIES` (3) times while the version is
         `MERGE_MAP_LOAD_FAILED`, then raise `SystemExit`, as `tgs_linked_teams` does.
       - T is `merges.resolve(alias.team_id_master)`.
   - **Teams**: read `teams` (`team_id_master, team_name, age_group, is_deprecated`) for every T, in
     batches of 100, paged.
     - An id is evaluated only when T exists and is not deprecated (R5: live after merge resolution).
     - T's bands come from its stored age: `re.fullmatch(r"u([0-9]{1,2})", age_group.strip().lower())`
       with the age in `YOUTH_AGES`, then `age_group_bands(age_group, season)`. Any other value
       (blank, `u20`, `U-12`) gives no bands. `age_group_bands` alone would return a band for `u20`.
   - **Disposition per id**: put this in one pure function, so the next plan can add a release check
     in one place. In this order:
     1. `stored age unreadable` when T's bands are empty, whatever the name says (R2: never held,
        always listed).
     2. No row when the name gives no band or agrees with T.
     3. `held` when `has_switched(...)`.
     4. `mismatch, no switch shown` otherwise (R4: not held).
   - **Last season's evidence**, for mismatched ids only:
     - The family is T plus `{d for d in merges.get_deprecated_teams() if merges.resolve(d) == T}`.
     - Read `games` (`id, game_date, provider_id, home_team_master_id, away_team_master_id,
       home_provider_id, away_provider_id, home_score, away_score, is_excluded`) with
       `.eq("provider_id", tgs_uuid)`, and `game_date` between `date(season - 1, 8, 1)` and
       `date(season, 7, 31)`.
       - Query each master-id column `in_` the family, in batches of 100, every query paged by `id`
         with the audit's `page`, as `Reader.games_of` does (`scripts/audit_reused_provider_ids.py:269-285`).
       - The provider filter matters: a GotSport id can equal a TGS id numerically.
     - Read `teams` (`team_id_master, team_name`) for every merge-resolved opponent of those games,
       in batches of 100, paged. An opponent missing from `teams` gets an empty name and casts no
       vote.
     - Build `Fixture` objects as `fixtures_of` does (`scripts/audit_reused_provider_ids.py:654-688`).
       The opponent is `merges.resolve(opponent_row)`, named from that read;
       `provider_team_id` is `clean_provider_id(g[f"{side}_provider_id"])`.
     - Then call `switch_votes(fixtures, tgs_id, family, team_bands, season)`.
   - **Fixtures, not rows**:
     - The fixture key is `(game_date, low_side, high_side, score_of_low, score_of_high)`, with scores
       read as above (`None` when blank), so unscored rows key without error.
       - A side is its TGS id, or `name:<name>` when TGS gave no id. The scraper writes a blank id
         and keeps the name (`scripts/scrape_tgs_event.py:585-620`), so two unidentified opponents
         on one day with one score stay two fixtures.
       - The sides are ordered as strings.
     - Totals count every fixture in the file. A held fixture is an in-scope fixture where either
       side's id is `held`, and both of its perspective rows are held together.
     - A fixture whose two sides are both held counts once in the totals and once under each id's
       count.
   - **Stored match** (R6), decided before the import for held fixtures only:
     - Read `games` (`id, game_date, home_provider_id, away_provider_id, home_score, away_score,
       is_excluded`) with `.eq("provider_id", tgs_uuid)`, `game_date >= season_start`, and
       `.in_("home_provider_id", batch)` over the held ids. Run it again with `away_provider_id`. Page
       both.
     - Rows with the same date and the same pair of ids (`reconcile_tgs_scores._game_key`'s shape)
       classify the fixture, and the strongest wins. A fixture with a blank-id side is `none` with no
       lookup:
       - `games.home_provider_id`/`away_provider_id` are `TEXT NOT NULL`
         (`supabase/migrations/20240101000000_initial_schema.sql:67-68`);
       - `_bulk_insert_games` skips a record with a blank side (`src/etl/enhanced_pipeline.py:2638-2647`);
       - so no stored TGS game has one.

       The classes:
       - `exact`: scores line up either way round (`_on_sides_of`'s shape);
       - `other_score`: a stored row with both scores that differ;
       - `unscored`: a stored row with a null score;
       - `none`: no such row.
     - Excluded rows count, as in Kitman's `stored_games`. R6's "already stored" is `exact`.
     - The split exists because the importer corrects a changed TGS score in place
       (`src/etl/enhanced_pipeline.py` `SCORE_CORRECTION_PROVIDERS`). A re-scored fixture is not a new
       game for the ranking count.
   - **Outputs** in `--out-dir`, all written at the end, so a failure leaves none behind:
     - `import.csv`:
       - Report mode: a byte-for-byte copy of the input (`shutil.copyfile`), so report-only cannot
         change what imports.
       - Hold mode: the input header with the held rows removed (`csv.DictWriter`, same field order).
       - The path goes to `--github-output` as `filtered_csv`.
     - `shard.json`, written in every run whatever it found: `mode`, `shard`, `fixtures_total`,
       `fixtures_in_scope`, `fixtures_held` and `fixtures_passed`. The weekly command reads the mode
       from here, so a shard with no listed id still records it.
     - `held_games.csv`:
       - The held rows in the input's columns, plus `held_ids`, `linked_teams`, `linked_ages`,
         `name_bands`, `votes_for_team`, `votes_other`, `stored_match` and `mode`.
       - Multi-id values are joined by `;` in the same order.
       - In report mode the rows are the ones that would be held.
     - `id_report.csv`:
       - One row per listed id, with `tgs_id`, `tgs_name`, `name_date`, `schedule_id`, `name_bands`,
         `name_unique`, `team_id_master`, `team_name`, `team_age_group`, `team_bands`, `distance`,
         `votes_for_team`, `votes_other`, `held_fixtures`, `disposition`, `mode` and `shard`.
       - `distance` (R19):
         - `uncertain` when the reading holds two bands. That is a single-year name, whose two bands
           always sit at different distances.
         - Otherwise, take `d` = the name's band minus the nearest of T's bands (a younger squad has
           the larger birth year): `one younger` when `d == 1`, `two or more younger` when `d >= 2`,
           `older` when `d < 0`.
         - Blank for the other dispositions.
       - Text goes through `csv_safe`, as `write_rows` does.
   - **Step summary** and stdout:
     - The heading names the mode ("would hold" in report mode).
     - Fixtures found (in-scope and total), fixtures held or would-hold, and fixtures passed to import.
     - A table of each held id with its TGS team name, the linked team's name and the held-fixture
       count, without the TGS id.
     - The counts for the other two dispositions.
     - From July 1 (`as_of.month == 7`), a line under the table saying those games import onto T at
       the next Aug 1 unless their card is decided first (R9).
     - The script reads no owner-decisions file, so a team the owner kept at its stored age has no
       exemption (R11's second sentence holds by construction).
   - **Fail closed** (R7): every table read goes through the audit's `retrying`, and the merge map
     reloads as above. An exception from any alias, team or game read, or a merge map still failed
     after its retries, exits non-zero before any output exists.
   - **Tests**:
     - Double: a strict one built on `test_audit_reused_provider_ids.py`'s `_Query`/`_DB`, extended
       with `like` and with `COLUMNS` for the tables read here. It records reads at `execute()` and
       raises on any write. Every test ends with `assert db.writes == []`.
     - Pass-through and holding:
       - report mode copies bytes exactly, and calling `main` without `--mode` does the same;
       - `main`, given a temporary `--github-output` file, writes one `filtered_csv=` line naming the
         `import.csv` it wrote, read back with the chain test's `_outputs`;
       - hold mode drops both perspective rows;
       - unscored, half-scored and pre-Aug 1 rows pass;
       - found, in-scope, held and passed totals are exact for a CSV mixing scored, half-scored and
         unscored fixtures.
     - Dispositions:
       - a play-up whose name keeps its own band is not listed;
       - a mismatch with no history is listed and not held;
       - a blank stored age with an ageless name is listed as unreadable, and so is a stored `u20`.
     - Links and evidence:
       - a compound alias member links only without a plain alias;
       - a deprecated T is not evaluated;
       - a GotSport game carrying the same numeric id casts no vote;
       - a deciding vote and a stored copy placed past the double's `ROW_CAP` are still found;
       - an opponent whose name is read from `teams` rather than the shard votes.
     - Stored match:
       - `exact` in either orientation, `other_score`, `unscored` and `none`.
       - A fixture flagged on both sides counts once.
       - Two different blank-id opponents on one day with one score stay two fixtures, and both
         read `none`.
     - Names:
       - a pre-Aug 1 flight's U-age gives no band;
       - reversing two flights' row order in the CSV gives the same newest name and the same
         decision.
     - Re-offering (R9), on one fixture:
       - it passes once its alias points at a team of its band;
       - it passes once T's stored age changes to the name's band;
       - it passes with `--as-of` after the next Aug 1, since the game is then last season's.
     - July note: present for `--as-of 2027-07-05`, absent for `2027-06-30`.
     - Privacy:
       - A seeded TGS id appears in neither the captured stdout, nor stderr, nor the summary file. It
         does appear in `id_report.csv`.
       - A read failure whose exception message contains that id prints only the table and the
         exception class, and exits 1.
       - After `main`, the httpx logger's own level is set: `logging.getLogger("httpx").level >=
         logging.WARNING`, as `tests/unit/test_enqueue_opponent_frontier.py:936` reads it. The
         effective level cannot fail under pytest, whose root-logger handlers turn the helpers'
         `basicConfig(level=logging.INFO)` into a no-op.
       - The read-failure case also finds the seeded id in no `caplog` record.
     - Failures:
       - each failed read (aliases, teams, games, via `failures`) exits non-zero with no output files;
       - a merge map that fails once then loads proceeds;
       - one that fails three times exits non-zero.

3. **Workflow wiring** (`.github/workflows/tgs-event-scrape-import.yml`)
   - Add a workflow-level env `BAND_SHIFT_HOLD_MODE: 'report'`, with a comment saying `report` lists
     and passes every game, `hold` keeps switched games out, and the next plan's last step flips it.
   - Insert a step between "Find scraped CSV file" and "Import Games" with
     `name: Hold band-shifted games` and `id: hold_games`:
     - Its `if` is identical to Import Games' current `if` (R6), so the freeze and `skip_import`
       skip it too.
     - Its env matches Import Games' Supabase and `PYTHONPATH` entries, plus
       `CSV_FILE: ${{ steps.find_csv.outputs.csv_file }}`.
     - Its run block exports `PYTHONPATH` as Import Games does, then runs
       `python scripts/hold_band_shifted_tgs_games.py "$CSV_FILE" --mode "${BAND_SHIFT_HOLD_MODE:-report}" --out-dir band-shift-hold --shard "$TGS_SHARD_INDEX" --summary-file "$GITHUB_STEP_SUMMARY" --github-output "$GITHUB_OUTPUT"`,
       with no pipe, so `bash -e` sees the exit code.
     - It has no `continue-on-error`.
   - Change only Import Games' env to `CSV_FILE: ${{ steps.hold_games.outputs.filtered_csv }}`. Its
     `if` and run block stay as they are. Having no status function, the `if` carries the implicit
     `success()`, so a failed hold step skips it (R7).
   - Leave "Drop import marker", "Upload import marker" and "Report shard results" reading
     `steps.find_csv.outputs.*`. The scraped count keeps driving the end-of-range warning (R8), and
     a failed hold step skips the marker as a failed import would.
   - Add "Upload band-shift hold report" after Import Games:
     - `if: ${{ always() && steps.hold_games.outcome == 'success' }}`.
     - Uploads `actions/upload-artifact@v5` with name
       `tgs-band-shift-hold-${{ github.run_number }}-shard-${{ matrix.shard }}`.
     - Path: `band-shift-hold/shard.json`, `band-shift-hold/held_games.csv` and
       `band-shift-hold/id_report.csv` (not `import.csv`).
     - `retention-days: 30`, `if-no-files-found: error`.

4. **Workflow test** (new `tests/unit/test_tgs_workflow_band_shift_hold.py`, reusing the chain test's
   helpers by import, like `tests/unit/test_tgs_workflow_match_job.py`)
   - Order and gating:
     - Find, Hold and Import come in that order in the `import` job.
     - Hold's `if` equals Import Games' `if` literally.
     - Import Games' `if` contains none of `always()`, `failure()`, `cancelled()` or `success()`.
     - Neither step has a `continue-on-error` key.
   - Bindings:
     - Import Games' `CSV_FILE` is exactly `${{ steps.hold_games.outputs.filtered_csv }}`.
     - No step after Hold except "Report shard results" reads `steps.find_csv.outputs.csv_file`.
   - The real Hold-to-Import handoff:
     1. Put a raw `tgs_events_*.csv` in the scratch folder.
     2. Run Hold's own `run` block with a temporary `GITHUB_OUTPUT`. Prepend a `python()` shell
        function that creates `band-shift-hold/import.csv` and writes
        `filtered_csv=<that path>` to the file after its `--github-output` argument. Its absence
        would mean Hold stopped passing the flag.
     3. Read the emitted value with the chain test's `_outputs`.
     4. Check that Import Games' `CSV_FILE` names Hold's actual `id`.
     5. Run Import Games' own `run` block with that value as `CSV_FILE`, `python` recorded and
        `TGS_SHARD_COUNT=5`.
     6. The recorded call is `python scripts/import_games_enhanced.py <emitted path> tgs ...`, not
        the raw file.
   - Hold's `run`:
     - With a failing `python()` function under `bash -e`, it exits non-zero, so a pipe can never
       swallow the failure.
     - With `python` recorded and the workflow env, it shows `--mode report` and the shard CSV path.
     - With `BAND_SHIFT_HOLD_MODE` unset, it still shows `--mode report`.
     - The workflow env sets `BAND_SHIFT_HOLD_MODE` to `'report'`.
   - End-of-range warning:
     - "Drop import marker"'s `if` and `GAME_COUNT` still read `steps.find_csv.outputs`.
     - Running it and "Check for any imported shard" for a shard whose hold-mode filtered CSV has
       zero rows (the scraped CSV has games) gives `any_imported=true`.
   - The upload step's artifact name, with run number and shard filled in, matches `ARTIFACT_PATTERN`
     imported from `scripts/hold_band_shifted_tgs_games.py`. Its path lists all three of
     `shard.json`, `held_games.csv` and `id_report.csv`.

5. **Weekly summarize command** (new `scripts/summarize_tgs_band_shift_holds.py`, tests in new
   `tests/unit/test_summarize_tgs_band_shift_holds.py`)
   - **CLI**:
     - `--seed-run <run id>`: the week's scheduled run. It defaults to the newest completed `schedule`
       run of `tgs-event-scrape-import.yml`. A date is not used, because GitHub creates the scheduled
       seed 10-20 hours after its Monday 06:30 UTC cron (the 2026-12-15 seed was created Tuesday
       02:20 UTC).
     - `--out-dir`: defaults to `data/exports/tgs_band_shift_holds_<seed created date>`, gitignored
       under `data/*`.
     - `--today`: defaults to `today_utc()`.
     - It writes only local files.
   - **When to run it**: once per week, after that week's chain finishes and before the next Monday
     run, so the ranking reads describe that week.
     - Each `summary.md` names its seed run.
     - Two complete weeks means summaries for two different seed runs. Repeated summaries for one
       seed count once.
   - **Prototype (2026-12-15, read-only, scratch copy outside the repo).** The run discovery and the
     stored-state lookup below were prototyped. The complete-week rule was checked by hand against
     the job data the prototype printed.
     - **Inputs used**:
       - GitHub GETs (runs and their attempt-1 jobs) for the weeks seeded by runs #408 (2026-12-07)
         and #421 (2026-12-15);
       - the scraped CSVs of chain link 4301-4600 (all five shards) and 4151-4300 (shard 0);
       - database GETs behind an in-process guard, which refused a synthetic POST.
     - **Links.** Both weeks resolved to 8 of 8 links: the seed plus seven `github-actions[bot]`
       `(chain)` dispatches. Every `prepare`, `scrape (N)` and `import (N)` job concluded `success`,
       on attempt 1.
     - **Empty shards and links.** The final link 4601-4900 ran "Import Games" in 0 of 5 shards both
       weeks, and shard 4 of link 4301-4600 was header-only. Each would upload no hold artifact.
     - **Window.** One window was computed, for the #421 week: 2026-12-07T22:33:28Z to
       2026-12-15T04:35:45Z. Five manual dispatches (#416-#420) fell inside it, all from the owner's
       account.
     - **Stored state**, up to 400 scored in-season fixtures sampled per shard, in that one window:

       | Shard | Sampled | Already stored | New | Two or more copies | No copy with matching scores |
       |---|---|---|---|---|---|
       | 4301-4600 shard 0 | 400 | 388 | 12 | 1 | 1 |
       | 4301-4600 shard 1 | 400 | 400 | 0 | 3 | 2 |
       | 4301-4600 shard 2 | 400 | 400 | 0 | 0 | 5 |
       | 4301-4600 shard 3 | 6 | 6 | 0 | 0 | 0 |
       | 4301-4600 shard 4 | 0 (header-only) | | | | |
       | 4151-4300 shard 0 | 152 | 152 | 0 | 0 | 1 |

       - "No copy with matching scores" counts fixtures with stored copies, none of whose scores
         match TGS's current ones (a stored null score counts here). A score-keyed lookup would have
         reported each of them as not stored.
       - 0 of the scored in-season fixtures in those six CSVs had a blank-id side.
       - Every first copy checked carried a timezone offset in `created_at`; only the first copy of
         each fixture was checked.
     - **Not exercised**:
       - the hold step and its artifacts, which were not built yet;
       - the per-shard artifact, three-file and mode checks;
       - a programmatic complete-week verdict;
       - `crossings` and `eligible_counts` on new fixtures;
       - an explicit older `--seed-run`;
       - reruns.
   - **Logging**: set `logging.getLogger("httpx").setLevel(logging.WARNING)` after its imports.
     Importing `check_scheduled_jobs` runs `logging.basicConfig(level=logging.INFO)`
     (`scripts/check_scheduled_jobs.py:78`), which would otherwise print the request lines with id
     filters.
   - **Seeds and chain links**, all through `check_scheduled_jobs.list_runs("tgs-event-scrape-import.yml", ...)`
     and `run_jobs`:
     - **Seeds.** List `schedule` runs of any status. The target seed is `--seed-run`. The next seed
       is the earliest `schedule` run created after it, and the previous seed is the latest created
       before it.
     - **Links.**
       - The seed is itself the first link. Its `display_title` reads
         `TGS Event Scrape · 3400-3550 (scheduled, chain start)` (the workflow's `run-name`, :2-4).
       - The other links are `runs_query("workflow_dispatch", seed_created, bot=True)` runs whose
         `display_title` ends `(chain)` and whose exact `created_at` is after the seed's and before the
         next seed's (or now). `runs_query`'s `created` filter is rounded to the date, so the exact
         bounds are applied after fetching.
       - Each link's range is parsed from its `display_title`. The newest run per range counts.
     - **Expected ranges.** Read them from the workflow file as it was at the seed's `head_sha`
       (`gh api repos/<REPO>/contents/.github/workflows/tgs-event-scrape-import.yml?ref=<head_sha>`,
       a GET), not from the local checkout.
       - Parse them from its "Dispatch next chain link" `case` arms with the regex the chain test
         uses (`tests/unit/test_tgs_workflow_chain.py:147`), never typed out. The seed's range is one
         of them.
       - A `(chain)` link whose range is not expected makes the week incomplete.
   - **Week window for "new"**:
     - **Start**: the newest `updated_at` among the previous seed's link runs that exist (found the
       same way, bounded by this seed's `created_at`), the previous seed itself included.
     - **End**: the newest `updated_at` among this week's links.
     - Comparisons use timezone-aware datetimes, and a copy is inside the window when
       `start < created_at <= end`.
     - The command prints why and exits 1 when there is no previous `schedule` run, or when `start`
       is not before `end` (a rerun of an earlier link can do that).
     - **What counts as new.** A game first stored inside the window is new this week. Manual
       dispatches before the seed import part of the chain's ranges, and their games land in the
       window too, whatever branch ran them.
       - Five such dispatches fell in the 2026-12-15 week's window.
       - `games.created_at` defaults to `now()` and nothing in the importer sets it
         (`supabase/migrations/20240101000000_initial_schema.sql:86`).
     - **Score corrections.** A TGS score correction updates the stored row in place.
       `apply_game_correction` is defined at
       `supabase/migrations/20240201000001_add_game_corrections.sql:78`, its only definition, and does
       the score update at `:110-111`.
       - So a re-scored game keeps its `created_at`: one first stored before the window stays already
         stored, and one first stored inside it stays new.
     - **Coverage.** Only the chain's own artifacts are read, and `summary.md` says the figures cover
       the held fixtures the chain observed. The scraper reads only flights TGS marks
       `hasActiveSchedule` and carries on past a flight that errors (`scripts/scrape_tgs_event.py:840-886`),
       so a fixture a manual run imported can be missing from the chain's view.
   - **Artifacts, per shard.**
     - For each link and each `import (N)` job whose "Hold band-shifted games" step concluded
       `success`, the artifact `tgs-band-shift-hold-<link run_number>-shard-<N>` must exist and hold
       its own three files.
     - Download with
       `subprocess.run(["gh", "run", "download", str(run_id), "-R", REPO, "-p", ARTIFACT_PATTERN, "-D", <dir>], check=True)`,
       only for links with at least one such job. `gh` puts each artifact in a folder named after it,
       and it exits non-zero when a pattern matches nothing, which is why the final link 4601-4900
       (normally no games) is not downloaded.
     - **Each shard's files are checked before they count:**
       - `shard.json` parses, says `shard == N`, and has `mode`.
       - `held_games.csv` and `id_report.csv` each begin with exactly the header Step 2 writes.
         Header-only is valid; an empty or headerless file is not.
       - The distinct fixtures in `held_games.csv` number `shard.json`'s `fixtures_held`.
   - **Complete-week rule** (R10):
     - Every expected range has a completed link run, and no link has an unexpected range.
     - In each link, the `prepare` job concluded `success`.
     - The `scrape (N)` and `import (N)` job indices are the same non-empty set, so a link that never
       built its matrix fails.
     - Every `scrape (N)` and every `import (N)` job concluded `success`. The import job can run
       after a failed scrape, so a scrape failure on the final range would otherwise go unseen.
     - In each import job, the hold step concluded `success` (its own artifact passed the checks
       above) or `skipped` (no games, `skip_import`, or the freeze). "Import Games" ran only where
       the hold step succeeded.
     - The week holds at least one `shard.json`, and every one says `mode: report`. A frozen or
       import-skipped week has none and is not a report-only week.
     - The run's own conclusion is not used, since the final link's end-of-range alarm fails
       `finalize` after successful imports.
     - The command prints the first failed condition and exits 1 when the week is incomplete.
   - **Inputs**: the chain's `shard.json`, `held_games.csv` and `id_report.csv`, plus live reads of
     `providers` (the `tgs` row's `id`), `games`, `team_merge_map`, `teams`, `team_ranking_exclusions`
     and `rankings_full`.
   - **Counts** (R19). Each fixture counts once across perspectives, sides, shards and links, keyed as
     in Step 2. A fixture's held ids are the union of `held_ids` over its own held rows.
     - **Stored state.**
       - Read the stored copies for each held fixture's date and id pair: `id, game_date,
         home_provider_id, away_provider_id, home_team_master_id, away_team_master_id, home_score,
         away_score, is_excluded, created_at`, paged, `provider_id` the TGS id only.
       - Scores are not part of the read, because the score reconciler can correct a copy between
         the hold step and the summary.
       - **Assigning copies to fixtures**:
         - When a date and pair has one held fixture, all its copies are that fixture's, twins
           included.
         - When it has several (a same-day rematch, such as the two August 16 games between one pair
           in shard 0 of link 4151-4300, scored 2-2 and 1-4), a copy goes to the fixture whose scores
           it lines up with, either way round. A copy matching none stays unassigned.
         - Each copy belongs to at most one fixture, and the summary reports how many multi-fixture
           date-pairs it met.
       - A fixture's age is its earliest-created copy:
         - **already stored** when that copy's `created_at <= start`;
         - **new** when `start < created_at <= end`;
         - **not stored at chain end** when it has no copy, or only copies created after `end`.
           Reported apart.
       - The hold step's `stored_match` (R6) stays in `held_games.csv` for the owner to read. The
         weekly split uses `created_at`, because a manual run earlier in the week makes the chain see
         its games as `exact`.
     - **Distance.**
       - Each held row takes the `distance` of each held id from the `id_report.csv` of its own run
         and shard. The same id can read differently in another shard, whose newest name differs.
       - A fixture counts once in each category one of its held sides falls in, and once in the
         total.
       - An id counts once in each category it was seen in, and once in the distinct total.
     - **Other counts.**
       - Distinct TGS ids per other disposition, from `id_report.csv`.
       - Ranked linked teams: the distinct `team_id_master` of `id_report.csv` rows whose disposition
         is `held`, across links and shards, with `rankings_full.rank_in_cohort_final` not null
         (`team_id`, batches of 100).
     - **New fixtures only** (R19).
       - **Which copies.** For each new fixture, keep its copies created inside the week's window that
         are also inside the ranking window `[today - 365, today]`, scored and not `is_excluded`. An
         already-stored fixture contributes nothing here, its in-window twins included.
       - **Load once.** Load `meta = team_meta(sb)`, the merge map, and
         `excluded = expanded_exclusions(ranking_exclusions(sb), merge_map)` once, before the loop,
         as `crossings` does (`scripts/audit_reused_provider_ids.py:1591-1602`).
       - **Opponents that would lose a game.** For each kept copy and each side whose
         `*_provider_id` is one of that fixture's own held ids, the opposite side's team
         (`merge_map.get(t, t)`) is an opponent when `eligible_counts([copy], meta, merge_map, excluded)`
         credits it.
         - Count distinct opponents, so a fixture held on both sides gives two.
         - `eligible_counts` does not check `is_excluded` itself; its existing caller filters first
           (`:1607-1617`).
       - **Teams on a public board crossing 10 games either way.** The figure is the number of rows in
         the first element of
         `crossings(sb, today, ranking_loader, ranking_exclusions, Changes(hidden=<kept copy ids>))`.
         - Hiding the copies models not importing them.
         - It counts board teams only (owner, 2026-12-15), and the report labels the figure that way.
         - Its disagreement `RuntimeError` stops the command before any output file is written.
   - **Output**:
     - Print the counts with no TGS ids. A read failure prints the table and the exception class
       only, as in Step 2.
     - Write `summary.md` and `held_fixtures.csv` (through `write_rows`) under `--out-dir`. These are
       local, gitignored files, where CLAUDE.md allows a per-team list with provider ids.
     - `held_fixtures.csv` has one row per de-duplicated fixture: `game_date`, `side_a`, `side_b` (a
       TGS id, or `name:<name>`), `name_a`, `name_b`, `score_a`, `score_b`, `held_ids`,
       `linked_teams`, `distances`, `weekly_class` (`already stored`, `new` or
       `not stored at chain end`), `links` and `shards`.
   - **Tests**:
     - Stand-in: one replacement for `subprocess.run`, installed with
       `monkeypatch.setattr(subprocess, "run", fake)` as `test_check_scheduled_jobs.py` installs
       `FakeGh`.
       - Because both modules share the `subprocess` module, the stand-in routes on `command[1]`.
       - `api` answers like `FakeGh`, including a `contents` route for the workflow at a `head_sha`.
       - `run download` writes fixture artifacts, one folder each, into the `-D` folder. When the
         pattern matches none of the run's artifacts, it raises `CalledProcessError` as `gh` does.
     - Complete-week rule, accepted:
       - a complete chain made of a seed titled as the workflow's `run-name` writes it, plus seven
         `(chain)` successors, whose final link has no hold artifacts;
       - a red `finalize` with successful imports;
       - a complete report-only week with zero held fixtures and populated other dispositions. Its
         disposition counts are non-zero, its ranking figures zero, and its `held_fixtures.csv`
         header-only.
     - Complete-week rule, refused, each on its own:
       - a failed import shard on the seed;
       - a failed scrape shard on the final link whose import succeeded;
       - a missing link;
       - a `(chain)` link whose range the workflow at the seed's `head_sha` does not list;
       - a link with no import jobs;
       - two successful hold jobs with only one shard's artifact;
       - a shard whose artifact lacks each one of its three files in turn;
       - a zero-byte `id_report.csv`;
       - a `shard.json` whose `shard` differs from the job's `N`;
       - a `held_games.csv` whose fixture count differs from `fixtures_held`;
       - an "Import Games" that ran beside a skipped hold step;
       - an import job that failed before Hold;
       - an all-`hold` week;
       - a week mixing modes;
       - a frozen week with no `shard.json`.
     - Seeds and window:
       - An explicit older `--seed-run` while the next week's `(chain)` links exist uses only its own
         week's links. A dispatch created exactly at the next seed's `created_at` is excluded.
       - With no previous `schedule` run, and with `start` not before `end`, the command exits 1.
       - A copy created after the previous seed's `created_at` but before its links' newest
         `updated_at` counts as already stored. This uses fixed expected timestamps.
       - `created_at` exactly at the window's start counts as already stored, and exactly at its end
         as new.
     - Counting:
       - de-duplication across both perspectives, both sides and two shards;
       - a fixture whose copy was created by a manual run inside the window counts as new;
       - a copy re-scored in place counts by its `created_at`: before the window it stays already
         stored, inside it stays new;
       - a copy whose score the reconciler changed after the hold step is still found, by date and
         pair;
       - a copy created after the window's end counts as not stored at chain end;
       - twin copies, one before the week and one inside it, give "already stored" in either
         database order, and nothing is hidden;
       - a new fixture with one copy inside the window and a twin after `end` hides only the inside
         copy;
       - a same-day rematch with different scores and one stored copy gives one fixture that copy
         and the other "not stored at chain end", and the copy is hidden at most once;
       - a game on the same date and pair under another provider is ignored;
       - the same id at two distances in two shards puts each fixture in its own shard's category;
       - reversing the artifact order gives identical totals;
       - distance categories, including `uncertain`.
     - Ranking counts, with `ranking_loader`/`ranking_exclusions` injected as the audit's tests inject
       them:
       - an excluded copy is not counted;
       - a fixture held on both sides gives two opponents;
       - A held against B, with B held only in an unrelated shard, gives one opponent;
       - one board team going from 10 eligible games to 9, beside an off-board control and more than
         one game scanned, reports exactly one crossing;
       - a recount disagreement exits non-zero with no `summary.md` written;
       - two held ids linked to one ranked team count once, and a ranked team appearing only under
         another disposition does not count;
       - the opponent count reads `team_meta` once however many copies there are. `crossings` reads
         its own, unchanged for its existing callers.
     - Privacy: no seeded TGS id in stdout, stderr or `caplog`, and
       `logging.getLogger("httpx").level >= logging.WARNING` after `main`.

## Verification

- Python checks:
  - Tests:
    `python -m pytest tests/unit/test_reused_provider_ids.py tests/unit/test_hold_band_shifted_tgs_games.py tests/unit/test_tgs_workflow_band_shift_hold.py tests/unit/test_summarize_tgs_band_shift_holds.py tests/unit/test_tgs_workflow_chain.py tests/unit/test_tgs_workflow_match_job.py tests/unit/test_check_scheduled_jobs.py tests/unit/test_age_rollover_freeze_coverage.py tests/unit/test_audit_reused_provider_ids.py -q`
    passes.
  - Lint: `python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py` is clean.
  - Leave the full suite to CI.
- Mutation checks:
  - Each one must fail a new test by name:
    - Make Hold's `if` differ from Import Games'.
    - Point Import Games back at `find_csv.outputs.csv_file`.
    - Pipe the hold command through `tee`.
    - Add `continue-on-error: true` to Hold.
    - Default the script's `--mode` to `hold`.
    - Default the workflow fallback `${BAND_SHIFT_HOLD_MODE:-report}` to `hold`.
    - Drop the `.eq("provider_id", tgs_uuid)` on the evidence read.
    - Remove the `MERGE_MAP_LOAD_FAILED` check.
    - Remove the merge-map reload.
    - Drop the cohort check from the U-age reading.
    - Count rows instead of fixtures.
    - Treat a single-year reading as unique.
    - Vote against the name band only instead of every other band.
    - Download every run's artifacts unconditionally.
    - Drop the `is_excluded` filter before `eligible_counts`.
    - Leave the seed out of the chain links.
    - Start the "new" window at the previous seed's creation instead of the end of its chain.
    - Read `team_meta` inside the per-copy loop.
    - Drop `--github-output` from Hold's command.
    - Remove the httpx `WARNING` line from either script.
    - Print the exception text on a failed read.
    - Drop the `scrape (N)` conclusion check.
    - Drop the next-seed bound on chain links.
    - Read the expected ranges from the local workflow file instead of the seed's `head_sha`.
    - Count opponents from every id held anywhere that week instead of the fixture's own held ids.
    - Look stored copies up by score as well as date and pair.
  - Mutate the three-condition `has_switched` one condition at a time.
- Smoke, read-only against production:
  - Download a recent shard scrape with `gh run download <run-id> -p "tgs-events-*" -D <scratch>`.
  - From a branch checkout, run the hold script on it in report mode, in one Python process: a
    scratch runner (outside the repo) that does the following.
    1. Loads `C:\PitchRank\.env` with python-dotenv.
    2. Patches `httpx.Client.send` and `requests.Session.send` so GET and HEAD pass and are counted,
       and any other method raises.
    3. Sends one synthetic POST through an `httpx.Client` and confirms it is refused.
    4. Sets `sys.argv` to `[<script>, <csv>, "--mode", "report", "--out-dir", "<scratch>/hold"]`.
    5. Runs `scripts/hold_band_shifted_tgs_games.py` with `runpy.run_path(..., run_name="__main__")`.

    A wrapper process that launches the script as a child would not guard the child.
  - Expected:
    - The guard counted at least one GET and refused nothing but the synthetic POST.
    - `cmp <csv> <scratch>/hold/import.csv` reports no difference.
    - `shard.json` says `report`.
    - `id_report.csv` lists mismatched ids. The 2026-12-09 census found 916 TGS ids linked to a row
      of another age, so a non-empty list is expected.
    - The Scorpions and FC Stars ids fixed by hand do not appear.
    - Spot-check three `held` ids by reading their T's last-season opponents.
    - The terminal output holds no TGS id.
- After merge:
  - The first Monday chain shows the "Hold band-shifted games" step in every importing shard, with
    a "would hold" summary.
  - `tgs-band-shift-hold-*` artifacts appear on each link that had games.
  - Import Games' counts match the previous week's shape, since report mode imports the same bytes.
  - Each week, once its chain finishes, `python scripts/summarize_tgs_band_shift_holds.py` prints
    that week's R19 counts for the owner. Two complete weeks are required before holding goes on.
- Risks noted at expansion:
  - An id carrying both a plain alias and a compound alias resolves in whatever order the
    `get_approved_aliases` RPC returns them in the importer's alias cache. The hold takes the plain
    alias, so the two can disagree on such an id. Approved compound TGS aliases numbered 0 on
    2026-12-15.
  - A header-only filtered CSV, which only hold mode can produce, has not been run through
    `import_games_enhanced.py --stream --checkpoint`. The next plan should confirm it exits 0 before
    flipping the switch.
  - A same-day rematch with an identical score between the same two ids collapses to one fixture
    key. The CSV carries no TGS match id. Two of the 2026-12-15 chain's links listed 3 of 49,336
    scored fixtures under two events each. Such a fixture could be held in one shard and passed in
    another, and the weekly count would still model it as not imported.
  - A stored game that was unscored before the week and gained its score inside it keeps its old
    `created_at`, so the weekly split counts it as already stored, not new. When the chain is
    the first run to see it scored, the hold step's `stored_match` of `unscored` records it for the owner. The ranking counts leave it out.
  - The existing team-match step (`scripts/extract_and_import_tgs_teams.py:444-455`) already prints
    TGS ids for every linked team, and for failures, in the same workflow's public log. This plan
    does not change that step; the owner put it in the backlog as IMP-458 (2026-12-15).
  - A hold step that fails closed in one shard fails the link, and no later link is dispatched that
    week. That matches how an import failure behaves today, and costs more than one shard's games.
  - Artifact names carry no run attempt. A re-run job's upload either collides, which fails the job
    and leaves the week incomplete, or replaces the shard's report. A link re-run after the final
    link finished also moves that week's window end (its newest `updated_at`) later, so a manual
    import made in between counts as this week's. No run in the 8 weeks to 2026-12-15 had a second
    attempt or a repeated chain range.
  - A manual run that sets `chain_next=true` dispatches successors titled like the scheduled chain's,
    and could fill a failed scheduled week's missing ranges. None of the owner's manual runs in those
    8 weeks carried the chain label.
  - Downstream: the next plan adds a "released by a declined card" disposition and flips
    `BAND_SHIFT_HOLD_MODE`. Keeping the disposition logic in one pure function, and the mode in one
    workflow env, gives it a seam that needs no schema change.

## Context Files

- `.turbo/specs/band-shifted-provider-ids.md`: R1-R11 and R19, the requirements this plan implements.
- `src/utils/reused_provider_ids.py` (:300-400): the band helpers the reader and switch test sit
  beside.
- `src/tournaments/cohort_labels.py` (`read_label`, `_year_run`): how single years and season pairs
  read.
- `scripts/extract_and_import_tgs_teams.py` (:63-110, :156-185, :249-283): the TGS CSV sides, id
  normalization, the newest-name rule and the fail-closed merge-map check.
- `scripts/build_mlsnext_kitman_games_csv.py` (:97-140, :257-290): the pre-import hold shape to
  mirror.
- `scripts/audit_reused_provider_ids.py` (:200-236, :654-688, :1509-1720): the read helpers, fixture
  building and ranking-count helpers to reuse.
- `scripts/reconcile_tgs_scores.py` (:240-260): the either-orientation stored-game key.
- `scripts/check_scheduled_jobs.py` (:625-705): GitHub run and job listing.
- `.github/workflows/tgs-event-scrape-import.yml` (:273-394 import job, :410-506 finalize): where the
  step goes, and what the markers feed.
- `tests/unit/test_tgs_workflow_chain.py` and `tests/unit/test_tgs_workflow_match_job.py`: the
  workflow-test harness.
- `tests/unit/test_audit_reused_provider_ids.py` (:60-170): the strict Supabase double to extend.
