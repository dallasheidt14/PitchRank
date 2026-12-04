#!/usr/bin/env python3
"""Assert the claims that .claude/skills/merging-duplicate-teams makes about this repo.

That skill governs a data-destroying write, and most of what it says is a claim about code
behaviour or row counts rather than a judgement. Prose claims cannot fail, so they rot
silently: the skill spent months telling operators the birth-year guard protected them while
the Monday normalizer was disarming it, and three fresh errors were introduced into it in the
hour it took to write the corrections.

This script makes those claims executable. Run it before trusting the skill.

ASSERTIONS fail the run. Each one is a behaviour the skill's guidance depends on, phrased so
that a fix to the underlying bug fails the check and sends you to the skill to update it.
A failure here does not mean the codebase is broken -- it means the skill is now wrong, or, for the
pinned revert_team_merge digest, must be re-read against the changed function.

MEASUREMENTS never fail. They print current counts and warn when one has drifted far from the
figure the skill quotes, which is the signal to re-measure the prose.

Usage:
    python scripts/check_merge_skill_assumptions.py               # everything
    python scripts/check_merge_skill_assumptions.py --code-only   # no database
    python scripts/check_merge_skill_assumptions.py --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / ".env.local", override=True)

from supabase import create_client  # noqa: E402

SKILL_DIR = ROOT / ".claude" / "skills" / "merging-duplicate-teams"
WORKFLOW = ROOT / ".github" / "workflows" / "data-hygiene-weekly.yml"
ENQUEUE_MIGRATION = "20260822000000_resolve_merges_in_scrape_enqueue_rpcs.sql"
MIGRATIONS = ROOT / "supabase" / "migrations"
# Digest of revert_team_merge's body with comments and `public.` removed and whitespace collapsed: the
# function pipeline-gotchas "Reverting" is written against. Any other edit to the body fails the
# check; re-read that section, then re-pin with the digest the failure prints.
REVERT_BODY_SHA256 = "3a9cf98f816c2a07f584400ba0607807f4582093c1994cfd5eb19fb2b50dc4a2"

DRIFT_TOLERANCE = 0.20

# Figures quoted in the skill, with the date they were measured. Update both together.
RECORDED = {
    "live_teams": 207989,
    "null_club": 14940,
    "null_team_name_original": 97861,
    "u_label_no_year": 22728,
    "u19_guard_blind": 6914,
    "protected_division_rows": 5054,
    # Renamed from gender_word_year_rows, which counted rows merely matching an
    # NN Boys/Girls shape. A run predating IMP-136 reports 2,953 against this
    # key: a change of metric, not movement in the data.
    "gender_word_only_year_rows": 758,
    # Positive set Doorway C calibrates against: hand-made merges only.
    "human_vetted_merges": 2938,
}
RECORDED_ON = "2026-09-12"


@dataclass
class Result:
    assertions: list[dict] = field(default_factory=list)
    measurements: list[dict] = field(default_factory=list)
    manual: list[dict] = field(default_factory=list)

    def check(self, name, ok, detail):
        self.assertions.append({"name": name, "ok": bool(ok), "detail": detail})

    def needs_human(self, name, detail):
        """A claim this script could not establish either way. Never counts as holding."""
        self.manual.append({"name": name, "detail": detail})

    def measure(self, name, value):
        recorded = RECORDED.get(name)
        drift = None
        if recorded:
            drift = (value - recorded) / recorded
        self.measurements.append({"name": name, "value": value, "recorded": recorded, "drift": drift})

    @property
    def failures(self):
        return [a for a in self.assertions if not a["ok"]]

    @property
    def drifted(self):
        return [m for m in self.measurements if m["drift"] is not None and abs(m["drift"]) > DRIFT_TOLERANCE]


def get_client():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY")
    if not url or not key:
        raise SystemExit(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set. Note that "
            "decide_team_merges.py reads .env.local, which "
            "does not exist here -- the keys live in root .env."
        )
    return create_client(url, key)


def count(sb, table, apply_filters=None) -> int:
    q = sb.table(table).select("team_id_master", count="exact", head=True)
    if apply_filters:
        q = apply_filters(q)
    return q.execute().count or 0


def check_birth_year_guard(r: Result) -> None:
    """The guard the skill leans on, and the two ways it still goes silent."""
    from src.utils.team_name_utils import birth_years, birth_years_conflict

    r.check(
        "birth_years reads an explicit four-digit year",
        birth_years("Club 2008 Red") == {2008},
        f"birth_years('Club 2008 Red') -> {sorted(birth_years('Club 2008 Red'))}",
    )
    r.check(
        "birth_years is blind to a U-label (skill: the normalizer creates these weekly)",
        birth_years("Club U19 Red") == set(),
        f"birth_years('Club U19 Red') -> {sorted(birth_years('Club U19 Red'))}",
    )
    r.check(
        "birth_years_conflict stays silent on U-label vs either u19 birth year",
        not birth_years_conflict("Club U19 Red", "Club 2008 Red")
        and not birth_years_conflict("Club U19 Red", "Club 2009 Red"),
        "conflict('Club U19 Red', 'Club 2008 Red') and ..2009 both False",
    )
    r.check(
        "birth_years reads the 'NN Boys' form (IMP-136: _GENDER_WORD was a dead branch)",
        birth_years("Club 12 Boys") == {2012} and birth_years("Club Boys 12") == {2012},
        f"birth_years('Club 12 Boys') -> {sorted(birth_years('Club 12 Boys'))}, "
        f"('Club Boys 12') -> {sorted(birth_years('Club Boys 12'))}",
    )
    bands = ("PDA-SCP U13/14 Girls", "Century United Under 10 Boys Gold", "Green Army U17/18/19B")
    r.check(
        "a U-age band contributes no year, in every spelling (the fix's other half)",
        not any(birth_years(name) for name in bands),
        ", ".join(f"{name!r} -> {sorted(birth_years(name))}" for name in bands),
    )
    r.check(
        "birth_years_conflict fires when both sides state a year",
        birth_years_conflict("EPIC SC 2008 Dash", "EPIC SC 2009 Dash"),
        "conflict('EPIC SC 2008 Dash', 'EPIC SC 2009 Dash') is True",
    )


def check_protected_division(r: Result) -> None:
    """AD/HD/EA are matched as tokens, so East/Eagles names reach the scan (IMP-135)."""
    from scripts.find_queue_matches import has_protected_division

    r.check(
        "EAST/EAGLES names are no longer withheld as a protected division",
        not has_protected_division("FC EAST 2012") and not has_protected_division("SC EAGLES 2013"),
        "has_protected_division('FC EAST 2012') and ('SC EAGLES 2013') both False",
    )
    r.check(
        "the exclusion is no longer position-dependent",
        not has_protected_division("EAST MEADOW 2012"),
        "has_protected_division('EAST MEADOW 2012') is False",
    )
    r.check(
        "a real EA division marker keeps its protection",
        has_protected_division("Club EA 2013") and has_protected_division("Dallas Hornets North U15 AD"),
        "has_protected_division('Club EA 2013') and ('... U15 AD') both True",
    )


def check_normalizer_launders_names(r: Result) -> None:
    """Step 1 of the same weekly job erases the evidence the scan depends on."""
    from scripts.normalize_team_names import normalize_team_name
    from src.utils.team_utils import CURRENT_YEAR

    # The two bands u19 holds this season (B09/08 and B08/07 in 2026-27): the one above
    # them has aged out and keeps its text, so the pair moves with the season.
    def band(younger_year: int) -> str:
        return f"B{younger_year % 100:02d}/{(younger_year - 1) % 100:02d}"

    older = normalize_team_name(f"EPIC SC {band(CURRENT_YEAR - 17)} Dash", "EPIC SC", "u19")
    younger = normalize_team_name(f"EPIC SC {band(CURRENT_YEAR - 18)} Dash", "EPIC SC", "u19")
    r.check(
        "two different u19 bands normalize to one identical token",
        older == younger,
        f"{older!r} == {younger!r}",
    )

    boys = normalize_team_name("Rush 14B Black", "Rush", "u13")
    girls = normalize_team_name("Rush 14G Black", "Rush", "u13")
    r.check(
        "the gender letter is erased, so two cohorts collide on one name",
        boys == girls,
        f"{boys!r} == {girls!r}",
    )


def check_precondition_compares_raw_strings(r: Result) -> None:
    """basics_disagree treats a NULL club as a value, in both directions."""
    from scripts.decide_team_merges import basics_disagree

    def evidence(club_a, club_b):
        row = {"state_code": "PA", "gender": "Female", "is_deprecated": False, "team_name": "x"}
        return {
            "teams": {
                "a": {**row, "club_name": club_a},
                "b": {**row, "club_name": club_b},
            }
        }

    pair = {"merge_id": "a", "keep_id": "b", "merge_name": "Squad 2012", "keep_name": "Squad 2012"}
    both_null = basics_disagree(pair, evidence(None, None))
    null_vs_named = basics_disagree(pair, evidence(None, "FC Delco"))

    r.check(
        "two NULL clubs compare equal and pass the precondition unchecked",
        both_null is None,
        f"basics_disagree(NULL, NULL) -> {both_null!r}",
    )
    r.check(
        "a NULL club is refused against a named one",
        null_vs_named is not None and "clubs differ" in null_vs_named,
        f"basics_disagree(NULL, 'FC Delco') -> {null_vs_named!r}",
    )


def check_doorway_c_club_matching(r: Result) -> None:
    """Both club-key gaps the Doorway C guidance routes around.

    Fixing either one makes the skill's workaround unnecessary, so these fail loudly
    rather than letting stale guidance stand.
    """
    from scripts.find_cross_provider_duplicates import normalize as squash
    from src.utils.team_name_utils import normalize_club_for_comparison

    r.check(
        "the detector's own club key keeps 'X' apart from 'X SC'",
        squash("Colorado EDGE") != squash("Colorado EDGE SC"),
        f"normalize('Colorado EDGE')={squash('Colorado EDGE')!r} vs {squash('Colorado EDGE SC')!r}",
    )
    r.check(
        "normalize_club_for_comparison also keeps 'X' apart from 'X SC'",
        normalize_club_for_comparison("Denver Kickers")
        != normalize_club_for_comparison("Denver Kickers Sport Club"),
        "'Denver Kickers' -> "
        f"{normalize_club_for_comparison('Denver Kickers')!r} vs "
        f"{normalize_club_for_comparison('Denver Kickers Sport Club')!r}",
    )

    # The branch-in-either-column pair the skill's asymmetric key exists for.
    pm_club, pm_team = "ALBION SC Boulder County", "GU11 Premier"
    gs_club, gs_team = "Albion SC Colorado", "ALBION SC Boulder County GU11 Premier"
    r.check(
        "a symmetric club+team key cannot match a branch-placement pair",
        squash(pm_club + pm_team) != squash(gs_club + gs_team),
        f"{squash(pm_club + pm_team)!r} vs {squash(gs_club + gs_team)!r}",
    )
    r.check(
        "the asymmetric key (club+team vs team alone) does match it",
        squash(pm_club + pm_team) == squash(gs_team),
        f"{squash(pm_club + pm_team)!r} == {squash(gs_team)!r}",
    )


def check_scorer_backend(r: Result) -> None:
    """CI installs neither rapidfuzz nor thefuzz, so SequenceMatcher is the real scorer."""
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8").lower()
    r.check(
        "rapidfuzz is absent from requirements.lock, so CI scores with SequenceMatcher",
        "rapidfuzz" not in lock,
        "requirements.lock has no rapidfuzz entry",
    )


def check_workflow_flags(r: Result) -> None:
    """The weekly duplicate scan is off; the skill's re-enabling section assumes so."""
    text = WORKFLOW.read_text(encoding="utf-8")
    for flag, expected in (
        ("FUZZY_AUTO_MERGE_ENABLED", "false"),
        ("AGE_DERIVATION_ENABLED", "false"),
        ("AGE_ROLLOVER_FREEZE", "false"),
    ):
        found = re.search(rf"^\s*{flag}:\s*'([^']*)'", text, re.M)
        value = found.group(1) if found else None
        r.check(
            f"{flag} is still {expected!r}",
            value == expected,
            f"{flag} = {value!r} in data-hygiene-weekly.yml",
        )


def _newest_function_body(name: str, migrations: Path) -> tuple[str | None, str | None]:
    """(file, body) of a SQL function's newest definition, comments removed; (None, None) when no
    migration defines it, (file, None) when no dollar-quoted body follows its header. Migrations
    supersede a function by redefining it in a later file, so resolve it by name across all of them;
    files sort by their timestamp prefix."""
    header = re.compile(rf'CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+(?:public\.)?"?{name}"?\s*\(', re.I)
    found = None
    for path in sorted(migrations.glob("*.sql")):
        text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
        text = re.sub(r"--[^\n]*", "", text)
        for match in header.finditer(text):
            found = (path.name, text, match.end())
    if not found:
        return None, None
    file_name, text, start = found
    quoted = re.compile(r"(\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$)(.*?)\1", re.S).search(text, start)
    return file_name, quoted.group(2) if quoted else None


def check_revert_rpc_alias_rule(
    r: Result, migrations: Path = MIGRATIONS, expected: str = REVERT_BODY_SHA256
) -> None:
    file_name, body = _newest_function_body("revert_team_merge", migrations)
    if body is None:
        detail = "no migration defines it" if file_name is None else f"{file_name}: body could not be parsed"
        r.check("revert_team_merge is defined in a migration whose body can be read", False, detail)
        return
    digest = hashlib.sha256(" ".join(body.replace("public.", "").split()).encode()).hexdigest()
    r.check(
        "revert_team_merge's body is the one pipeline-gotchas 'Reverting' was written against",
        digest == expected,
        f"{file_name}: body sha256 {digest}, pinned {expected}",
    )


def check_enqueue_migration_applied(r: Result, sb) -> None:
    """Step 7's stranded-fixture repair is obsolete once this is applied, not merely on disk."""
    on_disk = (MIGRATIONS / ENQUEUE_MIGRATION).exists()
    version = ENQUEUE_MIGRATION.split("_")[0]
    name = "Step 7's stranded-fixture repair is obsolete (enqueue migration applied)"
    try:
        rows = (
            sb.schema("supabase_migrations")
            .table("schema_migrations")
            .select("version")
            .eq("version", version)
            .execute()
            .data
        )
    except Exception as exc:  # noqa: BLE001 - supabase/config.toml exposes only public schemas
        r.needs_human(
            name,
            f"file on disk: {on_disk}. Applied state UNVERIFIED: supabase_migrations is not "
            f"exposed through PostgREST ({type(exc).__name__}). Verified applied 2026-08-31 by "
            f"direct query, with both enqueue RPCs confirmed to read team_merge_map; re-confirm "
            f"version {version} the same way before trusting Step 7's skip.",
        )
        return

    r.check(name, bool(rows), f"file on disk: {on_disk}; applied: {bool(rows)}")


U_LABEL = re.compile(r"(^|[^a-zA-Z0-9])[uU]-?\d{1,2}([^a-zA-Z0-9]|$)")
FOUR_DIGIT_YEAR = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")
GENDER_WORD = re.compile(r"\b(?:boys|girls)\b", re.I)


HUMAN_MERGE_ACTORS = (
    "dallasheidt@gmail.com",
    "DALLASHEIDT@GMAIL.COM",
    "dallas",
    "manual",
    "cursor_agent",
    "cursor-agent",
    "your-email@example.com",
)


def measure_calibration_set(r: Result, sb) -> None:
    """Size of the positive set Doorway C's calibration rests on.

    The skill segments team_merge_map by actor because the bot rows include a run that merged
    1,772 pairs of distinct teams. Only the hand-made rows are ground truth, and that pool grows
    every time the operator merges something, so it is worth watching for drift.
    """
    res = (
        sb.table("team_merge_map")
        .select("deprecated_team_id", count="exact", head=True)
        .in_("merged_by", list(HUMAN_MERGE_ACTORS))
        .execute()
    )
    r.measure("human_vetted_merges", res.count or 0)


def note_doorway_c_calibration_unverifiable(r: Result) -> None:
    """Doorway C's discriminating figures need self-joins PostgREST cannot express.

    Every one of them compares pairs of teams -- same club and cohort, differing provider, or
    having played each other -- which is a self-join on `teams` plus an aggregate over `games`.
    PostgREST offers neither, so this script must not imply it re-measured them.
    """
    r.needs_human(
        "Doorway C calibration figures (cross-provider 78.3%/1.7%, opponent Jaccard 0.053/0.200)",
        "Measured 2026-09-12 by direct SQL against 2,530 hand-made merges with games on both "
        "sides (positives) and 33,674 live same-club/cohort pairs that have played each other "
        "(negatives). Head-to-head base rate 0.43%; identical-name tier 0 provable false "
        "positives in 1,082 historical candidates against ~4.7 expected, containment tier 10 "
        "against ~10.5 expected. The containment delta classes (2026-09-13, scored in strict "
        "order so the classes are mutually exclusive) are part of the same family, as "
        "pairs / owner-merged / played-each-other: rl 29/0/0, roman 78/1/2, bare number 39/1/1, "
        "colour 211/2/4, gender token 89/8/0, club prefix 884/53/1, residual 1,348/51/5, "
        "total 2,678/116/13. Re-derive with a self-join on `teams` keyed on normalised "
        "club + age_group + gender + state_code, joined to per-team aggregates over `games`; "
        "PostgREST supports neither the self-join nor the aggregate, so this script cannot. "
        "`human_vetted_merges` below tracks the positive pool's size as a proxy.",
    )


def note_self_play_unverifiable(r: Result) -> None:
    """Step 5's survivor-integrity rule rests on a figure PostgREST cannot produce.

    The rule rejects a merge whose surviving row appears in a game as both home and away team.
    Counting those needs a column-to-column comparison, which PostgREST has no filter for, so
    this script cannot re-measure it and must not imply that it did.
    """
    r.needs_human(
        "self-play rows remain a live defect (Step 5 survivor-integrity rule)",
        "Measured 2026-09-12 by direct SQL: 1,028 game rows across 552 live teams have "
        "home_team_master_id = away_team_master_id, 894 of them GotSport. PostgREST cannot "
        "compare two columns, so re-measure with "
        "`select count(*) from games where home_team_master_id = away_team_master_id` before "
        "trusting that figure. If it has reached zero the Step 5 screen is no longer load-bearing.",
    )


def measure_counts(r: Result, sb) -> None:
    """Cheap server-side counts, for the figures a plain operator can express."""
    r.measure("live_teams", count(sb, "teams", lambda q: q.eq("is_deprecated", False)))
    r.measure(
        "null_club",
        count(sb, "teams", lambda q: q.eq("is_deprecated", False).or_("club_name.is.null,club_name.eq.")),
    )
    r.measure(
        "null_team_name_original",
        count(sb, "teams", lambda q: q.eq("is_deprecated", False).is_("team_name_original", "null")),
    )


def measure_names(r: Result, sb) -> None:
    """One pass over every live name, scored with the same predicates the skill cites.

    Deliberately not PostgREST regex filters: these figures are the skill's evidence that a
    guard is blind, so they have to be produced by the guard itself rather than by a pattern
    that only resembles it.

    The .order() is load-bearing. PostgREST leaves row order unspecified without it, so paging
    200k rows silently duplicates and drops some -- which shifted this script's own u19 figure
    by 7% before the clause was added.
    """
    from scripts.find_queue_matches import has_protected_division
    from src.utils.team_name_utils import birth_years

    rows, off = [], 0
    while True:
        page = (
            sb.table("teams")
            .select("team_name,age_group")
            .eq("is_deprecated", False)
            .order("team_id_master")
            .range(off, off + 999)
            .execute()
            .data
        ) or []
        rows += page
        if len(page) < 1000:
            break
        off += 1000

    names = [(row.get("team_name") or "", row.get("age_group") or "") for row in rows]
    u19 = [n for n, age in names if age == "u19"]

    r.measure("u_label_no_year", sum(1 for n, _ in names if U_LABEL.search(n) and not FOUR_DIGIT_YEAR.search(n)))
    r.measure("protected_division_rows", sum(1 for n, _ in names if has_protected_division(n)))
    # Removing the gender word is what switches _GENDER_WORD off: no other branch
    # reads "boys"/"girls", so a name that loses its year with them gone had no
    # other source for it.
    r.measure(
        "gender_word_only_year_rows",
        sum(1 for n, _ in names if birth_years(n) and not birth_years(GENDER_WORD.sub(" ", n))),
    )
    r.measure("u19_guard_blind", sum(1 for n in u19 if not birth_years(n)))
    r.measurements[-1]["of_total"] = len(u19)


def render(result: Result) -> None:
    print("\nASSERTIONS -- a failure means the skill is now wrong, not the code\n")
    for a in result.assertions:
        print(f"  [{'ok ' if a['ok'] else 'FAIL'}] {a['name']}")
        print(f"         {a['detail']}")

    if result.measurements:
        print(f"\nMEASUREMENTS -- skill quotes figures recorded {RECORDED_ON}\n")
        for m in result.measurements:
            line = f"  {m['name']:<26} {m['value']:>8,}"
            if m["recorded"]:
                line += f"   (skill says {m['recorded']:,}"
                line += f", drift {m['drift']:+.0%})" if m["drift"] is not None else ")"
            if "of_total" in m:
                line += f"   of {m['of_total']:,}"
            print(line)

    if result.drifted:
        print(f"\n  WARNING: {len(result.drifted)} figure(s) drifted past {DRIFT_TOLERANCE:.0%}.")
        print("  Re-measure and update the skill prose and RECORDED in this script together.")

    if result.manual:
        print("\nNOT VERIFIED -- this script could not establish these either way\n")
        for m in result.manual:
            print(f"  [??] {m['name']}")
            print(f"         {m['detail']}")

    if result.failures:
        print(f"\n{len(result.failures)} assertion(s) failed. Update the skill before relying on it:")
        for a in result.failures:
            print(f"  - {a['name']}")
    elif result.manual:
        print(
            f"\nEvery assertion checked holds, but {len(result.manual)} claim(s) went unverified. "
            "Confirm those by hand before relying on them."
        )
    else:
        print("\nAll assertions hold. The skill's claims still match the code.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--code-only", action="store_true", help="skip every database check")
    parser.add_argument("--json", action="store_true", help="emit machine-readable output")
    args = parser.parse_args()

    result = Result()
    check_birth_year_guard(result)
    check_protected_division(result)
    check_normalizer_launders_names(result)
    check_precondition_compares_raw_strings(result)
    check_doorway_c_club_matching(result)
    check_scorer_backend(result)
    check_workflow_flags(result)
    check_revert_rpc_alias_rule(result)
    note_self_play_unverifiable(result)
    note_doorway_c_calibration_unverifiable(result)

    if not args.code_only:
        sb = get_client()
        check_enqueue_migration_applied(result, sb)
        measure_counts(result, sb)
        measure_calibration_set(result, sb)
        measure_names(result, sb)

    if args.json:
        print(
            json.dumps(
                {
                    "assertions": result.assertions,
                    "measurements": result.measurements,
                    "unverified": result.manual,
                },
                indent=2,
            )
        )
    else:
        render(result)

    return 1 if result.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
