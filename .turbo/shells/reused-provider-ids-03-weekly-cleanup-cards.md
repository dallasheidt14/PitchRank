---
spec: .turbo/specs/reused-provider-ids.md
depends_on: [reused-provider-ids-01-rule-and-measurement, reused-provider-ids-02-age-lane-holds]
---

# Plan: The weekly reused-id cleanup stage and its cards

## Context

This shell puts the finder in front of the owner. A new `reused_ids` stage in the weekly team-cleanup
loop gathers candidates, runs Shell 1's rule on them, and shows every raised case as one card on the
cleanup review page, with the evidence and the proposed fix. The owner decides on the website. The
stage writes no team, alias or game: its apply step writes the approved cases to a hand-off file, and
a session applies each one by hand with the splitting or merging skill, as on 2026-12-09/10. Automatic
fixing is deferred to its own spec (owner, 2026-12-11: "Finder first").

Build this after Shell 1's measurement has been reviewed with the owner and any rule changes it
called for are in the spec: the cards should rest on rules that real data has checked.

## Produces

- The `reused_ids` stage in the weekly loop, before ages: its candidate sources (R12), the cut that
  keeps ages and merges off its teams that week, the off switch (R14), and the capped provider reads
  with unevaluated candidates listed (R15).
- One card per raised case, keyed by provider, id and season, carried through page build, collection
  and the owner's recorded decision (R13).
- The website's cleanup page showing and deciding this stage's cards: the stage in `CLEANUP_STAGES`, a
  card type for a case, and the decisions route accepting it.
- A migration adding the stage to the stage CHECK constraints of `team_cleanup_cards` and
  `team_cleanup_decisions`.
- The approved-cases hand-off file written before the batch runner, listed in the run summary, and a
  `splitting-fused-provider-ids` skill section for applying it by hand (R16).

## Consumes

- The shared rule and its proposed fix for each case (from Shell 1)
- The age applier's `held_reused_id` rows (from Shell 2)
- The weekly loop's propose, page, collect and apply scripts, the run store and the config file (from
  existing codebase)
- The website's cleanup page and decisions route (from existing codebase)
- The same-day clash scan, the reconcile logs and triages, and the TGS flight reader (from existing
  codebase)

## Covers Spec Requirements

- R3 (the relabelled-team condition the owner added on 2026-12-14)
- R12
- R13
- R14
- R15
- R16

## Implementation Steps (High-Level)

1. **Send lane-relabelled cases to a card**
   - Make the shared rule return unsettled, with that reason, for a case on a team an age lane moved
     younger since Aug 1, still reading it at its logged old age and still proposing the age restore
     (R3); re-run the measurement and report the new settled count beside the 2026-12-11 one.
2. **Register the stage**
   - Add `reused_ids` to the loop's stage lists before ages, the config switch and read cap, and the
     migration for the two CHECK constraints.
3. **Propose**
   - Gather candidates from every R12 source (one-day clashes included, the November triage seeded,
     GotSport logs pre-filtered by the squad-word test), confirm them at the provider within the cap,
     run the rule, and extend the cross-stage cut to ages and merges.
4. **Cards and the website**
   - Build one card per case keyed by provider, id and season, show the evidence and the proposed fix,
     and add the card type to the website's cleanup page and decisions route.
5. **Collect and hand off**
   - Select approvals by case key, write `approved.json` with each case's action before the batch
     runner, and list the approved cases in the run summary.
6. **The by-hand section**
   - Add the splitting skill's section for working the approved list: re-check each case, move the
     provider id column and pending scrape requests, record Keep separate, rename or record the ages
     decline, and restore a lane-moved age.

## Open Questions

- None. The owner settled the one this shell had on 2026-12-14: a case on a team an age lane moved
  younger since Aug 1 (111 of the 129 settled in Shell 1's 2026-12-11 measurement) goes to a card
  rather than settling on its own (spec R3).

## Expansion Deferred

The following are filled in when `/expand-shell` runs:

- Pattern survey against the codebase state at implementation time
- Concrete `file_path` references with named functions or symbols for each Implementation Step
- Verification section with specific test commands and smoke checks
- Context Files section with the files to read in full before editing
