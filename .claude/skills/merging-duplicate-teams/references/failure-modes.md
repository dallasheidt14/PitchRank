# Failure modes

Shapes in which name similarity has already declared two different squads a duplicate. Use
these to recognise a known shape quickly and to spend review effort hunting for new ones.

## Contents

- Why the list keeps growing
- Shapes found in the names
- The birth-year guard is silent more often than it fires
- Silent exclusions — pairs the scan drops without saying so
- Shapes no name rule can reach
- Shapes found only across a batch
- Regional shapes
- What review should hunt for

## Why the list keeps growing

Assume this list is incomplete and that a fresh sweep will find another shape. The underlying
cause is not a parsing bug: clubs legitimately field several squads that differ only in ways
the names do not reliably encode, so no amount of name-rule work terminates.

## Shapes found in the names

**Placeholder names.** `unknown_781631` against `unknown_781653` scores 0.929 on the shared
prefix and the closeness of two provider ids, and two "Unknown team" rows score 1.0. Guarded.

**Two different birth years.** `EPIC SC 2008 Dash` against `EPIC SC 2009 Dash` scores 0.941
plus a club-match bonus. U19 holds two birth years at once, which is why that cohort produced
the most. Guarded — **but only when both stored names carry a four-digit year.** Read the next
section before relying on that word.

**Age label against birth year.** `STA MOSC U19 DPL` against `STA MOSC 2009 DPL`. `birth_years`
reads nothing from a U-label, and an empty set never disagrees with anything, so the conflict
check cannot fire. Meanwhile the distinction check canonicalises both to the same cohort — 
correctly — and sees no difference. Both guards are individually right and jointly blind.
Resolved by dating the label through the season played.

**Two-digit years.** `Select-09` against `Select-07/08`. Same hole from the other side:
nothing is read from the two-digit form, so no conflict is detected.

**Band against single year.** `MVP 2015 Grey` against `MVP B15/16 Grey`. The subset rule lets
these through by design, having been chosen for recall.

**Numeric squad suffix.** `NYSA B1607`, `B1609`, `B1611`, `B1710` at one club — four squads
distinguished only by a trailing number, three pairs of which have played each other. `1607`
is not in the birth-year range, so nothing is read from either side.

**Gender letter.** `2017G` against `2017`, `U10 Premier` against `BU10 Premier`. Both pairs
have played each other.

**The flagship pattern is not safe either.** A bare name against a club-prefixed name —
`Academy ECNL 2013` into `Charlotte Soccer Academy - Charlotte SA ECNL 2013` — is the case the
duplicate scan exists to catch, and that club fields two ECNL 2013 squads that share ten game
dates.

## The birth-year guard is silent more often than it fires

`birth_years_conflict` is the **first** rule that stops a 2008 team absorbing a 2009 team, not
the only one — `cohort_of` in `decide_team_merges.py` is a second, independent layer that dates
U-labels from the seasons actually played and can refuse where the guard was silent. Neither is
a backstop for the other, and one branch bypasses both (see below). That dating is itself a
defect once a row has been renamed, and it resolves a label to one birth year where the cohort
holds two; evidence-rules.md carries both.

The guard returns `False` — no conflict — whenever **either** side states no years. Measure the
blind rate on the cohort you are working rather than assuming; on live `u19`:

```
u19 live rows: 27,225
birth_years() returns empty: 6,526  (24.0%)
```

Measure it with `scripts/check_merge_skill_assumptions.py`, and **order the query**. PostgREST
leaves row order unspecified without an `.order()` clause, so paging a cohort silently drops
rows: on 2026-08-27 the same u19 count came back as 22,508 rows and 4,855 blind unordered,
against 26,756 and 5,848 ordered. A 16% undercount, reproducible, in the direction that makes
the problem look smaller than it is.

Two causes leave a side stating no years, neither visible in the output. A third — a dead
branch in the extractor — is closed, and is kept below because the shape recurs.

**1. A U-label carries no year, and the weekly normalizer creates U-labels.**
`scripts/normalize_team_names.py --all-teams` is Step 1 of the same Monday job, and it is the
only hygiene step with no freeze flag. It rewrites every birth-year band but an aged-out one into
a single U-age:

```
'EPIC SC B09/08 Dash' -> 'EPIC SC U19 Dash'
'EPIC SC B08/07 Dash' -> 'EPIC SC U19 Dash'      <- two cohorts, identical output
'EPIC SC B07/06 Dash' -> 'EPIC SC B07/06 Dash'   <- aged out in 2026-27, left as written
```

And the guard then reads nothing from either:

```
birth_years('Club U19 Red')                          -> set()
birth_years_conflict('Club U19 Red', 'Club 2008 Red') -> False
birth_years_conflict('Club U19 Red', 'Club 2009 Red') -> False
```

21,420 live rows carry a U-label and no four-digit year in `team_name`. The normalizer disarms
the merge scan's own safety check, every week, on the row it just rewrote — and `u19` is the one
cohort where that check has to earn its keep, because it is the only one holding two birth years.

**The documented fallback does not rescue `u19`.** Reading `team_name_original` is partial
corpus-wide (97,862 live rows have it NULL) but in `u19` it is effectively useless: of the 5,476
blind rows counted on 2026-08-27, one had a year recoverable that way. Do not plan around the fallback in that cohort.

**2. Gender is erased too.** `'Rush 14B Black'` and `'Rush 14G Black'` both normalize to
`'Rush 2014 Black'`. 21,214 live rows are byte-identical in (club, name, age group) to an
opposite-gender team. The stored `gender` column is the only thing separating them.

**3. A mangled escape reads as live code (closed 2026-09-08, IMP-136).** `_GENDER_WORD` was
written with literal backspace bytes where `\b` was intended, so the branch could never match
anything — and nothing said so: it compiled, imported, and returned an empty set. That is the
shape to watch for, not this instance of it. `tests/unit/test_birth_years_guard.py` now scans
the module's bytes for a control character, which is the only check that sees a mangled escape
inside a string, a list, an inline literal or a comment.

The extractor reads the gender-word form:

```
birth_years('Club 12 Boys')   -> {2012}
birth_years('Club Boys 12')   -> {2012}
birth_years('Cowboys 12 Red') -> set()     # the boundaries are real boundaries
```

427 live rows state a birth year that comes from this branch alone, and `_UAGE_TOKEN` consumes
a whole band label rather than its first half — `'U13/14 Girls'` leaving `/14` behind is read as
2014 by a later pass, which is what `'GSA U13/14B Grey'` used to state through `_AFFIX_2`.

**A birth year read off a name is still only as good as the name.** Of those 427, 349 land on the cohort the row is filed under and 56 on the neighbouring
one, which is what a band label looks like from one end. The remaining 22 are names where the
two digits were a squad or rec number (`'Polonia 19 Boys Red Eagles'`, filed `u11`). The guard
refuses a merge on them; it does not approve one.

The documented workaround — read `team_name_original` — is partial: **97,862 live rows have
that column NULL**, because it is stashed only on the first rewrite and rows normalized before
that behaviour shipped never got one. `birth_years`' own docstring says it reads the raw name
and that `normalize_team_name` is the wrong substrate; the shipped scanner passes it
`teams.team_name` anyway.

## Silent exclusions — pairs the scan drops without saying so

These remove pairs from consideration entirely. They produce no verdict, no log line, and no
entry in `decisions.json`, so nothing downstream can tell they existed.

**A division token — `AD`, `HD`, `EA` or `MLS NEXT`.** `has_protected_division` withholds these
from the scan, 4,890 live rows. That is intended: the tiers must not be merged across.

Until IMP-135 it tested bare substrings, so any name whose second-or-later word merely began
with those letters read as a division and was excluded with no log line:

```
'FC EAST 2012'                         -> was protected, now eligible
'SC EAGLES 2013'                       -> was protected, now eligible
'FSA Timberwolves 2016GR (L Adams NR)' -> was protected, now eligible
'EAST MEADOW 2012'                     -> was not protected   # first word, no leading space
```

That withheld 2,418 unrelated rows and made the exclusion position-dependent, which is why a
leading EAST behaved differently from a trailing one. The check now matches whole tokens, so
those names reach the scan; 116 rows became protected in the same change, either leading with a
real token or punctuating it against the tier it qualifies (`2012 EA/NPL`, `[MLS Next HD]`).
The token boundary is any non-alphanumeric for that reason, not whitespace alone, and `EA`
carries its numeric suffix into the token because `EA2` is a separate league from `EA`.

**Placeholder names.** "Unknown team" or `unknown_<digits>` on either side returns `None` before
scoring. Correct as a name rule — the names carry no information — but it means the whole placeholder class can
only be reached through Doorway B.

**Rows the fetch never returned — closed.** `fetch_teams` paged 1,000 rows at a time with no
`.order()` clause, and PostgREST does not guarantee a stable order across pages without one, so
every cohort scan dropped a share of its own input — 16% when reproduced on `u19`. Those rows
were never fetched, so they appeared in no count, no verdict and no report.
`.order("team_id_master")` closed it (IMP-134), guarded by
`tests/unit/test_find_fuzzy_duplicate_teams.py`, whose Supabase double refuses `range()` before
`order()`.

Figures this pipeline produced before that are floors. The scan now reaches rows it never saw,
so a pre-fix estimate of what auto-merge would touch is a floor too — the pool is larger than
the one the 2026-08-19 run drew 1,772 wrong merges from.

## Shapes no name rule can reach

**Byte-identical names.** Two rows both called `ECNL RL G08/07` in the same club, cohort and
state, each with roughly fifty games and six conflicting fixture dates. The names carry no
distinguishing information, so only behaviour separates them. TGS also lists some clubs' two
squads under one name, each with a full schedule, so an identical provider name on both rows of a
merge is no evidence of one squad.

**Truncated names.** An importer cutting names near fifty characters makes different teams
collide on an identical prefix, and the same truncated string can appear on several unrelated
rows in a large club.

**Laundered names.** Name normalization rewrites a two-year band to a single year and strips
gender letters, erasing the exact token that distinguished two squads — and it runs *before*
the duplicate scan in the same weekly job. Any band or gender check must therefore read
`team_name_original`, not `team_name`.

## Shapes found only across a batch

**A row that is already a fusion.** `SC Blues 2012 DPL` carries 176 games — the club's DPL, ECNL
and ECNL-RL squads sharing one row, fused at the **alias** layer with no merge in its history.
Concurrent registrations in different competitions are the signature, except a cross-provider pair
in a region where one squad plays two leagues at once ("Two leagues on one day" under Regional
shapes); sequential ones are ordinary season re-registration. Merging into such a row compounds an
existing error.

**A recreational squad name reused each season.** A recreational club can give a name with no
age in it (a mascot such as `Venom` or `Mayhem`) to a new group of children every season, so a
shared name is no evidence that two rows a season apart are one squad; two such merges were
undone in October 2026. Compare the stored cohorts of each row's opponents, as for "A provider
record reused for a younger squad" under Regional shapes: where the earlier row's opponents sit
a cohort above the later row's, they are two squads. Where they agree, nothing separates a new
group from a re-registered one, so hold the pair.

**Inherited history read as empty.** A row that is itself the canonical target of earlier
merges holds games filed under absorbed ids. Counting raw ids makes it look empty and removes
the evidence that would have refused the merge.

**A cluster that is one import event.** A large single-state or single-club cluster is usually
a season registration wave, which is legitimate and raises confidence. Establish which it is
from provider ids and creation dates rather than assuming either way.

## Regional shapes

Found running whole states on 2026-09-24. Each one made two squads look like one, or one squad
look like two, and none shows in a single pair's names.

- **A provider record reused for a younger squad.** HTX (Texas) hands each GotSport team record
  to the next cohort down at the season change, so one row carries last season's squad and a
  younger squad's new schedule. Read the opponents' ages across the season boundary before
  treating the row as either squad.
- **A provider record reused across genders (Texas, found 2026-11-08).** A GotSport record can keep
  a girls team's games under a boys team's current name, so two rows can share a name and cohort
  and still be two teams; if the boys row is also stored as girls, they share a stored gender too.
  `team_name_original` can be NULL, as on both rows here, and `display_gender` from `team_details`
  describes the current squad only. Read the opponents' names in each row's games: one row played
  only girls teams, the other boys teams. Where that leaves a doubt, read the names on the record's
  own match list (`/api/v1/teams/<id>/matches?past=true`). `Galaxy Elect FC '17 Girls` was merged
  into a 16/17B boys row this way; the merge has since been undone.
- **Two leagues on one day (North Texas, found 2026-12-01).** Pre-ECNL squads there play a TGS
  league game and a GotSport league game on the same day. A cross-provider pair with different
  opponents on one date can therefore be one squad. Treat it as weak evidence of two squads there,
  and decide from the opponents' names and the rest of the schedule.
- **A league importer splitting a squad at the new season (Washington, found 2026-12-11).** The
  Affinity WA importer created new rows for a club's 2026-27 RCL squads, although the club's existing
  GotSport rows already held those squads' Affinity WA aliases from 2025-26. The league wrote the
  club's full name (`<Club Name> <G/B>U <age> <squad>`) where the GotSport rows used its initials
  (`<Initials> <G/B>U<age> <squad>`); whether that is what refused the match is open (IMP-448). Each
  GotSport row's games stop in July and the new row holds the fall league. Check a WA team whose games
  stop before Aug 1 for a same-squad `affinity_wa` row of its club.
- **Colours reshuffled between seasons.** SA United (Texas) moved its 2014 boys squads to new
  colours, so last season's Black is this season's Gold. Pair by the original name and the
  schedule, not by the colour word.
- **Original names crossed between squads.** Several Sting and Challenge rows (Texas) carry a
  current name for one squad and an original name for a sibling squad. Where the two disagree,
  the cluster goes to the owner.
- **A league filed as a club.** `club_name = "El Paso Premier League"` covers many clubs; the
  real club is in the team name, and two rows naming different clubs are different teams.
- **A U-label that is current and one that is stale, in one state.** North Carolina Classic
  League and PlayMetrics names such as `14 (U12)` name a two-year band by its older year, so the
  U-label is this season's. SincSports labels such as `12 (14U)` on a birth year, and Charlotte
  Soccer Academy names, carry last season's.
- **Birth-year codes in SincSports ids are a hint.** `NCM13…` or `TXF12…` usually encodes the
  birth year, but 165 of 833 North Carolina ids checked did not match it.

## What review should hunt for

The shapes above are handled or recognisable. Spend review effort on what a per-pair name
check structurally cannot see:

- two rows in different flights of the same league, with disjoint opponent sets
- a squad qualifier that is load-bearing at that specific club — a coach surname, a branch, a
  colour, a tier number — where the other row carries none
- a surviving row that has never played and has never been scraped, so nothing has confirmed
  what it is
- a stored cohort or gender that the games contradict
