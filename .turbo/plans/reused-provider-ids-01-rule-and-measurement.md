---
status: done
spec: .turbo/specs/reused-provider-ids.md
---

# Plan: The handed-over-id rule and its read-only measurement

## As built

Built as planned in `src/utils/reused_provider_ids.py` and `scripts/audit_reused_provider_ids.py`, with
these changes found in review and in the measurement runs:

- **Hand fixes are scored against every completed move**, not only those since Aug 1: the fixes moved
  last season's games wherever the two squads were apart then (one id: 17 this season, 10 before),
  so a since-Aug-1 comparison counted the rule's correct older moves as extras.
- **Same club uses the matcher's own test**, `club_normalizer.are_same_club` (registered id, else
  similarity 0.85), folded into the club key the caller passes: an exact key split "Union KC" from
  "Union KC Soccer Club".
- **The target filter recognises a copy of one game by its GotSport match id**, as the hides step
  does; it had rejected a target holding the same match filed against another opponent row.
  `match_id_from_uid` sits in the module.
- **`merge_path` reads the first holder from the case's own fixtures** instead of a separate argument.
- **Hand fixes read the provider before asking whether the case is raised**, since none has a logged
  provider name.
- **Triage rows are judged only while the team is as the triage saw it.** Of the 127 `reused_id`
  teams, 118 were relabelled to GotSport's age by the age applier on 2026-11-23 and 119 now carry
  GotSport's name, so today's tables show no case for them; those rows, and rows whose id has moved
  off the team, are reported apart. Reconcile-log rows are judged only where the id still links to
  the team.
- **Reads retry on a dropped connection** (the gateway closes an HTTP/2 connection after 20,000
  requests, failing the request in flight), and each source's teams are read in batches first.
- **The loader cross-check allows teams whose difference comes from games saved or scored during
  the run** (imports run every 15 minutes), counts them, and raises on any other difference.
- **A crossing counts only for a team on a public board** (`AGE_GROUPS`): the live run listed a new
  U8 row as gaining a published rank, which no board shows.
- **A team an age lane relabelled younger since Aug 1 is judged at its logged old age by every
  source**, as R5 says, taking the newest relabel across the rows merged into it.
- **A merge in the id's path that was wrong when it was made is proposed for revert instead of a
  split**, keeping the team's age restore, and the hand fixes that reverted a merge are scored that way.
- **Holds are checked on the id chosen to move as well as the case's own id**, and an id chosen to
  move that no longer links to the team holds the case.
- **A settled case on a team holding merged rows is traced again with the provider's older games on
  them** (the owner's choice, 2026-12-11): they can show the row that held the id first, and whether two
  of its ids played apart in a merge's season. The rebuild reads them as they were before the fix.
- **Targets are picked a second time once the settled moves are known** (the owner's choice,
  2026-12-11): a team whose other id a settled case moves away can take the incoming squad, and that
  id's games, which leave with it, neither clash with it nor keep a copy of its game. A case whose
  target is free only through a move left unsettled is unsettled too (the owner's choice, 2026-12-11).
- **Clash pairs are judged only for ids still linked to the team**, and the team's own id is judged
  when its partner has moved off. The two-day threshold is the module's `MIN_CLASH_DAYS`, which
  `audit_second_squad_links.py` now imports.
- **Upcoming unscored fixtures are hidden with the season's other unscored games** (found in PR
  review, 2026-12-13): on the 129 settled cases that adds 296 hides across 31 cases, none of which the
  exclusion trigger would carry to another game, so no verdict and no crossing changes.
- **A placeholder club ("No Club Selection" and the rest of `src.utils.placeholder_clubs`) is no
  club**, for teams, provider answers, candidates and opponents alike, so it neither makes two teams
  one club nor raises "the provider's club differs". On the 2026-12-11 run no team behind the 86
  club-differs holds, and no logged GotSport club behind the 17 that hold on it alone, is a placeholder.
- **`propose_rename` compares T's name with the moving id's provider name**, as R10 says (equal, or one
  extending the other once folded), and renames T to the one staying registration that is named and
  played since Aug 1; with several or none it proposes the ages decline, and when T's name does not
  resemble the moving id's it proposes neither.
- **The module also imports `second_squad_guard.season_start_for` and `team_gender.stored_gender`**,
  both light `src.utils` modules, rather than restating the season start and the gender reading.
- **`latest_rows` moved from the triage into `scripts/fix_band_cohorts.py`**, which the triage and
  this script both import.

Measured 2026-12-11 after both review rounds, live with `--gotsport-limit 600` under the write guard
(0 refused, the recount equal to the loader on 1,040,093 games):

- **Hand fixes (146 ids):** 8 matched; 112 unsettled; 21 none; 5 settled differently (three leave
  5, 8 and 31 older games, one TGS id picks a new row where the fix used an existing one, one TGS id
  reverts a merge where the fix split the id). Unsettled reasons: name and band do not settle it (97,
  42 of them two same-band squads on one row), too few band-named fixtures (47), club or state
  differs (25, 6), a person's merge in the path (5). Of the 21 none, 13 are the Atletico Dallas band
  shift, which moved aliases and no games.
- **Triage:** of the 9 `reused_id` teams not relabelled since (above), 1 agrees and 8 disagree; 25 of
  25 `relabel` rows agree.
- **Live:** 129 settled (all path a: 119 reconcile log, 9 TGS flights, 1 triage), 558 unsettled,
  7,715 none, 4,399 GotSport cases unread. The first run settled 17; judging a relabelled team at its
  old age for every source (not one) settled 112 more, 111 of them teams an age lane moved younger
  since Aug 1 (94 by the 2026-09-15 band pass, 15 by the 2026-11-22 GotSport divisions). These may
  be clubs re-forming squads by school year rather than handed-over ids, which the spec must decide
  before the weekly stage (shell 03).
- **Age lanes:** every legacy row held for missing provenance (bulk lane 1, Tuesday recheck 216,
  triage relabel 95, cleanup ages 1,147 of 1,179); the other 32 cleanup rows take the age from the
  team's own name.
- **Crossings:** 99 gain a published rank (all new rows), 45 lose one (39 of them relabelled teams).
- **Review rounds:** the same 129 settle and the crossings are identical; four settled cases hide
  one more game each. No settled case moves to an existing team, so no case settles through the
  second target pass today.

## Context

GotSport and TGS sometimes hand an existing team id to a different squad, usually at the Aug 1
rollover, and PitchRank keeps filing the new squad's games on last season's team. The spec builds a
finder that puts each such case in front of the owner as a weekly cleanup card. This plan builds the
part every later step stands on: one shared module that decides whether an id was handed over
(settled, unsettled with reasons, none, or unevaluated when a provider read failed) and works out the fix a card would propose. It also builds a
read-only measurement that replays the rule on real teams, including the cases fixed by hand on
2026-12-09/10, rebuilt from their logs as they were before the fix.

The owner chose (2026-12-11) to run this measurement before anything else is built, because three
review rounds kept finding edge cases in the rule and real data settles them faster. Its results go to
the owner and feed back into the spec before the weekly stage (the third build step) is built. Nothing
in this plan writes to the database.

The spec's requirements this plan implements are R1-R11 and R19 of
`.turbo/specs/reused-provider-ids.md`. The age-lane holds (R17-R18) and the weekly stage (R12-R16) are
later steps; this plan gives them a stable seam: a pure module whose functions take fetched evidence
and return a decision and a proposal, so `fix_band_cohorts.apply_plan` and the cleanup stage can call it
without a schema change.

## Pattern Survey

### Analogous Features

- `src/utils/second_squad_guard.py` (#1539) is the closest pure-module analog: standard library and
  `src.utils` imports only; reads through an injectable `execute`; `_pages` reads until an empty page;
  `resolve_target(db, team_id_master, execute)` returns the survivor and every absorbed row;
  `season_start_for(day)`; a failed read raises rather than answering "nothing". This plan's module goes
  one step further: it does no reads at all, and the audit script fetches.
- `scripts/audit_second_squad_links.py` is the matching read-only audit: `scan(sb, provider_code, since,
  today)`, `main()`, `sides_played(game_rows, provider_id, canonical, tracked)` and `clash_days(mine,
  theirs, first, last, *, reference)` (the PostgREST port of the fused-row scan: different opponent row,
  event and score), `REFERENCE_CLASH_DAYS = 2`.
- `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` is what R19 measures agreement
  against: `squad_words` (with `_WORD`, `_NOISE`), `assess`, `classify`, `fixture_verdict`,
  `opponent_age`, `latest_rows`. Traps: `opponent_age` falls back to the opponent's stored `age_group`
  (R5 forbids it); `fixture_verdict` counts games, not distinct fixtures; `squad_words` drops words of two
  letters or fewer, so "RL" is never a squad word and only R1(b) can separate an ECNL squad from its RL
  squad; its birth-year override of `same_squad` (in `assess`) stays in the triage.
- `scripts/fix_band_cohorts.py`: `attach_fixture_evidence` (opponents' band names, absorbed ids through
  `merged_away_ids`), `load_owner_decisions(sb)` (all four sections, follows merges forward; raises
  `SystemExit` on a bad file, so call it from the script, never the module), `apply_plan` whose apply log
  carries `old_age_group` (R5's relabel source), `cohort_years`, `csv_safe`/`csv_unsafe`, `write_csv`.
  Traps in `attach_fixture_evidence`: counts every game, no scored or `is_excluded` filter, no merge
  resolution of the opponent, a season fixed at import, a short-page stop. Do not reuse it.
- `.claude/skills/splitting-fused-provider-ids/references/finding-at-scale.md` (Sections 1-5) and the
  skill's scripts `list_id_games.py`, `split_provider_ids.py`, `move_game_sides.py`, whose logs the replay
  reads.

### Reusable Utilities

- `scripts/find_cross_provider_duplicates.py`: `get_client()`, `page(build, order_col, size=10000)` (reads
  until empty), `batched(seq, n=100)`, `load_merge_map(sb)`, `resolver(raw)` (whole merge chains),
  `fetch_games(sb, team_ids, columns)`. Script-side only (heavy imports).
- `src/utils/team_utils.py`: `extract_band_birth_year(name, current_year=None)` (younger year of the first
  band; refuses runs of more than two years) and `calculate_age_group_from_band(younger, current_year=None)`
  (uppercase label, folds the U18 band into U19, None when aged out). Compare bands by younger year, never
  by label: labels cannot tell the two u19 bands apart.
- `src/utils/team_name_utils.py`: `birth_years`, `_UAGE_TOKEN`, `normalize_club_for_comparison`,
  `has_ecnl_rl`, `has_ecnl_only`, `has_protected_division`.
- `scripts/find_squad_key_duplicates.py`: `LEAGUE_PATTERNS`, `stated_leagues`, `is_protected_division`.
  Trap: `COMPATIBLE_LEAGUES` treats Pre-ECNL and ECNL as compatible, the opposite of R7; read tier words
  with `stated_leagues` and compare sets, not with `leagues_conflict`.
- `src/utils/club_normalizer.py` `normalize_to_club(name)` and the matcher's fallback
  `normalize_club_for_comparison` (`src/models/game_matcher.py`), for R7's club test.
- GotSport reads: `scripts/discover_teams_from_opponents.py` `GotSportResolver` (paced, keeps the raw
  gender string, records failures) rather than `src/utils/gotsport_team_details.TeamDetailsResolver`,
  which is unpaced, collapses a 404 and a failure into `{}`, maps Coed to None and folds u20 into u19.
- TGS reads: `scripts/scrape_tgs_event.py` `get_event_details`, `get_games_for_flight(event_id,
  flight_id)` (returns `[]` on any failure, so an empty active flight is unevaluated, not "no games"), and
  the flight's place in `girlsDivAndFlightList`/`boysDivAndFlightList` for gender.
- `src/models/game_matcher.py` `SCHEDULE_ID_SUFFIX_PROVIDERS` (GotSport, not TGS): a repeat-day GotSport
  game's `game_uid` ends in a fifth `:<schedule_id>` field.
- `scripts/exclude_none_opponent_games.py` `cascade_key(game)` and `cascade_collisions(to_exclude,
  all_games)`: the exclusion trigger's exact key (date, sorted raw master ids, scores; not merge-resolved;
  two null scores match).
- `src/rankings/data_adapter.py` `fetch_games_for_rankings(supabase_client, lookback_days=365, ...)`
  (async, pandas; applies the window, scored, `is_excluded`, `team_ranking_exclusions`, merge resolution
  and self-game filters; merge resolution only when a `MergeResolver` is passed) and
  `src/etl/glicko_config.py` `GlickoConfig().MIN_GAMES_PROVISIONAL` (10), a class attribute.
- Test doubles: `tests/unit/test_second_squad_guard.py` `_Query`, `_DB`, `game()`, `ROW_CAP`, which
  `tests/unit/test_audit_second_squad_links.py` already imports.

### Convention Anchors

- The rule lives in `src/utils/<name>.py` with stdlib and `src.utils` imports only; the measurement in
  `scripts/audit_<name>.py`, importing siblings packaged (`from scripts.x import ...`); tests in
  `tests/unit/`. CI ruff covers `src/` and `scripts/`, not `.claude/skills/*/scripts`.
- Read-only audit shape (`scripts/audit_second_squad_links.py`): ROOT on `sys.path`, `.env` then
  `.env.local`, a docstring naming what it reads, writes and cannot see, argparse with
  `RawDescriptionHelpFormatter`, `--out-dir` defaulting to `data/exports` (gitignored), timestamped CSVs
  with `csv_safe` on provider text, a printed summary and `wrote <path>`, `return 0`.
- Paging: order by a unique column, advance by rows returned, stop on an empty page, `.in_()` in batches
  of 100. Do not copy the short-page stop in `attach_fixture_evidence`, `triage.fetch_games`,
  `list_id_games` or `MergeResolver`.
- Tests drive `scan` and `main` through the strict `_DB` (columns per table, `range()` needs `order()`,
  `in_` ≤ 100, calls recorded at `execute()`), not only the inner helpers.
- Moving `squad_words`: `tests/unit/test_reconcile_gotsport_skill.py` pins it as `triage.squad_words`, and
  `scripts/check_age_skill_assumptions.py` loads the triage by path; keep `squad_words`, `_WORD` and
  `_NOISE` importable from the triage under the same names.
- Hand-fix logs (outside the repo, under `data/exports/`): split logs `{at, new_team, aliases: [{provider_id,
  provider_team_id, from, to, prior_method}]}`; move logs, a list of `{game_id, side, from, to, result}`;
  per-folder `progress.json` (different schema in `fused_rows_2026-12-09`, `owner_review_2026-12-10`,
  `atlfire_girls_split_20261209`); TGS moves of 2026-12-10 named only in `runs/move_*.out` last lines;
  merge reverts in `runs/revert_*_exec.json`; hides in `unscored_excluded.json`; renames in
  `apply_team_fields_*.csv`; ages in `fix_band_cohorts_apply_*.csv`. Not logged: the
  `teams.provider_team_id` suffix writes, and whether a split target pre-existed. Reconcile logs and triage
  CSVs are `csv_safe`-escaped: read with `csv_unsafe`.
- Merge provenance: `team_merge_map` (`deprecated_team_id`, `canonical_team_id`, `merged_at`,
  `merged_by`), `team_merge_audit` (`action`, `deprecated_team_snapshot`, `performed_at`), and
  `team_cleanup_changes.log_file`, whose path holds `\merges\auto\` for the cleanup's automatic lane.

### Proposed Alignment

Mirror the `second_squad_guard` / `audit_second_squad_links` pair, with the module made pure (evidence
in, decision and proposal out) and every read in the audit script. Count distinct fixtures fresh rather
than reusing the triage's or the age fixer's game-counting helpers.

## Implementation Steps

1. **The module and its inputs** (`src/utils/reused_provider_ids.py`, new)
   - Import only the standard library, `src.utils.team_utils` and `src.utils.team_name_utils`. Everything
     that needs another module is computed by the caller and passed in: club identity (the caller applies
     `src/utils/club_normalizer.normalize_to_club` and falls back to `normalize_club_for_comparison`, as the
     matcher does), tier words (the caller reads each name with `scripts/find_squad_key_duplicates.stated_leagues`
     and passes the frozenset; the module compares sets for equality, never `COMPATIBLE_LEAGUES`), and league
     words for the squad-word test (the caller passes the lowercased letters of every
     `find_squad_key_duplicates.LEAGUE_PATTERNS` match in a name).
   - Frozen dataclasses for the inputs: a fixture (game id, date, the raw team row the side is filed under,
     the side's provider id, the raw opponent row, the merge-resolved opponent row, the opponent's current
     name and club, own and opponent score, event, `game_uid`, scored, excluded); a provider statement (name,
     age label, raw age label, raw gender string, club, state, read ok or failed, and the date of the newest
     scheduled game that dates it, or None); the linked team T (ids, current and original name, stored age
     group, gender, state, club identity, tier set, own provider and `provider_team_id`, the qualifying
     younger relabel's `old_age_group` or None, the protected flag, the owner-decision hold, rows merged into
     T); a merge edge (deprecated row, survivor, merged_at, actor, reverted_at, automatic-lane flag); and the
     outputs: a decision (`settled` / `unsettled` / `none`, reasons, the moving id, evidence counts) and a
     proposal.
   - The protected flag (R3) is true when T or the id carries a `modular11` or `mlsnext_kitman` alias, or a
     name holds `MLS NEXT`, or a standalone `AD`, `HD` or `EA` token. An ordinary `ECNL` or `ECNL RL` name is
     not protected: do not use `team_name_utils.has_protected_division` or
     `find_squad_key_duplicates.is_protected_division`, whose policies differ from R3.
2. **Band reading and counting** (R5)
   - Read an opponent's band from its name for a game date: a two-year band by its younger year through
     `extract_band_birth_year`; a U-age (`_UAGE_TOKEN`) only for games on or after the season start, since
     the name is today's; a lone birth year never. Compare bands by younger year; stored u19 is the set of
     its two bands. T's band is its stored age group's band(s), or the qualifying relabel's `old_age_group`.
   - Count distinct fixtures (one per date and merge-resolved opponent) per season voting for either of two
     candidate bands, and report the minimum (2) and ratio (3:1) separately, so each can be tested alone.
3. **Moved shared definitions**
   - Move `squad_words`, `_WORD` and `_NOISE` from `triage_reconcile.py` into the module unchanged; the
     triage imports them under the same names, and its birth-year override in `assess` stays.
   - Move `cascade_key` and `cascade_collisions` from `scripts/exclude_none_opponent_games.py` into the
     module, and `clash_days` (with its `Side` record) from `scripts/audit_second_squad_links.py`; both scripts
     re-import them under the same names, so `exclude_merge_duplicate_games.py`,
     `exclude_unplayed_forfeit_games.py`, `exclude_unscored_fixture_twins.py`,
     `exclude_rescheduled_fixture_leftovers.py` and `reconcile_tgs_scores.py` keep importing them unchanged.
4. **The case decision** (R1-R4)
   - `raise_case`: true when the squad-word test (squad words with the passed league words removed, both
     non-empty, disjoint) finds a different squad, when a same-provider clash day exists by `clash_days`
     with `reference=True`, or when T carries a qualifying younger relabel; false for an id with no game
     since Aug 1 unless T carries a qualifying relabel.
   - `decide`: R1(a) with each conjunct as its own check (provider band from the name, or for GotSport the
     age, agreeing when both state one; band differs from T's; squad words disjoint; this season at least 2
     fixtures and none for T's band; last season at least 2 fixtures at 3:1 for T's band); R1(b) (two or
     more clash days, counting a day only when the two opponents' club identities or bands differ, and both
     registrations read and named differently by name, age or gender); R2's moving id (each id needs at
     least 2 fixtures in each season, else unsettled; the id whose band steps moves; with no step, the id
     equal to T's own provider and `provider_team_id` stays); R3's reasons, each its own flag; a raised case
     not meeting R1 is unsettled. A provider statement with no dating game since Aug 1 is not current and the
     case is unsettled with that reason; a failed read makes it unevaluated, not unsettled.
5. **The proposed fix** (R6-R11)
   - `propose_target` (R7): from the candidate teams passed in (the caller excludes teams created after
     the case's as-of time), keep those matching the provider, club identity, the provider's gender (a
     missing or `Coed` gender is an R3 reason), T's state, band by younger year, the name equal to the
     provider's current name once both drop the club prefix and are case- and punctuation-folded, an equal
     tier set, no other live same-provider alias with a game since Aug 1 unless carded to move, and no game
     on it or a row merged into it against the moving id or on a moving-id clash day. Exactly one is the
     target; two or more, or one claimed by another case, is unsettled; none proposes a new team from the
     provider's name, `calculate_age_group_from_band`, the provider's gender, and T's club and state, unless
     T has no state, which is unsettled.
   - `propose_games` (R8): this season's fixtures of the moving id; for a stepped id, any fixture at T's
     band makes the season mixed and the case unsettled; the season before only in R2's no-step case, only
     with that season's own clash day or head-to-head, and only when the moving id's opponents that season
     sit in the band it plays now.
   - `propose_hides` (R9): the raw rows holding each game; unscored fixtures to hide; games the target or a
     row merged into it already holds, matched first by GotSport repeat-day id (a `game_uid` fifth field that
     is the game's GotSport match id, not an age label: the caller passes the game's provider match id where
     it has one and the module compares those) and otherwise by date, merge-resolved opponent and oriented
     score; T's copy listed to hide; and for every hide the games `cascade_collisions` would also hide, from
     the games the caller passes as sharing a `cascade_key`. A collision outside the authorised set, or same
     date and opponent with a different score, makes the case unsettled.
   - `propose_rename` (R10): rename T only when exactly one of T's staying registrations has a provider name
     that equals T's current name under the same folding as R7; otherwise propose the ages decline. Also
     report the staying registration and, when the old squad plays this season on another id, that id as
     the merge candidate (R6).
   - `merge_path` (R11): from the merge edges passed in, walk the id's path to T as of the case date using
     `team_merge_audit` `merge` actions and their own endpoints and actors (not `team_merge_map`'s current
     survivor, which a later merge rewrites), skipping edges reverted before that date. The first holder is
     the row whose raw id carries the id's games before the first merge. An edge is a job when its actor is
     `pitchrank-bot` or `cleany-auto`, or it is `team-cleanup:<run>` and its own `team_cleanup_changes` row
     (same merged-away team, applied at the merge time) has a `log_file` under `\merges\auto\`. A person or
     an untraceable edge is an R3 reason; an edge whose own season shows two squads proposes a revert.
   - Age restore (R6) for a qualifying relabel: restore `old_age_group`.
6. **The measurement** (`scripts/audit_reused_provider_ids.py`, new; R19)
   - **Population, in this read order.** (1) Every hand-fixed case from 2026-12-09/10. (2) The 2026-11-23
     triage's `reused_id` and `relabel` rows (read with `csv_unsafe`, names from the triage). (3) GotSport:
     the newest reconcile-log row per team (`triage_reconcile.latest_rows`) whose logged GotSport band
     differs from the stored one, evaluated on the team's GotSport alias the log names, with the logged
     GotSport name as the pre-read name for the squad-word test. (4) Same-provider clash pairs found with
     `sides_played` and `clash_days` over the season's games. (5) Qualifying younger relabels: rows with
     `result = updated`, new age younger than old, from every `fix_band_cohorts_apply_*.csv` under
     `data/exports` and `~/pitchrank-cleanup-runs/exports`, dated since Aug 1, excluding the 2026-12-09/10
     corrections, the newest row per team winning; kept only when the team's band-named opponents in the
     season before sit at the old band (2 fixtures, 3:1), as R12 says. (6) TGS: ids in the flights of TGS
     events whose games were saved in the last four weeks (`reconcile_tgs_scores.event_id_of` on
     `games.source_url`). Read GotSport answers in that order, ranked teams first within (3) and (5), up to
     `--gotsport-limit`; every candidate left unread is reported as unread.
   - **Provider reads.** GotSport through a paced resolver modelled on
     `discover_teams_from_opponents.GotSportResolver` (keeps the raw gender string, records failures); the
     statement's date is its newest stored game since Aug 1. TGS through `reconcile_tgs_scores._get_json`
     on the event's schedule-or-standings endpoint, reading `girlsDivAndFlightList` and
     `boysDivAndFlightList` separately for gender, then `get_games_for_flight` for names and `gameDate`; a
     `LiveFetchError` or an empty active flight is unevaluated. `--offline` uses the saved GotSport answers
     (`fused_rows_2026-12-09/gotsport_details.json`) dated by stored games, and marks TGS cases unevaluated
     (the snapshots hold no gender).
   - **Pre-fix replay.** `--input-root` names the export folders. For each case, inventory its receipts
     (split logs, the move logs that `progress.json` or the `runs/*.out` last lines name, `merge_snapshot`
     undos in `progress.json`, `runs/revert_*_exec.json`, the merge logs the fixes made, hides in
     `unscored_excluded.json` and `logs/*unscored*`, renames, ages), keep only completed operations (move
     `result` `moved`; split aliases actually listed; apply-log `result` `updated`), and reverse them newest
     first on an in-memory copy: alias owners, game sides joined by game id and side, merges and reverts,
     hides, names and ages. Exclude teams created after the case's first fix from R7 candidates
     (`teams.created_at`). List cases whose receipts are incomplete as unrebuildable, with the missing piece.
   - **Scoring.** A hand fix counts as matched when the rule settles it with the same moving id, the same
     target (existing team, or a new team), and the moved game ids equal to the completed moves since Aug
     1; a verified `none` or an unsettled case is a reported miss with its reason. Triage agreement maps
     `reused_id` to settled-or-unsettled and `relabel` to `none`, and reports triage rows that are also in
     source (5) apart, since R4 raises those by construction.
   - **Age lanes.** For the latest plan of each family (the bulk lane, the Tuesday recheck, the triage
     relabel and reused-ID plans, the cleanup ages `plan.csv`, each chosen by modified time), count the rows
     R18 would hold, split into: missing provenance (no registration or evidence source, which today is
     every legacy row), changed link, dormant id with a different-squad name, raised case, and failed read.
   - **Crossings.** Load with `asyncio.run(fetch_games_for_rankings(sb, merge_resolver=MergeResolver(sb)))`
     to count each team's eligible games once per game, then recompute the same counts from the raw games
     with the loader's filters (365-day window, both ids present, scored, not excluded,
     `fetch_excluded_team_ids`, merge resolution, no self-game) and fail loudly if the two disagree for any
     team. Apply every settled proposal's moves, hides and merge changes to the raw copy, re-filter, and
     report teams crossing `GlickoConfig().MIN_GAMES_PROVISIONAL` in either direction, including teams that
     start or end at zero. The loader and the provider readers are parameters of `scan`, so tests can
     replace them.
   - **Output.** CSVs under `--out-dir` (default `data/exports/reused_ids_measure_<stamp>/`, gitignored),
     `csv_safe` on provider text, and a plain summary printed for the owner. The script writes nothing to
     the database.
7. **Tests**
   - `tests/unit/test_reused_provider_ids.py`: one fixture per conjunct and reason, each violating exactly
     one, asserting the literal decision and reason: band reading (two-year band, u19's two bands, a U-age
     only this season, a lone birth year never placing); distinct-fixture counting; the 2-fixture minimum
     and the 3:1 ratio in the season before, and zero-for-T this season, each tested alone; R1(b)'s day
     filter (same-club-and-band opponents do not count) and both-registrations-named-differently; R2's
     step, no-step anchor, and missing history; each R3 reason on an otherwise-settled case; target
     selection with zero, one and several candidates, a competing claim, a merged row's clash, and T with
     no state; the repeat-day id versus an age-suffixed uid; a cascade collision; the merge path with a job
     merge followed by a person's merge and a reverted edge; the protected flag (ordinary ECNL not
     protected; standalone AD/HD/EA, MLS NEXT and a Kitman alias protected); and `squad_words`, `cascade_key`
     and `clash_days` unchanged through their old import paths.
   - `tests/unit/test_audit_reused_provider_ids.py`: a strict double extended from
     `tests/unit/test_second_squad_guard.py`'s `_Query`/`_DB` for this script's tables and columns
     (including `game_uid`, `games.created_at`, `teams.team_name_original`, `team_merge_audit`,
     `team_cleanup_changes`, `team_ranking_exclusions`), `order(col, desc=...)`, a row cap above what a
     ten-game case needs, and `insert`/`update`/`upsert`/`delete`/`rpc` recorded at `execute()` rather than
     raising; drive `scan` and `main` with injected loader and provider readers and `--out-dir tmp_path`;
     assert a literal 9 to 10 and 10 to 9 crossing, a rebuilt hand-fix case, and an empty write list. The
     script's read-failure handler catches only the provider readers' own errors, so an unexpected
     exception fails the test.

## Verification

- `python -m pytest tests/unit/test_reused_provider_ids.py tests/unit/test_audit_reused_provider_ids.py
  tests/unit/test_reconcile_gotsport_skill.py tests/unit/test_second_squad_guard.py
  tests/unit/test_audit_second_squad_links.py -q` passes, plus the tests of every script that imports
  `cascade_key` or `cascade_collisions` (`grep -rln "cascade_key\|cascade_collisions" tests/unit`).
- Mutate one check at a time (each R1(a) conjunct's own test, R1(b)'s day filter, R2's anchor, each R3
  reason, R7's filters, R9's collision rule) and confirm a test named for it fails.
- `python scripts/check_age_skill_assumptions.py --code-only` and
  `python scripts/check_reconcile_skill_assumptions.py --code-only` pass after the moves.
- `python -m ruff check src/ scripts/` is clean.
- Run `python scripts/audit_reused_provider_ids.py --offline` under the write-refusing Supabase proxy
  and read the proxy log: no write attempted. Spot-check five rebuilt hand
  fixes against their `RECORD.md` entries, and confirm every case the owner approved on 2026-12-10 appears
  as matched, a reported miss with its reason, or unrebuildable with the missing piece.
- Then a live run with `--gotsport-limit 600` under the same proxy; confirm the loader cross-check passed,
  the unread count is reported, and the counts are labelled as covering only the read candidates.
- Report to the owner in plain English: how many hand fixes the rule matches, how many it misses and why,
  how many ordinary age-lane rows it would hold, how many cases it would raise, and how many teams would
  gain or lose a published rank.

## Context Files

- `.turbo/specs/reused-provider-ids.md` — R1-R11 and R19, the rules this module encodes
- `src/utils/second_squad_guard.py` — the pure-module pattern to mirror
- `scripts/audit_second_squad_links.py` — the audit pattern, `sides_played`, `clash_days`
- `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` — `squad_words` to move; the triage
  R19 compares against
- `scripts/fix_band_cohorts.py` — `load_owner_decisions`, `cohort_years`, CSV helpers, apply-log fields
- `src/utils/team_utils.py` — the band readers
- `scripts/find_cross_provider_duplicates.py` — paging, batching, merge resolution, game fetch
- `scripts/exclude_none_opponent_games.py` — `cascade_key` and `cascade_collisions`
- `.claude/skills/splitting-fused-provider-ids/references/finding-at-scale.md` — the clash scan, the
  older-games rule, renaming
- `tests/unit/test_second_squad_guard.py` — the strict doubles
