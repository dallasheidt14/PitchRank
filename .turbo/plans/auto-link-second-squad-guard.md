---
status: done
---

# Plan: Stop the daily unknown-opponent job attaching a second squad's GotSport id to a team

## As built

Where the code differs from the steps below, the code is right:

- **Guard reads.** The games read selects `id` and `<side>_provider_id` only. `other_id_played_this_season` stays the
  per-row check; the audit replays with `ids_played_this_season`, because it needs every blocking id, and subtracts the
  linked id.
- **Audit.** It pages `team_merge_map` itself (it needs `merged_at`) and takes `page`, `batched`, `resolver` and
  `fetch_games` from `scripts/find_cross_provider_duplicates.py`. The 1.0 writer label reads "daily job, dashboard approval or match --execute", since `--execute`
  stores 1.0 for a perfect score. `blocked_at_link_time` dates when a blocking id reached the team, not when its games
  were filed.
- **Match step.** `guarded_row` decides which rows the check covers, for `match_row` and the report pass alike. A
  guarded row needs `decision_day`: without one the check fails and the row is held, rather than reading the clock per
  row. The same-run rule also counts a proposal whose check failed, so its partner is not linked alone.
  `SECOND_SQUAD_BLOCKED` and `SECOND_SQUAD_CHECK_FAILED` count distinct GotSport ids, not report rows.
- **Workflow step.** It runs on `${{ !cancelled() }}`, not `always()`, so a cancelled run is not blamed on the match
  step. It requires both count lines as whole numbers.
- **Tests.** The match-step double is built on the guard test's `_DB` / `_Query`, refuses `select()` after `update()`
  as postgrest-py does, and raises the client's own error types. The restricted-install check also runs the match
  script's `--help`.
- **Also fixed (owner, 2026-12-10):** the match step's `--execute` path crashed after its first alias write, because
  postgrest-py's update builder has no `.select()`; both updates now run without it.
- **Backlog.** The planned "write step links to a merged-away team" entry already existed ("Follow a merge before the
  unknown-opponent cleanup writes a link") and got an Update line instead. The job's per-team previews in its public
  log went onto the existing "Stop Actions run logs and artifacts publishing GotSport team ids" entry as an Update
  (owner chose "Note for later", 2026-12-10).
- **Verified against production, read-only, 2026-12-10:** the replay over 694 links blocks 314 (189 of the 234 that
  clashed; 39 of the 45 misses were made in August and September). Main's match step and this one, run back to back
  over the day's 1,108-row export under a write guard, differ only in 79 rows / 48 ids going from `auto_link` to
  `no_match`; each of the 48 was blocked by an id on the team before that day's run.

## Context

A team row holds every game of every provider id linked to it. When an automatic link attaches a
second squad's GotSport id to a row that already belongs to another squad, the row's games, record
and ranking mix two teams. A customer report on 2026-12-09 traced several wrong top-of-board
rankings to this shape, and the repair that night (about 75 rows split or re-merged by hand) showed
it is still being produced.

Measured read-only on 2026-12-10 against production, over approved `team_alias_map` rows created
since 2026-08-01 with `match_method = 'fuzzy_auto'`, on a live team whose own `teams.provider_id`
is GotSport with a different `provider_team_id`, leaving out ids that arrived through a merge:

- 694 GotSport ids were attached automatically to a team that already had its own GotSport id.
- 686 of them carry `match_confidence = 1.0`. Two things write that value with `fuzzy_auto`:
  `scripts/apply_unknown_opponent_matches.py` (the daily job's write step) and the dashboard's Due
  Diligence "Approve & Link" button, which upserts the same payload, so the alias row cannot tell
  them apart. The hours of the day at which the 686 were created line up with the job's recorded
  run times, which points to the job for nearly all of them. 8 are below 1.0: the importer's
  `GameHistoryMatcher._create_alias` and the event intake's alias writer both cap at 0.99, and the
  match step's own `--execute` writes its score, so those 8 came from one of those three.
- 222 of the 686 show the two ids playing different opponents on the same day (two squads). None of
  the other 8 does.
- 373 of the 694 were linked after 2026-11-18, 89 of those already clashing, so it is ongoing.
- TGS is already covered: #1440 (2026-11-12) never puts two TGS ids on one team, and no TGS row in
  the 2026-12-10 re-scan was linked after 2026-11-18.

Owner decisions, 2026-12-10:

1. **Rule:** refuse an automatic link when the team's own GotSport id has played this season
   ("Block if old ID still plays"). On the 694 past links this refuses 354: 217 of the 222 clashing
   links, plus 137 without a same-day clash. It lets 340 through, mostly a squad's new-season id
   joining its old row (265 with no clash and the row's own id quiet this season, 62 where the
   row's own id has no games, 8 where the new id has no scored games, 5 clashing links whose own id
   was quiet). The option also named a second, name-only check (Navy I against Navy II) for a row
   whose own id is quiet; decision 4 moves that to its own follow-up.
2. **A refused id gets its own team**, as the TGS rule does. "Never a second GotSport id" was
   turned down because it would also refuse the 334 or so legitimate new-season links, and
   "send them to review" because it is about 120 cards a week.
3. **Scope:** the daily unknown-opponent job only. The importer's name matcher is left as it is
   (8 links since August, none wrong); the measurement script keeps counting it.
4. **Core only** (after two review rounds, in which nearly every new finding sat in safety extras
   the first round had added, not in the rule): the check lives in the matching step; an id gets
   one answer per run; two new ids that match the same team in one run both get their own team
   (16 of 1,078 job-marked links since 2026-08-01, on 8 team-days); a check that could not run
   ends the run red. There is no second check at the write step. The name check for names written
   with a U-age is its own follow-up (IMP-377): as probed it stopped "U8 Boys Navy I" joining
   "2016 Boys Navy II" but also refused same-squad pairs (a coach's name on one side, Grey against
   Gray, accents). The rule's 217-of-222 figure is by today's data and is optimistic for links
   made early in a season, which is the case that follow-up is for.

How the measurement differs from the guard this plan builds, so its counts are a guide and not a
target: it read only the row's own `teams.provider_team_id` on games filed directly under the row,
while the guard reads any other GotSport id across the row's merge family; it judged "played this
season" as of 2026-12-10, not as of each link's date; and about 200 wrong links already split on
2026-11-18 and 2026-12-09 are missing from it, because their ids now sit on their own teams. Step 2
re-measures with the guard's own functions before anything is wired.

Out of scope: a re-check when a provider hands an existing id to a different squad (reused ids, the
TGS id match that skips age validation), a scheduled weekly two-squad report, the importer's fuzzy
auto-approve, the U-age name check (IMP-377), any check at the write step, Modular11, clearing the
existing backlog of mixed rows, merges, and ranking changes.

## Pattern Survey

All of this was read at origin/main 0b11f8b5f. No code was run. Where it says what a reader returns
for the example names, that was worked out from the code unless a test pins it.

### Analogous Features

**A. Every place an approved alias gets written without a person**

- **Base matcher accept point**, `src/models/game_matcher.py:893-966` (`GameHistoryMatcher._match_team`, Strategy 3):
  - It calls `self._link_guards(...)`, then `if confidence >= self.auto_approve_threshold and not year_conflict and not gender_conflict:` → `_create_alias(match_method="fuzzy_auto", review_status="approved")` (`:906-918`).
  - `elif confidence >= self.review_threshold or year_conflict:` → `_create_review_queue_entry(... "match_method": "fuzzy")` (`:928-942`). A gender conflict at ≥0.90 lands here too.
  - Anything lower → a `fuzzy_low_confidence` review row (`:951-966`).
  - No fuzzy result → a `no_match` review row at 0.75 with no suggestion (`:969-983`).
  - The base matcher never creates a team.
  - Thresholds come from `config/settings.py:185-200`: fuzzy 0.75, auto 0.9, review 0.75, `fuzzy_confidence_ceiling` 0.99.
  - This is the GotSport path: `src/etl/enhanced_pipeline.py:474-476` builds a plain `GameHistoryMatcher` for gotsport and any provider without its own matcher, and the drainer feeds it every 15 minutes through `import_games_enhanced.py` (`scripts/process_missing_games.py:320-338`).
- **`_link_guards`** (`game_matcher.py:1208-1246`) returns `(year_conflict, gender_conflict)` from `birth_years_conflict`, `u19_shared_year_ambiguous` and `_genders_conflict`, which re-reads the matched `teams` row.
  - Its comment says it sits on the accept path "because the subclasses override _fuzzy_match_team: those that link by name reach it through super()._match_team(), TGS through link_candidate".
- **Base candidate search** (`_fuzzy_match_team`, `game_matcher.py:1317-1531`):
  - It first queries club-filtered rows (`.eq(age_group).eq(gender).ilike(club_name).limit(100)`). It falls back to the whole cohort (paged, max 5000) only when no club could be extracted. There is no `is_deprecated` filter.
  - A gate runs inside the candidate loop with `continue`. It requires equal `colors`, `directions`, `programs`, `team_number`, `location_codes` and `squad_words` from `extract_distinctions`. It also skips a candidate on `birth_years_conflict`, on two different coach names, and on a B/G gender twin.
  - Because the gate is a `continue`, refusing the best candidate lets a lower-scoring sibling win. (That is why SincSports and TGS make a claimed row win ties.)
  - ECNL-RL on one side only costs −0.08 (`:1497-1498`).
- **`_create_alias`** (`:1661-1727`):
  - It skips a blank id (`is_blank_provider_id`) and clamps to the 0.99 ceiling.
  - It selects by `(provider_id, provider_team_id)`, then updates or inserts. The update overwrites `team_id_master` and `created_at` (a naive local `datetime.now()`).
  - Writes are gated on `self.dry_run`. It updates `alias_cache` only when the cache is non-empty, and it swallows exceptions.
  - It never asks whether `team_id_master` already holds an id from the same provider.
- **`_match_by_provider_id`** (`:993-1134`): cache, then the `direct_id` tier, then a semicolon `like` tier, then any approved alias. Each tier is re-validated by `_validate_team_age_group` (`:1162-1206`), which uses `.single()` on `teams` and returns False on any error or on an age or gender mismatch.
- **`_create_review_queue_entry`** (`:1729-1782`):
  - It skips blank ids and looks up the provider code with `.single()`.
  - It writes `provider_id` as the code and `confidence_score = min(score, REVIEW_QUEUE_CLAMP)`. 0.89 caps the top only; nothing floors the bottom.
  - It dedupes on an existing pending row and gates on `dry_run`.

**Provider subclasses**

| Matcher | Links by fuzzy name? | Creates a team? | Where it writes the alias |
|---|---|---|---|
| **SincSports** (`sincsports_matcher.py`) | Yes. Own `_fuzzy_match_team` (`:331-489`): state-scoped, not deprecated, the same distinction gate, auto 0.91, review 0.70. | Yes. On any non-match, including after a 0.70-0.91 review row; `discovery_mode` suppresses that row (`:130-162`). | `_create_alias(direct_id)` `:627-637` |
| **PlayMetrics** (`playmetrics_matcher.py`) | Yes. `_fuzzy_match_team` `:335-487`: `are_same_club`, programs/number/colours with club words ignored, U-age and band checks. No `is_deprecated` filter; unpaged `.execute()` at `:503-511`. | Yes; the tournament path (`default_state_code is None`) holds `fuzzy_review` (`:551-552`). | `_create_alias(direct_id)` `:569` |
| **Affinity OR** (`affinity_or_matcher.py`) and UT/HI/GA through `AffinityUTGameMatcher` and `AffinityStateLeagueMatcher` (`affinity_state_league_matcher.py:52-63` swaps in the name's own age) | Yes. Own `_fuzzy_match_team` `:245+` with tier, lane and squad gates; the OR query has no `is_deprecated` filter. | Yes, on any non-match. Base 0.75-0.90 still writes a review row and then a team is created anyway. | `_create_alias` `:482` |
| **Affinity WA** (`affinity_wa_matcher.py:265-337`) | Yes. | Yes. | `_create_alias` `:315` |
| **Athletes2Events** (`athletes2events_matcher.py:432-494`), plus TourneyCentral, YSSL, Demosphere, HTG and Heartland through it; HTG and Heartland mix in `SquadWordRules` | Yes. `_fuzzy_match_once` `:321+`: state-scoped, not deprecated, skips `_created_this_run` (`:371`), applies `squads_conflict` (`:394`) and `_names_another_squad` (`:398`). | Only in `registration_mode` with a state. `fuzzy_review` returns review and creates nothing (`:458-459`). | `direct_id` `:475` |
| **Soccer Events Group** (`soccereventsgroup_matcher.py:213-264`) | Yes. | Same shape as A2E, plus `queue_for_review` (`:265-300`). | `direct_id` `:245` |
| **TGS** (`tgs_matcher.py:539-560`) | Never by name inside the import. | Never inside the import. | Linking and creating happen in `scripts/extract_and_import_tgs_teams.py` (Section B). |
| **Modular11** (`modular11_matcher.py:430-600`) | Yes. Replaces `_match_team` without `super()`; own `fuzzy_match_modular11_team` (`:741`, ≥0.93 with a 0.07 margin). Never reaches `_link_guards`. | Yes. | `_create_modular11_alias(... "fuzzy_auto")` `:1478-1569` |
| **Modular11 EA / MLS NEXT Kitman** (`modular11_ea_matcher.py`, `mlsnext_kitman_matcher.py`) | Alias-only. `scripts/link_modular11_ea_teams.py:96` and `link_mlsnext_kitman_teams.py:123` write `fuzzy_auto` for the "confident" bucket through `upsert_team_alias` (scheduled by `ea-scraper.yml:114` and `mlsnext-kitman-scraper.yml:80`). | No. | Those link scripts. |

**The unknown-opponent chain** (`.github/workflows/unknown-opponent-hygiene-weekly.yml`)
- **It now runs daily** (`cron: '17 18 * * *'`, `:7`), not on Tuesdays.
- `export_unknown_opponents.py --resolve-gotsport-details` (`:110`).
- `auto_match_unknown_opponents.py` runs as a dry run with no `--execute` (`:135-142`, auto 0.95, review 0.90).
  - `match_row` (`:275-338`) skips a candidate on `squad_labels_differ(...)` (`continue`, comment `:313-314`), scores with `score_team_pair`, then sets `auto_link`, `review` or `no_match`, with a U19 demote (`:329`).
  - `execute_auto_link` (`:341-412`) is not used by the workflow.
- `due_diligence_unknown_opponents.py` reads only `auto_link` rows (`:292`). Its `core_ok` (`:443-463`) refuses on:
  - `alias_conflict` (the incoming id is already mapped elsewhere, `:331-345`),
  - club, age or state mismatch, gender not ok/coed, `_tier_check` mismatch (`:167-177`; one-sided reads "unknown"), cohort-gender mismatch.
- Approved rows go to `apply_unknown_opponent_matches.py`, which writes the alias (`:129-139`): upsert `match_method: "fuzzy_auto"`, `match_confidence: 1.0` (the score is lost), no `created_at`. Its only guard is the same incoming-id conflict check (`:98-115`).
- `no_match` rows become new teams (`direct_id`) in `discover_teams_from_opponents.py:417-441`.
- `review` rows from auto-match are consumed by nothing.

**Other writers**
- **`src/tournaments/alias_writer.py:103-266` `upsert_team_alias`**:
  - It routes an approved alias that conflicts on the same `(provider, provider_team_id)` to `enqueue_match_review` (`:177-212`) and protects human tiers with `METHOD_TIER`.
  - Like `_create_alias`, it doesn't check what the target team already holds.
  - Callers: `link_mlsnext_kitman_teams.py:306`, `link_modular11_ea_teams.py:244`, and the GotSport event intake `src/scrapers/gotsport.py:3820-3875` (`_route_resolution` `:3994-4011` writes `fuzzy_auto` for strict_exact/high_confidence; operator-run only via `scrape_specific_event.py` and `tournament_intake.py`).
- **`scripts/find_queue_matches.py:1607`** writes `fuzzy_auto` but is gated off (`auto-merge-queue.yml` `QUEUE_AUTO_APPROVE_ENABLED: 'false'`; `data-hygiene-weekly.yml` is disabled).
- **`scripts/match_modular11_teams.py:421`**: manual.
- **`approve_team_match`** (`supabase/migrations/20240201000003_add_match_review_queue.sql:21-66`) is the person path, and is broken (IMP-398).

**B. Guards that already refuse a link for a similar reason**

- **TGS, "never two TGS ids on one team" (#1440).**
  - `tgs_linked_teams` (`extract_and_import_tgs_teams.py:266-282`): every approved TGS alias plus every `teams.provider_id = tgs` row, paged with `_paged` and resolved through `MergeResolver`. It aborts if `MERGE_MAP_LOAD_FAILED`.
  - `match_or_create` (`:285-342`) finds every candidate first (`link_candidate`, `tgs_matcher.py:416-429`, which re-applies `_link_guards`). It links only when `candidate["team_id"] not in matcher.claimed_team_ids and wanted[...] == 1`. Otherwise it calls `create_team` with outcome `"created: match carries a TGS id"`.
  - The claimed row wins ties (`tgs_matcher.py:372`, `tiebreak = (team_id in claimed_team_ids, variant_match, club_sim)`), so the refusal can't be dodged by an equally scored twin.
  - `ReuseRefused` (`tgs_matcher.py:50-51`, raised in `_reusable` `:735-744`) is the gender veto on reusing a row by provider id; the outcome is `"held: gender guard"`.
  - `misaliased` (`:366-383`) reads the aliases back after writing.
  - Tests: `tests/unit/test_extract_and_import_tgs_teams.py:338` (parametrized by-alias, by-tgs-row, through-a-merge), `:347` (claim on a later page), `:388`, `:503` (tie), `:597` (dry run), `:720` (every call modeled).
- **SincSports, "two squads of one event" (#1401).**
  - The set is scoped to the event, not the provider: `teams_claimed_by_event` (`discover_sincsports_via_tournament.py:220-230`) holds merge-resolved teams of the event's already-aliased registrations, assigned at `:372` and grown at `:400`.
  - In the matcher, the claimed row wins ties (`sincsports_matcher.py:456`). A claimed best match at ≥ auto → `return None` (`:471-477`), so the base sees no match and SincSports creates a new team.
  - Game imports leave `claimed_team_ids` empty.
  - Tests: `test_sincsports_matcher_extensions.py:520-564`, `test_discover_sincsports_via_tournament.py`.
- **GotSport, blank opponent id (#1145).** `src/utils/provider_ids.py` (`BLANK_PROVIDER_IDS = {"", "none", "null"}`, `is_blank_provider_id`, `clean_provider_id`) is applied in `_create_alias`, `_create_review_queue_entry`, `_match_by_provider_id` and the pipeline cache. Tests: `test_game_matcher_blank_provider_id.py`, `test_enhanced_pipeline_blank_provider_id.py`, `test_exclude_none_opponent_games.py`.
- **Opposite-gender guard** (`.turbo/plans/stop-opposite-gender-record-links.md`, status done).
  - Reader: `src/utils/team_gender.py` (`name_gender`, `stored_gender`, `row_genders`, `gender_verdict`).
  - Wired into: `_link_guards` / `_genders_conflict` (`game_matcher.py:1236-1273`; `unreadable_row_is_conflict` is set False for TGS so a held match raises); the candidate-loop twin skip (`:1426-1428`); the due-diligence `gender_check` (`:373-381`); and the reconcile rename veto.
  - Tests: `tests/unit/test_game_matcher_gender_guard.py`, `test_due_diligence_gender_gate.py`, `test_birth_year_guard_wiring.py:58-70`.
  - The plan explicitly left Modular11 and `maintain_gotsport_direct_id_aliases.py` out of scope.
- **Season-scoped "already linked" in EA and Kitman.**
  - `match_mlsnext_kitman_teams.py:136-144`: "its candidate is already linked to another squad this season" goes to review.
  - `match_modular11_ea_teams.py:225` drops a candidate holding another EA key of the same season, and `:281` handles "claimed by another EA team".
- **A2E / SEG**: `_created_this_run` (`athletes2events_matcher.py:154, 371`) only covers teams created in this run.
- **Affinity WA RCL refusal** (`affinity_wa_matcher.py:275-300`) re-reads the matched row after `super()._match_team()` and un-matches on a different RCL number.
  - Note it runs after the base has already written the `fuzzy_auto` alias. The bad alias is only corrected because the following `_create_alias(direct_id)` update overwrites it.
- **Unknown-opponent conflict guards**: `apply_unknown_opponent_matches.py:98-115` and `due_diligence:331-345` both check only "this incoming id already maps to another team". Neither checks what the target team holds.
- **`decide_team_merges.py:83` `FUSED_REGISTRATION_THRESHOLD = 3`** (used `:388-389`) sends a merge to REVIEW. Its comment: "Several registrations from one provider are normal when sequential -- a club re-registers each season and the provider issues a new id. Three or more concurrent ones indicate squads already fused."

**D. The review queue**
- Table (`20240201000003_add_match_review_queue.sql:2-15`): `provider_id VARCHAR(50)` holding the code, `confidence_score DECIMAL(3,2)`, `CONSTRAINT confidence_range CHECK (confidence_score >= 0.75 AND confidence_score < 0.90)`. `priority_score` was added in `20260424000000_*`.
- Writers: base `_create_review_queue_entry`, `alias_writer.enqueue_match_review` (`:269+`), the Modular11 enqueue, and SEG `queue_for_review`.
- Consumers:
  - `dashboard.py` "Review Queue" (`:314-500`): query `:386` filters `provider_id` by code; Approve calls RPC `approve_team_match`, which always fails (IMP-398).
  - "Due Diligence Review" (`:5271+`) reads `*_needs_review.csv` and writes rejections to the queue (`:5616-5621`).
  - `find_queue_matches.py` (gated off) and `populate_review_queue.py`.
- So a link refused at the base accept point already lands here (the year/gender demote path). For the Affinity/SincSports/PlayMetrics-league matchers a review row is written and a new team is created as well.

### Reusable Utilities

**C. Name readers, with what each gives for the two example pairs**

Pair W is "Worthington United 94 2016 Boys Navy II" against "Worthington United 94 U8 Boys Navy I". Pair A is "Atlanta Fire ECNL G10" against "Atlanta Fire ECNL RL G10".

- `src/utils/team_name_utils.py:1060` **`extract_distinctions`**: colors, directions, programs, team_number, location_codes, state_codes, squad_words, age_tokens, secondary_nums, coach_name.
  - W: colors {navy} on both; team_number `"ii"` vs `"i"` (the roman regex at `:1114`), so it splits them. age_tokens differ (u11 vs u8).
  - A: programs {ecnl} vs {ecnl, rl}, so it splits them.
  - Pre-ECNL: "pre" lands in location_codes, so it splits.
  - Letter: "B" is in NOISE_WORDS (`:144-167`, b/g/m/f), so a "B" squad letter is invisible; "A" splits.
- `team_name_utils.py:1433` **`should_skip_pair`**: True for both W and A (it also compares age_tokens and secondary_nums).
- `team_name_utils.py:751` **`squad_labels_differ`**: reads the label only after a birth year.
  - W: False. The U8 name states no birth year; `test_birth_years_guard.py:141` pins "Worthington United 94 U13 Boys Navy III" → `set()`.
  - A: False (nothing follows G10).
  - This is the gap IMP-377 describes.
- `team_name_utils.py:567` **`birth_years`**, `:631` **`birth_years_conflict`**: W gives no conflict (one side states none).
- **`extract_team_variant`**: copies at `game_matcher.py:291`, `team_name_utils.py:916` and `find_queue_matches.py:267`. It returns the colour first, so W gives "navy"/"navy". Its roman check (`ii|iii|iv|vi..`) never reads "I".
- `scripts/find_fuzzy_duplicate_teams.py:64` **`score_team_pair`**: None for any `has_protected_division` name (ECNL, MLS NEXT, "ga "), so the unknown-opponent job never auto-links pair A. W isn't refused (same variant, no year conflict).
- `src/models/squad_name_gates.py`: `extract_tier_tokens` / `tiers_conflict` give A a conflict; Pre-ECNL needs `tier_extra`. Also `extract_lane_number` and `is_same_club`.
- `src/models/tournament_name_gates.py`: `squad_marks` / `squads_conflict` (W: team_number differs on both sides, conflict), `squad_numbers` (II=2, I=1), `TOURNAMENT_TIER_TOKENS` (includes "pre").
- `src/models/squad_word_rules.py` `SquadWordRules._names_another_squad` / `_names_no_squad`: the latter demotes to `REVIEW_QUEUE_CLAMP`.
- `scripts/find_squad_key_duplicates.py`:
  - `:248` `pairing_key`: W gives {94, navy, ii} vs {94, navy, i}; A gives {ecnl} vs {ecnl rl}.
  - `:273` `cohorts_compatible`: W False ({11,10} vs {8}).
  - `:303` `leagues_conflict`: A True; `COMPATIBLE_LEAGUES` treats Pre-ECNL vs ECNL as compatible.
  - `:225` `is_club_initials`; `:308` `is_protected_division` refuses any ECNL name outright.
- `scripts/decide_team_merges.py`: `basics_disagree` (`:313`), `states_a_band`, `cohort_of`.
- `due_diligence_unknown_opponents.py:154-177` `_tier_check` (A: mismatch).
- `team_name_utils.py:1305` `resolve_distinction` (stored as `teams.distinction`); `src/utils/team_utils.py:94` `extract_band_birth_year`.
- `src/utils/team_gender.py`: the gender verdict.

**G. Read-only scan building blocks**
- `scripts/find_cross_provider_duplicates.py`: `page` (`:154`), `batched`, `resolver` / `load_merge_map` (`:210-228`), `fetch_aliases` (`:536`, approved), `fetch_games` (`:525`), `Evidence` / `build_evidence` (`:279-327`: self_play, dates, opponents, per-provider registrations, whose docstring says it "cannot separate sequential from concurrent"), `registered_name`, `stated_gender`.
- `src/utils/merge_resolver.MergeResolver` together with `src.rankings.data_adapter.MERGE_MAP_LOAD_FAILED`.
- `scripts/enqueue_helpers.py:21` `_paged`, `:41` `_keyset`.
- Pipeline alias cache: `enhanced_pipeline.py:219-262` preloads every approved alias of the provider via RPC `get_approved_aliases`. Inverted, it gives "teams already holding an id from this provider" with no extra query.
- `src/utils/gotsport_team_details.py` `TeamDetailsPacer` / `TeamDetailsResolver`: the provider's word on whether two ids are two squads.
- `.claude/skills/splitting-fused-provider-ids/references/finding-at-scale.md:9-29`: the same-day/different-event/different-score clash SQL, the "wrong link" evidence.
- `csv_safe` (`src/tournaments/reports/render_csv.py`, `scripts/fix_band_cohorts.py`).

### Convention Anchors

**Where the guard sits and what a refusal does**
- The guard lives on the accept path, not in a candidate list:
  - `_link_guards` is the one place base-reaching subclasses and TGS `link_candidate` both pass through.
  - A refusal there becomes `year_conflict`-style demotion to the review queue.
  - A candidate-loop `continue` instead lets a sibling win, unless the refused row wins ties (as TGS and SincSports do).
  - Modular11 and the unknown-opponent scripts bypass it.
- What follows a refusal depends on the matcher:
  - The base/GotSport matcher writes a review row.
  - SincSports, PlayMetrics league, Affinity and Modular11 create their own team.
  - The A2E family creates only in registration_mode, and otherwise reviews.
  - TGS creates.
  - In the unknown-opponent job, `no_match` leads to discovery creating a team, and `review` goes nowhere.

**Dry-run and test conventions**
- Dry run: every pipeline branch passes `dry_run=self.dry_run`, pinned by `tests/unit/test_provider_matcher_dry_run.py:101-114`, except the GotSport/default `else` (IMP-221 is open and the test doesn't check that branch).
- That test's doubles are the weak kind: `_Query.single()` returns None, and `insert()` records at construction (`:164-189`); the first fixture is a `MagicMock`.
- Doubles to copy:
  - `_Query` in `test_game_matcher_gender_guard.py:21-110` applies filters, projects columns, raises on a `.single()` that doesn't return exactly one row, records the payload at `execute()`, and refuses unmodeled methods.
  - `supabase-pitchrank` SKILL "Testing against PostgREST" adds max-rows caps and refusing unordered `range`.
- Composition tests:
  - `test_extract_and_import_tgs_teams.py:275-278` drives `main()` via monkeypatched `create_client`, argv and `LOGS_DIR`.
  - `test_due_diligence_gender_gate.py:120-127` and `test_auto_match_squad_words.py:24-36` (`match_row` with `_DB`, `assert db.executed`).
- Wiring tests: source inspection, as in `test_birth_year_guard_wiring.py:37-115` (`_SUBCLASS_PATHS`).

**Read-only scripts**
- Docstring states "Read-only: writes a CSV/JSON, never touches the database".
- `--out-dir data/exports` (gitignored via `data/*`) or `logs/` (gitignored). `.turbo/reports` is tracked and public.
- Merges resolved first; paged with `order()`; DB writes reserved for a separate `--execute` / `--apply` step (`audit_polluted_gotsport_aliases.py`, `find_squad_key_duplicates.py`, `find_cross_provider_duplicates.py`).
- `audit_name_age_disagreements.py` uses psycopg2 plus `DATABASE_URL`, which no local env file carries.

**F. Backlog entries**
- **IMP-278** "Stop fuzzy alias auto-links from fusing a second squad onto a team row". Status: open. Where: `GameHistoryMatcher._match_team`. Its Why ends "which matcher wrote each alias is unverified."
- **(no ID) "Stop the unknown-opponent job attaching one rec league's teams to one row"** (noted 2026-11-10). No Status line, which the backlog test reads as open. Its Why: "A check that refuses a link when the candidate record has played the row's own record (or another record on it) would have stopped each one."
- **(no ID) "Find what links a second GotSport id onto an existing team, fusing two squads"** (noted 2026-11-18). Open by default.
- **(no ID) "Promote the bulk fused-row tooling into the splitting-fused-provider-ids skill"**. Open by default; not this plan's.
- **Other open entries this overlaps**: IMP-377 (`squad_labels_differ` ignores U-age-only names), IMP-376, IMP-221 (GotSport dry run writes aliases), IMP-230 (`_create_alias` swallows its write failures), IMP-214 (self-play games), IMP-398 (Approve always fails), IMP-373 (deferred), and the unnumbered "Stamp new team aliases in UTC…" and "Treat Grey and Gray as one colour…".

**Surprises a planner needs**
- The "weekly" unknown-opponent job is daily (`cron '17 18 * * *'`); CLAUDE.md's workflow table on `origin/main` already says so.
- `scripts/maintain_gotsport_direct_id_aliases.py` rewrites every approved GotSport alias to `direct_id` at 1.0. It runs in `scrape-games.yml:178` (manual and chained). Combined with `_create_alias` overwriting `created_at` in naive local time, `apply_unknown_opponent_matches` writing confidence 1.0, there being no alias audit table, and artifacts kept only 30 days (`unknown-opponent-hygiene-weekly.yml:281`), neither `match_method` nor `created_at` reliably shows which aliases since 2026-08-01 were automatic.
- `execute_team_merge` repoints aliases to the survivor (`20251230000001_fix_merge_idempotency.sql:177-180`), and season re-registrations get new ids. A literal "already holds an approved id from the same provider" rule would also refuse legitimate re-registrations. TGS accepts that cost; EA and Kitman scope it to the season; `decide_team_merges` treats 3+ as the fused signal.
- The base, PlayMetrics, Affinity OR and Affinity WA candidate reads don't filter `is_deprecated`.
- The `data-hygiene-weekly` job is switched off in GitHub, and the `find_queue_matches` auto-approve step is gated off in `auto-merge-queue.yml`.

### Proposed Alignment

- The owner's rule is the season-scoped form of the TGS guard, the shape EA and Kitman already use ("already linked to another squad this season"): refuse when another id of the same provider on the row has played this season.
- In the unknown-opponent job a `no_match` already means "discovery gives this id its own team", which is the outcome the owner chose for a refused link; `review` means "nothing is written and the next run proposes it again", which is the right hold when the check itself cannot run.
- The job's existing squad gate, `squad_labels_differ`, is left as it is. Extending it to names written with a U-age (IMP-377) was probed and then moved to its own follow-up by the owner: it fixed the pair that prompted it and also refused same-squad pairs. `squad_marks` / `squads_conflict` are not an option for this job: `src/models/tournament_name_gates.py` reaches numpy on import, which the job does not install, and that reader refuses 4 of the 41 same-squad pairs the tests pin.
- The measurement script reuses `find_cross_provider_duplicates`' paging and merge-resolution helpers and the same-day clash test as ground truth, written as a read-only CSV under `data/exports`.

## Implementation Steps

0. **Baseline and workspace**
   - Build on `origin/main`. `C:\PitchRank` is about 100 commits behind on an unrelated branch and holds other sessions' uncommitted files, so do not branch there: create a worktree off `origin/main` (`git fetch origin`, then `git worktree add -b fix/unknown-opponent-second-squad-guard <path> origin/main`) and confirm `git status --short` is empty in it before the first edit.
   - This plan file is untracked in `C:\PitchRank\.turbo\plans\`; copy it into the worktree's `.turbo/plans/` so it ships with the change.
   - A worktree has no `.env`. For the read-only runs in Step 2 and in Verification, load the environment from `C:/PitchRank/.env`; never print a value from it.

1. **Add the guard module `src/utils/second_squad_guard.py`** (new; nothing calls it yet)
   - **It must import under the job's install.** The workflow installs only `supabase`, `python-dotenv` and `requests`. Import nothing but the standard library, `src.utils.provider_ids` and `src.utils.team_utils`; both load in an environment holding just those three packages (checked 2026-12-10). Do not import `src.models.tournament_name_gates`, `src.models.game_matcher` or `config.settings`: each reaches numpy through `src.rankings`, and the match step would then crash on import every day with CI still green.
   - Every function that reads takes an optional `execute` argument: a callable that is handed a zero-argument function which builds and executes one query, and returns its response. The default calls that function once. The match script passes its own `_execute_with_retry`, which has exactly that shape, so the guard's reads retry transient errors like every other read in that script.
   - **Read to exhaustion, by one rule.** Every multi-row read orders by a unique column, requests a fixed range, advances by the number of rows that actually came back, and stops only on an empty response: the rule `page` in `scripts/find_cross_provider_duplicates.py` follows, because the server's row cap differs by deployment and a short page is not proof of the end. (`page` itself calls `.execute()` directly, so the module carries its own small loop that goes through `execute`.)
   - `resolve_target(db, team_id_master, execute=...)` returns `(canonical_id, family)`. The canonical id is the `canonical_team_id` of the `team_merge_map` row whose `deprecated_team_id` is the team, or the team itself when there is none (a row can be live and still carry a merge entry). The family is the canonical id plus every `deprecated_team_id` whose `canonical_team_id` is it. One hop is enough: `execute_team_merge` flattens chains.
   - `other_id_played_this_season(db, family, provider_id, incoming_provider_team_id, season_start, as_of, execute=...)` returns the other provider team id as a string, or `None`. `as_of` is required.
     - For each side (`home`, `away`): read `games` rows whose `<side>_team_master_id` is in the family (batches of 100 ids), with `provider_id` equal to the given provider UUID, `game_date` from `season_start` through `as_of` inclusive, `home_score` and `away_score` both not NULL, and `is_excluded` false. `games.is_excluded` and both provider-id columns are NOT NULL in production (checked 2026-12-10), so plain equality filters are enough. Select only `id`, `game_date` and `<side>_provider_id`.
     - Return at the first row whose side id is not blank by `src/utils/provider_ids.is_blank_provider_id` and differs from the incoming id. Do not cap the read: 1,834 game sides filed under teams this season carry a blank, `None` or `null` provider id (measured 2026-12-10), so a small limit can return only rows the Python filter discards and read as "quiet".
     - The upper bound matters: production holds 5 scored GotSport games dated in the future (measured 2026-12-10), and a game that has not happened yet must not block a link today.
   - `season_start_for(day)` returns `date(season, 8, 1)` for the soccer season `day` falls in, using `src/utils/team_utils._soccer_season_year(day)`.
   - `second_squad_block(db, team_id_master, provider_id, incoming_provider_team_id, day, execute=...)` composes them: resolve the target, then return what `other_id_played_this_season` returns for the family with `season_start=season_start_for(day)` and `as_of=day`.
   - Every function lets a failed query raise (after the caller's retries). None returns "not blocked" for a check it could not run; the caller decides what a failure means.
   - No Supabase client is built in this module and it writes nothing.
   - **Known limits, accepted** (owner, 2026-12-10, "core only"):
     - The check sees games filed under the team. A game whose side still has no team is invisible to it even when that side's id is already linked to the team. That state follows a failed backfill in the write step and is repaired by the next import of the game or the next run; production held none on 2026-12-10. Step 2 counts it.
     - There is no exemption for an id that is already linked to the team. If such an id still has unfiled games and another id on the team is active, the row is blocked and discovery skips it (its alias exists); the importer files those games when either team is next scraped. Same population as the limit above: none today.

2. **Add the read-only measurement script `scripts/audit_second_squad_links.py` and read its output before wiring anything**
   - Docstring states it is read-only: it writes one CSV under `--out-dir` (default `data/exports`) and never touches the database. It makes no GotSport calls.
   - Population (`--since`, default `2026-08-01`; `--provider`, default `gotsport`): approved `team_alias_map` rows with `match_method = 'fuzzy_auto'` created on or after `--since`, whose team is live, whose team's own `provider_id` is the same provider with a different, non-blank `provider_team_id`, leaving out an id that is the own `provider_team_id` of a team merged into that team. Page with `page(...)` from `scripts/find_cross_provider_duplicates.py`; resolve merges with `load_merge_map` and `resolver` from the same file.
   - Say in the output header what the population cannot show: `scripts/maintain_gotsport_direct_id_aliases.py` rewrites approved GotSport aliases to `direct_id` whenever it runs, which removes rows from this population, so two runs of this script are comparable only when that job has not run between them.
   - Label the writer only as far as the row allows. `match_confidence = 1.0` with `fuzzy_auto`: "daily job or dashboard approval" (the write step and the dashboard's Due Diligence "Approve & Link" button upsert the same payload). Below 1.0: "importer, event intake or the match step's own `--execute`" (`_create_alias` and `src/tournaments/alias_writer.py` both cap at 0.99, and `execute_auto_link` writes its score).
   - Ground truth per link, from scored, non-excluded games on the team's merge family, reported two ways and never pooled:
     - the reference scan's definition (`finding-at-scale.md` Section 1), per pair of ids, inside the season the link was made in, with opponents resolved through the merge map: days on which the two ids played different opponent rows at different events with different scores, counted as a clash at two or more such days;
     - the looser count the Context used: any day since 2025-08-01 on which the linked id and another id of the provider played different opponent rows.
   - Replay the guard by importing Step 1's functions, never by re-implementing them: `resolve_target`, then `other_id_played_this_season(family, ..., season_start=season_start_for(<link date>), as_of=<link date>)`.
   - **State the look-ahead bias in the header and adjust for it.** `as_of` bounds the game date, not when a game was filed: the replay reads today's filing, so games of an id linked to the team after this link count against it, where the live guard would not have seen them. For each link, look at every other id with a qualifying game, not only the first one found, and add a column `blocked_at_link_time`: `yes` when at least one of those ids was already on the team (the team's own `provider_team_id`, or an alias created before this link), `no` when every one of them was linked later, `unknown` when an alias's creation time cannot settle it. Print every count for all rows and for `blocked_at_link_time = yes` alone; the second is the closer estimate of the live guard.
   - Also print: scored game sides this season that have no team while their provider id has an approved alias (the Step 1 limit), and team-days on which two or more job-marked links landed on one team (what Step 3's same-run rule would have refused; 8 team-days and 16 links on 2026-12-10).
   - Output one CSV row per link and print a table: writer × (blocked, not blocked) × (reference clash, looser clash only, no clash).
   - **Gate before Step 3.** Read the CSV, not only the table: every clashing link the rule does not block, and at least 20 non-clashing links it blocks. The rule is the owner's decision and ships as decided; counts far from the Context section are a finding to explain first, since those came from a simpler query.

3. **Wire the guard into `scripts/auto_match_unknown_opponents.py`**
   - `match_row` gains keyword parameters with defaults, so every existing call (all pass eight arguments by position) and every existing test behaves as before: `provider_id: str = ""`, `guard_provider_id: Optional[str] = None`, `decision_day: Optional[date] = None`.
   - After the action is settled, including the `u19_shared_year_ambiguous` demotion, and only when the action is `auto_link`, `guard_provider_id` is set, `provider_id` equals it, and the row's `unknown_provider_team_id` is not blank: call `second_squad_block(supabase, best["team_id_master"], provider_id, <unknown id>, decision_day, execute=_execute_with_retry)`.
     - An id back: action `no_match`, `block_reason` `second_squad`. No fall-through to the next-best candidate: a blocked best match means its own team.
     - An exception: action `review`, `block_reason` `second_squad_check_failed`.
     - Return `block_reason` in the result dict (empty string when there is none).
   - In `main`:
     - Right after `code_to_id` is built, stop with a clear error when it has no `gotsport` entry. The guard must never be silently off.
     - Pass the per-row `provider_id` that `main` already derives (the row's value or, failing that, the id for its code), `guard_provider_id=code_to_id["gotsport"]` and `decision_day=date.today()` (read once before the loop) to `match_row`. Today `main` passes the raw row only, so a CSV with a blank `provider_id` column would otherwise miss the guard.
     - Leave the row loop as it is otherwise: decision, the `execute_auto_link` call under `--execute`, stats, `report_rows.append`. Add `block_reason` as the last key of the appended dict, on every row. Due diligence, discovery and the dashboard read their columns by name, and none reads this one.
   - **One answer per id, on the report.** After the loop and before the CSV is written, and only when `--execute` is not set, make one pass over `report_rows`. The report is all that the daily job's later steps read. Consider only rows whose `provider_id` is the GotSport UUID:
     1. Same run, same team: when `auto_link` rows of two or more different `unknown_provider_team_id` values name the same `matched_team_id_master`, every one of those rows becomes `no_match` with `block_reason` `second_squad_same_run`. Neither id's games are filed under the team yet, so the per-row check cannot see the other; at most one of them is that team's own new id, and each gets its own team (owner, 2026-12-10).
     2. Then per `unknown_provider_team_id`: when any of its rows has `block_reason` `second_squad_check_failed`, every row of that id becomes `review` with that reason, including a row that was `no_match` on its own. Discovery reads only `no_match` rows and due diligence only `auto_link` rows, so the id neither links nor gets a team this run, and the next run proposes it again.
     3. Otherwise, when any of its rows has a `block_reason` starting `second_squad`, every `auto_link` row of that id becomes `no_match` with that reason.
     - Why a pass at all: the export writes one row per id per missing side, and a field GotSport left blank is borrowed from each row's own known opponent, so an id's two rows can reach different candidates. Without the pass, a block or a failed check on one row would not stop the id being linked, or given a team, through the other.
     - Recount the `auto_link` / `review` / `no_match` stats from `report_rows` after the pass, so the printed summary matches the CSV.
     - Under `--execute` (an operator's direct path; the workflow never passes it) each row is acted on as it is decided, so the pass is skipped and the report records what happened. The per-row guard still applies there.
   - Print two `KEY=VALUE` lines at the very end of a completed run, always, even when both are zero: `SECOND_SQUAD_BLOCKED=<rows whose block_reason is second_squad or second_squad_same_run>` and `SECOND_SQUAD_CHECK_FAILED=<rows whose block_reason is second_squad_check_failed>`. Print counts only. A workflow step's output is public, and the per-row reason is in the report CSV.
   - **Accepted, not fixed here:** a manual run capped with the workflow's `limit` or `max_rows` inputs can drop the row of an id that would have blocked it, as it can drop any row today; scheduled runs pass neither. `scripts/apply_unknown_opponent_matches.py` is not changed, so an approved list fed to it by hand is not re-checked, as with every other match-step gate today.
   - Preserve everything else in `match_row` and `main`: the protected-division skip, `fetch_candidates` and its cache, the `squad_labels_differ` gate, the thresholds, the stats keys, the report's existing columns and their order, the `exec_status` values, and the CSV field names taken from the first row's keys.

4. **Make a check that could not run visible in `.github/workflows/unknown-opponent-hygiene-weekly.yml`**
   - Add one step as the last step of the job, after "Workflow summary", with `if: always()`. Do not edit the match step.
   - The step reads `logs/unknown_match.log` (the match step's `tee` target), takes the last `SECOND_SQUAD_BLOCKED=` and `SECOND_SQUAD_CHECK_FAILED=` lines, appends both counts to `$GITHUB_STEP_SUMMARY`, and exits 1 when the `SECOND_SQUAD_CHECK_FAILED` line is missing, is not a whole number, or is above zero.
   - Why a missing line fails: the match step pipes its script into `tee` without `pipefail`, so a crashed script leaves the step green. The script prints both lines at the end of every completed run, so a missing line means the match step did not finish, which is the silent daily breakage this step exists to surface.
   - Why last: the "Execute approved matches" and "Discover new teams" steps are not `always()`, so failing earlier would skip linking and discovery for the whole run. The rest of the run still happens and the run ends red, the behaviour the owner chose for the TGS job on 2026-11-12.
   - Preserve everything else in the file: the cron, the freeze conditions, the artifact list, every existing step and output.
   - `scripts/apply_unknown_opponent_matches.py`, `scripts/due_diligence_unknown_opponents.py`, `scripts/discover_teams_from_opponents.py` and `dashboard.py` are not changed.

5. **Tests**
   - `tests/unit/test_second_squad_guard.py` (new). Use a double that applies every filter, projects the selected columns, refuses an unmodelled method, records at `execute()` and **caps each response below the range the module requests**, so a loop that stops on a short page fails; `_Query` in `tests/unit/test_game_matcher_gender_guard.py` is the shape to start from, but its `limit()` is a no-op, so the cap has to be added.
     - Activity, one fixture row per condition, each failing exactly one: another id with a scored game this season, once on the home side only and once on the away side only (blocked both times); its only game last season; only the incoming id's games; an excluded game; a game with only `home_score` NULL, and one with only `away_score` NULL; a scored 0-0 (blocked); a blank and a `"None"` provider id; another provider's game; a scored game dated after `as_of`; an unrelated team's game. A qualifying row that sits beyond the first capped response, behind rows the filter discards, is still found. A failing query raises.
     - Target: a game filed under a merged-away team id blocks through the family; a target that is itself a merged-away id is resolved to its survivor, and a game filed only under the survivor or a sibling blocks.
     - `execute`: every read goes through the wrapper passed in (a counting wrapper sees each query; a wrapper that fails once and then succeeds yields the normal answer).
     - Import: the module imports with numpy and pandas blocked, using the `workflow_install_import` fixture pattern in `tests/unit/test_enqueue_opponent_frontier.py`.
   - `tests/unit/test_auto_match_second_squad.py` (new), with a double that models `teams`, `team_merge_map`, `providers` and `games`; `_DB` in `tests/unit/test_age_token_span.py` models `teams` only and its `writes()` counts inserts only, so build on a copy that also records upserts and updates, and do not loosen the original.
     - `match_row`: best candidate's team has another GotSport id with a scored game this season → `no_match`, `block_reason` `second_squad`, and a second, quiet candidate does not win; the same team quiet → `auto_link`; the check raising → `review`, `second_squad_check_failed`; a non-GotSport row → unchanged; `guard_provider_id=None` → unchanged; a scored game dated after `decision_day` does not block.
     - `main`, driven end to end with a monkeypatched client factory and argv and an export CSV with the real column set:
       - a row whose CSV has a blank `provider_id` still gets the guard through the derived id;
       - `providers` without a `gotsport` row stops the run with an error;
       - one id with a blocked row and an `auto_link` row to another, quiet team ends with both rows `no_match`, in both row orders;
       - one id with a failed check on one row and a plain `no_match` on the other ends with both rows `review`, in both row orders, and so does failed check plus blocked;
       - two different ids that both `auto_link` to one team end `no_match` with `second_squad_same_run`;
       - a control id that links normally keeps its own row identity in the report (provider code, provider id, unknown id, missing side, matched team), so a pass that mixes rows up fails;
       - the stats printed match the report after the pass;
       - under `--execute`: the pass is skipped, a blocked row writes no alias and no game update, and the control row's exact upsert and side updates are recorded;
       - stdout ends with the two `KEY=VALUE` lines, and neither line contains the fixture's recognisable provider ids.
   - A workflow test for Step 4, following `tests/unit/test_tgs_workflow_chain.py` (take the new step's script from the YAML by step name and run it as Actions runs a step, under the same bash-availability skip): with a log holding `SECOND_SQUAD_CHECK_FAILED=0` it exits 0; with `=1` it exits 1; with no such line, with a non-numeric value, and with no log file it exits 1; in each case that has counts, both reach the summary file.
   - Existing tests stay as they are and must pass unchanged, including `tests/unit/test_auto_match_squad_words.py` and `tests/unit/test_unknown_opponent_resolvers.py` (no edit to its `SCRIPT_MODULES` list: the write script is not touched).
   - Mutation checks while writing them: remove each condition of the games query one at a time, the home loop and the away loop each on its own, the upper date bound, the read-to-exhaustion loop, each of the three rules of the report pass, and the missing-line branch of the workflow step; for each, the new tests' names must be among the failures, not only pre-existing tests.

6. **Backlog and docs, in the same change**
   - Close the two unnumbered entries, "Stop the unknown-opponent job attaching one rec league's teams to one row" and "Find what links a second GotSport id onto an existing team, fusing two squads": set `- **Status**: done`, add `- **Refs**:` naming the PR, and move each into `.turbo/improvements-archive.md` by hand (do not run the sweep script in a feature change). Record what was found: links of this shape since 2026-08-01 carry the daily job's marker in 686 of 694 cases, and the rule that shipped. The second entry's bursts of 2026-03-05/06 and 03-16/18 (143 of its 226 ids) fall before this measurement's window and stay unattributed: say so in that entry before archiving it.
   - IMP-278 stays open: its Where is the importer's `_match_team`, which this change leaves alone. Add `- **Update (YYYY-MM-DD)**:` with the measurement (8 second-id links since 2026-08-01 below confidence 1.0, none clashing) and the name of the measurement script.
   - IMP-377 stays open: add an Update line recording what the 2026-12-10 probe of a U-age anchor in `_squad_reading` showed. It made "… U8 Boys Navy I" / "… 2016 Boys Navy II" and "Cincy SC U12 Elite" / "… Premier" read as two squads with the 174 existing squad tests still passing; it also refused same-squad pairs where one side adds a word after the age (a coach's name, Grey against Gray, an accented name, a spaced range such as "U18 / 19"), and it still missed squads written before the age ("Navy I U12" against "Navy II U12"). `age_token_span` and `_UAGE_RUN` already read whole U-age ranges. The owner moved this name check to its own follow-up on 2026-12-10.
   - Add four open entries: nothing re-checks an id whose squad changed (reused ids; the TGS id match skips age validation); the write step has no second-squad check, so an approved list fed to it by hand is not re-checked; the write step writes its alias to the list's target even when that row has since been merged away; and the due-diligence, write and discovery steps of this workflow each pipe their script into `tee` without `pipefail`, so a crashed script there leaves its step green (the new last step covers the match step only).
   - In `CLAUDE.md`, in the paragraph on the unknown-opponent chain under "Scope & Approach Discipline": add that the match step refuses a GotSport link to a team whose other GotSport id has a scored game this season, that a refused id leaves the match step as `no_match` so discovery gives it its own team, and that a check that could not run leaves the id as `review` and ends the run red.

## Verification

- **Unit:** `python -m pytest tests/unit/test_second_squad_guard.py tests/unit/test_auto_match_second_squad.py tests/unit/test_auto_match_squad_words.py tests/unit/test_auto_match_provider_gender.py tests/unit/test_due_diligence_gender_gate.py tests/unit/test_unknown_opponent_resolvers.py tests/unit/test_team_cleanup_apply_stage.py tests/unit/test_age_rollover_freeze_coverage.py tests/unit/test_improvements_backlog.py` plus the new workflow test passes, and `python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py` is clean.
- **The job's own install:** in a fresh virtual environment holding only `supabase`, `python-dotenv` and `requests`, `python3 scripts/auto_match_unknown_opponents.py --help`, run from the repo root the way the workflow runs it, exits 0. (It exits 0 on `origin/main` today; an import that reaches numpy, or a `src` import the script cannot resolve, makes it fail.)
- **Replay (Step 2), read-only against production:** `python scripts/audit_second_squad_links.py --since 2026-08-01`. Expect roughly 700 GotSport links (the population grows daily), nearly all in the "daily job or dashboard approval" bucket. Report the share of clashing links the rule blocks twice: over all rows, and over `blocked_at_link_time = yes` alone. Read the rows named in Step 2's gate. Save this CSV: it is the baseline for the comparison after shipping.
- **The match step on production data, with a control:** take the newest `unknown-opponent-hygiene-weekly` run's export aggregate CSV from its artifact (kept 30 days; no new GotSport calls). Run the match step over that same CSV twice, back to back and away from the 18:17 UTC scheduled run, each to its own output path, each under a transport guard that passes GET and HEAD and records and refuses every other request: once from an `origin/main` copy and once from the branch, both as `python3 scripts/auto_match_unknown_opponents.py --input <export CSV> --provider gotsport --auto-threshold 0.95 --review-threshold 0.90 --max-candidates 160 --output <its own path>` (the workflow's flags; no `--execute`).
  - Every row that differs goes from `auto_link` to `no_match` or `review` and carries a `block_reason`, or goes from `no_match` to `review` with `second_squad_check_failed`; no row's matched team changes and no row changes in any other way.
  - One caveat when reading it: ids that run itself linked now have their games filed, so a second id proposed for the same team in that export shows as blocked by the first.
- **What a blocked id becomes:** filter the branch's match report to the ids it blocked and run `discover_teams_from_opponents.py --match-report <filtered report> --export-aggregate <the same export CSV>` without `--execute` (the aggregate supplies the GotSport answers, so it makes no lookups for ids the export resolved). Reconcile each blocked id to its outcome: "would create" is expected; an id discovery skips (a team or alias already exists, or the metadata is too thin) gets no team, so list those.
- **The red-run step:** covered by its unit test against the five log cases. After merging, the first scheduled run's summary shows both counts.
- **Edge cases to spot-check by hand in the comparison:** a team whose other id's only games this season are unscored fixtures (not blocked); a team whose other id's games sit under a merged-away row (blocked); an unknown id that has itself played the candidate team this season (blocked, the self-play case from the 2026-11-10 entry); a protected-division name (still skipped, unchanged).
- **After it ships:** each scheduled run prints its blocked and failed-check counts, and its discovery step creates teams for the blocked ids. One week later, run `audit_second_squad_links.py --since <merge date>` and compare with the saved baseline using the same columns: among job-marked links created after the merge, the count whose `blocked_at_link_time` is `yes` should be zero, against the baseline's count for the weeks before. Check first that `maintain_gotsport_direct_id_aliases.py` has not run in between, since it removes rows from the population. The counting rules for that comparison will be settled against the real post-change rows when it runs, since they cannot be checked before those rows exist.

## Context Files

- `scripts/auto_match_unknown_opponents.py` — `_execute_with_retry`, `build_unknown_profile`, `fetch_candidates`, `match_row`, `main`: where a link is decided and the report row is built.
- `scripts/export_unknown_opponents.py` — why one id yields a row per missing side.
- `scripts/due_diligence_unknown_opponents.py`, `scripts/apply_unknown_opponent_matches.py`, `scripts/discover_teams_from_opponents.py` — what each later step reads from the match report and does with it (all unchanged).
- `.github/workflows/unknown-opponent-hygiene-weekly.yml` — the step order, the three-package install, the match step's `tee`, the summary step.
- `src/utils/provider_ids.py` and `src/utils/team_utils.py` — `is_blank_provider_id`, `_soccer_season_year`.
- `scripts/find_cross_provider_duplicates.py` — `page` (the read-to-exhaustion rule), `batched`, `load_merge_map`, `resolver`.
- `tests/unit/test_auto_match_squad_words.py`, `tests/unit/test_game_matcher_gender_guard.py`, `tests/unit/test_age_token_span.py`, `tests/unit/test_enqueue_opponent_frontier.py`, `tests/unit/test_tgs_workflow_chain.py` — the test shapes, the doubles, the import test and the workflow-step test to follow.
- `.claude/skills/splitting-fused-provider-ids/references/finding-at-scale.md` — the same-day clash scan used as ground truth.
- `CLAUDE.md`, "Scope & Approach Discipline", "Verification & Regeneration" and "Code Quality" — the multi-stage-chain rule, the test-double rules and the public-log rule this change must meet.
