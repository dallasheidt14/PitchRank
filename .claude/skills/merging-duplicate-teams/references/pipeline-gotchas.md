# Pipeline behaviour around a merge

What `execute_team_merge` actually does, and the places downstream that do not expect it.

## Contents

- What a merge writes
- The RPC reports failure on success
- Resolve ids before counting anything
- Merged teams stop being scraped
- Merged teams lose their rank chart
- Which row survives
- Reverting

## What a merge writes

Four writes and an audit row: cascade any incoming `team_merge_map` rows, insert a
`team_merge_map` row, repoint `team_alias_map` to the canonical, set `is_deprecated = TRUE`,
and record a full JSONB snapshot of the deprecated row in `team_merge_audit`.

It does **not** touch `games` — `v_games_affected` is a count, not an update. Games stay
immutable and resolve to the surviving team at read time. It also copies no columns onto the
survivor, so any field populated only on the deprecated row disappears from the live team
(recoverable from the snapshot).

Because the snapshot is complete and games are untouched, a merge is genuinely reversible.

Every insert or update on `team_merge_map` passes the `check_merge_chains` trigger
(`prevent_merge_chains`). It refuses a row whose canonical has its own `team_merge_map` row or is
flagged `is_deprecated`, and a row retiring a team others are merged into. The merge RPC stays
inside it by cascading the incoming rows first. An undo must reverse the merge first — delete the
team's own row and clear its `is_deprecated`, as `revert_team_merge` does — before pointing earlier
merges back at it; until then the trigger refuses any row naming it as canonical. A test double for
`team_merge_map` must refuse the same rows, or tests pass on a write order production refuses.

**Before saying who decided a merge, read more than `merged_by`.** `team-cleanup:<run>` marks both
the owner's card choices and the weekly cleanup's automatic lane. The pair's `team_cleanup_decisions`
rows tell them apart by `source`: `page:<run>` for the owner's cards, `auto:<run>` for the automatic
lane. Read every row for the pair's `subject_key`, since an undo adds an `undo:<card>` row.
`team_cleanup_changes.log_file` names the applier log of the batch. `pitchrank-operator` marks batches
carrying the owner's choices too. A row's `merged_by` names who retired that team, not who chose its
current survivor: the merge RPC repoints earlier rows' `canonical_team_id` to each new survivor and
keeps their `merged_by`. `team_merge_audit` counts the aliases a merge moved without naming them; the
applier log entry's `alias_ids` lists them.

## The RPC reports failure on success

The RPC's success payload carries a `message` key, and supabase-py's client (postgrest-py) reads
any response whose data holds `message` as an API error. So a committed merge raises `APIError`
with the message `JSON could not be generated`; the real payload, containing `"success": true`,
sits in the exception's `details` and so in its text.

`scripts/run_all_merges.py` and `scripts/apply_vetted_team_merges.py` both parse it out. Any
new caller must do the same, or it reports every committed merge as failed. The applier also reads
each merge's `team_merge_map` row back after the call, which is what its `--revert` replays, so a
reply lost altogether still leaves a revertable entry.

Verify a batch against the database — each intended row deprecated, its canonical matching,
no surviving row deprecated without a chain to explain it — rather than trusting the reply.

## Resolve ids before counting anything

Read games for a team **and** for every team already merged into it. A row that is the
canonical target of earlier merges reads as empty when counted by raw id, which removes the
evidence a decision depends on. In one batch this made a row holding 33 inherited games look
empty, nearly handing a 2008 squad's identity to the club's 2009 squad.

This applies to every derived signal, not just counts: shared dates, shared opponents and
season overlap are all wrong if computed on unresolved ids.

## Merged teams stop being scraped

`find_yesterday_null_score_teams` and `find_recently_active_teams` match games by the raw
`team_id_master` and then require `teams.is_deprecated = false`. After a merge neither side
satisfies both — the game names the deprecated row, which is filtered out, and the survivor is
named by no game. The team's unplayed fixtures stop being enqueued for a score fill, and no
other producer looks at NULL scores.

`supabase/migrations/20260822000000_resolve_merges_in_scrape_enqueue_rpcs.sql` resolves both
RPCs through `team_merge_map`, and is applied — verified 2026-08-31, both function bodies
confirmed to read `team_merge_map`. The paragraph above is therefore history, not current
behaviour. `scripts/enqueue_stranded_merge_fixtures.py` remains only for fixtures stranded
before that date. The yesterday-games job no longer calls its RPC; it resolves merges in Python
(`resolve_merges` in `scripts/enqueue_helpers.py`), while `find_recently_active_teams` still
does it in SQL, for its 6-day cooldown on our own GotSport scrapes as well as for the games: a
scrape logged under a merged-away id holds the survivor back.

What a merge still leaves behind is the *played* fixture recorded twice; see
`scripts/exclude_merge_duplicate_games.py` and Step 7 of the skill.

## Merged teams lose their rank chart

`ranking_history` is keyed by the raw `team_id` and a merge never rewrites those rows, so a
surviving team's history stays filed under the ids it absorbed. Reading the canonical id alone
returns an empty chart.

`getRankHistory` in `frontend/lib/api.ts` and the insights route both read across the merged
id set via `resolveMergedTeamIds` in `frontend/lib/team-merge.ts`. Use that helper for any new
reader. Dedupe by snapshot date, preferring the canonical team's own row — the weeks before a
merge hold one snapshot per team, and a plain union double-plots them.

## Which row survives

`pick_canonical_pair` in `scripts/find_fuzzy_duplicate_teams.py` scores name aesthetics —
club name present, mixed case, length — and is uncorrelated with which row holds the data.
It is duplicated as `pick_canonical` in `scripts/run_all_merges.py`, so the two must change
together.

Ranking on game volume instead makes things worse: measured on a real batch it roughly doubled
the number of stranded fixtures, because the long-history row is usually the dead registration
while the short one holds the live schedule. If the rule changes at all, rank on live activity
— most recent game, or the presence of unscored future fixtures.

## Reverting

A batch `apply_vetted_team_merges.py` applied is undone from its own log with `--revert`, which
also points back the merges into each retired team and the aliases its merge moved;
`revert_team_merge` alone leaves the incoming merges on the survivor and moves back only the
aliases the retired team's games name. Neither moves game sides, so run the checks below around
either. `--revert` stops at an entry whose run never read back its merge row; SKILL.md Step 6 says
how to settle that team by hand.

`scripts/revert_fuzzy_auto_merges.py` is for merges with no such log: it un-deprecates the team,
repoints `team_alias_map` and drops the `team_merge_map` row, reading the snapshot from
`team_merge_audit`. None of its filters (date, actor, `--placeholders-only`,
`--birth-year-conflicts`, `--limit`) names one merge; revert a single merge with
`revert_team_merge` on its `team_merge_map` row.

**Pass `--merged-by` and `--since` explicitly — the defaults select the wrong merges for a batch
this skill applied.** `revert_fuzzy_auto_merges.py` filters on `--merged-by`, which defaults to
`pitchrank-bot`, the actor the weekly job records, and on `--since`, which defaults to 2026-08-19;
`apply_vetted_team_merges.py` records its `--actor`, `pitchrank-operator` by default. Without
`--merged-by`, a revert meant for an operator-applied batch selects the weekly job's merges since
that date instead; with it alone, it selects every un-reverted merge by that actor since that
date. Compare the dry run's count with the size of the batch you reviewed before `--execute`.

Judge what to revert from the audit snapshots rather than a naive birth-year sweep over current
names: normalization drops a year from band names, so names that agreed at merge time can look
disjoint afterwards, and such a sweep over-reports heavily. On clash evidence, count a clash only
as SKILL.md's "A clash shows that a row holds two squads" says.

**Check aliases and game sides around every `revert_team_merge`, whoever made the merge.** The RPC
clears `is_deprecated`, deletes the map row and records the revert. It moves to the restored row
every alias on the survivor whose `provider_team_id`, under any provider, appears on a game side
filed under the restored row's own id, and it moves no game sides
(`scripts/check_merge_skill_assumptions.py` fails if the function's body changes). That misplaces
aliases three ways:
- When no side filed under the restored row carries the restored squad's own id, that alias stays
  on the survivor.
- When such a side carries a third squad's id, that squad's alias moves to the restored row.
- When such a side carries the survivor's own id, the survivor's alias moves to the restored row.

Before the call, save the `team_merge_map` row, whose `merged_at` the revert deletes, and list the
aliases the RPC would move, so the repairs below are known in advance. Afterwards, with
`splitting-fused-provider-ids`' scripts:
1. Put every alias that is not on its own squad's row there with `split_provider_ids.py
   --to-existing`; a squad with no live row gets one from the same script without `--to-existing`.
   That covers a third squad's alias the RPC moved onto the restored row, and the survivor's own
   alias if it moved there. Then move that squad's game sides on both rows to its row: the sides
   filed under the restored row, and the sides filed under the survivor from games imported after
   the merge, since the merge had already moved its alias to the survivor. List each as in step 2.
   For the survivor's own id, only the sides filed under the restored row move. Each row then holds
   only its own ids (SKILL.md, "Decide which ids move").
2. Move the restored squad's games that landed on the survivor, for each of its ids, not only its
   `provider_team_id`. List them with `list_id_games.py --team <survivor> --provider <code>
   --provider-team-id <id>`, which matches the provider and the id together, and leave out
   `--since`: it filters on game date and misses a game played before the merge but imported
   after it. Decide each season as that skill's Step 2 does, then run `move_game_sides.py
   --provider-team-id <id>` to the restored row. It skips unscored fixtures; exclude those instead,
   after counting the copies the exclusion trigger would also hide (`supabase-pitchrank`, "Bulk
   `is_excluded` updates").
3. List once every row merged into the survivor that may be the restored squad's: rows whose games
   carry its ids, and rows that had been merged into the restored row before its own merge, which
   that merge cascaded onto the survivor. Find the cascaded ones in the merge's `cascade_alias`
   row in `team_merge_audit`, which has no `merge_id` (look it up by the merged pair of team ids)
   and lists the cascaded team ids in `notes`, or in an applier log's `incoming_ids`, which are
   `team_merge_map` row ids (read each row's `deprecated_team_id`). For each one that is the
   restored squad's, revert its merge, run steps 1 and 2 for it, and merge it into the restored
   row with `apply_vetted_team_merges.py` so the move is logged; split a row that holds both
   squads instead.
4. Review the games the merge's duplicate cleanup hid. `exclude_merge_duplicate_games.py` excludes
   one copy per merge-resolved fixture group, so after a wrong merge a group can join two squads'
   games and usually hide the restored row's copy. Find the run whose `--merge-log` named this
   merge: its `--out` log lists each excluded game, the game kept and the raw team ids. With no
   log, list the excluded games whose raw home or away id is the restored row's, and match each to
   a visible game under the survivor with the same date, score and resolved opponent. Check each
   against the provider, since `is_excluded` is also set by other paths, then unhide the distinct
   fixtures one game at a time by id: the tool's `--revert` undoes a whole log.
5. Rename the survivor as SKILL.md's write order (step 5) says when it still wears the absorbed
   squad's name.

The 177 merges recorded as `cleany-auto` (the retired Cleany agent, all on 2026-01-31) have **no
`team_merge_audit` row**, so neither `apply_vetted_team_merges.py --revert` nor
`revert_fuzzy_auto_merges.py` reaches them. To revert one that review found wrong, call
`revert_team_merge` on its map row and run the checks above.
