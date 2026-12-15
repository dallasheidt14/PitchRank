---
status: done
spec: .turbo/specs/reused-provider-ids.md
---

# Plan: Stop the age lanes following a handed-over id

## As built (2026-12-15)

Where the build departed from the steps below, and why. Three review rounds shaped most of it.

- **The hold judges the row the write targets.** `reused_id_holds` judges each plan row's own live
  team and the rows merged into it, not its merge survivor: the update lands on the plan's row. A
  live row that still carries a merge entry into another planned row sits in both families, and each
  gets its games; filing a game under one family made a hold depend on id order. Opponents are
  identified through the merge map whether or not they are in the plan.
- **Team ids are read as the database reads them.** `team_key` canonicalises only the uuid
  spellings Postgres accepts (any case, balanced braces, a hyphen after any group of four digits) and
  leaves any other spelling to fail at the first read. `apply_plan` canonicalises every plan row's id
  and `--exclude` once at selection, so exclusions, owner decisions, holds, the update and the log
  name the same row; revert still canonicalises a log's ids.
- **A blank provider id is no second registration.** The rule's other-ids list drops blank sides,
  which it had read as another registration; 1,834 GotSport game sides this season carry one.
- **The audit models the write's own guard.** In `fix_band_cohorts.py`, `write_matches` restates
  the update's filters for the audit and `miss_result` gives the applier and the audit their miss
  labels; `test_the_audit_counts_what_an_executed_apply_writes` keeps the update and `write_matches` in
  step. A row counts as written only when the update would match it exactly (a stored
  `u20`, which `normalize_age_group` folds into `u19`, is one), and otherwise as already applied,
  moved since the plan or team gone. A blank deprecation flag now logs `skipped_deprecated`.
- **The reconcile skill relabels before it renames.** Step 6c relabels and Step 6d renames only the
  teams an apply log of that relabel records `updated`: a rename first would put GotSport's name on a
  team the relabel then holds. A row held for naming no registration or GotSport name is left and
  reported; a later reconcile's row is applied alone as a one-row plan.
- **`archive_split.py apply --plan`** is optional and ignored; apply refuses whatever it is given.
- **Spec R18** now names the logged GotSport name (no GotSport call at apply, owner 2026-12-14) and
  holds a row with no logged name instead of a failed read.

Measured in the read-only rehearsal (GET/HEAD-only guard, 0 requests refused), each lane's latest
plan rebuilt with the new fields: bulk 35 written / 7 `held_reused_id` / 1 `held_name_contradicts`;
Tuesday recheck 241 / 11; triage relabel 1,528 / 7 / 91; cleanup ages 1,117 / 11 / 9. An execute
run through a recording client recorded exactly the bulk lane's 35 updates, each after the apply log
held its row. About 3 of the 36 held rows look like one squad read as two (IMP-455); the triage
needs read retries on a large rebuild (IMP-454); IMP-456 and IMP-457 record two small follow-ups.

## Context

When GotSport hands a team's id to a younger squad, GotSport then reports the younger age for that id,
and the age lanes relabel the team to follow it. That is how a U19 girls team landed in the top five
of the U17 board. This plan makes the age applier hold those moves while ordinary same-squad
corrections keep flowing, using the shared rule in `src/utils/reused_provider_ids.py`. It also closes
the old reconcile route that splits a reused id the opposite way (`archive_split.py`), so that route
cannot run on a case the weekly stage will own.

The hold sits at `fix_band_cohorts.apply_plan`, the write boundary every age lane's plan goes through
(`scripts/repair_out_of_board_cohorts.py` writes ages outside it; see Risks). For it to work, every
builder of a GotSport-derived age plan has to carry the GotSport registration and the evidence source
into each row. Old plans without those fields are held and rebuilt.

Covers spec R17 and R18. The owner's 2026-12-14 change to R3 (cases on lane-relabelled teams go to a
card) does not touch this plan: the hold acts on a *raised* case (R4), settled or not.

Calls this plan makes where the spec leaves room, with the owner's answers where they were asked:

- **Which rows are GotSport-derived.** Every bulk-lane, Tuesday-recheck and reconcile-triage row is,
  `A_own_name_band` bulk rows included: their value is GotSport's cohort, which the team's own band
  merely agrees with (the 2026-12-11 measurement counted them the same way). In the cleanup ages
  stage, two kinds are:
  - `ulabel_plays_up` rows: this season's opponents back the stored group and only
    `gotsport_age == key` turns the stale U-label into a move (`review_age_labels.py:416-428`);
  - `Y_single_year` rows whose cohort came from the GotSport age fallback (:442-443).
  Band and `ulabel_confirmed` rows take their value from the team's own name. Other `Y_` rows come
  from the division, opponents or year witness choosing between the two cohorts the team's own birth
  year fits. The hold passes all of these, and the moves the owner asks for by hand.
- **GotSport's name is the logged one** (owner, 2026-12-14: "Keep the logged name"). The applier
  makes no GotSport call. The name compared and the age being written come from one reconcile
  lookup, so they describe the same squad. A row with no GotSport name is held: the lookup failed,
  or the reconcile blanked a placeholder or retired name.
- **No "moved younger this season" trigger in the applier** (owner, 2026-12-14: "Drop it from the
  check"). R4 also raises a case for a team in R12's relabelled-team source. The applier passes the
  rule no relabel (`relabel_old_age_group=None`). Its other tests still run on every GotSport row,
  and the weekly stage keeps R12's relabelled-team source. Doing it faithfully at apply time needed
  four more pieces:
  - R12's previous-season filter;
  - a per-merge-family reduction of the apply logs;
  - finding the main checkout's logs from a worktree;
  - skipping a pilot's own move.
- **Missing provenance is its own result**, `held_no_provenance`, so the weekly stage, which reads
  `held_reused_id` rows as candidates (R12), never mistakes an old plan for a reused-id case.
- **No landing re-check after a hold** (owner, 2026-12-14: "Drop it"). The bulk and recheck
  builders clear a collision by assuming every mover leaves its cohort (`fix_band_cohorts.py:581-600`,
  `weekly_age_recheck.py:129-140`). A held move can therefore leave a same-named team where
  another row lands. That was measured read-only on 2026-12-14 (see Risks): 0 such rows in each
  lane's latest plan, and 10 of 51,178 rows across the 70 plans on disk.
- **A failed database read during the hold stops the apply before its log and before any write**, as
  `second_squad_guard` does for links, rather than holding every row.

## Pattern Survey

Worktree `C:\pitchrank-reused-ids-02` at HEAD 998a9842c (= origin/main). Every path below is under that root. Anything not read directly from source is marked **(inference)**.

### Answers to the survey questions

**(a) Who builds age plans, and who calls `apply_plan`**

The registration is already recorded upstream. The reconcile log writes `provider_team_id` in `log_row` (`scripts/reconcile_teams_with_gotsport.py:486-491`). That value is the newest approved GotSport alias in the rankings id space, picked by `fetch_gotsport_aliases` (`src/utils/gotsport_alias.py:55-84`, rule at :82). The log also carries `action`: `skipped_lookup_failed`, `skipped_gone` and so on (`reconcile_teams_with_gotsport.py:416-419`). **Every builder below drops the id.**

1. **Bulk lane**
   - Built by `scripts/fix_band_cohorts.py` `build_plan` (:533-629), which runs when the script gets no arguments. Candidates come from `derive_candidates` (:295-323), which keeps only `team_id_master`, `audit_age_group`, `new_age_group` and `gotsport_team_name`, so the log's `provider_team_id` is lost.
   - Output: CSV `fix_band_cohorts_plan_<stamp>.csv` with columns `PLAN_FIELDS` (:81-97), written at :603-604.
   - The value is always GotSport's younger cohort, confirmed by `single_band(gotsport_team_name, team_name)` (:312, :562; `single_band` at :211-215).
   - `evidence_tier` is one of `A_own_name_band`, `B_gotsport_name_only`, `C_bare_year_fits` or `D_name_contradicts` (:355-370).
   - Holds are set as plan `action` values while the plan is built: `held_name_contradicts` and `held_fixtures_disagree` (:583-587), `would_update_collision` (:596-600), and several `skipped_*` values (:548-573).
   - **(inference)** It is ambiguous whether an `A_own_name_band` row counts as "own name". The value is GotSport's cohort, and our own band happens to agree.
2. **Tuesday recheck**
   - This is not a GitHub workflow. It is a Windows Task Scheduler job, "PitchRank Weekly Age-Group Recheck" (`.claude/skills/reconcile-gotsport/SKILL.md:400-403`), that runs `scripts/weekly_age_recheck.py`. Nothing in the repo registers the task.
   - `pending_population` (:57-105) builds rows from the reconcile logs and drops `provider_team_id`. It sets `evidence_tier="W_weekly_recheck"` (:102).
   - Output: CSV `weekly_age_recheck_plan_<date>.csv` via `fbc.write_csv(..., fbc.PLAN_FIELDS)` (:146-147). Only `would_update` rows are written.
3. **Reconcile triage** (`.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py`)
   - `assess` puts `provider_team_id` in the triage CSV (:429). The value is the reconcile log's, falling back to `teams.provider_team_id`, which is not checked to be a GotSport id **(inference: it may belong to another provider)**.
   - `write_plans.age_plan_row` (:542-561) drops it. It sets `new_age_group = gotsport_age_group`, so every row is GotSport-derived, plus `action` `would_update` or `pending_split` and `evidence_tier` `R_relabel` or `R_reused_id`.
   - Output: CSVs `reconcile_triage_{relabel,reused_id}_age_plan_<stamp>.csv` (:564-568).
4. **archive_split's relabel step**
   - `.claude/skills/reconcile-gotsport/scripts/archive_split.py:260-285` writes a one-row CSV, `archive_split_relabel_<stamp>_<record>.csv`, with `evidence_tier "R_reused_id"`. It knows the GotSport id (`r['record']`) but does not write it into the age row.
5. **Cleanup ages stage**
   - `scripts/team_cleanup/propose_week.py:219-233` runs `review_age_labels.py review`, then `write-plan --groups 1,2,3,4,5` into `ages/plan.csv`.
   - `write_plan` (`.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py:498-519`) uses its own copy of `PLAN_FIELDS` (:77-81) and a `DictWriter` that raises on unknown keys. Tiers: `A_own_name_band`, `U_own_name_ulabel_opponent_confirmed`, `U_own_name_ulabel_plays_up`, `Y_single_year` (:501-503).
   - The review reads only the GotSport name and age from the reconcile logs, not the id (:250-258).
   - **GotSport chooses the age in one place only:** for `kind == "year"`, when the division, the band-named opponents and the year witness all fail to decide (:436-445, `pick = {r["gotsport_age"]}` at :442-443).
   - `ulabel_plays_up` requires `gotsport_age == key` (:419), but its value comes from the team's own U-label.
   - Nothing marks a GotSport-chosen row: every year row is `Y_single_year`, and `fixture_verdict` is `review_group_<g>_<cat>`. The audit's age-lanes count treats only `A_` tiers as own-name (`scripts/audit_reused_provider_ids.py:1474`).
6. **Other builders**
   - `.claude/skills/correcting-team-age-groups/scripts/sweep_stage1.py:63-137` (one-off, hardcoded paths) writes `fix_band_cohorts_plan_all_{t1,gs}.csv`, including the tier `U_own_name_ulabel_gotsport_agrees` (:120).
   - Hand-written plans with `evidence_tier owner_request_<date>` (age skill `SKILL.md:270-283`).
   - Own-name `held_fixtures_disagree` rows copied into a new plan (reconcile `SKILL.md:390-396`).
   - Synthetic plans in the self-checks: `scripts/check_age_skill_assumptions.py:375-388`; `scripts/check_reconcile_skill_assumptions.py:571-638` and :803-860.

**Every caller of `apply_plan`**
- `fbc.main` (:856-871), reached through the CLI `--apply`.
- `archive_split.apply`, via a subprocess running `fix_band_cohorts.py --apply <ages> --execute` (:285).
- `scripts/team_cleanup/apply_stage.py` `applier_command` (:594-596), which passes `--execute --skip-name-contradictions --exports-dir --actor`, run through `run_batch` (:1279-1307).
- `check_age_skill_assumptions._run_applier` → `fbc.main()` (:391-398).
- `check_reconcile_skill_assumptions`: `check_triage_plans` → `run_main(db, fbc, "--apply", ...)` (:619), and `check_archive_split` through `_InProcess` (:742-780).
- Tests:
  - `tests/unit/test_fix_band_cohorts.py` `_apply` (:186-195), plus the patched `apply_plan` at :285 and :536.
  - `tests/unit/test_check_age_skill_assumptions.py:328-342`.
  - The fake applier in `tests/unit/test_team_cleanup_apply_stage.py:467-488`.
- Documented commands: reconcile `SKILL.md:295` and :363; age `SKILL.md:257`; the report text in `weekly_age_recheck.py:32` and :186-189.
- `scripts/audit_polluted_gotsport_aliases.py:307` has its own unrelated `--apply`.
- **Exception to "one write boundary":** `scripts/repair_out_of_board_cohorts.py:251` writes `age_group` from GotSport directly and never goes through `apply_plan`.

**(b) `apply_plan` as it stands**
- Signature (`fix_band_cohorts.py:677-691`): `(sb, plan_path, execute, limit, include_collisions, strong_only, boarded_only, unboarded_only=False, exclude=frozenset(), gotsport_only=False, skip_name_contradictions=False, exports_dir=None, actor=DEFAULT_ACTOR)`.
- Row schema: `PLAN_FIELDS` (:81-97). The log adds `result`, `hold_reason` and `actor` (:98). `write_csv` uses `extrasaction="ignore"` (:258), so a field missing from `PLAN_FIELDS` is silently dropped. `TEXT_FIELDS` get formula escaping (:224, :253-255).
- Selection: `action` in {`would_update`} plus collision rows when asked, minus excludes and the strong/gotsport/boarded filters (:696-706).
- Holds today (apply-time only):
  - `held_owner_decision`: decisions are re-read and merge-followed (:707-714; `load_owner_decisions` :493-530).
  - `held_name_contradicts`, only with `--skip-name-contradictions` (:716-719; `name_contradiction` :649-668).
  - `held_fixtures_disagree` is a plan action from `build_plan`, never an apply result.
- Order and limit: writable rows sorted by id; `--limit` slices them, and **with any `--limit` the held rows are left out of the log** (:721-727; backlog IMP-327, `.turbo/improvements.md:2029-2031`).
- Log: written before the first write (:729-735), checkpointed every 500 rows (:756-758), rewritten in `finally` with `in_flight` → `unconfirmed` (:759-767).
- Results:
  - Dry run: `would_update`.
  - Execute: `planned_not_applied` → `in_flight` → `updated`, or a `classify_miss` outcome: `skipped_missing`, `skipped_deprecated`, `already_applied` or `skipped_moved` (:635-641, :745-755).
  - The summary is a `Counter` (:769-771); the header prints "N to write, M held" (:737-739).
- Each write is guarded on team id, `is_deprecated=False` and the planned old age (:746-754).
- `revert` (:777-810) replays only `REVERTABLE` = `updated`, `unconfirmed`, `in_flight`, `planned_not_applied` (:79), so held rows are never reverted. It holds decided teams, and its outcomes are `held_owner_decision`, `would_revert`, `reverted` and `skipped_changed_since`, the last two with an `_unconfirmed` suffix where it applies.
- CLI flags: :814-846. `--dry-run` wins over `--execute` (:850); a negative `--limit` is refused (:848-849).
- Tests pinning each behaviour (`tests/unit/test_fix_band_cohorts.py`):
  - Guards: :205, :216, :228, :240.
  - Dry run: :267, :279.
  - Limit: :296, :374, :385.
  - Name hold: :310, :765.
  - Owner holds: :784, :830, :939, :954, :967.
  - Revert: :324, :335, :347, :360, :402, :412, :422, :799, :813.
  - In-flight: :431, :480.
  - Exports dir and actor: :494, :507, :532, :549.
  - Unreadable decisions: :877.
  - Plan holds: :730, :891.
  - Self-check coverage: `check_age_skill_assumptions.check_applier` (:401-445) and its tests at `test_check_age_skill_assumptions.py:326-366`.

**(c) What the shared rule needs** (`src/utils/reused_provider_ids.py`; pure, no database or provider client, docstring :7-9)
- Public signatures:
  - `raise_case(case: Case) -> bool` (:519)
  - `decide(case: Case) -> Decision` (:645)
  - `evaluate(case, candidates=(), edges=(), cascade_games=(), moving_this_week=frozenset()) -> tuple` (:977-983)
  - `different_squad(name_a, name_b, clubs=(), league_words=()) -> Optional[bool]` (:416)
  - `squad_words(name, club)` (:62)
  - Verdicts `SETTLED`, `UNSETTLED`, `NONE`, `UNEVALUATED` (:28)
- Dataclasses:
  - `Case(provider, provider_team_id, team, as_of, fixtures=(), statements={}, pre_read_name="", pre_read_league_words=frozenset(), compound_alias=False, cross_provider_clash=False)` (:231-242)
  - `LinkedTeam(team_id, family, name, original_name, age_group, gender, state, club, club_key, league_words, provider, provider_team_id, relabel_old_age_group, alias_providers, owner_hold)` (:185-201)
  - `Statement(provider_team_id, read_ok, name, raw_age, raw_gender, club, club_key, state, tiers, league_words, dated)` (:168-182)
  - `Fixture(game_id, day, side, row, provider_team_id, opponent_row, opponent, opponent_name, opponent_club, opponent_provider_team_id, own_score, opponent_score, event, match_id, excluded)` (:127-145)
- **`raise_case` needs no GotSport read.**
  - Any `relabel_old_age_group` makes it return True (:524).
  - Otherwise it needs the id to have played since Aug 1 (`_played_since_aug_1` :505-507).
  - The squad-word test uses the read statement's name or, failing that, `pre_read_name` (`case_name` :510-516), compared with `team.name`, `team.club` and the league words (:528-531).
  - The same-day clash with another id on T uses `Side(opponent, event, scores)` and needs merge-resolved opponents (:532-537).
  - So inputs from the database plus the logged `gotsport_team_name` are enough.
  - `decide` returns `UNEVALUATED` if a statement exists with `read_ok=False`, or if none exists for a raised case (:652-657).
- How the audit builds a case (`build_case` :692-756):
  - The family through `View.canonical`/`family`.
  - Teams with `TEAM_COLS` (:76-79).
  - Games since the previous season's Aug 1 with `GAME_COLS`, which include `home_provider_id`, `away_provider_id`, `game_uid` and `event_name` (:80-83, :263-280).
  - Opponent teams; approved aliases on the family (:300-316); providers (:244-246).
  - Owner decisions (`decided`).
  - GotSport through `GotSportStatements.get` → `resolver.resolve` and `resolver.failed` (:521-552), then `statement_from` (:626-642).
- Import side effects in the audit script:
  - `load_dotenv` runs at import in the audit script (:58-59), `find_cross_provider_duplicates.py:67-68` and `reconcile_tgs_scores.py:46-47`.
  - `Reader.__init__` pages the **entire** `team_merge_map` (:247).
  - `Reader.edges` reads every `team_merge_audit` merge and `team_cleanup_changes` row (:322-363); `ranked` reads `rankings_full`.
  - **Circular import:** the audit imports `scripts.fix_band_cohorts` at :65, so `fbc` importing the audit would form a cycle.
  - The pure helpers `club_identity` (:175), `league_words` (:184, built on `find_squad_key_duplicates.LEAGUE_PATTERNS`) and `same_club_key` are importable, but only through that same module **(inference: prefer copying or moving them over importing the audit into a write path)**.
- GotSport reads:
  - `TeamDetailsPacer` (`src/utils/gotsport_team_details.py:47-82`): `__init__(spacing_sec=3.0, cooldown_sec=None→env GOTSPORT_WAF_COOLDOWN_SEC or 300, sleep=time.sleep)`; `get(session, url, *, params, timeout) -> requests.Response`.
  - It sleeps 3 s before each request. On a CloudFront 403 it waits out the cooldown and retries once. If still blocked it sets `stopped=True` and returns the 403; every later call raises `LookupsStopped`.
  - The paced resolver the audit uses is `scripts/discover_teams_from_opponents.py` `GotSportResolver` (:121-180; no `load_dotenv` at import). A 404 is cached as `{}`. Any exception, including a 403 or `LookupsStopped`, goes into `.failed` and returns `{}`. Keys are `name`, `club_name`, `state`, `age`, `gender`.
  - `src/utils/gotsport_team_details.TeamDetailsResolver` (:85-131) has no pacer and no `failed` set, and uses different keys (`age_group`, `state_code`). The reconcile paces it with `time.sleep`.
  - Pacer tests: `tests/unit/test_unknown_opponent_resolvers.py:211,375`; `tests/unit/test_discovery_coed_and_unread_teams.py:247`.
- "No longer links": the audit's `links_to` (:765-771) and `still_linked` (:1337-1345) check for an approved GotSport alias whose canonical owner is the team. `fetch_gotsport_aliases` returns only the newest id per team, so it cannot answer whether an older registration is still linked **(inference)**.
- "Dormant": the audit's lane count checks the case's fixtures for that id since the season start (:1484-1489). `second_squad_guard.ids_played_this_season` (:65-100) yields the ids that played scored, non-excluded games since Aug 1.

**(d) archive_split**
- Every archive plan is a reused-ID plan: `plan_rows` keeps only `class == "reused_id"` triage rows (:101-127). The plan has no class column; its columns are `PLAN_COLUMNS` (:60-73), the file is named `archive_split_plan_<stamp>.csv` (:306), and `read_plan` refuses a file missing those columns (:138-148). So a triage `reconcile_triage_reused_id_age_plan_*.csv` already exits at :142.
- Order of operations:
  - `main` builds the Supabase client before reading the plan (:312-314).
  - `apply` reads owner decisions (:193) and the live team (:201-207).
  - **The first write is `ensure_archive`'s insert (:173-185), with `--execute` only.** Subprocess writes follow at :227-285.
- CLI: subcommands `plan --triage` and `apply --plan [--names ...] [--execute]` (:291-299).
- Tests:
  - `tests/unit/test_reconcile_gotsport_skill.py:457-569`: `test_archive_identity_names_the_season_that_ended`, `test_plan_rows_take_reused_records_only…`, `test_plan_round_trips_and_refuses_a_live_provider_id`, `test_dry_run_creates_nothing`, `test_a_record_the_owner_decided_on_is_skipped_before_any_step`, `test_ensure_archive_creates_once_with_no_provider`.
  - `check_reconcile_skill_assumptions.check_archive_split` (:822-880), which runs `apply --execute` and asserts that each tool logs first and prints its undo, `fix_band_cohorts` included. Its tests are at `tests/unit/test_check_reconcile_skill_assumptions.py:483-537`, and the whole check is pinned at **40 assertions** (:137).
- Open backlog items aimed at this script: IMP-309 (:1914-1922), IMP-326 (:2014-2023), IMP-360 (:2273-2281).

**(e) reconcile-gotsport SKILL.md routing for reused_id** (there is no `references/` folder, and no other skill reference names `archive_split`)
- :14 — reused_id fix: "Move the games before the season start to the old squad's new record, then rename and relabel the reused one".
- :139-141 — "a relabel plan and a reused-ID plan … Reused rows are `pending_split`, which the applier ignores until Step 6 flips them."
- :145-146 — `--probe-gotsport` for reused rows.
- :169-170 — move a doubtful relabel row "to the reused-ID plan as `pending_split`".
- :180 — "Add a reused one's row to the reused-ID plan."
- :184-211 — Step 4, finding the old squad, including the "archive route" at :205-211.
- :215-219 — Step 5 asks the owner about reused rows.
- :228-241 — archive_split's log and undo behaviour.
- :251-263 — Step 6b: `archive_split.py plan` and `apply`.
- :265-276 — `reassign_games_between_teams.py`.
- :278-281 — rename.
- :298-300 — "In the reused-ID plan, change `action` from `pending_split` to `would_update` only on rows whose split and rename you verified".
- :310-311 and :317 — Step 7 checks and follow-ups.
- The description at :3 also says the skill "splits a reused record's games by date".

**(f) Tests and guards a change could trip**
- `tests/unit/test_fix_band_cohorts.py`:
  - Its `_Db` asserts the table is only `teams` or `team_merge_map` (:129-140); `PLAN_ROW` has no new fields (:23-39).
  - `test_an_interrupted_execute…` (:431-447) makes every `table()` call raise, so **any read added before the log write leaves no log** and the test fails.
- `check_age_skill_assumptions`:
  - The `_plan` row has a blank `evidence_tier` (:375-388), and `_Recorder` returns no rows for every read (:158-161).
  - `_Request` supports only `eq`, `in_`, `or_`, `gte`, `is_`, `order`, `range`, `limit` (:140-156). There is no `lte`, `lt` or `not_`.
  - It has **no network audit hook**; only the database client is refused (:168-186).
  - **This check gates the weekly ages stage** (`propose_week.py:113`): a failure marks the stage `skill_stale`.
- `check_reconcile_skill_assumptions`:
  - The `Database` refuses a column a table does not declare, and `games` here has no `home_provider_id`/`away_provider_id` (:91-113).
  - `check_triage_plans` asserts the relabel row reaches the applier as `would_update` (:619-628) with `provider_team_id` blank.
  - The audit hook refuses all network (`scripts/skill_check_offline.py:394-398`).
  - `test_every_check_is_run` is at :125-127.
- `tests/unit/test_team_association_map.py:40-42` and :146-170: a derived glob over `scripts/*.py` for the `team_ranking_data/team_details` literal. Any new resolver copy must avoid `payload.get('age'|'state'|'gender'|'full_name')`.
- `tests/unit/test_audit_reused_provider_ids.py:1404-1440` pins the field names the age-lanes count reads.
- `tests/unit/test_reconcile_gotsport_skill.py:619-635` and :674-692 cover where the triage plans land.
- `tests/unit/test_weekly_age_recheck.py:95-330`.
- `tests/unit/test_review_age_labels.py` covers `credential_roots` only.
- Owner decision floors: `check_age_skill_assumptions.py:72`.

**(g) What reads apply-log results downstream**
- `apply_stage._age_log_changes` (:1046-1060) reports any result outside `("updated","unconfirmed")` as skipped, with `result: hold_reason`.
- `write_record` lists those under "Held or not written" (:1578-1582).
- `review_age_labels.review` counts only `updated` and `already_applied` as earlier fixes (:262-275).
- The audit's `relabelled_teams` counts `updated` only (:1306-1322); its hand-fix inventory likewise (:1119-1120).
- `REVERTABLE` excludes held rows (`fbc.py:79`).
- `.claude/skills/running-team-cleanup/SKILL.md:456-458` tells the operator how to handle held age rows, but names only `held_name_contradicts`.
- The weekly recheck's history and report count `held_name_contradicts` (:164, :203).
- `revert` treats only `held_owner_decision` specially (:793-795).
- No frontend code reads apply logs.

### Analogous Features
- `scripts/fix_band_cohorts.py:707-720` — apply-time holds: a re-read of the owner's decisions and a name check, each setting `result` to `held_*` plus a `hold_reason`, logged before any write.
- `scripts/audit_reused_provider_ids.py:1463-1507` — `lane_counts`, which already implements R18's holds read-only, in R18's order, against `evidence_source` and `gotsport_registration`.
- `src/utils/second_squad_guard.py:121-140` — `second_squad_block`, a write-path guard that resolves the family, reads this season's played provider ids and raises on a failed read (docstring :9-11).
- `.claude/skills/reconcile-gotsport/scripts/archive_split.py:191-200` — a refusal before any step, using the owner-decision skip pattern.
- `scripts/reconcile_teams_with_gotsport.py:391-404` — `classify_lookup`, which separates resolved, gone and failed.

### Reusable Utilities
- `src/utils/reused_provider_ids.py:519` — `raise_case`. It runs on stored fixtures plus `pre_read_name`, with no GotSport call.
- `src/utils/reused_provider_ids.py:416` — `different_squad`, for the dormant-registration name test (the audit uses it at :1492).
- `src/utils/second_squad_guard.py:41-62` — `resolve_target(db, team_id)` → (canonical, family).
- `src/utils/second_squad_guard.py:65-100` — `ids_played_this_season(db, family, provider_id, season_start, as_of)`, the dormancy test.
- `scripts/fix_band_cohorts.py:373-391` — `merged_away_ids`, one-hop absorbed rows.
- `src/utils/provider_ids.py:25` — `clean_provider_id`.
- `scripts/discover_teams_from_opponents.py:121-180` — `GotSportResolver` with a `failed` set, paced by `src/utils/gotsport_team_details.py:47` `TeamDetailsPacer`.
- `src/utils/gotsport_alias.py:49-84` — `is_rankings_space_id` and `fetch_gotsport_aliases`, the registration the reconcile consults.
- `tests/unit/test_second_squad_guard.py` `_DB`/`_Query` — a double for these reads that records when the query runs; the audit tests reuse it (`test_audit_reused_provider_ids.py:26-27`, :86-148).

### Convention Anchors
- One shared plan schema: `fbc.PLAN_FIELDS` is imported by the triage, archive_split, the recheck and the self-checks. `review_age_labels.py:77-81` keeps a hand copy, and `sweep_stage1` uses that copy. New fields have to go into both lists.
- The plan's provenance lives in `evidence_tier` today (`A_`, `B_`, `C_`, `D_`, `W_`, `R_`, `U_`, `Y_`, `owner_request_`). `is_strong` reads it (`fbc.py:644-646`).
- Hold outcomes are recorded as `result` = `held_<reason>` plus a readable `hold_reason`, in the apply log named `fix_band_cohorts_apply_<stamp>.csv` under `--exports-dir`. The team-cleanup loop picks up whichever new log appears (`apply_stage.py:162`, :1283-1303).
- Write-path modules under `src/utils/` are pure or standard-library only and raise on a failed read (`second_squad_guard`, `reused_provider_ids`). Measurement scripts load the whole graph.
- Every tool's behaviour is pinned by a skill self-check that drives its entry point against a strict stand-in database (`scripts/skill_check_offline.py`, `check_age_skill_assumptions.py`). Each claim about a tool is an assertion, and the assertion count is pinned.
- Sibling scripts are imported with the package prefix (`from scripts.x import …`, CLAUDE.md).

### Proposed Alignment
Follow the existing pattern. Carry the reconcile log's `provider_team_id` into every builder under the two field names `lane_counts` already uses (`evidence_source`, `gotsport_registration`). Add the hold beside the owner-decision and name holds in `apply_plan`, recorded as `result=held_reused_id` with a `hold_reason`, and decide all holds before the log is written. Build the hold's reads from `second_squad_guard`, `merged_away_ids` and `rule.raise_case` with `pre_read_name`, not from `audit_reused_provider_ids`: that module loads env files on import, pages the whole merge map, and would form a circular import. Budget explicitly for updating the self-checks. The age check gates the weekly ages stage, and the reconcile check's `check_archive_split` is today the only place `fix_band_cohorts`'s log-before-write and undo output are proven, through the very archive route R17 closes. The open interpretation questions:
- Whether bulk-lane `A_own_name_band` rows count as "own name".
- How to mark the cleanup review's GotSport-picked year rows.
- Whether hand-written plans with `owner_request_` tiers get held.
- Whether held rows should be logged under `--limit` (IMP-327).

## Implementation Steps

1. **Share what the hold needs, without importing the audit into a write path**
   - `scripts/audit_reused_provider_ids.py` loads `.env` at import (:58-59), pages the whole merge map
     in `Reader.__init__` and imports `scripts.fix_band_cohorts` (:65), so neither the applier nor a
     `src/utils` module may import it. Move, don't copy:
   - `LEAGUE_PATTERNS` from `scripts/find_squad_key_duplicates.py:115-123` into
     `src/utils/team_name_utils.py` (which that script already imports); `find_squad_key_duplicates.py`
     imports it back under the same name for its own uses (:286, :296).
     `scripts/backfill_team_leagues.py:47` has an unrelated list of the same name; leave it.
   - `league_words` from `scripts/audit_reused_provider_ids.py:184-190` into
     `src/utils/reused_provider_ids.py`, reading the moved `LEAGUE_PATTERNS`. The audit calls
     `rule.league_words` and drops `LEAGUE_PATTERNS` from its import at :64 (it keeps
     `stated_leagues`), or ruff's F401 fails the lint job. Grep the audit and
     `tests/unit/test_audit_reused_provider_ids.py` for every use before moving.
   - In `src/utils/reused_provider_ids.py`:
     - rename `_played_since_aug_1` (:505) to `played_since_aug_1` and update its two callers
       (:526, :888), so the audit's age-lane count and the hold share one meaning of "played this
       season": scored, not excluded, dated from Aug 1 through `as_of`;
     - add `pre_read_club: str = ""` to `Case` (:232-242);
     - `raise_case` reads its clubs as
       `(case.team.club, case.statement.club if case.statement else case.pre_read_club)` (:529).
     The audit never sets `pre_read_club`, so its answers do not change.
   - `tests/unit/test_audit_reused_provider_ids.py` and `tests/unit/test_reused_provider_ids.py` pass
     unchanged apart from the rename. Add one rule test: a pre-read club strips GotSport's club words
     when there is no statement.

2. **Carry the registration, GotSport's club and the evidence source** (R18's builders)
   - `scripts/fix_band_cohorts.py`:
     - append `"evidence_source"`, `"gotsport_registration"` and `"gotsport_club_name"` to
       `PLAN_FIELDS` (:81-97; `APPLY_LOG_FIELDS` follows);
     - add `"gotsport_club_name"` to `TEXT_FIELDS` (:224), since it is provider text;
     - add the vocabulary as constants: `EVIDENCE_GOTSPORT = "gotsport"`,
       `EVIDENCE_OWN_NAME = "own_name"`, `EVIDENCE_OWNER_REQUEST = "owner_request"`.
     `lane_counts` (`scripts/audit_reused_provider_ids.py:1463-1507`) already reads the first two
     field names.
   - Every GotSport-derived builder takes all three values from the same reconcile-log row it takes
     `gotsport_team_name` from:
     - `gotsport_registration` = `clean_provider_id(row.get("provider_team_id"))`;
     - `gotsport_club_name` = `row.get("gotsport_club_name")`, read the way `gotsport_team_name` is
       read today. The log escapes both, and IMP-451 tracks the unescaping.
   - **Bulk lane.** `derive_candidates` (:295-323) keeps both; `build_plan` (:533-629) writes them
     and `evidence_source="gotsport"` on every row.
   - **Tuesday recheck.** `scripts/weekly_age_recheck.py` `pending_population` (:57-105): the same.
   - **Reconcile triage.** `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` `assess`
     (around :429) adds `gotsport_registration` from the log row only, never the
     `teams.provider_team_id` fallback its `provider_team_id` column uses (that may be another
     provider's id), and `gotsport_club_name`. `write_plans.age_plan_row` (:542-561) writes both and
     `evidence_source="gotsport"` into the relabel and the reused-ID plans. Add both to
     `TRIAGE_FIELDS` (:101-108) too. Its writer drops keys outside that list, and the saved triage
     CSV is what the operator works from when promoting a row by hand (`SKILL.md:175-180`).
   - **Cleanup ages stage.**
     `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py`:
     - In `review`, the reconcile-log read (:250-258) also keeps `provider_team_id` and
       `gotsport_club_name`, written as the review columns `gotsport_registration` and
       `gotsport_club`.
     - Each proposed row records `picked_by`, computed by two pure functions taken out of
       `review`'s loop so they can be tested without a database:
       - `pick_year(allowed, div_says, band_opps_say, witness, gotsport_age)` holds the
         `kind == "year"` choice (:436-445), keeping today's outcomes:
         - The division and opponent votes that name an allowed cohort form the pick. Two different
           cohorts propose nothing, with no fall-through to GotSport. One cohort is reported as
           `division` when the division names it, otherwise `opponents`.
         - Only with no such vote and two allowed cohorts is the year witness asked. `witness` is
           the existing `year_witness(tid, a, b)` closure, returning `(ca, cb, verdict)`.
         - Only then does GotSport's age decide, when it is allowed.
         It returns `(proposed, source, witness_result)`. `witness_result` is the closure's tuple,
         or None when it was not asked, so the caller writes the `year_witness` column
         (`f"{v} {ca}:{cb}"`) from the same evaluation.
       - `picked_by(cat, year_source)` gives `own_name` for band and `ulabel_confirmed` rows,
         `gotsport` for `ulabel_plays_up` rows, and the year source for year rows.
       Add the three columns to the review's `fields` list (:479-482).
     - `write_plan` (:498-519) writes `gotsport_registration`, `gotsport_club_name` and
       `evidence_source`:
       - `gotsport` when `picked_by` is `gotsport`;
       - `own_name` when it is `own_name`, `division`, `opponents` or `year_witness`;
       - blank for any other value, including a review with no `picked_by` column (written before
         this ships). The applier then holds those rows as `held_no_provenance` rather than
         guessing.
     - Append the three fields to the script's own `PLAN_FIELDS` copy (:77-81).
   - **Owner-requested plans.** `.claude/skills/correcting-team-age-groups/SKILL.md` (the one-row
     plan section, :272-283):
     - A row copied from the weekly recheck plan keeps its `evidence_source=gotsport`, registration
       and club, so the hold still checks it.
     - A hand-written row sets `evidence_source=owner_request`, which the hold passes.
     - A copied row that comes back `held_reused_id` is never re-applied. Tell the owner the reason.
       Only when the owner, having seen it, still asks for the move is a new hand-written
       `owner_request` row written: a fresh instruction, not the held row re-labelled.
   - **The sweep scripts.** `.claude/skills/correcting-team-age-groups/scripts/sweep_stage1.py` stays
     as it is. The skill's "Sweeping many teams at once" section (:320-338) gains one line: its plans
     are held as `held_no_provenance` until each row's `evidence_source` (and, for GotSport rows, the
     registration) is set.

3. **The hold, as a `src/utils` module the applier calls**
   - New `src/utils/reused_id_hold.py`, shaped like `src/utils/second_squad_guard.py`: standard
     library plus `src/utils` only, an `execute` callable for every query, paged reads ordered by a
     unique column, `.in_()` batches of 100, and a failed read raising.
   - **The decision**, a pure function both callers use, so the applier and the audit's
     `lane_counts` (Step 6) cannot build different inputs:
     `hold_reason(row, live_team, family, alias_owner, games, survivor_of, today) -> Optional[tuple[str, str]]`.
     - `row` is the plan row, read for `gotsport_registration`, `gotsport_team_name` and
       `gotsport_club_name`.
     - `live_team` is a mapping with the survivor's `team_id_master`, `team_name` and `club_name`.
     - `family` is the survivor and every row merged into it.
     - `alias_owner` is the team id of the approved GotSport alias for the registration, or None.
     - `games` are the family's GotSport game rows from Aug 1 through `today`, with the columns read
       5 below.
     - `survivor_of` maps a team id to its survivor.
     - It returns a code and a readable reason, or None. The codes are `changed_link`,
       `dormant_other_squad` and `raised_case`.
   - Inside `hold_reason`:
     - Build one `rule.Fixture` per game side filed under a family row, the way `fixtures_of`
       (`scripts/audit_reused_provider_ids.py:654-688`) does: `opponent` is
       `survivor_of(opponent row)`, `event` is `event_name or competition`, and `excluded` comes from
       `is_excluded`. Leave the opponent's name and club blank: `raise_case` reads only opponent,
       event and scores (`clash_days`, `reference=True`).
     - Skip a side whose provider id is blank after `clean_provider_id`, as the finder's clash scan
       does (:1392-1396). `_other_ids` (`src/utils/reused_provider_ids.py:501-502`) would otherwise
       count `""` as a second registration and raise a clash case on it.
     - Build
       `rule.Case(provider="gotsport", provider_team_id=<registration>, team=rule.LinkedTeam(team_id=<survivor>, family=<family>, name=<live name>, club=<live club>, league_words=rule.league_words(<live name>), provider="gotsport", provider_team_id=<registration>), as_of=today, fixtures=<those fixtures>, pre_read_name=<gotsport_team_name>, pre_read_league_words=rule.league_words(<gotsport_team_name>), pre_read_club=<gotsport_club_name>)`.
       `relabel_old_age_group` stays None (see Context).
     - Hold on the first of these that applies, in R18's order:
       1. **The registration no longer links to the team:** `alias_owner` is None or not in
          `family`. Reason: `GotSport registration <id> no longer links to this team`.
       2. **A dormant registration whose GotSport name names another squad:**
          `not rule.played_since_aug_1(case, <id>)`, and
          `rule.different_squad(gotsport_team_name, <live name>, (<live club>, gotsport_club_name), league words of both names)`
          is True. Reason:
          `registration <id> has no game since Aug 1 and GotSport's name for it names another squad`.
       3. **The shared rule raises a case:** `rule.raise_case(case)` is True. Reason:
          `the reused-id rule raises a case for registration <id>`.
   - **The applier's reads:** `reused_id_holds(db, rows, *, today: date, execute=_once) -> dict`
     takes the GotSport-derived rows that name a registration and a GotSport name, and returns
     `team_id_master -> hold_reason` for those to hold. Its reads are batched across the rows, not
     per row:
     1. The GotSport provider's uuid (`providers` by `code`, as `src/utils/gotsport_alias.py:63`
        does); none found raises.
     2. Each row's survivor and family (`team_merge_map` both ways), the batched form of
        `second_squad_guard.resolve_target`. One hop is enough: `execute_team_merge` flattens chains,
        and production held no chained row on 2026-12-14.
     3. The survivors' live `team_id_master,team_name,club_name,is_deprecated` (`teams`). The
        squad-word tests use these, not the plan's copies, so a rename between plan and apply is
        seen.
        - A survivor the read does not return, or returns deprecated, gets no reason. The write's own
          guard then logs it `skipped_missing` or `skipped_deprecated` (`classify_miss`,
          `fix_band_cohorts.py:635-641`).
        - A failed read still raises.
     4. Approved GotSport aliases for the registrations (`team_alias_map`: `provider_id`,
        `provider_team_id` in the batch, `review_status = approved`).
     5. GotSport games on every family row from `season_start_for(today)` through `today`, both
        sides, with
        `id,game_date,home_team_master_id,away_team_master_id,home_provider_id,away_provider_id,home_score,away_score,event_name,competition,is_excluded`.
        Unscored and excluded rows are kept; `played_since_aug_1` and the rule's clash test drop
        them.
     6. The opponents' survivors (`team_merge_map` by `deprecated_team_id`), behind `survivor_of`.
     Then it calls `hold_reason` once per row whose survivor came back live.
   - Read `rule.raise_case`, `rule.Case` and `rule.LinkedTeam` (`src/utils/reused_provider_ids.py`
     :185-201, :232-262, :519-537) before writing this; the call above follows their fields after
     Step 1.

4. **Hold at the applier** (`scripts/fix_band_cohorts.py` `apply_plan`, :677-775)
   - After the owner-decision hold (:707-714) and before the name hold, for each selected row
     without a hold:
     - `evidence_source` blank or outside the three constants: `result = "held_no_provenance"`,
       reason `no evidence source; rebuild the plan with its current builder`.
     - `own_name` or `owner_request`: no reused-id hold.
     - `gotsport` with no `gotsport_registration`: `held_reused_id`,
       `names no GotSport registration`.
     - `gotsport` with no `gotsport_team_name`: `held_reused_id`,
       `no GotSport name recorded for registration <id>`.
     - The rest go to `reused_id_holds` in one call, and each returned reason is logged as
       `held_reused_id`.
   - The held rows go to `held`, the log written before the first write records them, and `revert`
     skips them (`REVERTABLE`, :79).
   - **Held rows stay in the log under `--limit`**, without counting against it: `todo` is the sliced
     writable rows plus every held row (:721-727). This is IMP-327's fix. Close IMP-327 in the same
     PR: set `Status: done` with a `Refs` line, and cut the entry into
     `.turbo/improvements-archive.md` by hand.
   - Holds are decided before the log write, as today. A read failure raises out of `apply_plan`
     before the log and before any write; say so in a comment at the call.

5. **Close the archive route** (R17)
   - `.claude/skills/reconcile-gotsport/scripts/archive_split.py`:
     - In `main`, the `apply` branch raises `SystemExit` before `load_env`, `get_supabase` or
       `read_plan` (:309-316). The message names the weekly reused-id stage and, until it ships, the
       `splitting-fused-provider-ids` skill by hand.
     - The `apply` function itself starts with the same refusal, so an in-process caller cannot
       bypass `main`.
     - Delete the code the refusal makes unreachable, including the relabel step's one-row age plan
       (:260-285). Grep `ensure_archive` and `run_tool` across `scripts/`, `.claude/` and `tests/`,
       and delete them only with the tests that exist solely to exercise them.
     - `plan` stays read-only and unchanged. Rewrite the module docstring to say `apply` is closed
       and where reused records go.
   - `.claude/skills/reconcile-gotsport/SKILL.md`: route `reused_id` rows to the weekly reused-id
     stage, and until it ships to the `splitting-fused-provider-ids` skill on the owner's request.
     Remove the instructions that apply a reused record here:
     - the class table's fix (:14) and the frontmatter description (:3);
     - Step 6b's archive commands (:251-263);
     - the `reassign_games_between_teams.py` reused-record split (:265-276) and the reused-record
       rename (:278-281);
     - flipping `pending_split` to `would_update` (:298-300).
     Keep Steps 2-5's triage, reading and asking, so the owner still sees the rows. Re-grep
     `archive_split`, `pending_split`, `reused`, `reassign` and `Step 6b` afterwards and fix every
     remaining reference. Line :58 names Step 6b's `reassign_games_between_teams.py` run, for
     example.
   - Close the backlog entries the deletion settles, in the same PR:
     - IMP-309 (`run_tool`'s missing `--exports-dir`/`--actor`) and IMP-326 (the `relabel:`
       print) are `Status: dropped`, with a `Refs` line naming this change, cut into
       `.turbo/improvements-archive.md` by hand;
     - IMP-360's item (1), about `archive_split.py apply`'s printed revert, becomes an
       `Update (date)` line saying the path is closed. Its other items stay open.
   - Tell every operator who reads an apply log what the two new results mean:
     - `held_reused_id`: leave the row for the reused-id stage, or until it ships, the
       `splitting-fused-provider-ids` skill on the owner's word. Never re-apply the held row; the
       only other route is a new `owner_request` row the owner asks for after seeing the reason
       (Step 2);
     - `held_no_provenance`: the plan predates the fields; rebuild it with its builder.
     Add these lines beside the existing `held_name_contradicts` text in:
     - `.claude/skills/running-team-cleanup/SKILL.md` (:456-458);
     - `.claude/skills/correcting-team-age-groups/SKILL.md` Step 4 (:264-268);
     - `.claude/skills/reconcile-gotsport/SKILL.md` Step 6d (:300-303) and the bulk lane's pilot
       (Bulk 3, :360-367).

6. **Self-checks and tests**
   - `scripts/check_age_skill_assumptions.py`. This check gates the weekly ages stage
     (`propose_week.py:113`).
     - `_plan` (:375-388) writes `evidence_source="own_name"`, so the existing applier assertions
       still reach a write.
     - Add to `check_applier` (:401-445):
       - a GotSport-derived row naming no registration, but carrying a GotSport name, is logged
         `held_reused_id` with the reason `names no GotSport registration` and writes nothing. The
         name is set so the no-name hold cannot satisfy this check;
       - a row with no evidence source is logged `held_no_provenance` and writes nothing;
       - in a fresh folder that no dry run has written to, the execute run's log is on disk and holds
         the row as `planned_not_applied` when the recorder sees its first update. Log names only go
         to the second, so a dry run's log in a shared folder could satisfy a bare existence check;
       - the execute run prints its `Undo with:` command.
       Today only `check_archive_split` proves these last two, and it is about to lose its path.
     - `tests/unit/test_check_age_skill_assumptions.py` pins each new assertion with its own
       `test_..._fails_when_...` mutation, as the file does today (:328-366):
       - the no-registration hold skipped;
       - the missing-source hold skipped;
       - the log written after the first update;
       - the undo print dropped.
   - `scripts/check_reconcile_skill_assumptions.py`:
     - `check_triage_plans` (:571-640) hands assessed triage rows straight to `write_plans`; it
       has no reconcile-log row.
       - Give both assessed rows a `gotsport_registration` and a `gotsport_club_name`. Assert that
         the relabel and reused-ID plan rows carry `evidence_source="gotsport"`, that registration
         and that club.
       - Replace the relabel applier drive (:618-621 for `relabel`, and the assertion at :627-631)
         with an assertion on the plan file that the row is `would_update`. A complete relabel row
         would reach the hold's reads, and the check's `Database` declares no `home_provider_id` or
         `event_name` on `games` (:105-114).
       - Keep the applier drive over the reused-ID plan. Assert the run exits 0 and writes a new
         apply log with its header and no data rows: that is the proof the applier never selects
         `pending_split`. An early exit must not read as an empty selection. Give the reused row a blank
         `gotsport_team_name`, so a mutation that marks it `would_update` is held by the applier-side
         "no GotSport name" hold before any read, and the check fails on the logged row instead of
         raising.
     - `check_archive_split` (:822-880): `apply`, through `main` with and without `--execute`, and
       called directly, refuses before building a client and writes nothing.
     - In `tests/unit/test_check_reconcile_skill_assumptions.py`:
       - Replace the archive mutation tests (:481-496 patch `archive.run_tool`; :516-537 make a child
         tool write before its log or omit its undo) with mutations the new check must catch: a
         refusal moved after the client is built, and a missing refusal in the direct `apply`.
       - Add a mutation test that drops `evidence_source` in `age_plan_row`, and a consumer-side
         one that makes the applier select `pending_split` while the plan file stays unchanged. Update the action
         mutation tests (:391-402) and their pinned assertion names (:57-58) to the new assertion
         text.
       - Update the pinned count (:137, 40) to the number of assertions the check then makes.
   - New `tests/unit/test_reused_id_hold.py`, on a double built from
     `tests/unit/test_second_squad_guard.py`'s (`_DB` :151, `_Query` :78). Keep its recording at
     `execute()`, its column check and its 100-value `.in_()` cap. Add what production refuses and
     that double allows: a filter before `select()`, and a second `select()`. Model the request
     state on `scripts/skill_check_offline.py` (:179-190, :205-211). Test `hold_reason` directly,
     and `reused_id_holds` through the double. One fixture per hold, each violating exactly one
     condition:
     - an unlinked registration, and one linked to a row outside the family;
     - an approved alias of another provider with the same id text, and a pending GotSport alias,
       each on the right team, each held as a changed link;
     - a linked one merged in through a deprecated row, which passes;
     - a side with a blank provider id beside a scored game of the registration, which raises no
       clash, next to a real two-id clash, which does;
     - a survivor the `teams` read does not return, beside a valid row: the first gets no reason,
       the second is judged;
     - dormant with another squad's name; dormant with the same squad's name, which passes;
     - a registration whose only game since Aug 1 is excluded, or unscored, which counts as dormant;
     - a raised case by squad words, and one by a clash day;
     - GotSport's spelled-out club (`Tucson Soccer Academy 2013 Boys` against `TSA Sabercats 2013`,
       club `TSA`, GotSport club `Tucson Soccer Academy`), which passes;
     - a plan name of `Blue` with a live name of `Red`, which uses `Red`;
     - and a clean row, which passes.
     Also test, all through `reused_id_holds`:
     - three rows in three distinct families cost one query per table per batch, not per family;
     - with the double capping a page at two rows, a decisive clash game on the third page still
       holds the row;
     - 101 family ids split across two `.in_()` batches;
     - a failed read raises.
   - `tests/unit/test_fix_band_cohorts.py`:
     - Give `PLAN_ROW` (:23-39) `evidence_source="own_name"` so the existing apply tests still write.
     - Add tests for the applier-side holds:
       - a blank or unknown source logs `held_no_provenance`;
       - a row with no registration, or no GotSport name, logs `held_reused_id`.
     - Patch `reused_id_holds` (the `_Db` double at :129-140 allows only `teams` and
       `team_merge_map`), with a stub returning a reason for one of two complete GotSport rows.
       Execute the apply, then assert:
       - that row's exact `held_reused_id` result and reason, and no update for its id, using the
         double's update record (:88-101, :141-146);
       - an update for the other row;
       - one call holding only the GotSport rows;
       - an `own_name` row triggering no call.
     - A raise from it leaves no log and no write.
     - `revert` skips both new results.
     - Under `--limit 1`, every held row is in the log and only one row is written. Update the
       existing limit tests (:296, :374, :385) where they assert the old behaviour.
   - Builders, each driven from a reconcile log written by the test with values chosen
     independently of the fixture's teams (a registration like `9001`, a club like
     `Independent FC`). Assert those exact values and the expected source in the emitted plan:
     - bulk (`derive_candidates` and `build_plan` in `tests/unit/test_fix_band_cohorts.py`), with an
       `A_own_name_band` row marked `gotsport`;
     - recheck (`pending_population` in `tests/unit/test_weekly_age_recheck.py`);
     - triage (`assess` in `tests/unit/test_reconcile_gotsport_skill.py`). The log's id differs from
       the team's own `provider_team_id`, and a blank log id gives a blank registration while the
       `provider_team_id` column keeps its fallback. The saved triage CSV carries both fields. Its
       archive tests (:457-569) become refusal tests or are deleted with the code they cover.
     - `tests/unit/test_review_age_labels.py`:
       - `pick_year` for every source, including two conflicting allowed votes with a matching
         GotSport age present, which proposes nothing;
       - `picked_by` for every category, `ulabel_plays_up` included;
       - `write_plan`'s `evidence_source` for each `picked_by`, an unknown value, and a review CSV
         with no `picked_by` column;
       - the review's `fields` list includes `picked_by`, `gotsport_registration` and
         `gotsport_club`.
       An unknown value also goes through the applier to `held_no_provenance`. `review()`'s own
       wiring, which needs a full database, is checked on real data in Step 7.
   - One test that an ages plan's `evidence_source`, `gotsport_registration` and
     `gotsport_club_name` columns survive `collect.write_vetted` and `apply_stage.write_cut`. Both
     copy rows whole today, and nothing pins it.
   - `scripts/audit_reused_provider_ids.py` `lane_counts` (:1463-1507) makes the applier's decision
     with its own reads, not the weekly verdict. That verdict can include a provider read and a
     relabel the applier never sees.
     - Rows whose `evidence_source` is `own_name` or `owner_request` count as
       `own_name_unaffected`, in place of its `A_`-tier special case (:1473-1475).
     - A blank or unknown source counts as missing provenance. Today only a blank one does
       (:1479).
     - A GotSport row with no registration counts as missing provenance, and one with no GotSport
       name as `failed read`, as the applier holds them.
     - The rest go through `hold_reason`, with inputs from the audit's `View`:
       - the family is `view.family`, and the live team comes from `view.teams`;
       - the alias owner comes from `view.reader.alias_owners`;
       - the games are `view.games(family)` filtered to GotSport's provider and to
         `view.reader.season_start` through the run's date;
       - `survivor_of` is `view.canonical`.
       `hold_reason` builds the fixtures and the `Case` itself, so the audit cannot keep blank-id
       sides or miss the GotSport club. The codes map to the existing buckets: `changed link`,
       `dormant id, other squad's name`, `raised case`. Prefetch the families in batches first
       (`prefetch`, :1325).
     - Select rows as the applier's default does: `action == "would_update"` (today it is
       `startswith("would_update")`, :1471). Report `would_update_collision` rows in their own
       column.
     - Give every selected row exactly one bucket, in the applier's order:
       - `owner decision`, from the owner decisions the audit already reads;
       - then provenance and the reused-id buckets;
       - then `name contradicts`, from `fbc.name_contradiction(team_name, new_age_group)`, since
         every documented apply passes `--skip-name-contradictions`;
       - then `team gone` for a survivor the audit's teams read does not return live;
       - else `would_pass`.
     - `owner decision`, `name contradicts` and `team gone` join `LANE_HOLDS` (:106), and
       `not evaluated` goes from `LANE_FIELDS` (:168).
     - Update `print_summary` (:1959-1966). It reads `r['not evaluated']` after `age_lanes.csv` is
       written (:2031, :2038), so a lane row without it ends the audit in a `KeyError`.
     - Tests in `tests/unit/test_audit_reused_provider_ids.py`:
       - the `evidence_source="games"` test (:1406-1416) becomes an unknown-source test expecting
         missing provenance;
       - add tests for an `own_name` row, a registration whose only game since Aug 1 is excluded,
         and a row the shared decision holds for each code;
       - keep `test_a_legacy_plan_row_is_held_for_missing_provenance` (:1419) as it is;
       - add a `run_main`-level test with one lane plan on disk, so `print_summary` runs over a lane
         row. The existing `run_main` test (:1384) has none.
   - Mutation-check each hold one condition at a time, collecting the failing test names. The new
     test for that hold must be among them.

7. **Check ordinary corrections still pass** (read-only, against production through the write guard)
   - Every command below runs under the guard, which also loads the credentials:
     `python C:/PitchRank/data/exports/second_squad_guard_2026-12-10/tools/run_guarded.py C:/PitchRank/.env <worktree> <scratch>/refused_<lane>_<step>.log <script> <args>`.
     - Each command gets its own refused log, checked empty after it runs. The guard rewrites the
       file in its `finally` block, so a shared one would keep only the last command's.
     - `<scratch>` is `C:/pr-scratch/plan02`, holding copies of every
       `reconcile_teams_with_gotsport_*.csv` in `C:\PitchRank\data\exports`. The worktree's own
       `data/exports` is empty.
     - For the triage, also copy the same logs, sorted by name, to `C:/pr-scratch/plan02/t/000.csv`,
       `001.csv` and so on, and pass those in that order. The triage lets a later log win, so the
       order must match the original names. Nothing else reads these copies. The 469 full names
       alone would exceed Windows' 32,767-character command line.
   - **Population:** the newest plan of each lane, rebuilt with the new builders.
     - Bulk lane: `scripts/fix_band_cohorts.py --exports-dir <scratch>`.
     - Tuesday recheck: `scripts/weekly_age_recheck.py --exports-dir <scratch>`, so its history file is
       the scratch copy.
     - Triage: `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py --log <scratch>/t/000.csv ... --exports-dir <scratch>`,
       with every numbered copy and no `--probe-gotsport`. All 469 logs are dated 2026-10-09 or
       earlier.
     - Cleanup ages, from the store's own logs as `propose_week.py:219-233` does, for every state
       (no `--state`, as the all-states run):
       `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py review --exports-dir <store>/exports --out <scratch>/review.csv`.
       `<store>` is what `run_store.store_dir()` resolves to on this machine; print it first. The
       command writes only `--out`. Confirm its output does not warn that GotSport evidence or
       earlier fixes are missing (:276-278). Then
       `write-plan <scratch>/review.csv --groups 1,2,3,4,5 --out <scratch>/ages_plan.csv`.
   - **Apply each as a dry run:**
     `scripts/fix_band_cohorts.py --apply <plan> --skip-name-contradictions --exports-dir <scratch>`,
     with no `--execute`. Every lane's documented apply passes the name flag: reconcile `SKILL.md`
     :295-302 and :360-364, `weekly_age_recheck.py:185-189`, and the cleanup applier
     (`apply_stage.py:594-596`).
   - **Judge each rebuilt plan against itself:**
     - the guard's refused log is empty;
     - the plan's selected rows (`action == would_update`) equal the log's rows, split by every
       result: `would_update`, `held_reused_id`, `held_no_provenance`, `held_owner_decision` and
       `held_name_contradicts`. Count `would_update_collision` rows
       separately: the dry run leaves them out;
     - how many rows took each evidence path (`gotsport`, `own_name`), so a lane that exercised no
       GotSport rows is visible;
     - the cleanup plan's wiring: join each selected row to `<scratch>/review.csv` by team id.
       Every `ulabel_plays_up` row and every year row whose `picked_by` is `gotsport` must carry
       `evidence_source=gotsport`, and every other proposed row `own_name`. Count each
       `picked_by`;
     - `held_no_provenance` is 0;
     - every `own_name` row ends `would_update` or with an owner or name hold, never a reused-id
       hold;
     - for each hold reason, up to 10 held rows read by hand (registration, GotSport name and club,
       live team name, this season's ids) confirm the reason is real;
     - the triage's reused-ID plan, whose rows are all `pending_split` and so never reach the log, is
       checked in the file itself: every row carries `evidence_source=gotsport`, and a registration
       wherever its log row had one.
   - Report the per-lane table to the owner. A lane where most GotSport rows are held is a finding to
     bring back, not a defect to tune away.

## Verification

- `python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py` and
  `python -m ruff check .claude/skills/reconcile-gotsport/scripts .claude/skills/correcting-team-age-groups/scripts`
  are clean.
- `python -m pytest tests/unit/test_reused_id_hold.py tests/unit/test_fix_band_cohorts.py tests/unit/test_weekly_age_recheck.py tests/unit/test_reconcile_gotsport_skill.py tests/unit/test_review_age_labels.py tests/unit/test_check_age_skill_assumptions.py tests/unit/test_check_reconcile_skill_assumptions.py tests/unit/test_audit_reused_provider_ids.py tests/unit/test_reused_provider_ids.py tests/unit/test_second_squad_guard.py tests/unit/test_team_cleanup_apply_stage.py tests/unit/test_placeholder_clubs.py tests/unit/test_team_association_map.py tests/unit/test_find_squad_key_duplicates.py tests/unit/test_improvements_backlog.py tests/unit/test_agent_doc_references.py -q -p no:cacheprovider`
  passes.
- `python scripts/check_age_skill_assumptions.py --json` and
  `python scripts/check_reconcile_skill_assumptions.py --code-only --json` report no failed assertion.
  The ages stage reads the first; a failure there marks it `skill_stale`.
- `python .claude/skills/reconcile-gotsport/scripts/archive_split.py apply --plan <any csv>` exits
  non-zero with the refusal and builds no client (no credentials needed to see it).
- A dry run of `fix_band_cohorts.py --apply`, under the guard, on any plan written before this
  ships (any `fix_band_cohorts_plan_*.csv` in `C:\PitchRank\data\exports`) logs every selected
  row exactly once. A team with an owner decision logs `held_owner_decision`; every other row logs
  `held_no_provenance`; nothing is written. With `--limit 5` the same rows are all logged.
- Step 7's table: zero refused requests, no missing-provenance holds on rebuilt plans, every
  selected row accounted for, every hold reason confirmed on samples.
- Edge cases to spot-check:
  - a registration linked through a row merged into the team passes the link check;
  - a cleanup `Y_` row picked by the division is `own_name`, and a `ulabel_plays_up` row is
    `gotsport`;
  - `revert` of a log with held rows writes nothing for them.

## Risks

- **Departures from the spec's wording, decided by the owner on 2026-12-14:**
  - The applier does not raise R4's relabelled-team case. The weekly stage keeps R12's source, so a
    team already moved younger reaches a card that way.
  - GotSport's name is the one the reconcile logged, not a fresh read.
- **Interpretation calls** (see Context): bulk `A_` rows are held like any GotSport row; cleanup band,
  `ulabel_confirmed` and non-GotSport `Y_` rows pass. The 2026-12-11 `lane_counts` treated every
  cleanup row but `A_` as GotSport-derived. Step 6 updates it to read `evidence_source`.
- **`scripts/repair_out_of_board_cohorts.py:251` writes `age_group` from GotSport without
  `apply_plan`.** Out of this plan; note it with `/note-improvement` if it is not already in the
  backlog.
- **The switch-over week.** A cleanup run proposed before this merges and applied after holds every
  approved age change as `held_no_provenance`, own-name rows included. Nothing is written, and the
  next week's proposal carries the fields. Tell the owner when it happens.
- **Between this plan and the weekly stage**, `reused_id` rows have no automated route. The skills
  point at `splitting-fused-provider-ids` by hand.
- **Downstream seam for the weekly stage:** apply-log rows with `result = held_reused_id`, their
  `hold_reason`, `team_id_master` and `gotsport_registration`. `held_no_provenance` rows are not
  candidates. Keep those names stable.
- **A held move can leave a same-named team in the group another row lands in** (owner,
  2026-12-14: "Drop it"). The builders' collision check assumes every mover leaves. Measured
  read-only on 2026-12-14: 0 rows whose landing depends on another mover in each lane's latest plan
  (bulk 5 rows, recheck 216, triage relabel 95, cleanup ages 1,179). Across all 70 plans on disk it
  was 10 of 51,178 rows, and each matters only when the other team's move is held. The result
  would be two same-named teams in one age group until someone notices.
- **The pinned assertion count** in the reconcile self-check's test changes. Count the assertions the
  code now makes; don't adjust the pin until it passes.

## Context Files

- `.turbo/specs/reused-provider-ids.md` — R4, R12, R17, R18 and the Design bullet "The age lanes".
- `scripts/fix_band_cohorts.py` — `PLAN_FIELDS`, `derive_candidates`, `build_plan`, `apply_plan`,
  `revert`, `main`: the boundary the hold joins.
- `src/utils/reused_provider_ids.py` — `Case`, `LinkedTeam`, `Fixture`, `raise_case`,
  `different_squad`, `squad_words`.
- `src/utils/second_squad_guard.py` — the shape and read helpers the new module mirrors.
- `scripts/audit_reused_provider_ids.py` — `league_words`, `fixtures_of`, `lane_counts`: what
  moves, the fixture shape to copy, and the measured form of R18.
- `scripts/weekly_age_recheck.py`, `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py`,
  `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` — the builders.
- `.claude/skills/reconcile-gotsport/scripts/archive_split.py` and
  `.claude/skills/reconcile-gotsport/SKILL.md` — the route R17 closes.
- `scripts/check_age_skill_assumptions.py`, `scripts/check_reconcile_skill_assumptions.py` — the
  self-checks that pin the applier and the archive route.
- `tests/unit/test_fix_band_cohorts.py`, `tests/unit/test_second_squad_guard.py` — the doubles to
  extend.
