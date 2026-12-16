# Band-shifted provider ids

## Overview

At the Aug 1 rollover some clubs hand every TGS team id to the next-younger squad at once. Last
season's "2012" id becomes the club's "B2012/13" squad, the "2013" id becomes "B2013/14", and so on
down the club. Each id still points at last season's team row, so every game the younger squad plays
lands on the older squad's row. Nothing reports it. Scorpions SC (MA) boys showed the whole shape on
2026-12-15: 17 TGS ids moved one band younger across ECNL, ECNL RL and Pre-ECNL, and 108 games this
season sat on the wrong rows until they were moved by hand with `splitting-fused-provider-ids`.

Two things let it through, both verified on origin/main on 2026-12-15:

1. The TGS import trusts an id match and never compares ages. `TGSGameMatcher._match_by_provider_id`
   skips the age check on purpose, on the assumption that an id follows its squad up a year.
2. The weekly reused-id rule (`.turbo/specs/reused-provider-ids.md`, R4) raises a case only when the
   provider's name carries a different squad word, two ids on one row clash on a day, or an age lane
   relabelled the row. A band-only shift (same club, same tier, no squad word, one band younger) is
   treated as an ordinary age correction and returns `none` by design. All six Scorpions ECNL ids and
   all 13 FC Stars (MA girls) ids repointed by hand on 2026-12-09 were `none` in the 2026-12-11 measurement,
   and 1,191 of that run's `none` TGS cases have names the squad-word test can never fire on.

This spec covers the import-time check that `reused-provider-ids` deferred to a spec of its own, in a
deliberately smaller form than that deferral described: the import holds a game whose TGS id has
switched squads rather than fixing anything, and the fix stays a reviewed card applied by hand. It
also amends that spec's rule so a band-only switch becomes a card. TGS only. One operator (the owner)
reviews the output. The weekly TGS workflow is the only automated path that imports new TGS games; the
TGS score reconciler (`tgs-score-reconcile.yml`) can still correct or hide stored ones, so a card
re-checks scores and exclusions when it is applied, as `reused-provider-ids` already requires. The
2026-12-09 census found 916 of 10,045 TGS ids this season linked to a row of a different age than
TGS's current band (639 one band younger, 128 two younger, 109 one older, 40 otherwise), some since
fixed, some real play-ups and some rows whose stored age is wrong for the squad that kept its id.
Every write this work leads to is a reviewed, logged and reversible hand step.

## Users

- **The owner** reads the TGS run's held-games summary and approves or declines each weekly card.
- **The weekly TGS workflow** (`tgs-event-scrape-import.yml`) runs the hold step unattended.

## Requirements

### Reading a band

- **R1.** The system shall read an id's band from TGS's current name for it: the newest name the id
  carries among games dated on or after the current Aug 1 in the names the reader sees (one shard's
  scrape for the hold, the season's flights for the card). A two-year band reads by its younger year.
  A U-age reads against the current season only when every game of its flight (the row's
  `schedule_id`) in what the reader sees is dated on or after the current Aug 1; otherwise it gives no
  band. A name stating one birth year Y names two possible bands, Y and Y+1 (younger years). A name
  gives no band when it states no age, an age outside u7-u19, or a two-year band and a U-age that
  disagree. Two of the id's current-season names read differently when their sets of possible bands
  differ; the newest name then still decides the hold (R5), and the card records the disagreement
  (R12). The division never sets or bounds a band.
- **R2.** A team row's bands are its stored `age_group`'s bands for the current season (`u19` has two).
  A row whose stored age reads as no band is never held and is listed.
- **R3.** An id mismatches its linked row when it has a band and none of its possible bands is one of
  the row's bands: younger or older, by any distance. A two-year band or a U-age states a unique band;
  a single birth year does not (R15). A team playing up keeps its own band in its TGS name, so a
  play-up never mismatches.
- **R4.** An id has switched squads when it mismatches its row T and, in the season before the current
  Aug 1, its stored scored games on T or on any row merged into T, on the side carrying this id, include
  at least 2 distinct fixtures against band-named opponents, with fixtures voting for T's bands
  outnumbering those voting for any other band at 3:1 or better. Fixtures are read as
  `reused-provider-ids` R1(a) reads them: one per date and merge-resolved opponent, opponents' bands
  through `name_band`. A mismatch without that history is listed as "mismatch, no switch shown" and is
  not held; it stays with the age lanes.

### The import hold

- **R5.** The system shall hold a scored game, both perspective rows, when it is dated on or after the
  current Aug 1 and either side's TGS id has an approved alias, alone or as a member of a compound
  `<id>;<id>` alias, to a team that is live after merge resolution and that the id has switched from
  (R4). Unscored rows pass to the import untouched.
- **R6.** The hold runs as a step in the TGS workflow's `import` job, once per shard, after the shard's
  CSV is found and before Import Games, under Import Games' own conditions, so it is skipped while
  `AGE_ROLLOVER_FREEZE` is armed. Before the import it decides, for each held game, whether a copy is
  already stored (a stored game with the same date, scores and both TGS ids, either orientation). It
  writes:
  - the filtered CSV, which is the only file Import Games reads;
  - the shard's held-games file, uploaded with the run: the held rows in the import CSV's own format
    with reason columns added (linked team, its stored age, the band the name states, the switch
    evidence counts, already stored or not);
  - the shard's id report, uploaded with the run: every mismatched id with the TGS id and the resolved
    team in separate columns and one disposition (held, mismatch no switch shown, stored age
    unreadable, released by a declined card);
  - the shard's step summary, listing each held id with its TGS name, linked team and held-game count.

  It writes nothing to the database.
- **R7.** If the step cannot read the aliases, team rows, stored games or merge map it needs, including
  a merge map `MergeResolver` reports as failed to load, it fails and the shard's import does not run,
  as an import failure does today. The games come back on the next weekly run.
- **R8.** The summary reports games found, games held and games passed to import separately. The
  scraped count keeps driving the chain's end-of-range warning, so holding never hides active events.
- **R9.** A held game is recorded nowhere else. The chain re-reads every event in its range each week
  and finished TGS flights stay readable (event 3967, from Sep 2025, still had 20 of 20 flights active
  on 2026-12-15), so the game is offered again and imports once the id's alias points at a team of its
  band, its card is declined (R11), or T's age changes so the id no longer mismatches. At the next Aug 1
  the hold stops covering last season's games, so a game still held then imports onto T; from July 1
  the summary lists every id still held, so its card can be decided first.
- **R10.** A switch, defaulting to report-only, decides whether the step holds games or only lists
  them. In report-only mode it writes the same files (mode `report`) and a step summary marked
  "would hold", and passes every game to the import. Holding is switched on only once the weekly
  cards carry this spec's cases (R12-R18), after at least two complete report-only weeks' counts
  (R19) have reached the owner. A week is complete when every chain link and every shard that
  imported wrote its id report, every link's prepare, scrape and import jobs succeeded, and every
  report is in report mode. A workflow test, built like `tests/unit/test_tgs_workflow_chain.py`,
  shall show that Import Games reads the filtered CSV, that a failing hold step stops Import Games,
  and that the end-of-range warning still sees the scraped count.
- **R11.** When the owner declines the card for an id this season, the hold step passes that id for
  the rest of the season. No team gets a standing exemption from the hold: a team the owner kept at its
  stored age in `owner_decisions.json` gets a card once a season like any other.

### The weekly card (amending reused-provider-ids, TGS only)

- **R12.** Amend `reused-provider-ids` R4: a case is also raised for a TGS id when any of its
  current-season names in the season's flights, read on its own, shows a switch (R4 of this spec) and
  TGS lists at least one played game for the id since Aug 1, stored or held. The stage builds that
  case from the flight read (R13) even when the id has no stored game since Aug 1. A case whose
  current-season names read differently (R1) is unsettled with that reason. GotSport and every other
  provider keep the current triggers.
- **R13.** The stage's TGS flight read keeps each id's played fixtures since Aug 1: date, event name,
  both TGS ids, both names and the score. An opponent's TGS id resolves through its approved alias
  (compound aliases expanded) and the merge map; an unlinked opponent is keyed by its TGS id. A game
  present both in a flight and in `games` counts once, keyed by date and resolved opponent, and the
  stored copy's values win; a fixture whose stored copy is excluded does not count. Flight fixtures
  count wherever the rule reads this season's play: votes, same-day clashes, which ids a candidate
  target row has played on, and which card frees which target. They never enter a card's
  games-to-move list.
- **R14.** Amend `reused-provider-ids` R12: the TGS flight source reads every TGS event with a stored
  game dated on or after the current Aug 1, not only events imported in the last four weeks, so a held
  id in an event whose other games stored long ago still gets a card.
- **R15.** Amend `reused-provider-ids` R1 with a third, TGS-only way to settle, (c): the id has switched
  (R4) and its name states a unique band (R3); since Aug 1 at least 2 distinct fixtures (R13) vote for
  that band at 3:1 or better, with none for T's bands; another TGS id of the same club, gender and tier
  now names one of T's bands and has a game since Aug 1, so the old squad visibly continues on another
  id; and nothing in that spec's R3 applies. A single-year mismatch raises a card but never settles.
- **R16.** For a case settled by R1(c), `reused-provider-ids` R7's target search admits live rows of any
  provider with the same club, gender, state and tiers whose stored age covers the id's band, and whose
  name carries no squad word other than the incoming squad's, in place of its same-provider,
  exact-folded-name test. For this test a roman numeral (`I`, `II`, `ll`), a team letter and a team
  number count as squad words. Its other checks stand. Exactly one row must fit, or the case is
  unsettled. A target of another provider keeps its own `provider_team_id`; the TGS id joins it as an
  alias only, and the row the id leaves keeps its own `provider_team_id`, as the 2026-12-15 Scorpions
  fix did.
- **R17.** The card lists two disjoint sets, keyed by fixture: the stored games of the id on T dated
  since Aug 1, with the action `reused-provider-ids` R8 gives each (move, hide or skip), including
  games imported while the hold was report-only; and the held fixtures with no stored copy, which import
  after the alias moves.
- **R18.** Cards for one club and provider raised in the same week are shown together. Target
  selection repeats until a pass settles no further case, so a chain of any length settles in any input
  order; a cycle of cases that each wait on the other is left unsettled. A card whose target is freed by
  another card's move is applied only after that card is applied and verified; if that card is declined
  or its apply fails, the dependent card is left unapplied with the reason.

### Measuring

- **R19.** For each complete report-only week (R10), a read-only summarize command over that week's
  held-games files and id reports reports, counting each fixture once across both perspectives, both
  sides, every shard and every chain link:
  - the ids and fixtures that would be held, by one band younger, two or more younger, older, and
    uncertain distance (a single-year name whose two possible bands fall in different categories;
    owner, 2026-12-15);
  - how many of those fixtures were already stored before the import and how many were new;
  - the "mismatch, no switch shown" and unreadable-stored-age ids;
  - how many linked teams are ranked;
  - for the new fixtures only, counted as the ranking run reads games (scored, not excluded,
    merge-resolved, inside its 365-day window): how many opponents would lose a game and how many teams
    on a public board would cross 10 games in either direction (owner, 2026-12-15).
- **R20.** Before the cards carry R1(c), a read-only replay of R1(c), R16 and R18 shall run on the
  hand-fixed cases from their state before the fix, as the split, move and merge logs recorded it, one
  club at a time so chain targets are selected as the cards would select them. Its inputs are
  `data/exports/scorpions_tgs_shift_20261215/` (15 Scorpions ids, the RL merges included) and
  `data/exports/tgs_band_shift_20261209/` (13 FC Stars ids), plus teams the owner kept at their stored
  age as controls. For each case it reports settled with the target used by hand, settled elsewhere,
  unsettled with its reason, or not replayable (missing log or unreadable evidence); for each control,
  whether the switch trigger fired before the owner hold made it unsettled.

## Design

- **The hold step** is a new script, run in the `import` job of `tgs-event-scrape-import.yml` between
  "Find scraped CSV file" and "Import Games" in every shard of every chain link (R6). It collects the
  shard's distinct TGS ids from scored games dated since Aug 1, reads their approved `team_alias_map`
  rows in batches of 100, expanding compound aliases, where a member links only when the id has no
  plain approved alias (no approved TGS alias was compound on 2026-12-15, 0 of 30,831), resolves teams
  through `MergeResolver`, and stops when the merge map still fails after three reloads (R7). For each mismatched id it reads last season's stored
  games of T and of the rows merged into T on both master-id columns and keeps the side carrying the id
  (R4), as `scripts/audit_reused_provider_ids.py` builds a team's family. It reads names from the rows'
  `team_name` / `opponent_name`, never `team_name_age`, which falls back to the division.
- **One shared reader.** A new reader in `src/utils/reused_provider_ids.py` returns a name's validated
  reading per R1: no band, one unique band, or a single year's two possible bands, after checking that
  a two-year band and a U-age agree and that the age is in u7-u19. The hold and the R1(c) path use it.
  `name_band` stays unchanged for opponent votes, which rely on it returning nothing for a lone year,
  and `age_group_bands` gives a row's bands.
- **Why before the import, not in the matcher.** The matcher sees the team name, but a side it refuses
  still inserts as a half-matched game with a NULL team; holding the whole game needs the game-level
  step. It runs in the `import` job because that job imports even when the `match-teams` job fails and
  each shard downloads the original scrape. The Kitman (`build_mlsnext_kitman_games_csv.hold_reason`)
  and Elite Academy builders hold games before the import the same way.
- **No new storage.** The weekly re-read is the retry (R9). Releasing a declined id (R11) reads the
  card decisions the weekly cleanup already records.
- **The rule change** lands in `src/utils/reused_provider_ids.py` and the stage, gated to TGS: the
  switched-id trigger in `raise_case`, case construction from the flight read, the R1(c) settle path,
  the widened target search for (c), flight fixtures in votes, clashes and target occupancy, and target
  selection repeated to a fixed point. The stage reads the season's TGS events (R14). While a card is
  open, the protection against an age lane relabelling T is `reused-provider-ids` R12's cross-stage cut
  (ages and merges proposals touching T or its target are left out that week) and its R3 rule reading a
  relabelled team at its old age. Plan 02's age-lane holds evaluate GotSport registrations only and do
  not cover these cases.
- **The `reused-provider-ids` spec** is edited in the same change as the rule: R1 gains (c), R4 the
  switched-id trigger, R7 the widened search for (c), R12 the season-wide TGS event window and flight
  fixtures, and its MVP Scope points the import-time check here.

## MVP Scope

Ships in this order:

1. The hold step in report-only mode, with its workflow test and R19's weekly counts (R1-R11, R19).
2. The card amendment (R12-R18), with or after `reused-provider-ids` shell 03 (the weekly cards), with
   R20's replay run before its cards carry R1(c).
3. Holding switched on, on the owner's word, once 2 has shipped and two complete report-only weeks
   have been read.

Deferred:

- GotSport and every other provider.
- TGS games imported outside the weekly workflow (a hand-run `import_games_enhanced.py <csv> tgs`), which
  bypass the step.
- Automatic fixing, as `reused-provider-ids` already defers it.
