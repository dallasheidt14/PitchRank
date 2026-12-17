---
name: splitting-fused-provider-ids
description: "Fixes a PitchRank team row whose games belong to more than one real squad because several provider ids point at it: an ECNL and an ECNL-RL id on one row, or a TGS/GotSport id that the club handed to a younger squad at the Aug 1 rollover so its new games sit on last season's team. Reads each id's opponents by season to say which squad it is, then gives each squad its own row, repoints the aliases and moves the games, every write dry-run first, logged and reversible. Use when asked why a game is filed under the wrong team, why a TGS team seems to be missing games it played, why a team has games against the wrong cohort or the RL team instead of the ECNL team, to split a fused team, to move one id's games to another team, or when a team's history mixes ECNL with ECNL-RL or two birth-year cohorts."
---

# Splitting fused provider ids

A team row holds every game of every provider id aliased to it. When a row carries two squads' ids (ECNL and ECNL-RL, or an id reused at the rollover), its games, record and ranking mix two teams. The fix is per id: decide which squad each id is in each season, then move aliases and games to a row for that squad. The merging-duplicate-teams skill's "Splitting a fused row" covers the same operation for a squad that arrived through a merge or sits on a SincSports row; revert a merge there rather than moving its games here. Before reverting one, read the band the id played before and after Aug 1 from its opponents (Step 2), not from names: a deprecated row does not record when its U-label was written, and a bare year sits in two bands. When the id stepped one band younger at Aug 1 and its pre-Aug 1 band and squad word match the kept row's, the absorbed row was the kept squad's own registration: leave the merge and treat the id as Step 2's reused id. Otherwise revert the merge and handle any reuse on the restored row.

To find fused rows across the database rather than split one reported row, follow [references/finding-at-scale.md](references/finding-at-scale.md).

```
Task Progress:
- [ ] Step 1: Name the ids on the row
- [ ] Step 2: Read each id's squad by season
- [ ] Step 3: Draw the map
- [ ] Step 4: Check the targets
- [ ] Step 5: Apply
- [ ] Step 6: Verify and record
```

Credentials come from root `.env`, with `.env.local` layered over it. Run every script from the main checkout; logs land in `data/exports/`. Games are immutable: the scripts change which team a game side points at and nothing else.

## Step 1: Name the ids on the row

List every alias on the wrong row and on the sibling rows of the same club, gender and cohort band:

```sql
select a.provider_team_id, p.code, a.team_id_master, a.review_status from team_alias_map a
join providers p on p.id = a.provider_id
where a.team_id_master in (<row ids>);
```

Count each id's games by season from `games`, grouping on the side's team and provider id (`home_provider_id` / `away_provider_id`) with `games.provider_id`. Include rows merged into the wrong row (`team_merge_map`), since games keep the pre-merge team id.

When the row's ids look shifted to another age group, list every id the club uses this season before moving anything, and compare each id's name at the provider with the row its alias points at. For TGS, take event ids from `games.source_url` on the club's rows and flights as `scraper-patterns` describes, then read `hometeamID`/`homeTeam` and `awayteamID`/`awayTeam` from `get_games_for_flight` in `scripts/scrape_tgs_event.py`, filtering on `homeTeamClub`/`awayTeamClub`. It returns an empty list on any failed request, so re-read an empty active flight. A shift rarely stops at the rows reported: two reported Atletico Dallas Youth rows led to ten shifted ids, U10 to U16, and fixing only those two would have left the rows their games moved to still holding other squads' games.

A report that a TGS team is missing games can be the same shift: the games are stored on the row holding the id TGS now uses for that squad. On 2026-12-15 every Scorpions SC (MA) boys id had moved one band younger, and the reported team's two December games sat on the next-older team's row. Run the check above for every id of the club before suspecting the scraper or the importer.

## Step 2: Read each id's squad by season

Run `list_id_games.py` per id with `--before` and `--since` set to the Aug 1 season start (arguments in Step 5). It prints opponent names and the event for each game. Opponent names that state a cohort (`G2011/12`, `ECNL RL 2012`) are the witnesses; opponents' stored `age_group` is circular, since the same imports set it. Opponents' gender is not a witness on its own: some girls squads regularly play boys teams and enter boys brackets, so read an id's gender from the provider's own name and gender for it. Two patterns decide the case:

- **ECNL and RL on one row.** One id's opponents are ECNL teams and the other's are `RL` or `ECNL-RL` teams, in the same cohort. They are two squads, since ECNL and ECNL-RL are different competitions.
- **Reused id.** Read the cohort as a birth-year band (`2011/12`), never as a U-age. A squad that keeps its id moves up one U-age each season; an id handed to a younger squad plays the same or a lower U-age after Aug 1, and its opponents' bands step one band younger. Its games before Aug 1 belong to the old squad and its later games to the new one. A club that shifts every id down a year makes a chain: id X's old squad now plays on id Y, so X's pre-Aug 1 games go to the row Y's squad lives on.

An id whose opponents stay in one band is not reused; leave its games alone. A GotSport id belongs to a squad when its fixtures and scores match that squad's results on the provider's own team page.

When neither pattern decides, search every season, not only the ranking window, and judge each season on its own. In a season, a head-to-head (`list_id_games.py` shows it as the row playing itself) or games on the same day at different events show the two ids were different squads that season; several games on one day at one tournament are normal for one squad. Run any same-day pair through `merging-duplicate-teams` Step 4's four-step test before believing it (a TGS league game and a GotSport league game on one day can be one squad: "Two leagues on one day" in that skill's `references/failure-modes.md`), and compare opponents rather than event names across providers, since TGS labels most events before late August 2026 `Event <number>`. Without such evidence, two ids whose own provider names in the same season differ by a squad word (mascot, colour, letter, numeral or coach surname, as in `merging-duplicate-teams` Step 5) are different squads; names that differ only in format are not evidence.

## Step 3: Draw the map

Write one line per id and period: `<provider>:<id> <before/after Aug 1> -> <squad row>`. The fused row keeps the squad its own `teams.provider_team_id` named when the row was created, not the squad its current name matches: `reconcile_teams_with_gotsport.py` copies the name of the row's highest-numbered approved GotSport alias whenever GotSport's age group and gender agree with the row (unless the row carries an MLS NEXT (Kitman) alias), so the name can belong to a squad that moves. A reused id still leaves its pre-Aug 1 games with the old squad, though the provider now gives the id the younger squad's name. The alias follows the squad that uses the id now, so a reused id's alias goes to the new squad's row and its pre-Aug 1 games to the old squad's row. Existing live rows for the squad (same club, band, gender, ECNL vs RL) are targets; create a row only when none exists, named like its siblings (`<Club> ECNL G2011/12`, `<Club> ECNL RL G2011/12`) with the stored age group for that band.

In a club-wide TGS shift the club's GotSport registrations usually kept their squads, so the target is the row whose own GotSport id still belongs to that band's squad (Step 2's team-page check), often a GotSport-owned row. The TGS id joins it as an alias only (`split_provider_ids.py --to-existing`), and neither row's own `provider_team_id` changes: the GotSport row keeps the id its scrape reads. The club's ECNL RL squads can each sit on two rows, last season's TGS row and a GotSport row created later. After Step 5's moves, settle those pairs with `merging-duplicate-teams` before merging any: one Scorpions pair was two squads, shown by a same-day clash at two events.

Present the map and the game counts to the user before Step 5 when any id is ambiguous or a squad's old games would join a row that already holds a season of its own, since that fuses two squads. Where nobody can say where the old squad went, leave those games in place and say so.

## Step 4: Check the targets

- **Duplicate fixtures.** The same fixture recorded by two providers doubles a result. Compare the dates of the games being moved with the target's existing games; remove an overlapping game from the ids file and list it in the report.
- **`teams.provider_team_id` is unique per provider**, deprecated rows included, and the live squad's row must hold its real id. Scrape jobs read this column, and GotSport's `scrape_team_games` parses it as a number: a suffixed id (`<id>-<season>`) logs `Invalid team_id` and returns no games without a request, and the row's aliases are not tried instead. When the live squad's real id is taken, free it on the row that holds it, often the fused row: repoint that row to an id it keeps if it is still live, or to `<id>-<season>` if it only holds history. Pass `--own-provider-team-id <id>-<season>` only when the new row is the history-only one.
- **Unscored fixtures** on the moving id are excluded (`is_excluded`), as the merging-duplicate-teams skill says, since the score import would otherwise add a second row. `move_game_sides.py` skips them and reports each. First count the copies the exclusion trigger would also hide (`supabase-pitchrank`, "Bulk `is_excluded` updates").
- **A game the user's reference page omits** stays out of the ids file. Check the target row's existing games from the current season against that page too; earlier seasons of a reused id follow Step 3. A game the page lacks is a suspect even when the provider files it under the squad's own id. List each suspect in the report. Once the user confirms one belongs to another squad that no row holds, count the copies the exclusion trigger would also hide (`supabase-pitchrank`, "Bulk `is_excluded` updates"). Hold the exclusion when any of them must stay visible; otherwise exclude the game (`is_excluded`) and log every id it hid.

## Step 5: Apply

Dry-run each command, read it, then add `--execute`. Order: rows and aliases first, games after, so an import in between reads an alias that already points at the new row. Take a created row's id from the `--execute` output; a dry run prints none.

```bash
# new row + alias repoint (the first --alias also supplies the row's provider_team_id)
python .claude/skills/splitting-fused-provider-ids/scripts/split_provider_ids.py \
  --name "<Club> ECNL G2011/12" --club "<Club Name>" --age-group u15 --gender Female --state-code CA \
  --league ECNL --alias tgs:<id>:<current team uuid> [--alias gotsport:<id>:<current team uuid>] [--own-provider-team-id <unique>]

# alias repoint to a row that already exists
python .claude/skills/splitting-fused-provider-ids/scripts/split_provider_ids.py \
  --to-existing <team uuid> --alias tgs:<id>:<current team uuid>

# games held by one id on one team, within a window; build every ids file before the first move
python .claude/skills/splitting-fused-provider-ids/scripts/list_id_games.py \
  --team <team uuid> --provider tgs --provider-team-id <id> [--since YYYY-08-01 | --before YYYY-08-01] --out data/exports/ids_<name>.txt

# move them
python .claude/skills/splitting-fused-provider-ids/scripts/move_game_sides.py \
  --from <team uuid> --to <team uuid> --games-file data/exports/ids_<name>.txt --provider-team-id <id>
```

`split_provider_ids.py` takes `--alias provider_code:provider_team_id:current_master_uuid` and skips an alias that no longer points at the stated team or has no alias row. `move_game_sides.py` moves the side that holds `--from`, which also covers games filed under a merged-away team that `scripts/reassign_games_between_teams.py` refuses. It writes its log before the first write, skips a game that would play itself, an unscored game and a side with another provider id, and stops on an error. Use `reassign_games_between_teams.py` only when every game in the window belongs to the squad being moved; otherwise pass `--exclude`.

When a row's current name belongs to a squad that moved, rename it last, after its aliases and games, with `.claude/skills/reconcile-gotsport/scripts/apply_team_fields.py --plan` (dry run, then `--execute`; `--revert` undoes it), to the current provider name of the id the kept squad plays on now. Hold the rename when no such id carries the kept squad's name, and send any age-group change it implies to `correcting-team-age-groups`.

A move is a clear then a fill, so a stopped run can leave a game with an empty side that a re-run cannot see. Finish it with `move_game_sides.py --resume <log> --execute`, which addresses each logged game by id.

Undo: `split_provider_ids.py --revert <log> --execute` repoints aliases back; `move_game_sides.py --revert <log> --execute` moves games back. A created row stays and keeps being scraped while live, so deprecate it or leave games on it.

## Step 6: Verify and record

Query the database, not the script output:

- each target row's game count before and after Aug 1, and its aliases, each pointing at the intended row and approved
- for every game id in the move logs, the moved side equals `to` and the other side is not `to`; a team query cannot see an empty side, and database-wide empty-side counts include rows broken before this work
- no team plays itself on the rows touched
- each touched row's name names the squad it holds

Report the new rows with their ids, the log paths, what was left in place and why, and the follow-ups for other skills: club and state on new rows (`normalizing-club-names`, `assigning-team-states`), age labels on rows that hold both cohorts' games (`correcting-team-age-groups`), and rows that fell below 12 games, which lose their published rank. The weekly ranking run regroups the boards.
