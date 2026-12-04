# Evidence rules

The rules `scripts/decide_team_merges.py` applies, why each exists, and what happens when
they are loosened.

## Contents

- The precondition
- The decisive refusals
- Reading an age label
- What a merge requires
- The measured trade-off
- What none of this establishes

## The precondition

Before any evidence is weighed, the two rows must agree on club, state and stored gender, and
neither name may contradict its own stored gender.

The duplicate scan already compares only within one club, state and gender, so these normally
hold. Re-check them anyway: a candidate list can arrive from anywhere, and the stored gender
is not self-validating. A batch import filed every California row named `GU8`/`GU08` created
on one day as Male, including one at a girls-only club. A merge across that error deprecates a
live boys squad into a girls team.

**Two of the three preconditions are artifacts, and the code compares them as raw strings.**

`state_code` is not a property of the club. A row auto-created from a tournament inherits the
**event's** state, so a Pennsylvania club that played a showcase in New York is stamped `NY`.
FC Delco alone holds live rows stamped PA, NY, MD, NJ and OH for one club. On the 2026-08-27
placeholder batch, 41% of pairs differed this way. The precondition refuses on that difference
before reading a single game, and the refusal reason reads `states differ` — indistinguishable
in the output from two genuinely different clubs. **State is never evidence of distinctness.
Treat a `states differ` refusal as unexamined, not as answered.**

`club_name` is compared with `(a.get('club_name') or '').strip().lower()`, so NULL coerces to
`''`. That cuts both ways, and the direction matters:

- **NULL against a named club** mismatches and refuses, on a comparison that never happened.
  17,600 live rows have no club name, and each is refused against every named row.
- **NULL against NULL** compares *equal* and passes. Two club-less rows clear the precondition
  with nothing having been checked, so the club agreement in the verdict is vacuous.

`Chula Vista FC` versus `Chula Vista Soccer Club` is refused as a plain mismatch, even though
`src/utils/club_normalizer.py` exists to canonicalise exactly that and is not imported here.

Gender is the one precondition compared **case-sensitively** — `Male` against `male` refuses.
Harmless for scan-generated candidates, since both sides come from one column, but a live
hazard for any `--candidates` file that normalised gender differently.

Where a name spells out "Boys" or "Girls" in words and the column disagrees, the name wins and
the pair is refused — fix the column first with
`scripts/fix_gender_from_registered_name.py`. A bare `B`/`G` letter is not enough to
contradict a column: it can be a colour, a squad code, or a coach initial.

## The decisive refusals

**They played each other.** Two rows that met on the pitch are two teams. No further argument
applies.

**They both played on the same calendar day.** A squad cannot be in two places. Verify the
opponents are genuinely different clubs before trusting a single instance — a duplicated
fixture against a duplicated opponent can imitate this. Of 23 same-day conflicts in one
batch, 21 involved different opponent clubs, and the two that did not each had many other
conflicting dates.

In one full batch the set of pairs sharing a game date was exactly the set provable as
different teams — no exception in either direction. Outside that batch, a cross-provider pair can
share a date and still be one squad, where it plays both a TGS and a GotSport league ("Two leagues
on one day" in [failure-modes.md](failure-modes.md)).

**The code performs none of that verification.** The rule is `elif dates_a & dates_b:` — one
shared date, no opponent check, no score check. The paragraph above describes the judgement a
person should make; the script does not make it. Two consequences:

- It fires on the **double import**, whose signature is identical dates. That is the dominant
  duplicate shape in this database and the reason all 639 merges of 2026-08-27 had to bypass
  this script. One pair examined in full shared 15 dates, every one of them the same fixture
  against the same opponent with the same score.
- It reads unplayed fixtures. Games are selected with no score predicate, so two rows each
  carrying a scheduled NULL-score fixture on one date refuse as "both played a game on the
  same day" when no game was played.

So: **identical opponent and identical score on a shared date is evidence of duplication, not
of distinctness.** Recompute this by hand for every `both played a game on the same day`
verdict before accepting it.

Differing opponents do **not** finish the argument, because the opposing rows may themselves be
a duplicate pair — the caveat three paragraphs up, stated as a procedure. Resolve each differing
opponent to a name and ask whether the two names are one club's row imported twice
(`W&H America U14 Adrenalina DPL` against `W&H America 15U Adrenalina DPL`). Only opponents that
survive that check make the shared date a real refusal.

**Their birth years disagree.** After resolving labels, as below.

A pair is also refused outright when either row is missing or already deprecated, and routed
to review when either row carries three or more registrations from one provider — a row
already fusing several squads at the alias layer, which a further merge compounds.

## Reading an age label

`U11` names no cohort by itself: the label moves every Aug 1 while a birth year does not. So
`U11` and `2016` can be the same squad or two different ones, and which one depends on the
season the label was written in.

A U-age covers **two** birth years. `normalize_team_names._resolve_band` defines
`U_N = {SEASON+1-N, SEASON-N}`, and CLAUDE.md's label key gives the same pair: `U11` is
2016/2015, the cohort also written `15/16`, `2015/16` and `2015/2016`. `U19` additionally
covers 2009 under the U18 fold.

A bare birth year (`2014`, `14B`) fits two cohorts: it is the younger year of one two-year band and
the older year of the next. A two-year band or a current U-age states one. A name's stated age decides
that row's cohort even against its own stored cohort, which is then the value in error. So two names
are different cohorts only when no reading of them gives one cohort; when a bare year fits the other
name under one reading, settle it from this season's opponents: two rows whose opponents this season
sit in different cohorts are two squads, and a pair whose opponents do not settle it is held.

`cohort_of` resolves a label to `(SEASON+1) − N` alone, the band's younger year, for each
season that side's games fall in. Compare the resulting birth-year sets with that in mind: a
label against a written band overlaps where it should equal, and the pair reaches review rather
than a merge. Where both names were written in the season their games fall in, the comparison
still separates `CFA OC SC U12 Miguel` / `CFA OC SC 2015 Miguel` — two live squads — from
`SW U12 - SOCAL` / `SW 2015 - SOCAL`, one squad re-registered. The paragraphs below are where
that condition fails.

Read labels with `team_name_utils._UAGE_TOKEN`. It matches the gender-affixed forms
(`GU11`, `U11G`, `BU12`, `U12B`) that make up most real labels, the spelled-out and spaced
ones (`Under 11`, `U 11`), and a U-led band whole rather than its first half (`U13/14`,
`U17/18/19B`). A hand-rolled pattern that misses them reads no cohort at all and silently
disables the check — that mistake hid 99 mergeable pairs and 14 genuine cohort conflicts in
one run. The band case matters twice over: half a band left in the string is read as a birth
year by a later pass, which is how `GSA U13/14B Grey` used to state 2014.

**The reverse-token spelling is the exception, and it is a live one.** `13/14U` matches from
`14U` alone, so `label_numbers` reads 14 where `U13/14` reads 13 — one band, two cohorts,
depending on which way the club wrote it. 38 live rows use it, and GotSport emits it
(`src/scrapers/gotsport_tier_parser.py` calls it "Form 5. Reverse-token"). Resolve such a pair
by hand rather than trusting a `birth years disagree` refusal.

**The label is dated from the games; the name is not.** A row's name takes most of the
provider's renames (the GotSport reconcile withholds one where GotSport files the team in another
age group, where our name's birth year fits our group and GotSport's name would trade it for
another age or no number, where GotSport's name marks a retired or archived registration, and
where the row carries an MLS NEXT (Kitman) alias), so
through the autumn a live row can carry this season's label over a schedule that is still last
season's, and `cohort_of` dates the label from those games.
`Warriors BU11 Attack`, renamed by GotSport on 2026-09-12 with no game since April, resolved to
`{2014, 2015}` — its label read against each of the 2024 and 2025 seasons — against
`Warriors B15/16 Attack`'s stated `{2015, 2016}`. That pair was refused for sharing a game date,
so the years never decided it, but the same reading decides pairs that share none. The
`correcting-team-age-groups` skill states it from its side: a U-label in our own name is only as
current as the season that wrote it.

**The one-side-only band rule reads a band in any spelling, and only a band.** `states_a_band`
counts a registered name as a band when one run of it holds two U-ages (`U13/14`, `U9/10`,
`13/14U`) or two birth years (`B08–09`, `09/2008`, `2015 / 2016`, `B2007/09`). A season
(`25/26`), a club number (`CF10 - 2013`) and two years written apart (`(est. 2009) B2008`) are no
band. So `2015/2016` against `15/16`, one cohort in two spellings, goes on to the merge
branches, while a band against a single year or a single U-age (`GU8/9 Blue` against `GU9 Blue`)
reaches `a two-year band on one side only`. A registered name over 200 characters is read only in
part, so a pair holding one reaches `a registered name is too long for the band check to read`
instead. A disjoint pair is still refused first: the birth-year REFUSE branch runs ahead of
both in `decide`.

**Reading every label with the current season's key was measured, and is not the fix.** Judged
old against new over 8,144 pairs — same club, gender, state and stored age group, squad words
matching once club, age, band and gender words are stripped, at least one side carrying a
U-label or a four-digit band (2026-09-19): 1,039 merges lost and 319 gained, and a gain here is
a merge the current rules refuse. Among the gains are one club's reuse of a U-age name across
seasons for different children: `Citrus FC Storm U11` of 2024-25 against the 2025-26 row of the
same name, `Strikers U10 Boys 25/26` against `26/27`. That switch changes two things at once —
which season dates the label, and whether it resolves to one year or two — so neither figure is
attributable to either change alone. Separate them before reading the counts as a verdict.

So date a label by the season its **name** was written. Two writers set it, and they differ: a
provider rename carries the club's current label, which may sit over an older schedule, while
`normalize_team_names.py` rewrites every band but an aged-out one (2006/07 in 2026-27, left as
written) into a U-label derived from the row's own band, which is current at the time it is
written and covers a large population (21,420 live rows carry a
U-label and no four-digit year). `team_name_original` holds the pre-rewrite name where the row
has one. Where the season cannot be established, resolve the pair by hand: `decide` has no
review path for it — it refuses on the disagreement — and its module docstring still describes
the old reading.

## What a merge requires

Absence of contradiction is not evidence of duplication. A merge needs a positive reason:

- both names resolve to the **same** birth-year set, **and**
- the two schedules never share a season — a club re-registering one squad — **or** they
  share at least two opponents, meaning one schedule split across two records

One shared opponent is too easily coincidence. Requiring two was the difference between
destroying a real team and not, in testing.

A band against a single year (`2015` vs `15/16`) always goes to review. Clubs use both
conventions for both situations, and the codebase's own subset rule was chosen for recall
rather than precision.

An empty row merges only when it also comes from a different provider — a cross-provider
duplicate. "No games" alone is weak: most empty rows are stale registrations rather than fresh
ones, and many have never been scraped, so nothing has confirmed they are empty.

## The measured trade-off

Scored against pairs judged independently from game data:

| Rule set | Real teams destroyed | True duplicates merged |
|---|---:|---:|
| merge on ≤1 game, or equal cohort | 3 | 84% |
| require positive evidence + exact cohort | 0 | 34% |
| **+ cross-provider empty shells (shipped)** | **0** | **36%** |
| + merge on a single shared opponent | 1 | 37% |
| + merge unknown cohorts with disjoint seasons | 2 | 42% |
| + merge any empty shell | 2 | 46% |

Safety and yield trade directly, and the safe edge is around a third. Past that the names
genuinely do not contain the answer, so more yield can only come from behavioural evidence or
a person — not from tuning.

Treat any change that raises the merge rate as a regression until it is re-scored against
adjudicated pairs.

**"True duplicates merged" is measured inside the candidate set the scan already produced.**
It is a precision-side number and it is **not** end-to-end recall. Everything the scan cannot
propose — a different `state_code` bucket, a club spelled two ways, a placeholder name, a name
containing a space before `EA` — is outside the denominator entirely. Reporting 36% as "the
share of real duplicates we find" is wrong, and it is the specific mistake this table invites.

The last row of the table is also the one that matters for the ceiling: *more yield can only
come from behavioural evidence or a person*. That sentence licenses a second signal. It does
not license a looser threshold. Adding an independent axis of evidence and loosening a rule on
the existing axis are opposite moves, and only the second one is what this table forbids.

## What none of this establishes

A shared game date is strong evidence of distinctness. Its absence is **not** evidence of
duplication — two squads in different divisions may simply never clash. The rules remove
demonstrable errors; they do not certify the remainder. That is why anything not refused and
not positively supported goes to review rather than through.
