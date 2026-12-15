# Provider ids handed to a different squad

## Overview

Clubs re-register squads, and GotSport and TGS sometimes hand an existing team id to a different squad,
usually at the Aug 1 rollover. PitchRank links a provider id to one team and trusts that link for as
long as it exists, so the new squad's games keep landing on last season's team. Nothing re-checks the
link, nor the merge that brought the id onto a team, and two later steps then follow the wrong squad:
the GotSport age lanes relabel the team to the new squad's age (how a U19 girls team reached the top five
of the U17 board), and the weekly cleanup treats the fused team as healthy. In the December 2026 repair,
reused ids explained cases at four clubs outright and several merges that had been right in their own
season and went wrong once the squads re-formed.

This spec builds the finder: a weekly team-cleanup stage that finds handed-over GotSport and TGS ids and
puts each case in front of the owner as a card with the evidence and the proposed fix. An approved card
is applied by hand with the `splitting-fused-provider-ids` skill (or `merging-duplicate-teams` for a
revert), as on 2026-12-09/10. It also stops the GotSport age lanes relabelling a team to follow a
handed-over id, without stopping their ordinary same-squad corrections. Fixing cases automatically, and
the same check inside the 15-minute importers, each get their own spec once the finder's accuracy is
measured (owner, 2026-12-11: "Finder first"; MVP Scope).

Bounds: one owner, who is also the only operator. This spec's writers are the weekly team-cleanup
autopilot on the owner's machine, which writes only cards and decisions for this stage, and the age
applier (`scripts/fix_band_cohorts.py`), whose new holds only withhold writes. No team, alias or game is
changed by code this spec adds. The data is customer-facing (the public rankings boards), so every case
reaches the owner before anything changes.

## Users

- **The owner** decides each case on the weekly cleanup review page and asks a session to apply the
  approved ones.
- **Customers** see teams on the rankings boards and expect each team's record to be that squad's games
  only.

## Requirements

### The rule

- **R1.** The system shall call a GotSport or TGS id linked to team T "settled" (handed to a different
  squad) only when a case is raised for it (R4), nothing in R3 applies, and one of these holds:
  - (a) all of: the provider's current name for the id states a band, or for GotSport its age does, and
    where both do they agree; that band differs from T's band; the squad words of the provider's current
    name and of T's name (club, age, gender and league words removed) share none, while both have some;
    since Aug 1, at least 2 distinct fixtures (one per date and merge-resolved opponent) against
    band-named opponents vote for the provider's band or T's, at 3:1 or better for the provider's band,
    with none for T's; and in the season before, at least 2 distinct fixtures vote the same way at 3:1 or
    better for T's band.
  - (b) on two or more days since Aug 1 the id and another id of the same provider on T played different
    games (different opponent row, event and score), counting a day only when the two opponents are not
    the same club and band; a successful provider read of both registrations names them differently (by
    name, age or gender); and R2 settles which of the two ids moved.
- **R2.** For (b), each id's band history needs at least 2 distinct band-named fixtures in each season;
  without it the case is unsettled. The moving id is the one whose band steps from T's band in the season
  before to another band since Aug 1. When neither id steps, the id matching T's own provider and
  `teams.provider_team_id` stays and the other moves; when neither id is T's own, or both step, the case
  is unsettled.
- **R3.** A raised case is unsettled, with the reason on its card, when any of these holds: T's own name
  states the provider's band and that band differs from T's; T's current and original names state
  different bands; the provider's age is outside u7-u19; the provider gives no name for the id, or no
  gender, or `Coed`; T, or any row merged into it, is held by any section of
  `.claude/skills/correcting-team-age-groups/scripts/owner_decisions.json` as
  `fix_band_cohorts.load_owner_decisions` reads it; T or the id is MLS NEXT, AD, HD or EA (a Modular11 or
  Kitman alias, or those tokens in a name); the provider's club or state disagrees with T's; the id sits
  in a compound alias (`<id>;<id>`); the clash is between ids of different providers; two ids on T both
  qualify; a merge made by anyone but a job (R11) is in the id's path to T, or the path cannot be
  traced; an age lane relabelled T younger since the last Aug 1, so that R5 reads T at its logged
  `old_age_group`; or R7 cannot settle the target. The relabelled-team condition is the owner's call
  (2026-12-14, "Send to review cards"): such a case fits a club re-forming its squads by school year as
  well as a handed-over id, so the card still shows the old-age reading and R6's age restore, and the
  owner decides.
- **R4.** A case is raised for an id only when the squad-word test in R1(a) finds the provider's name
  names a different squad, the id and another same-provider id on T clashed on at least one day since
  Aug 1, or T comes from R12's relabelled-team source. Otherwise the rule returns `none`, and an ordinary
  same-squad age correction stays with the age lanes. An id with no games since Aug 1 raises no case,
  except from the relabelled-team source. A raised case that does not meet R1 is unsettled.
- **R5.** The system shall read bands through the CLAUDE.md label key: a two-year band by its younger
  year; a single birth year as fitting two bands and so never placing a squad on its own; stored u19 as
  either of its two bands; and a U-age only against the season of the statement it comes from.
  Opponents' bands come from their names only, never their stored `age_group`, and since an opponent's
  name is today's name, a U-age in it counts only for games since Aug 1, while birth-year bands count in
  both seasons. A provider statement counts as current only when the id has a game since Aug 1 (stored
  games for GotSport, the flight's games for TGS), and carries that game's date. For a team an age lane
  relabelled younger since the last Aug 1 (R12's relabelled-team source), T's band is the
  `old_age_group` that lane's apply log recorded.

### What the card proposes

- **R6.** The squad already on T keeps T, with its games and ranking history. The card proposes moving
  the id's link, and the games R8 names, to the target R7 picks. For a team from R12's relabelled-team
  source, it also proposes restoring T's age to the logged `old_age_group` with that lane's revert of
  T's row. When the old squad already plays this season on another id of its own, the card names that id,
  and its card if it has one, as a merge candidate for the `merging-duplicate-teams` skill to check season
  by season.
- **R7.** The incoming squad's gender is the provider's for the id. The target is an existing live team
  only when exactly one team meets all of: the moving id's provider; the same club by the matcher's own
  test (`club_normalizer.are_same_club`); that gender; T's state; a stored band equal to the provider's band; a name equal to
  the provider's current name once both drop the club prefix; the same tier words (ECNL vs ECNL RL,
  Pre-ECNL, Academy and the like); no live alias of that provider that played since Aug 1, other than
  one a settled card moves this week (a target freed only by a move left unsettled leaves the case
  unsettled); and no game since Aug 1, on it or on any row merged into it, against the
  moving id or on a day the moving id played a different game. When two cards would pick the same team,
  both are unsettled. With no such team, the card proposes a new team named by the provider's current
  name, aged by `calculate_age_group_from_band`, with the provider's gender and T's club and state; when T
  has no state the case is unsettled. With two or more, it is unsettled.
- **R8.** The card proposes moving the id's games dated on or after Aug 1. For an id that stepped bands,
  any of them against a band-named opponent at T's band makes the season mixed and the case unsettled.
  Games before Aug 1 are proposed only for an id that stayed in one band (R2's no-step case), only for
  the season before, and only when that season shows the two ids apart (a clash day or a head-to-head)
  and the moving id's opponents that season sit in the band it plays in now. Older seasons stay on T.
- **R9.** The card lists, for the moved period: every raw team row holding each game (T and every row
  merged into T); the unscored fixtures to hide; and the games the target, or a row merged into it,
  already holds. The same game is the one with the same GotSport repeat-day game id, read from the suffix
  of `game_uid`, where both rows carry one; otherwise the same date, merge-resolved opponent and score in
  the same orientation. Such a game stays on the target and T's copy is listed to hide. For every hide,
  the card lists each other row the exclusion trigger (`trg_propagate_game_exclusion`) would hide with
  it; a hide that would catch a game that must stay visible makes the case unsettled. Same date and
  opponent with a different score makes the case unsettled.
- **R10.** When T's current name matches the provider's current name for the moving id by the similarity
  comparison in `splitting-fused-provider-ids` `references/finding-at-scale.md` Section 5, the card
  proposes renaming T to the provider's name of the id its own squad plays on now. When no such id is
  known, it proposes recording an ages Don't apply for T instead, so the ages stage does not relabel T
  from the moved squad's name.
- **R11.** The card shows the id's path to T: a direct link, or each merge in the chain with its date
  and actor, read from `team_merge_audit` and `team_merge_map` rather than from the holder's current map
  row (a later merge rewrites that row's target and keeps its actor). Because the merge audit does not
  record which alias a merge moved, the row that first held the id is the one holding the id's games
  under its own raw team id before that merge's date; when no such row shows, the path is untraceable.
  The jobs are `pitchrank-bot`, `cleany-auto`, and `team-cleanup:<run>` merges whose
  `team_cleanup_changes.log_file` lies under the merges stage's `auto` folder. When the evidence shows a
  merge in the path was wrong in the season it was made, the card proposes reverting that merge, naming
  the merge row and the row it restores, instead of a split.

### The weekly stage

- **R12.** The weekly team-cleanup loop shall run a `reused_ids` stage before ages, proposing from: the
  same-day clash scan (`splitting-fused-provider-ids` `references/finding-at-scale.md` Section 1, one
  provider at a time, keeping pairs with one clash day as well as two); ids whose band-named opponents
  since Aug 1 sit at a band other than T's; for GotSport, the newest reconcile log row per team whose
  GotSport band differs from the stored one, kept only when the squad-word test on the logged GotSport
  name raises a case (R4); the `reused_id` rows of every reconcile triage not yet decided on a card,
  starting with the 127 rows of the 2026-11-23 reused-ID plan; the age applier's `held_reused_id` rows;
  for TGS, the names TGS gives ids in the flights, with games since Aug 1, of TGS events imported in the
  last four weeks; and teams an age lane relabelled younger since the last Aug 1, read from that lane's
  apply logs, kept only when the team's band-named opponents in the season before sit at the old band
  (2 distinct fixtures at 3:1). Ages and merges proposals that touch T or a proposed target are left out of that week's run.
- **R13.** Every raised case is one card, keyed `<provider>:<id>:<season start year>`. The key is the
  card's identity on the page, on the website and in the owner's recorded decision, and the collector
  selects approvals by it, so approving one case never approves another on the same team. The card shows
  each id's band-named opponents in both seasons, the provider's current name, age and gender with their
  date, the path from R11, whether the case is settled or why not, and the proposed fix (R6-R11). The
  owner's choices follow the loop's lapse rules.
- **R14.** A switch in `config/team_cleanup.json` turns the stage off. It is turned off each July with
  the `AGE_ROLLOVER_FREEZE` re-arm and back on once the season's relabel is verified, because stored
  labels sit a season behind until then and R1(a) would fire on healthy squads.
- **R15.** The stage shall confirm candidates at the provider: GotSport through `team_details` at the
  3-second pace, at most the number of reads a week that `config/team_cleanup.json` sets (600 to start,
  about half an hour), ranked teams first, the rest waiting for the next week; TGS from the flights read
  for R12. A candidate whose provider read failed is listed as unevaluated and gets no card that week.
- **R16.** The stage writes no team, alias or game. Before its apply step reaches the batch runner, it
  writes the approved cases to `<run>/reused_ids/approved.json`, each with its key and its action (split
  or revert), and the run's summary lists them. A session applies each, re-checking the case against the
  database before the first write: a split with `splitting-fused-provider-ids`, a revert with
  `merging-duplicate-teams`. It moves `teams.provider_team_id` as the splitting skill's Step 4 says, and
  when no id stays on T, T's column takes `<id>-<season start year of the season before>`, which the
  GotSport scraper skips without a request. It moves the id's pending `scrape_requests` row to the
  target, or retires it when the target already holds an active request. It records Keep separate for T
  and the target, or for the reverted pair. It renames T, or records the ages Don't apply (R10), and
  restores T's age where the card proposes it (R6). A restored row is checked again by the next week's
  run.

### The GotSport lanes

- **R17.** The stage owns reused GotSport and TGS ids. The `reconcile-gotsport` skill routes its
  `reused_id` rows to the stage, and `archive_split.py apply` refuses every reused-ID plan before its
  first write, including plans written before this ships.
- **R18.** Every builder of an age plan whose value comes from GotSport (the bulk lane, the Tuesday
  recheck, the reconcile triage's relabel and reused-ID plans, and the cleanup ages stage's rows whose
  age GotSport chose) shall carry into each row the source of its evidence and the GotSport registration
  consulted. `fix_band_cohorts.apply_plan` shall hold such a row as `held_reused_id` when it names no
  registration, the registration no longer links to the team, the registration has no games since Aug 1
  and GotSport's name for it, as the reconcile logged it with the age, names a different squad, the
  shared rule raises a case for it (R4), or the row records no GotSport name. A row with no known
  evidence source, as every plan written before this ships has, is held as `held_no_provenance`, and
  the plan is rebuilt. Rows whose age comes from the team's own name
  are unaffected.

### Measuring

- **R19.** Before the stage's first run, a read-only measurement shall replay the rule and report: how
  it decides the cases fixed by hand on 2026-12-09/10, each replayed from its state before the fix as the
  split, move and revert logs recorded it (old alias owners and old game sides), with cases it cannot
  rebuild listed separately; its agreement with the 2026-11-23 triage's `reused_id` and `relabel` rows,
  reported as agreement, since those labels were never reviewed; how many rows of the latest age-lane
  plans R18 would hold, so ordinary corrections can be seen to pass; how many cases would be raised,
  settled, unsettled and unevaluated, by provider and by path; and how many teams would cross the 10-game
  ranking threshold in either direction under the ranking loader's own filters if every settled case
  were applied. Settled-case accuracy counts only independently judged cases: the hand fixes, and later
  the owner's decided cards. It is what the automatic-fixing spec starts from.

## Design

- **One rule, one module.** A shared module under `src/utils/` evaluates R1-R11 for an id and its linked
  team and returns `settled`, `unsettled` (with reasons), `none`, or `unevaluated` when a provider read
  failed or never ran, with the evidence and the proposed fix. It reads opponents' bands from their names
  (a two-year band through `extract_band_birth_year` in `src/utils/team_utils.py`, a U-age only for games
  since Aug 1), never from stored columns, and ages a new team with `calculate_age_group_from_band`. Its squad-word comparison is `squad_words` from
  `triage_reconcile.py`, moved into the module; the triage's extra step that marks the squads different
  when a stated birth year falls outside GotSport's cohort stays in `triage_reconcile.py`, so R1(a) is
  not satisfied twice by one age mismatch. Its thresholds are the ones the GotSport lanes already use
  (2 games at 3:1), counted over distinct fixtures.
- **Provider statements.** Stored games carry no provider name for a team, and stored TGS games carry no
  age or division. GotSport names, ages and genders come from `team_details` through `TeamDetailsPacer`;
  TGS names come from the TGS API's flights, read as `splitting-fused-provider-ids` Step 1 describes. A
  TGS name is the statement, never its division, because teams play up.
- **The weekly stage.** `reused_ids` joins `PROPOSED_STAGES` in `scripts/team_cleanup/propose_week.py`
  before ages and `STAGES` in `scripts/team_cleanup/run_store.py`. `pages.py` builds this stage's card ids
  from the case key rather than from team, field and value, and `collect.py` selects this stage's
  approvals by case key rather than by team id (`write_vetted` assumes one change per team). The apply
  step writes the hand-off file before `run_batch`, which runs whatever command `applier_command`
  returns; `applier_command` itself falls through to the states applier for a stage it does not name, so
  this stage never reaches it. The cut that keeps merges off teams other stages change is extended so
  ages and merges skip this stage's teams. A migration adds `reused_ids` to the stage CHECK constraints
  of `team_cleanup_cards` and `team_cleanup_decisions`, the two tables the stage writes; no new table.
- **The website.** `CLEANUP_STAGES` in `frontend/lib/mission-control/cleanup.ts` gains the stage, with a
  card type for a case (neither `TeamCard` nor `PairCard` fits), and the decisions route accepts it.
- **The skills.** `splitting-fused-provider-ids` gains a section for working the approved list (R16).
  `reconcile-gotsport` routes `reused_id` rows to the stage, and `archive_split.py` gains its refusal.
- **The age lanes.** The reconcile log records the GotSport registration it consulted; each plan builder
  in R18 carries it and the evidence source into its rows, and `apply_plan` runs R18's holds.

## MVP Scope

Ships in this order:

1. The shared rule, the fix it proposes and the read-only measurement (R1-R11, R19), with the counts
   reported to the owner.
2. The weekly stage, the website cards, the age-lane holds, the archive refusal and the skill changes
   (R12-R18).

Deferred:

- **Automatic fixing** (owner, 2026-12-11), its own spec once R19 and a few weeks of cards show the
  settled cases' accuracy. The 2026-12-10 reviews named what it needs: one all-or-nothing database step
  that frees the id from whichever row holds it (deprecated rows included), gives it to the target,
  repoints the link and moves pending scrape requests; per-case change records the loop's undo can find;
  game moves over every raw row merged into T; a fixture hide that cannot catch a staying id's fixture;
  a sweep for games filed on either side of the handover after the move, only while the case stands; and
  recovery that tells a committed step from a conflict.
- **The import-time check** (owner, 2026-12-10), its own spec. It needs a database step that creates the
  team, moves the link and files the game together; TGS decisions in the single `match-teams` job; each
  side's provider name and age through `process_missing_games.py`, `drain_queue.py` and both CSV loaders
  in `import_games_enhanced.py`, under keys the matcher ignores; a game outcome that survives a failure
  partway; `dry_run` passed to the GotSport `GameHistoryMatcher`, which `enhanced_pipeline.py`
  constructs without it; and the `AGE_ROLLOVER_FREEZE` gate.
- Other providers (SincSports, Affinity, PlayMetrics and the rest), the weekly two-squad report, and
  guarding the importer's own name matcher.
