---
spec: .turbo/specs/reused-provider-ids.md
depends_on: [reused-provider-ids-01-rule-and-measurement]
---

# Plan: Stop the age lanes following a handed-over id

## Context

When GotSport hands a team's id to a younger squad, GotSport then reports the younger age for that id,
and the age lanes relabel the team to follow it. That is how a U19 girls team landed in the top five
of the U17 board. This shell makes the age applier hold those moves while ordinary same-squad
corrections keep flowing, using the rule Shell 1 built. It also closes the old reconcile route that
splits a reused id the opposite way (`archive_split.py`), so that route cannot run on a case the
weekly stage will own.

The hold sits at `fix_band_cohorts.apply_plan`, the one write boundary every age lane goes through.
For it to work, every builder of a GotSport-derived age plan has to carry the GotSport registration
and the evidence source into each row. Old plans without those fields are held and rebuilt.

## Produces

- The evidence-source and registration fields on every GotSport-derived age plan row: the bulk lane,
  the Tuesday recheck, the reconcile triage's relabel and reused-ID plans, and the cleanup ages stage's
  rows whose age GotSport chose.
- `apply_plan` holds recorded as `held_reused_id` (R18). Shell 3 reads them as one of the stage's
  sources.
- `archive_split.py apply` refusing every reused-ID plan, and the `reconcile-gotsport` skill routing
  `reused_id` rows to the weekly stage (R17).

## Consumes

- The shared rule's case decision (from Shell 1)
- The reconcile log's recorded GotSport registration, the age plan builders and `apply_plan` (from
  existing codebase)
- `archive_split.py` and the `reconcile-gotsport` skill (from existing codebase)

## Covers Spec Requirements

- R17
- R18

## Implementation Steps (High-Level)

1. **Carry the registration and evidence source**
   - Add both fields to every GotSport-derived age plan builder named in R18, so each row says where
     its age came from and which GotSport registration was consulted.
2. **Hold at the applier**
   - In `apply_plan`, hold a GotSport-derived row as `held_reused_id` when it names no registration,
     the registration no longer links to the team, the registration is dormant this season and its
     GotSport name names a different squad, the shared rule raises a case for it, its GotSport read
     failed, or the row has no evidence-source field; leave own-name rows alone.
3. **Close the archive route**
   - Make `archive_split.py apply` refuse every reused-ID plan before its first write, and change the
     `reconcile-gotsport` skill to send `reused_id` rows to the weekly stage.
4. **Check ordinary corrections still pass**
   - Rebuild the latest age-lane plans with the new fields, run them through the holds read-only, and
     confirm ordinary same-squad corrections pass; Shell 1 held every legacy row for missing
     provenance, so the legacy plans cannot show it.

## Open Questions

- None.

## Expansion Deferred

The following are filled in when `/expand-shell` runs:

- Pattern survey against the codebase state at implementation time
- Concrete `file_path` references with named functions or symbols for each Implementation Step
- Verification section with specific test commands and smoke checks
- Context Files section with the files to read in full before editing
