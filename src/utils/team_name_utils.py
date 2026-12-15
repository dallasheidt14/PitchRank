"""
Shared team name parsing and matching utilities.

Consolidates structured name decomposition, distinction extraction, and
normalization logic used by both the import pipeline (game_matcher.py)
and the offline duplicate-detection scripts.

Key concepts:
 - **Distinctions**: Structural features (color, direction, program, team
   number, location code, squad word) that differentiate squads *within*
   the same club.  If ANY distinction differs, two names cannot be the
   same team.
 - **Normalized base**: The club + age portion of the name, stripped of
   noise words and common suffixes, used for fuzzy scoring.
 - **Club normalization**: Canonicalizes suffix variations so
   "Pride SC" == "Pride Soccer Club".
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional

from src.utils.age_group import normalize_age_group
from src.utils.team_utils import _BAND_RUN_RE, _BAND_SCAN_LIMIT, CURRENT_YEAR, calculate_age_group_from_birth_year

# ═══════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════

TEAM_COLORS = frozenset(
    {
        "red",
        "blue",
        "white",
        "black",
        "gold",
        "grey",
        "gray",
        "green",
        "orange",
        "purple",
        "yellow",
        "navy",
        "maroon",
        "silver",
        "pink",
        "sky",
        "royal",
        "crimson",
        "teal",
    }
)

DIRECTION_CANONICAL = {
    "north": "north",
    "south": "south",
    "east": "east",
    "west": "west",
    "central": "central",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
    "nw": "northwest",
    "ne": "northeast",
    "sw": "southwest",
    "se": "southeast",
    "nth": "north",
    "sth": "south",
}

PROGRAM_WORDS = frozenset(
    {
        "academy",
        "premier",
        "select",
        "elite",
        "ecnl",
        "ecrl",
        "npl",
        "ga",
        "rl",
        "comp",
        "recreational",
        "tal",
        "stxcl",
        "dpl",
        "scdsl",
        "next",
        "copa",
        "nal",
        "reserve",
        "classic",
        "division",
        "fdl",
        "showcase",
        "challenge",
        "development",
        "competitive",
        # National Academy League (NAL) and Pre-NL feeder labels
        "pre-nl",
        "prenl",
    }
)

LOCATION_CODES = frozenset(
    {
        # Texas
        "ctx",
        "ntx",
        "stx",
        "etx",
        "wtx",
        # Arizona
        "phx",
        "sev",
        "wv",
        "ev",
        # California
        "sm",
        "av",
        "mv",
        "le",
        "hb",
        "nb",
        "lb",
        "oc",
        "ie",
        "sfv",
        # General
        "cp",
        "wc",
        "up",
        "rc",
        "go",
        "sl",
        "tw",
        "tt",
        "cy",
    }
)

NOISE_WORDS = frozenset(
    {
        "fc",
        "sc",
        "sa",
        "ac",
        "cf",
        "fcs",
        "ysa",
        "soccer",
        "club",
        "futbol",
        "football",
        "youth",
        "boys",
        "girls",
        "the",
        "of",
        "and",
        "b",
        "g",
        "m",
        "f",
    }
)

# Leagues a lowercased name states, checked in order, so an RL or Pre-ECNL name is never read as
# plain ECNL.
LEAGUE_PATTERNS = (
    ("ecnl rl", re.compile(r"\becnl[\s-]*rl\b|\becrl\b|\brl\b")),
    ("pre-ecnl", re.compile(r"\bpre[\s-]*ecnl\b")),
    ("ecnl", re.compile(r"\becnl\b")),
    ("mls next", re.compile(r"\bmls[\s-]*next\b")),
    ("npl", re.compile(r"\bnpl\b")),
    ("dpl", re.compile(r"\bdplo?\b")),
    ("ga", re.compile(r"\bga\b")),
)

US_STATES = frozenset(
    {
        "al",
        "ak",
        "az",
        "ar",
        "ca",
        "co",
        "ct",
        "de",
        "fl",
        "ga",
        "hi",
        "id",
        "il",
        "in",
        "ia",
        "ks",
        "ky",
        "la",
        "me",
        "md",
        "ma",
        "mi",
        "mn",
        "ms",
        "mo",
        "mt",
        "ne",
        "nv",
        "nh",
        "nj",
        "nm",
        "ny",
        "nc",
        "nd",
        "oh",
        "ok",
        "or",
        "pa",
        "ri",
        "sc",
        "sd",
        "tn",
        "tx",
        "ut",
        "vt",
        "va",
        "wa",
        "wv",
        "wi",
        "wy",
        "dc",
    }
)

# ── Coach name detection exclusion sets ──
# Words that appear AFTER the age token but are NOT coach names.
# Ported from find_queue_matches.py and game_matcher.py.

NON_COACH_WORDS = frozenset(
    {
        "ecnl",
        "boys",
        "girls",
        "academy",
        "united",
        "elite",
        "club",
        "futbol",
        "soccer",
        "youth",
        "rush",
        "surf",
        "select",
        "premier",
        "gold",
        "blue",
        "white",
        "black",
        "grey",
        "gray",
        "green",
        "maroon",
        "navy",
        "lafc",
        "futeca",
        "selection",
        "fire",
        "storm",
        "fusion",
        "athletico",
        "atletico",
        "fc",
        "sc",
        "real",
        "inter",
        "sporting",
        "copa",
        "classic",
        "challenge",
        "showcase",
        "competitive",
        "development",
        "recreational",
        "reserve",
        "division",
        "national",
        "regional",
        "league",
        "cup",
        "premier",
    }
)

REGION_CODES_COACH = frozenset(
    {
        "ctx",
        "phx",
        "atx",
        "dal",
        "hou",
        "san",
        "sdg",
        "sfv",
        "oc",
        "ie",
        "la",
        "bay",
        "nyc",
        "nj",
        "dmv",
        "pnw",
        "sea",
        "pdx",
        "slc",
        "den",
        "chi",
        "stl",
        "kc",
        "min",
        "det",
        "cle",
        "pit",
        "atl",
        "mia",
        "orl",
        "tam",
        "ral",
        "cha",
        "dc",
        "md",
        "va",
        "pa",
        "ma",
        "ct",
        "ri",
        "vt",
        "nh",
        "me",
        "az",
        "ca",
        "tx",
        "fl",
        "ny",
        "ga",
        "nc",
        "sc",
        "co",
        "ut",
        "nv",
        "wa",
        "or",
        "id",
        "mt",
        "wy",
        "nm",
        "ok",
        "ks",
        "ne",
        "sd",
        "nd",
        "mn",
        "wi",
        "mi",
        "il",
        "in",
        "oh",
        "ky",
        "tn",
        "al",
        "ms",
        "ar",
        "mo",
        "ia",
        "ecnl",
        "rl",
        "ea",
        "npl",
        "usys",
        "ayso",
        "scdsl",
        "dpl",
        "mls",
        "ussda",
        "pre",
        # Small 2-letter codes that match US states
        *US_STATES,
    }
)

VARIANT_PROGRAM_NAMES = frozenset(
    {
        "aspire",
        "rise",
        "revolution",
        "evolution",
        "dynasty",
        "legacy",
        "impact",
        "force",
        "thunder",
        "lightning",
        "blaze",
        "inferno",
        "phoenix",
        "predators",
        "raptors",
        "lions",
        "tigers",
        "bears",
        "eagles",
        "hawks",
        "falcons",
        "united",
        "strikers",
        "raiders",
        "warriors",
        "knights",
        "spartans",
        "titans",
        "trojans",
    }
)

# Age/year patterns used for club extraction and variant detection
_VARIANT_AGE_PATTERNS = [
    r"\bU-?\d{1,2}\b",
    r"\b[BG]?\d{4}[BG]?\b",
    r"\b[BG]\d{2}(?!\d)\b",
    r"\b\d{2}[BG](?!\d)\b",
    r"\b\d{1,2}[Uu]\b",
]

# A U-age and every age joined to it, with or without a repeated U: "U14", "U14/15",
# "U14/U15/16", "15U/16U", "GU18/19", "Under 14G/15", and "13/14U", whose U comes only
# at the end. _UAGE_TOKEN stops at a repeated U, so a range written that way would
# leave its tail behind as the squad label.
_UAGE_RUN = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:[BGMF]?U-?\d{1,2}|\d{1,2}U|(?:under|[BG]?u)\s+\d{1,2}|\d{1,2}(?=(?:\s*[/-]\s*\d{1,2})+U))[BGMF]?"
    r"(?:\s*[/-]\s*(?:[BGMF]?U-?)?\d{1,2}U?[BGMF]?)*"
    r"(?![\dA-Za-z])",
    re.I,
)
# One year of a band run, with the gender letters and apostrophe it may carry.
_BAND_RUN_YEAR = re.compile(r"([BbGgMmFf]?)(['‘’]?)(20[0-9]{2}|[0-9]{2})([BbGgMmFf]?)")


def _band_run_span(name: str, run: re.Match) -> tuple[int, int]:
    """The part of a band run that is the team's age.

    A club number joined to a year by a dash matches the band grammar as one run:
    "CF10 - 2013", "T11 - 2014B", "Team LA 59-62 - 2008". A club number is two digits
    not written as a year, glued to the word before them or naming no birth year, that
    the years after it do not run on from. A letter glued in front of the digits is not
    a mark of a year, since it can end the club's own word ("CF10"). Each club number
    is left to the club, and whatever follows is the age, read whole: "T11 - 16/17B",
    "T11 - B2007/09", "Extreme Touch 90 - '15B".
    """
    text = run.group(0)
    found = list(_BAND_RUN_YEAR.finditer(text))
    years = [int(m.group(3)) if len(m.group(3)) == 4 else _four_digit_year(m.group(3)) for m in found]

    def club_number(i: int) -> bool:
        prefix, apostrophe, digits, suffix = found[i].groups()
        at = run.start() + found[i].start()
        glued = at > 0 and name[at - 1].isalpha()
        written_as_year = apostrophe or suffix or (prefix and not glued)
        non_year = not _BIRTH_YEAR_MIN <= years[i] <= _BIRTH_YEAR_MAX
        dashed = "/" not in text[found[i].end() : found[i + 1].start()]
        runs_on = all(abs(a - b) == 1 for a, b in zip(years[i:], years[i + 1 :]))
        return len(digits) == 2 and not written_as_year and (glued or non_year) and dashed and not runs_on

    first = 0
    while first < len(found) - 1 and club_number(first):
        first += 1
    return run.start() + found[first].start(), run.end()


def age_token_span(name: str, start: int, end: int) -> tuple[int, int]:
    """Widen an age token to the whole band or U-age run it sits in.

    The readers' age patterns match one year of a band, so without this "B2012/13"
    matches as "B2012" and its "/13" is read as the squad label, "2013/2014 Riedell"
    reads "/2014" instead of the coach, and a club cut at "14B" of "Texas Premier SC
    13/14B" keeps its "13/". The span a reader already
    chose is widened rather than re-picked, so a name with no band or range keeps it.
    """
    if len(name) > _BAND_SCAN_LIMIT:
        return start, end
    spans = [_band_run_span(name, run) for run in _BAND_RUN_RE.finditer(name)]
    spans += [run.span() for run in _UAGE_RUN.finditer(name)]
    for span in spans:
        if span[0] < end and start < span[1]:
            start, end = min(start, span[0]), max(end, span[1])
    return start, end


# Age/year regex applied to the raw name string
# The optional gender letter before the U is load-bearing: "GU12" and "BU08" are
# ages, but a bare \b before [Uu] cannot see them because the U is preceded by a
# word character. Without it they escape every age pass and surface as squad
# distinctions -- "LB GU12 Grey" resolved to "grey|gu12", which renders to a
# reader as "LB Gu12 Grey". _canonicalize_age_token already maps gu12 -> u12.
AGE_PATTERN = re.compile(r"\b(20\d{2})\b|'(\d{2})(?:/(\d{2}))?|\b[BbGgMmFf]?[Uu]-?(\d{1,2})\b|\b(\d{1,2})[Uu]\b")

# ── Birth-year comparison ────────────────────────────────────────────────
#
# An age label cannot separate cohorts and a birth year can. A U-age means one
# thing only against the season that wrote it, and U19 holds 2008 and 2009 at
# once, so no age-token comparison at any strictness separates "G09" from
# "2008". Team matching needs a test that does.

_BIRTH_YEAR_MIN, _BIRTH_YEAR_MAX = 2005, 2020

# U-age tokens are cohort labels, not birth years, so they are removed before
# any year is read — otherwise "GU18/19" reads as a 2018/2019 band.
#
# A band goes whole where the U leads it, because half a band left behind is
# read as a year by a later pass -- "U13/14 Girls" stating 2014, and
# "GSA U13/14B Grey" stating 2014 through _AFFIX_2. The reverse-token spelling
# ("13/14U") is matched from its last token only, leaving "13/"; harmless here
# since no branch reads a trailing separator, but it is why the token is not a
# general band parser. The spaced form takes only a B or G before its U ("GU 12
# Gold") and the spelled-out form ("Under 10 Boys") nothing, and neither may start
# mid-word, so the club initials in "MK MU 12 Boys" are not read as a U-age.
_UAGE_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:[BGMF]?U-?\d{1,2}[BGMF]?|[BGMF]?\d{1,2}U[BGMF]?|(?:under|[BG]?u)\s+\d{1,2}[BGMF]?)"
    r"(?:[/-]\d{1,2}[BGMF]?)*"
    r"(?![\dA-Za-z])",
    re.I,
)
# A game format is a squad size, not a year: "U19 OSC Girls 11v11" is not a 2011
# team. Stripped before the U-age, not after: "U13/11 v 11" would otherwise lose
# "U13/11" to the U-age pass and leave a "v 11" this can no longer recognise.
_FORMAT_TOKEN = re.compile(r"(?<![A-Za-z0-9])\d{1,2}\s*v\s*\d{1,2}(?![\dA-Za-z])", re.I)
# A band's years are joined by a slash, a hyphen or an en dash ("B08–09").
_DUAL_4_4 = re.compile(r"(?<!\d)(20\d{2})\s*[/–-]\s*(20\d{2})(?!\d)")
_DUAL_4_2 = re.compile(r"(?<!\d)(20\d{2})\s*[/–-]\s*'?(\d{2})(?!\d)")
_DUAL_2_4 = re.compile(r"(?<![\dA-Za-z])'?([BG])?(\d{2})\s*[/–-]\s*(20\d{2})(?!\d)", re.I)
_DUAL_2_2 = re.compile(r"(?<![\dA-Za-z])'?([BG])?(\d{2})\s*[/–-]\s*'?(\d{2})([BG])?(?![\dA-Za-z])", re.I)
_YEAR_4 = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_APOS_2 = re.compile(r"'(\d{2})(?!\d)")
# A bare two-digit number is a squad number until a B/G affix or an adjacent
# Boys/Girls makes it a year: "Arsenal 11 B" is not a 2011 team.
_AFFIX_2 = re.compile(
    r"(?<![A-Za-z0-9])[BG](\d{2})(?:(?![Uu])[A-Za-z])?(?![\dA-Za-z])"
    r"|(?<![\dA-Za-z])(\d{2})[BG](?:(?![Uu])[A-Za-z])?(?![\dA-Za-z])",
    re.I,
)
_GENDER_WORD = re.compile(r"(?<!\d)(\d{2})\s+(?:boys|girls)\b|\b(?:boys|girls)\s+(\d{2})(?!\d)", re.I)
# A two-digit number that OPENS the name is the cohort. Providers across the
# Carolinas write a team as "<birth year> <club> <squad>" -- "13 WUSC Revolution
# Blue" -- sometimes with the age band between them -- "15 (U11) TFA Purple".
# _AFFIX_2 refuses a bare number without a B/G affix and _UAGE_TOKEN erases the
# band, so both forms state no year at all: "13 (13U) X" and "12 (U14) X" score
# 1.0 against each other while the guard stays silent on two cohorts a year apart.
#
# Anchored to the start, which is what separates a cohort from every other number
# written beside a club or a band: a squad ("Elite S.C. 2008 Elite 11 U17" is a
# 2008 team whose squad is Elite 11), a season ("Spring 25 U12 Boys"), a
# registration window ("8/1/17-7/31/18 BU9") and a founding year ("Worthington
# United 94 U13 Boys"). A season that does lead ("25 BAC Shooting Stars") falls
# outside _BIRTH_YEAR_MIN.._BIRTH_YEAR_MAX and is dropped by the range check.
#
# A leading PAIR is a band and belongs to the _DUAL_ passes, so a following digit, slash
# or hyphen ends the match rather than starting one.
_LEADING_COHORT = re.compile(r"^\s*'?(\d{2})(?![\d/-])(?=[\s(])")


def _four_digit_year(two_digits: str) -> int:
    n = int(two_digits)
    return 2000 + n if n < 50 else 1900 + n


def birth_years(team_name: str | None) -> set[int]:
    """Birth years a team name states. Empty set means the name states none.

    Reads the RAW name. normalize_team_name is the wrong substrate: its
    "<2 digits> boys|girls" rule rewrites "08/07 Girls" to "08/2007", turning a
    band label into a single wrong year.
    """
    if not team_name:
        return set()
    text = _UAGE_TOKEN.sub(" ", _FORMAT_TOKEN.sub(" ", team_name))
    years: set[int] = set()
    spans: list[tuple[int, int]] = []

    # Read from the RAW name: the band that can follow the cohort is the first
    # thing stripped, and a cohort standing on its own has nothing to anchor to.
    opening = _LEADING_COHORT.match(_FORMAT_TOKEN.sub(" ", team_name))
    if opening:
        year = _four_digit_year(opening.group(1))
        if _BIRTH_YEAR_MIN <= year <= _BIRTH_YEAR_MAX:
            years.add(year)

    def _blanked() -> str:
        chars = list(text)
        for start, end in spans:
            for i in range(start, min(end, len(chars))):
                chars[i] = " "
        return "".join(chars)

    def _harvest(pattern, to_years, when=None) -> None:
        for m in pattern.finditer(_blanked()):
            if when is not None and not when(m):
                continue
            spans.append((m.start(), m.end()))
            for year in to_years(m):
                if year is not None and _BIRTH_YEAR_MIN <= year <= _BIRTH_YEAR_MAX:
                    years.add(year)

    _harvest(_DUAL_4_4, lambda m: (int(m.group(1)), int(m.group(2))))
    _harvest(_DUAL_4_2, lambda m: (int(m.group(1)), _four_digit_year(m.group(2))))
    # An unmarked two-digit pair is a band only when the years are consecutive
    # ("08/07"); "6/7 Grinch Unit" is not a cohort. Read before the mixed widths,
    # or "09/08/2007" loses its 2009 to them.
    _harvest(
        _DUAL_2_2,
        lambda m: (_four_digit_year(m.group(2)), _four_digit_year(m.group(3)))
        if (m.group(1) or m.group(4) or "'" in m.group(0) or abs(int(m.group(2)) - int(m.group(3))) == 1)
        else (),
    )
    # Mixed widths ("09/2008") are a band only when the years are consecutive. Any other
    # pair is left to the passes below, which read the four-digit year and keep the
    # two-digit one only where a B/G, an apostrophe or Boys/Girls marks it: the "11" of
    # "Elite 11 - 2015" is a squad number, the "11" of "Girls 11/2015" a birth year.
    _harvest(
        _DUAL_2_4,
        lambda m: (_four_digit_year(m.group(2)), int(m.group(3))),
        when=lambda m: abs(_four_digit_year(m.group(2)) - int(m.group(3))) == 1,
    )
    _harvest(_YEAR_4, lambda m: (int(m.group(1)),))
    _harvest(_APOS_2, lambda m: (_four_digit_year(m.group(1)),))
    _harvest(_AFFIX_2, lambda m: (_four_digit_year(m.group(1) or m.group(2)),))
    _harvest(_GENDER_WORD, lambda m: (_four_digit_year(m.group(1) or m.group(2)),))
    return years


def birth_years_conflict(name_a: str | None, name_b: str | None) -> bool:
    """True when two names state birth years that cannot belong to one team.

    Subset, not equality: a band label carries both of its years ("Dallas Texans
    ECNL B08/07") and the same team is often written from one end ("... 2008").
    Requiring equality refuses 55 of 2,929 human-approved merges; subset refuses 6.

    Two bands that merely OVERLAP are still a conflict: a club's 08/07 side and
    its 06/07 side are different teams that happen to share 2007.
    """
    years_a = birth_years(name_a)
    years_b = birth_years(name_b)
    if not years_a or not years_b:
        return False
    return not (years_a <= years_b or years_b <= years_a)


def u19_shared_year_ambiguous(
    name_a: str | None, name_b: str | None, age_group: str | None, season: int | None = None
) -> bool:
    """True when, on the u19 board, one name states only the year both u19 squads share
    and the other a band that holds it.

    U19 holds two squads sharing a birth year (2009/08 and 2008/07 in 2026-27), so a name
    stating only that year fits either one, and birth_years_conflict's subset rule accepts
    it against both bands. The two squads also share a stored age group, so nothing else
    on the row tells them apart, and the pairing needs a person rather than an automatic link.
    """
    if normalize_age_group(age_group) != "u19":
        return False
    shared = (CURRENT_YEAR if season is None else season) - 18
    years_a, years_b = _stated_years(name_a), _stated_years(name_b)
    return any(
        bare == {shared} and len(band) > 1 and shared in band for bare, band in ((years_a, years_b), (years_b, years_a))
    )


def _stated_years(name: str | None) -> set[int]:
    """birth_years, plus the years of a band birth_years leaves unread because it is glued
    to a letter ("M08/09", "07/08F", "08B/09"), as the band grammar reads them."""
    years = birth_years(name)
    if name and len(name) <= _BAND_SCAN_LIMIT:
        # Scan what birth_years reads: the "18/19" of "U 18/19" is a U-age range, not a band.
        text = _UAGE_TOKEN.sub(" ", _FORMAT_TOKEN.sub(" ", name))
        for run in _BAND_RUN_RE.finditer(text):
            run_years = [
                int(d) if len(d) == 4 else _four_digit_year(d) for d in re.findall(r"20[0-9]{2}|[0-9]{2}", run.group(0))
            ]
            # Only consecutive years are a band: "Elite 11 - 2008" is a squad number beside
            # a year, and the "18/" a reverse U-age range ("18/19U") leaves behind is not one.
            if all(abs(a - b) == 1 for a, b in zip(run_years, run_years[1:])):
                years.update(y for y in run_years if _BIRTH_YEAR_MIN <= y <= _BIRTH_YEAR_MAX)
    return years


_GENDER_LETTERS = frozenset("bgmf")
# Words in a squad label that name no squad: club and gender filler, and the state a team plays
# in unless the code also spells a program (GA is Girls Academy; a parenthesised "(GA)" is the
# state). Lone letters and league words are kept and compared on their own.
_SQUAD_FILLER = (NOISE_WORDS - _GENDER_LETTERS) | {"boy", "girl", "male", "female"} | (US_STATES - PROGRAM_WORDS)
_PAREN_CODE = re.compile(r"\(\s*([A-Za-z]{2})\s*\)")
_POSSESSIVE = re.compile(r"['’]s\b", re.I)
# birth_years' single-year passes, and its band passes for the bands the band grammar refuses at
# a U or an apostrophe. A four-digit pair needs no pass of its own: _YEAR_4 reads both years.
_YEAR_PASSES = (_DUAL_4_2, _DUAL_2_4, _DUAL_2_2, _YEAR_4, _APOS_2, _AFFIX_2, _GENDER_WORD)
# Single letters stay squad letters ("Navy S"); longer direction forms are folded ("Nth", "NW").
_SPELLED_DIRECTIONS = {word: direction for word, direction in DIRECTION_CANONICAL.items() if len(word) > 1}


def _blank(match: re.Match) -> str:
    return " " * len(match.group(0))


def _words(text: str) -> list[str]:
    return re.findall(r"[0-9a-z]+", text.lower())


def _year_spans(text: str) -> list[tuple[int, int]]:
    """Where a name states a birth year in range, an opening two-digit cohort included."""
    spans = [_band_run_span(text, run) for run in _BAND_RUN_RE.finditer(text)]
    spans += [m.span() for pattern in _YEAR_PASSES for m in pattern.finditer(text)]
    spans = [(start, end) for start, end in spans if _stated_years(text[start:end])]
    opening = _LEADING_COHORT.match(text)
    if opening and _BIRTH_YEAR_MIN <= _four_digit_year(opening.group(1)) <= _BIRTH_YEAR_MAX:
        spans.append(opening.span(1))
    # A letter glued between a band and a word is that word's initial: "B2014/15Black".
    return [(s, e - 1) if e < len(text) and text[e - 1].isalpha() and text[e].isalpha() else (s, e) for s, e in spans]


def _squad_reading(name: str | None, club: str | None) -> tuple[set[str], list[str]] | None:
    """The club's words, and the squad label after the name's first birth year."""
    if not name or len(name) > _BAND_SCAN_LIMIT:
        return None
    text = _POSSESSIVE.sub(_blank, _UAGE_TOKEN.sub(_blank, _FORMAT_TOKEN.sub(_blank, name)))
    text = _PAREN_CODE.sub(lambda m: _blank(m) if m.group(1).lower() in US_STATES else m.group(0), text)
    spans = _year_spans(text)
    if not spans:
        return None
    for start, end in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    start, end = min(spans)
    club_words = {w for w in _words(f"{text[:start]} {club or ''}") if w not in NOISE_WORDS}
    club_words |= {_club_acronym(club)} - {""}
    # A number past the birth years is a season ("25/26") or another year ("(2036)"), not a squad.
    label = [
        w
        for w in _words(text[end:])
        if w not in _SQUAD_FILLER and not (w.isdigit() and int(w) > _BIRTH_YEAR_MAX - 2000)
    ]
    return club_words, label


def _label_parts(label: list[str], club_words: set[str]) -> tuple[list[str], set[str], set[str]]:
    """A squad label's words, lone letters and league words, without the club's words."""
    label = [_SPELLED_DIRECTIONS.get(w, w) for w in label if w not in club_words]
    letters = {w for w in label if len(w) == 1 and w.isalpha()}
    leagues = {w for w in label if w in _LEAGUE_DISTINCTION_BLOCKLIST}
    return sorted(w for w in label if w not in letters and w not in leagues), letters, leagues


def squad_labels_differ(name_a: str | None, name_b: str | None, club_a: str | None, club_b: str | None) -> bool:
    """True when two names each name a squad after their first birth year, and not the same one:
    "Cincy SC B18-19 Elite" and "Cincy SC B18-19 Premier".

    The fuzzy scorer compares one variant word, so it scores "Gold" against "Gold II" as a perfect
    match. A word other than a gender letter that either name writes before that year, or that
    either club's name or initials hold, is the club's wherever it appears. A lone letter or a
    league tag on one side only, or a gender letter on either, does not part a squad from itself.
    A name with nothing after its year is left to the scorer.
    """
    reading_a, reading_b = _squad_reading(name_a, club_a), _squad_reading(name_b, club_b)
    if not reading_a or not reading_b:
        return False
    club_words = reading_a[0] | reading_b[0]
    words_a, letters_a, leagues_a = _label_parts(reading_a[1], club_words)
    words_b, letters_b, leagues_b = _label_parts(reading_b[1], club_words)
    # A league tag is set aside only beside other squad words, so a label that is nothing but
    # one ("13/14 Nal" against "13/14 Carolina") is still compared.
    if not (words_a and words_b):
        words_a, words_b = sorted(words_a + list(leagues_a)), sorted(words_b + list(leagues_b))
        leagues_a = leagues_b = set()
    return (
        (bool(words_a) and bool(words_b) and words_a != words_b)
        or (bool(letters_a) and bool(letters_b) and bool((letters_a ^ letters_b) - _GENDER_LETTERS))
        or (bool(leagues_a - leagues_b) and bool(leagues_b - leagues_a))
    )


# Pre-compiled patterns for _canonicalize_age_token — this helper runs per token
# during fuzzy duplicate scanning (O(n²) teams-per-cohort) so pattern compilation
# on every call is measurable. See `architecture_age_pattern_drift.md`.
_RE_BIRTH_YEAR_4 = re.compile(r"[bgmf]?(\d{4})[bgmf]?")
_RE_DIGIT_U = re.compile(r"(\d{1,2})u[bgmf]?")
_RE_U_PREFIX = re.compile(r"[bgmf]?u-?(\d{1,2})[bgmf]?")
_RE_2DIGIT_GENDER = re.compile(r"(\d{2})[bgmf]|[bgmf](\d{2})")
_RE_SLASH_DUAL = re.compile(r"(\d{2})/(\d{2})")
_RE_2DIGIT_BARE = re.compile(r"\d{2}")


def _canonicalize_age_token(tok: str) -> str | None:
    """Map any age token to a canonical cohort key like 'u14'.

    Accepts (case-insensitive; caller may pass lowercased and apostrophe-stripped):
      4-digit birth year:   '2012' -> calculate_age_group_from_birth_year(2012)
      2-digit shorthand:    '12' via the same birth-year rule (apostrophe-strip context)
      U-age form:           'U14', 'u-14' -> 'u14'
      Digit-then-U form:    '14U', '14u' -> 'u14'
      With gender suffix:   '14ub', 'u14b', '14b', 'b14', 'b2012', '2012b' -> canonical + drop gender
      Slash dual-age:       '10/11' -> the LARGER 2-digit year, 2011, then the same rule

    A birth year is deliberately NOT written as a fixed cohort here. The mapping
    re-derives from the wall clock every Aug 1, so any literal example rots: in
    the 2026-27 season 2012 is u15, and it was u14 the season before.

    Returns None for:
      - Out-of-range ages (outside U6-U19 after canonicalization)
      - Unrecognized tokens (do NOT fall back to raw — silent drift masks bugs)

    U18 remap:
      U18 is merged into the U19 cohort everywhere else in PitchRank (see AGE_GROUPS,
      scrape_playmetrics_league.derive_team_age_group).

    Slash-form rationale:
      Dual-age divisions are "play-up gates, not cohort labels" — the team is primarily
      the younger cohort (larger 2-digit year). So '10/11 resolves from 2011 and a
      single '10 resolves from 2010, one cohort apart, which is what keeps slash
      teams distinct from single-cohort teams. In 2026-27 that is u16 and u17.

    Bare 2-digit rationale:
      In the extract_distinctions path, bare 2-digit strings arrive only from the
      apostrophe-stripped AGE_PATTERN branch ('10, '10/11), where the semantic is
      always birth-year shorthand. Pass-3 callers wrap their emissions with 'u' prefix
      before calling this helper, so U-age inputs never arrive as bare digits here.
    """
    if not tok:
        return None
    t = tok.lower().strip().strip("'")
    if not t:
        return None

    age: int | None = None

    # 4-digit birth year (optionally gender-wrapped): '2012', 'b2012', '2012b'
    m = _RE_BIRTH_YEAR_4.fullmatch(t)
    if m:
        birth_year = int(m.group(1))
        if 1990 <= birth_year <= 2030:
            ag = calculate_age_group_from_birth_year(birth_year)
            if ag:
                age = int(ag[1:])

    # Digit-then-U form with optional gender: '14u', '14ub', '14um'
    if age is None:
        m = _RE_DIGIT_U.fullmatch(t)
        if m:
            age = int(m.group(1))

    # U-prefix form with optional gender prefix/suffix: 'u14', 'u-14', 'u14b', 'bu14'
    if age is None:
        m = _RE_U_PREFIX.fullmatch(t)
        if m:
            age = int(m.group(1))

    # 2-digit shorthand with gender: '14b', 'b14' → birth-year shorthand
    if age is None:
        m = _RE_2DIGIT_GENDER.fullmatch(t)
        if m:
            short = int(m.group(1) or m.group(2))
            birth_year = 2000 + short if short < 30 else 1900 + short
            ag = calculate_age_group_from_birth_year(birth_year)
            if ag:
                age = int(ag[1:])

    # Slash dual-age: '10/11' → take larger 2-digit year (younger cohort)
    if age is None:
        m = _RE_SLASH_DUAL.fullmatch(t)
        if m:
            y1, y2 = int(m.group(1)), int(m.group(2))
            short = max(y1, y2)
            birth_year = 2000 + short if short < 30 else 1900 + short
            ag = calculate_age_group_from_birth_year(birth_year)
            if ag:
                age = int(ag[1:])

    # Bare 2-digit: birth-year shorthand (apostrophe-strip context)
    if age is None:
        m = _RE_2DIGIT_BARE.fullmatch(t)
        if m:
            short = int(t)
            birth_year = 2000 + short if short < 30 else 1900 + short
            ag = calculate_age_group_from_birth_year(birth_year)
            if ag:
                age = int(ag[1:])

    if age is None:
        return None

    if not (6 <= age <= 19):
        return None

    if age == 18:
        age = 19

    return f"u{age}"


# Club-suffix canonicalization (from full_club_analysis.py)
_CLUB_SUFFIX_RE = [
    (re.compile(r"\s+soccer\s+club\s*$", re.I), " sc"),
    (re.compile(r"\s+s\.c\.\s*$", re.I), " sc"),
    (re.compile(r"\s+football\s+club\s*$", re.I), " fc"),
    (re.compile(r"\s+futbol\s+club\s*$", re.I), " fc"),
    (re.compile(r"\s+f\.c\.\s*$", re.I), " fc"),
    (re.compile(r"\s+soccer\s+academy\s*$", re.I), " sa"),
    (re.compile(r"\s+youth\s+soccer\s*$", re.I), ""),
    (re.compile(r"\s+soccer\s+association\s*$", re.I), ""),
    (re.compile(r"\s+soccer\s*$", re.I), ""),
]


# ═══════════════════════════════════════════════════════════════
# Team variant extraction  (color / direction / coach / numeral)
# ═══════════════════════════════════════════════════════════════


def extract_team_variant(name: str) -> Optional[str]:
    """Extract the variant that distinguishes squads within the same club.

    Returns a lowercase string identifying the variant, or None.
    Recognised variant types (checked in priority order):
      1. Color      — "blue", "gold", "navy"
      2. Direction   — "north", "south"
      3. Roman/digit — "ii", "3"
      4. Coach name  — "riedell", "davis" (last-name after age token)
    """
    if not name:
        return None

    name_lower = name.lower()
    words = name_lower.split()

    # Strip set must include `'*.,` so trailing markers like "Blue*" /
    # "Bolts'" / "Riedell," don't leak into the variant (color, direction, OR
    # coach branch below — coach_name in extract_distinctions is populated
    # from this function and a leaked marker breaks the distinction-equality
    # gate at game-match time). Mirrors `_tokenize` below — keep all three
    # extract_team_variant copies (here, find_queue_matches.py,
    # game_matcher.py) in sync.
    strip_chars = "-()[]'*.,"

    # 1. Color anywhere in name
    for w in words:
        w_clean = w.strip(strip_chars)
        if w_clean in TEAM_COLORS:
            return w_clean

    # 2. Direction
    for w in words:
        w_clean = w.strip(strip_chars)
        if w_clean in DIRECTION_CANONICAL:
            return DIRECTION_CANONICAL[w_clean]

    # 3. Roman numerals or single digits (I, II, III, IV, V, 1-10)
    roman_match = re.search(r"\b(i{1,3}|iv|v|vi{0,3})\b", name_lower)
    if roman_match:
        return roman_match.group(1)

    # 4. Coach name detection — look for names AFTER the first age/year token
    age_end_pos = -1
    for pattern in _VARIANT_AGE_PATTERNS:
        match = re.search(pattern, name, re.IGNORECASE)
        if match:
            age_end_pos = age_token_span(name, match.start(), match.end())[1]
            break

    if age_end_pos > 0:
        after_age = name[age_end_pos:].strip()
        # Strip trailing region markers in parens: "(CTX)" → ""
        after_age_clean = re.sub(r"\s*\([^)]+\)\s*$", "", after_age).strip()
        for word in after_age_clean.split():
            wc = word.strip(strip_chars).lower()
            if not wc or len(wc) < 3:
                continue
            if wc in NON_COACH_WORDS:
                continue
            if wc in PROGRAM_WORDS:
                continue
            if wc in REGION_CODES_COACH:
                continue
            if wc in VARIANT_PROGRAM_NAMES:
                continue
            if wc in TEAM_COLORS:
                continue
            if wc in DIRECTION_CANONICAL:
                continue
            if wc.isdigit() or re.match(r"^[bug]?\d+", wc):
                continue
            # Looks like a coach name
            return wc

    # 5. Coach name in parentheses: "2014 (Holohan)" (not region codes)
    coach_match = re.search(r"\(([a-z]+)\)\s*$", name_lower)
    if coach_match:
        w = coach_match.group(1)
        if w not in REGION_CODES_COACH and w not in PROGRAM_WORDS and len(w) >= 3:
            return w

    # 6. ALL-CAPS word after year: "2014 THOMPSON"
    caps_match = re.search(r"20\d{2}\s+([A-Z]{4,})\b", name)
    if caps_match:
        w = caps_match.group(1).lower()
        if (
            w not in NON_COACH_WORDS
            and w not in PROGRAM_WORDS
            and w not in REGION_CODES_COACH
            and w not in VARIANT_PROGRAM_NAMES
        ):
            return w

    # 7. Capitalized last word after age portion
    name_parts = name.split()
    if len(name_parts) >= 2:
        last = name_parts[-1]
        lc = last.strip("()[]").lower()
        if (
            last[0].isupper()
            and lc not in TEAM_COLORS
            and lc not in NON_COACH_WORDS
            and lc not in PROGRAM_WORDS
            and lc not in REGION_CODES_COACH
            and lc not in VARIANT_PROGRAM_NAMES
            and lc not in DIRECTION_CANONICAL
            and len(lc) >= 3
            and not re.match(r"^[BG]?\d+", last)
        ):
            return lc

    return None


# ═══════════════════════════════════════════════════════════════
# Tokenization
# ═══════════════════════════════════════════════════════════════


def _tokenize(name: str) -> List[str]:
    """Lowercase tokens, splitting on spaces / hyphens / underscores / dots."""
    if not name:
        return []
    normalized = re.sub(r"[-_./]", " ", name.lower())
    return [w.strip("()[]'*") for w in normalized.split() if w.strip("()[]'*")]


# ═══════════════════════════════════════════════════════════════
# Distinction Extraction  (from find_fuzzy_duplicate_teams.py)
# ═══════════════════════════════════════════════════════════════


def _collapse_age_hyphen(name: str) -> str:
    """Spell "GU-12" and "U-12" the one way the age passes recognise.

    Every tokenizer here splits on the hyphen, so the hyphenated forms arrive as
    a bare "gu"/"u" plus a number: the age passes never see an age, and the
    length-2/3 recovery emits the prefix as a distinction. "LB GU-12 Grey"
    resolved to "grey|gu".
    """
    return re.sub(r"(?<![A-Za-z0-9])([BbGgMmFf]?[Uu])-(?=[0-9]{1,2}(?![0-9]))", r"\1", name or "")


def extract_distinctions(name: str) -> Dict:
    """
    Decompose a team name into every distinguishing feature.

    Returns dict with frozenset / str / tuple values for:
        colors, directions, programs, team_number, location_codes,
        state_codes, squad_words, age_tokens, secondary_nums.

    Two names from the same club are duplicates **only** when every
    extracted distinction matches.
    """
    empty: Dict = {
        "colors": frozenset(),
        "directions": frozenset(),
        "programs": frozenset(),
        "team_number": None,
        "location_codes": frozenset(),
        "state_codes": frozenset(),
        "squad_words": frozenset(),
        "age_tokens": (),
        "secondary_nums": (),
        "coach_name": None,
    }
    if not name:
        return empty

    name = _collapse_age_hyphen(name)
    tokens = _tokenize(name)
    colors: set = set()
    directions: set = set()
    programs: set = set()
    location_codes: set = set()
    state_codes: set = set()
    team_number: Optional[str] = None
    classified: set = set()

    # Pass 1: classify known token types
    for idx, tok in enumerate(tokens):
        if tok in TEAM_COLORS:
            colors.add(tok)
            classified.add(idx)
        elif tok in DIRECTION_CANONICAL:
            directions.add(DIRECTION_CANONICAL[tok])
            classified.add(idx)
        elif tok in PROGRAM_WORDS:
            programs.add(tok)
            classified.add(idx)
        elif tok in LOCATION_CODES:
            location_codes.add(tok)
            classified.add(idx)
        elif tok in NOISE_WORDS:
            classified.add(idx)
        elif tok in US_STATES:
            state_codes.add(tok)
            classified.add(idx)
        elif re.fullmatch(r"(i{1,3}|iv|v|vi{0,3})", tok):
            team_number = tok
            classified.add(idx)
        elif re.fullmatch(r"[1-9]|10", tok):
            team_number = tok
            classified.add(idx)

    # Pass 2: extract canonical age tokens; mask age spans for secondary_nums.
    # Same shape as scripts/find_fuzzy_duplicate_teams.py.extract_distinctions — both
    # must canonicalize so the U-forms and the birth-year forms of the SAME cohort
    # collapse to one key. Note they are not interchangeable across forms: '14U' and
    # 'U14' are u14, while '2012' and "'12" go through the birth-year rule and land on
    # whatever cohort 2012 names this season (u15 in 2026-27).
    age_tokens: list = []
    age_spans: list = []
    for m in AGE_PATTERN.finditer(name):
        canonical = _canonicalize_age_token(m.group(0).lower().strip("'"))
        if canonical is not None:
            age_tokens.append(canonical)
        age_spans.append((m.start(), m.end()))

    # Mask all matched age spans before scanning for secondary numbers — otherwise
    # "14U 2012 Rush Union" would emit '2012' as a spurious secondary_num after
    # matching the first age at position 0.
    secondary_nums: list = []
    if age_spans:
        masked_chars = list(name)
        for start, end in age_spans:
            for i in range(start, min(end, len(masked_chars))):
                masked_chars[i] = " "
        masked = "".join(masked_chars)
        first_end = age_spans[0][1]
        secondary_nums = re.findall(r"\d+", masked[first_end:])

    # Pass 3: classify age/gender combo indices; canonicalize emissions.
    for idx, tok in enumerate(tokens):
        if idx in classified:
            continue
        age_gender = re.fullmatch(
            # The last alternative is the gender-prefixed U-age, "gu12" / "bu08".
            # Without it the token matches nothing here, falls through to Pass 4,
            # and is emitted as a squad word: "LB GU12 Grey" resolved to
            # "grey|gu12", which a reader sees as "LB Gu12 Grey". 5,548 live teams.
            r"(\d{1,4})u?[bgmf]|[bgmf](\d{1,4})u?|u(\d{1,2})[bgmf]|[bgmf]u\d{1,2}",
            tok,
        )
        if age_gender:
            # Pass the original token — the helper distinguishes 4-digit birth year,
            # 2-digit shorthand ('14b' -> birth year 2014, then the season's rule),
            # and U-forms ('u14b' -> U14, which never moves).
            canonical = _canonicalize_age_token(tok)
            if canonical is not None:
                age_tokens.append(canonical)
            classified.add(idx)
        elif re.fullmatch(r"20\d{2}", tok) or re.fullmatch(r"\d{2}/\d{2}", tok):
            classified.add(idx)
        elif re.fullmatch(r"u-?\d{1,2}|\d{1,2}u", tok) and _canonicalize_age_token(tok) is not None:
            classified.add(idx)
        elif re.fullmatch(r"\d+m?", tok):
            classified.add(idx)

    # Pass 4: remaining unclassified → squad words or location codes
    squad_words: set = set()
    for idx, tok in enumerate(tokens):
        if idx in classified or not tok:
            continue
        if not tok.isalpha() and not tok.isdigit() and len(tok) >= 2:
            squad_words.add(tok)
            continue
        if not tok.isalpha():
            continue
        if len(tok) == 1:
            squad_words.add(tok)
        elif 2 <= len(tok) <= 3:
            location_codes.add(tok)
        elif len(tok) >= 4:
            squad_words.add(tok)

    # Normalize: RL alone implies ECNL RL
    if "rl" in programs:
        programs.add("ecnl")

    # Extract coach name via the variant detector
    coach = extract_team_variant(name)
    # Only keep if the variant is a coach name (not a color/direction/numeral
    # already captured above)
    if coach and (
        coach in colors
        or coach in {DIRECTION_CANONICAL.get(coach, "")}
        or re.fullmatch(r"(i{1,3}|iv|v|vi{0,3}|\d{1,2})", coach)
    ):
        coach = None

    return {
        "colors": frozenset(colors),
        "directions": frozenset(directions),
        "programs": frozenset(programs),
        "team_number": team_number,
        "location_codes": frozenset(location_codes),
        "state_codes": frozenset(state_codes),
        "squad_words": frozenset(squad_words),
        "age_tokens": tuple(sorted(set(age_tokens))),
        "secondary_nums": tuple(secondary_nums),
        "coach_name": coach,
    }


# ═══════════════════════════════════════════════════════════════
# Composite distinction resolution
# ═══════════════════════════════════════════════════════════════
#
# resolve_distinction() collapses extract_distinctions() output into a
# single ordered, lowercase string (tokens joined with "|") suitable for
# storing in the teams.distinction column.
#
# Priority order (deterministic): coach | team_number | colors(sorted) |
# directions(sorted) | squad_words(sorted, club-stripped) | program tier |
# length-2/3 alpha-token recovery.
#
# Logic mirrors scripts/dryrun_team_distinction.py:resolve_distinction
# verbatim — that script was the validated reference implementation
# (89.5% coverage, 3.0% live-team collision rate). Keep in sync.

# Generic noise tokens stripped from club_name when computing skip tokens.
# Mirrors scripts/dryrun_team_distinction.py:_CLUB_NOISE.
_CLUB_NOISE = frozenset({
    "fc", "sc", "sa", "ac", "cf", "cd", "fcs", "ysa",
    "soccer", "club", "futbol", "football", "youth", "academy",
    "the", "of", "and", "association",
})

# League-equivalent words excluded from squad-word distinction extraction.
# These live in the `league` column; they are NOT distinctions.
# Named to make purpose explicit and avoid confusion with the canonical
# league enum (see iteration-2 review feedback).
_LEAGUE_DISTINCTION_BLOCKLIST = frozenset({
    "ecnl", "ecnl-rl", "ecrl", "rl", "ga", "npl", "dpl", "dplo",
    "scdsl", "nal", "mlsnext", "mls-next", "next", "ea", "ea2",
    "pre-ecnl", "aspire", "mls", "nl",
})

# Programs that legitimately distinguish squads within the same cohort
# (e.g., a club running Premier and Select tiers in the same age group).
# Excludes league-equivalents — those live in the `league` column.
_PROGRAM_DISTINCTIONS = frozenset({
    "premier", "select", "elite", "classic", "competitive", "comp",
    "recreational", "development", "showcase", "challenge",
    "division", "reserve", "copa", "tal", "stxcl", "fdl", "sccl",
})


def _club_tokens(club_name: Optional[str]) -> set:
    """Lowercase tokens of the club name, minus generic noise.

    Used to strip club-name leakage from distinction emissions
    (e.g. 'Cheshire SA → Cheshire 2009 DPL' should not emit 'cheshire').
    """
    if not club_name:
        return set()
    toks = re.split(r"[\s\-_./]+", club_name.lower())
    out = set()
    for t in toks:
        t = t.strip("()[]'*.,")
        if not t or t in _CLUB_NOISE or len(t) < 2:
            continue
        out.add(t)
    return out


def _club_acronym(club_name: Optional[str]) -> str:
    """First-letter acronym of a club's words (>=3 words), else ''.

    'California Odyssey Soccer Club' -> 'cosc'. Used to drop a club's own
    initials from its distinction — those identify the club, not the squad,
    so they are noise in the composite. Includes noise words (soccer/club) so
    the acronym matches how clubs actually abbreviate themselves. Returns ''
    for <3-word clubs (short acronyms collide too easily to drop safely).
    """
    if not club_name:
        return ""
    words = [
        w.strip("()[]'*.,")
        for w in re.split(r"[\s\-_./]+", club_name.lower())
        if w.strip("()[]'*.,")
    ]
    if len(words) < 3:
        return ""
    return "".join(w[0] for w in words)


def resolve_distinction(
    name: str,
    club_name: Optional[str] = None,
    state_code: Optional[str] = None,
) -> Optional[str]:
    """Composite distinction: ordered concat of every distinguisher.

    Order (deterministic):
      coach | number | colors(sorted) | directions(sorted) |
      squad_words(sorted, club-stripped) | program-tier | length-2/3 recovery
    Joined with '|'. NULL when no distinguishers remain.

    Club-token strip: any squad_word that matches a token of the team's
    own ``club_name`` is dropped (the club extractor sometimes leaves the
    club bleeding into team_name; we don't want that fragment counted as
    a distinction).

    State-token strip: when ``state_code`` is provided, the state's full
    name is also added to the strip set. Disambiguating clubs that share
    a literal name across states (e.g., 'FC Stars' in MA vs NH) live on
    ``state_code`` — distinction should not duplicate that signal.
    """
    if not name:
        return None
    # The length-2/3 recovery below re-splits this same string on hyphens, so the
    # collapse has to happen here too, not only inside extract_distinctions.
    name = _collapse_age_hyphen(name)
    d = extract_distinctions(name)
    parts: List[str] = []

    coach = d.get("coach_name")
    # Coach detector occasionally returns non-alpha tokens (e.g., "ecnl-rl"
    # from a hyphenated tier). Distinction values must be alphanumeric tokens,
    # so require coach to be alpha-only.
    if coach and coach.isalpha():
        parts.append(coach.lower())

    if d.get("team_number"):
        parts.append(str(d["team_number"]).lower())

    colors = sorted(d.get("colors") or [])
    parts.extend(c.lower() for c in colors)

    directions = sorted(d.get("directions") or [])
    parts.extend(dr.lower() for dr in directions)

    club_toks = _club_tokens(club_name)
    # State-name strip: skip tokens that match the team's state full-name.
    # E.g., state_code='NH' → strip {'new', 'hampshire'}.
    if state_code:
        try:
            from src.utils.us_states import STATE_CODE_TO_NAME
            state_full = STATE_CODE_TO_NAME.get(state_code.upper(), "")
            if state_full:
                for tok in state_full.lower().split():
                    if len(tok) >= 2:
                        club_toks.add(tok)
        except ImportError:
            pass

    club_acronym = _club_acronym(club_name)

    squad_words = sorted(d.get("squad_words") or [])
    for sw in squad_words:
        sw_l = sw.lower()
        if sw_l in club_toks:
            continue  # club or state leakage — drop
        if club_acronym and sw_l == club_acronym:
            continue  # club's own initials — identifies the club, not the squad
        parts.append(sw_l)

    # Programs that distinguish squads (Premier / Select / Elite / Classic / Copa / SCCL / ...).
    # Skip league-equivalents (those live in the `league` column).
    programs = sorted(p.lower() for p in (d.get("programs") or []))
    for p in programs:
        if p in _LEAGUE_DISTINCTION_BLOCKLIST:
            continue
        if p in _PROGRAM_DISTINCTIONS:
            parts.append(p)

    # Recover length-2 and length-3 alpha tokens that extract_distinctions
    # misclassifies as location_codes (Pass 4 dump-bucket). Most are real
    # distinguishers (coach initials like 'KH', 'CV', 'NT'; or short squad
    # words like 'Ace'). Filter against the canonical sets so we don't
    # re-introduce noise.
    raw_toks = re.split(r"[\s\-_./]+", (name or "").lower())
    # Strip leading/trailing non-alphanumeric chars that survive the split
    # (apostrophes from "'08/07", commas, parens, etc.).
    raw_toks = [re.sub(r"^[^a-z0-9]+|[^a-z0-9]+$", "", t) for t in raw_toks]
    raw_toks = [t for t in raw_toks if t]
    seen_so_far = set(parts)
    for tok in raw_toks:
        if len(tok) not in (2, 3) or not tok.isalpha():
            continue
        if tok in club_toks:
            continue
        if club_acronym and tok == club_acronym:
            continue  # club's own initials — drop
        if (
            tok in LOCATION_CODES
            or tok in US_STATES
            or tok in NOISE_WORDS
            or tok in TEAM_COLORS
            or tok in DIRECTION_CANONICAL
            or tok in PROGRAM_WORDS
            or tok in _LEAGUE_DISTINCTION_BLOCKLIST
        ):
            continue
        if tok in seen_so_far:
            continue
        if tok in {"the", "and", "for"}:
            continue
        parts.append(tok)
        seen_so_far.add(tok)

    if not parts:
        return None

    # Dedup while preserving order
    seen = set()
    out: List[str] = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return "|".join(out)


def should_skip_pair(name_a: str, name_b: str) -> bool:
    """
    Return True if ANY structural distinction differs — the two names
    represent different squads within the same club and must NOT be merged.
    """
    da = extract_distinctions(name_a)
    db = extract_distinctions(name_b)

    if da["colors"] != db["colors"]:
        return True
    if da["directions"] != db["directions"]:
        return True
    if da["programs"] != db["programs"]:
        return True
    if da["team_number"] != db["team_number"]:
        return True
    if da["location_codes"] != db["location_codes"]:
        return True
    if da["squad_words"] != db["squad_words"]:
        return True
    if da["age_tokens"] != db["age_tokens"]:
        return True
    if da["secondary_nums"] != db["secondary_nums"]:
        return True
    # State codes: skip only if BOTH names contain them and they differ
    if da["state_codes"] and db["state_codes"] and da["state_codes"] != db["state_codes"]:
        return True
    # Coach names: if both present and different → different squads
    if da["coach_name"] and db["coach_name"] and da["coach_name"] != db["coach_name"]:
        return True

    return False


# ═══════════════════════════════════════════════════════════════
# Club name normalization  (from full_club_analysis.py)
# ═══════════════════════════════════════════════════════════════


def normalize_club_for_comparison(club: str) -> str:
    """
    Normalize club name for grouping/comparison.

    Canonicalizes suffix variations so
    "Pride Soccer Club" → "pride sc", "Florida West F.C." → "florida west fc".
    Keeps prefixes like "FC" intact to avoid false matches
    ("FC Arkansas" ≠ "Arkansas SC").
    """
    if not club:
        return ""
    n = club.lower().strip()
    for pattern, replacement in _CLUB_SUFFIX_RE:
        n = pattern.sub(replacement, n)
    return n.strip()


# ═══════════════════════════════════════════════════════════════
# Normalized base name  (for fuzzy scoring)
# ═══════════════════════════════════════════════════════════════


def normalize_name_for_matching(name: str) -> str:
    """
    Strip league markers, gender chars, and normalize age formats for
    fuzzy comparison.  Produces a lowercase string with noise removed but
    club identity preserved.
    """
    if not name:
        return ""
    n = name.lower().strip()

    # Join multi-word compound tokens BEFORE stripping league markers
    # so that "ECNL RL" is recognised as a single unit.
    n = re.sub(r"\becnl[\s-]+rl\b", "ecnl-rl", n)
    n = re.sub(r"\bmls[\s-]+next\b", "mls-next", n)
    n = re.sub(r"\bpre[\s-]+ecnl\b", "pre-ecnl", n)

    # Strip league/tier markers (now includes the joined forms)
    n = re.sub(
        r"\b(ecnl-rl|ecnl rl|ecrl|ecnl|pre-ecnl|pre ecnl|mls-next|mls next|"
        r"mlsnext|ga|rl|npl|dpl|dplo|scdsl|copa|nal)\b",
        " ",
        n,
    )
    # Replace dashes with spaces
    n = re.sub(r"\s*-\s*", " ", n)

    # Normalize age formats — strip gender char, keep number
    n = re.sub(r"\b[bg]\s*(\d{2,4})\b", r"\1", n)
    n = re.sub(r"\b(\d{2,4})\s*[bg]\b", r"\1", n)
    n = re.sub(r"\bu\s*(\d+)\b", r"u\1", n)

    # Remove punctuation (except apostrophes in names like O'Brien)
    n = re.sub(r"[^\w\s']", "", n)

    # Remove standalone gender words
    n = re.sub(r"\b(boys?|girls?|male|female)\b", "", n)

    # Compress whitespace
    n = " ".join(n.split())
    return n


# ═══════════════════════════════════════════════════════════════
# Club extraction from team name
# ═══════════════════════════════════════════════════════════════

# Age/year patterns for splitting club from the rest
_AGE_SPLIT_PATTERNS = [
    r"\bU-?\d{1,2}\b",
    r"\b[BG]?\d{4}[BG]?\b",
    r"\b[BG]\d{2}(?!\d)\b",
    r"\b\d{2}[BG](?!\d)\b",
    r"\b\d{1,2}[Uu]\b",
]

_TRAILING_SUFFIXES = [
    re.compile(s, re.I)
    for s in [
        r"\s+(ECNL-RL|ECNL RL|ECRL)\s*$",
        r"\s+ECNL\s*$",
        r"\s+RL\s*$",
        r"\s+PRE-ECNL\s*$",
        r"\s+PRE\s*$",
        r"\s+COMP\s*$",
        r"\s+GA\s*$",
        r"\s+MLS NEXT\s*$",
        r"\s+ACADEMY\s*$",
        r"\s+SELECT\s*$",
        r"\s+PREMIER\s*$",
        r"\s+ELITE\s*$",
    ]
]


def extract_club_from_team_name(team_name: str) -> Optional[str]:
    """
    Extract club name from a provider team name by splitting on the
    first age/year token and stripping trailing league suffixes.
    """
    if not team_name:
        return None

    name = team_name.strip()
    earliest_pos = len(name)
    for pattern in _AGE_SPLIT_PATTERNS:
        match = re.search(pattern, name, re.IGNORECASE)
        if match:
            earliest_pos = min(earliest_pos, age_token_span(name, match.start(), match.end())[0])

    club = name[:earliest_pos].strip() if earliest_pos < len(name) else name

    for pat in _TRAILING_SUFFIXES:
        club = pat.sub("", club)
    club = club.strip(" -.")

    # Dedup repeated halves ("Kingman SC Kingman SC" → "Kingman SC")
    words = club.split()
    if len(words) >= 4:
        mid = len(words) // 2
        if " ".join(words[:mid]).lower() == " ".join(words[mid : mid * 2]).lower():
            club = " ".join(words[:mid])

    club = " ".join(club.split())
    return club if club and len(club) >= 3 else None


# ═══════════════════════════════════════════════════════════════
# League marker helpers
# ═══════════════════════════════════════════════════════════════


def has_ecnl_rl(name: str) -> bool:
    n = name.lower()
    return " rl" in n or "-rl" in n or "ecnl rl" in n or "ecnl-rl" in n


def has_ecnl_only(name: str) -> bool:
    return "ecnl" in name.lower() and not has_ecnl_rl(name)


def has_protected_division(name: str) -> bool:
    """Names with league-specific division markers should NOT be auto-merged
    across divisions (ECNL ≠ ECNL-RL ≠ MLS NEXT)."""
    n = name.lower()
    return any(kw in n for kw in ("ecnl", "mls next", "mls-next", "ga "))


# ═══════════════════════════════════════════════════════════════
# Inline tests (run via `python -m src.utils.team_name_utils`)
# ═══════════════════════════════════════════════════════════════


if __name__ == "__main__":
    import sys

    print(f"=== _canonicalize_age_token (season CURRENT_YEAR={CURRENT_YEAR}) ===")
    # Season-dependent assertions assume CURRENT_YEAR==2025 (2025-26 soccer season).
    # If run off-season these expectations shift with the helper's birth-year math.
    u14_forms = [
        "2012",
        "'12",
        "12",
        "U14",
        "u-14",
        "14U",
        "14u",
        "14ub",
        "u14b",
        "b2012",
        "2012b",
        "12b",
        "b12",
    ]
    passed = failed = 0
    for tok in u14_forms:
        got = _canonicalize_age_token(tok)
        ok = got == "u14"
        status = "✅" if ok else "❌"
        print(f"  {status} _canonicalize_age_token({tok!r:10}) → {got!r} (expected 'u14')")
        passed += 1 if ok else 0
        failed += 0 if ok else 1

    # U18 remap: U18 and 2007 birth year both merge into U19
    for tok, expected in [("U18", "u19"), ("2007", "u19")]:
        got = _canonicalize_age_token(tok)
        ok = got == expected
        status = "✅" if ok else "❌"
        print(f"  {status} _canonicalize_age_token({tok!r:10}) → {got!r} (expected {expected!r})")
        passed += 1 if ok else 0
        failed += 0 if ok else 1

    # Slash-form: larger 2-digit year (younger cohort) wins, so '10/11 → u15
    for tok, expected in [("10/11", "u15"), ("10", "u16")]:
        got = _canonicalize_age_token(tok)
        ok = got == expected
        status = "✅" if ok else "❌"
        print(f"  {status} _canonicalize_age_token({tok!r:10}) → {got!r} (expected {expected!r})")
        passed += 1 if ok else 0
        failed += 0 if ok else 1

    # Out of range / unrecognized → None
    for tok in ["20U", "5U", "2003", "random", ""]:
        got = _canonicalize_age_token(tok)
        ok = got is None
        status = "✅" if ok else "❌"
        print(f"  {status} _canonicalize_age_token({tok!r:10}) → {got!r} (expected None)")
        passed += 1 if ok else 0
        failed += 0 if ok else 1

    # AGE_PATTERN recognizes both orderings
    checks = [
        ("Phoenix FC 14U Black", "14U"),
        ("Phoenix FC U14 Black", "U14"),
    ]
    for text, expected in checks:
        m = AGE_PATTERN.search(text)
        got = m.group(0) if m else None
        ok = got == expected
        status = "✅" if ok else "❌"
        print(f"  {status} AGE_PATTERN.search({text!r}).group(0) → {got!r} (expected {expected!r})")
        passed += 1 if ok else 0
        failed += 0 if ok else 1

    # extract_team_variant detects coach name after 14U (uses _VARIANT_AGE_PATTERNS)
    got = extract_team_variant("FC Example 14U Riedell")
    ok = got == "riedell"
    status = "✅" if ok else "❌"
    print(f"  {status} extract_team_variant('FC Example 14U Riedell') → {got!r} (expected 'riedell')")
    passed += 1 if ok else 0
    failed += 0 if ok else 1

    # ── resolve_distinction (composite distinction) ──
    # Output order is: coach | number | colors | directions | squad_words(club-stripped) |
    # programs | length-2/3 recovery. Tests below reflect spec-compliant behavior.
    print("\n=== resolve_distinction ===")
    distinction_cases = [
        # (name, club_name, expected)
        ("Almaden FC Mercury 2013 Gold", "Almaden FC", "gold|mercury"),
        # Colors before directions (spec order):
        ("Cleveland Force 2016 Yellow East", "Cleveland Force SC", "yellow|east"),
        # Club-token strip drops "cheshire":
        ("Cheshire Soccer Academy - Cheshire 2009 DPL", "Cheshire Soccer Academy", None),
        # extract_team_variant detects "man" as coach (post-age token); "city" is squad_word:
        ("2014 Man City", "Islandia SC PAL", "man|city"),
        # "united" squad_word, then "challenge" via _PROGRAM_DISTINCTIONS:
        ("CHALLENGE UNITED ECNL RL 2009", "Challenge SC", "united|challenge"),
        # "select" via programs, "lc" via length-2 recovery:
        ("LC Select 2019", "El Paso Premier League", "select|lc"),
        # "gold" color, "premier" via programs:
        ("Phoenix Premier FC U12 Gold", "Phoenix Premier FC", "gold|premier"),
        ("FC Example 14U Riedell", "FC Example", "riedell"),
    ]
    for name, club, expected in distinction_cases:
        got = resolve_distinction(name, club)
        ok = got == expected
        status = "✅" if ok else "❌"
        print(f"  {status} resolve_distinction({name!r}, {club!r}) → {got!r} (expected {expected!r})")
        passed += 1 if ok else 0
        failed += 0 if ok else 1

    print(f"\n{passed} passed, {failed} failed")
    if failed:
        sys.exit(1)
