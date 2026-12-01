"""
Name gates shared by the per-event tournament providers (Soccer Events Group,
Athletes2Events).

Both platforms write the age before the club, glue the gender letter onto the age,
and tell squads of one club apart by colour, direction, squad number, squad code
and tier.  What differs is what each glues together and which tiers it names, so
those are hooks rather than copies: ``pre`` splits a platform's own spellings
before anything is read from a name, and ``extra`` / ``tier_extra`` add the tiers
the shared tier set does not carry.

``extract_team_variant`` is not used here: its coach-name fallback reads a
hyphenated tier such as "ECNL-RL" as a coach name.

``AGE_WORD``, ``begins``, ``initials``, ``squad_numbers`` and ``squad_number_fits`` serve
matchers that split names and compare them their own way.
"""

import re
from typing import Callable, Dict, FrozenSet, Optional, Sequence

from src.models.game_matcher import extract_club_from_team_name
from src.models.squad_name_gates import extract_tier_tokens, tiers_conflict
from src.utils.team_name_utils import extract_distinctions
from src.utils.us_states import STATE_CODE_TO_NAME

# A U-age written with the gender letter glued to either side (GU14, U14G, BU08),
# the number-first form (14U, 14uG), or run into the next token (U15N1).
_GLUED_U_AGE = re.compile(r"\b[BG]?U0?(\d{1,2})(?:[BG]\b|\b|(?=[A-Z]))|\b0?(\d{1,2})U[BG]?\b", re.IGNORECASE)
# Dotted initials ("S.C.", "F.C."): a lone "S" is read as the direction South.
_DOTTED_INITIALS = re.compile(r"\b([A-Z])\.([A-Z])\.?", re.IGNORECASE)
# One tier, several spellings. Left apart, the tier gate reads them as different
# tiers and the squad is created again beside its existing row.
_TIER_SPELLINGS = (
    (re.compile(r"\bgirls\s+academy\b", re.IGNORECASE), "GA"),
    (re.compile(r"\becnl\s*/\s*rl\b", re.IGNORECASE), "ECNL RL"),
    (re.compile(r"\bpre\s*[-/]?\s*(ecnl|ga|mls)\b", re.IGNORECASE), r"Pre-\1"),
)
_LEADING_U_AGE = re.compile(r"^U\d{1,2}\s+", re.IGNORECASE)
# No trailing \b: the gender letter is often glued on ("15/16B").
_TWO_DIGIT_BAND = re.compile(r"\b\d{2}/\d{2}(?!\d)")
_GENDER_WORD = re.compile(r"\b(?:boys?|girls?)\b", re.IGNORECASE)
_NAME_TOKENS = re.compile(r"[\s/\-(),.]+")
# A stored name can end in its state, "KC Athletics U11B (KS)", which names no squad.
_STATE_TAG = re.compile(r"\s*\(\s*([A-Za-z]{2})\s*\)\s*$")
# A squad code such as N1 or S2. U, B and G are left out: U14, B14 and G15 are ages.
_SQUAD_CODE = re.compile(r"^[ac-fh-tv-z]\d{1,2}$")

# Tiers the shared tier set does not carry, named by both platforms. "Pre-ECNL"
# and "Pre-GA" are a club's development squads, "GA Aspire" is Girls Academy's
# second tier, and EA, AD and HD are separate MLS NEXT tiers. Passed explicitly
# rather than defaulted: a tier set that applied itself would widen the gate for
# every provider reading ``squad_name_gates``, not only these two.
TOURNAMENT_TIER_TOKENS = frozenset({"pre", "aspire", "ea", "ad", "hd"})


def canonical_team_name(name: Optional[str], pre: Optional[Callable[[str], str]] = None) -> str:
    """Collapse NBSP, whitespace, dotted initials and tier spellings; write every U-age as ``U<n>``.

    'AFC Union U15G N1' and 'AFC Union U15N1' both become 'AFC Union U15 N1'.
    ``pre`` runs first, for a platform that glues its own marks on ("ECNL2").
    """
    if not name:
        return ""
    text = pre(name) if pre else name
    text = _DOTTED_INITIALS.sub(r"\1\2", " ".join(text.replace("\xa0", " ").split()))
    for pattern, replacement in _TIER_SPELLINGS:
        text = pattern.sub(replacement, text)
    text = _GLUED_U_AGE.sub(lambda m: f" U{int(m.group(1) or m.group(2))} ", text)
    return " ".join(text.split())


def club_from_team_name(name: Optional[str], pre: Optional[Callable[[str], str]] = None) -> Optional[str]:
    """The club a team name names, e.g. 'U12G FC LAKE COUNTY 14/15 SELECT' -> 'FC LAKE COUNTY'."""
    canonical = _LEADING_U_AGE.sub("", canonical_team_name(name, pre))
    stop = len(canonical)
    for pattern in (_TWO_DIGIT_BAND, _GENDER_WORD):
        match = pattern.search(canonical)
        if match:
            stop = min(stop, match.start())
    return extract_club_from_team_name(canonical[:stop].strip() or canonical)


# A word read as an age, not a squad: a U-age (U11, BU9, 12U), a two-digit year or band half
# (15/16B reads as 15 and 16B) or a birth year (B2015). Matched against one word at a time.
AGE_WORD = re.compile(r"[bg]?u?\d{2}u?[bg]?|[bg]?u\d[bg]?|[bg]?(?:19|20)\d{2}[bg]?", re.IGNORECASE | re.ASCII)
# A word of at least this many letters may stand for a longer word it begins ("Prem" for "Premier").
SHORTEST_ABBREVIATION = 4


def begins(short: str, long: str) -> bool:
    """``long`` begins with ``short``, a word long enough to abbreviate it."""
    return len(short) >= SHORTEST_ABBREVIATION and long.startswith(short)


def initials(words: Sequence[str]) -> str:
    return "".join(word[0] for word in words)


_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
# The numeral is ASCII-only: under IGNORECASE alone "İ" and "ı" match "i" and miss the table.
_SQUAD_NUMBER = re.compile(r"(?<![\d/])\b(?:([1-9])|(?a:(iv|i{1,3}))|([1-9])(?:st|nd|rd|th))\b(?![\d/])", re.IGNORECASE)
_BAND = re.compile(r"(?<!\d)(?:20)?\d{2}\s*/\s*(?:20)?\d{2}(?!\d)[bg]?", re.IGNORECASE)


def squad_numbers(text: str) -> FrozenSet[int]:
    """Standalone squad numbers: 2, II and 2ND alike. Ages, years and bands are not squad numbers."""
    return frozenset(
        int(digit or ordinal) if (digit or ordinal) else _ROMAN[roman.lower()]
        for digit, roman, ordinal in _SQUAD_NUMBER.findall(_BAND.sub(" ", text))
    )


def squad_number_fits(number: Optional[int], stored_text: str) -> bool:
    """An unnumbered or first squad fits a stored name with no number or a 1; a later squad needs its own number."""
    stored = squad_numbers(stored_text)
    return number in stored if number and number >= 2 else not stored or 1 in stored


def without_club(name: str, club: Optional[str]) -> str:
    """So a club's own words ("Blue Fire") are not read as squad marks."""
    if not club:
        return name
    return " ".join(re.sub(re.escape(club), " ", name, count=1, flags=re.IGNORECASE).split())


def without_state_tag(name: str) -> str:
    """The name without a trailing state code in brackets; other bracketed letters stay."""
    tag = _STATE_TAG.search(name or "")
    return name[: tag.start()] if tag and tag.group(1).upper() in STATE_CODE_TO_NAME else name


def tier_tokens(name: str, extra: frozenset = frozenset()) -> frozenset:
    """Shared tier tokens plus the provider's own.

    "MLS NEXT AD" names the AD tier, so an explicit AD or HD absorbs the "mls"
    beside it; a bare "MLS NEXT" keeps it and stays apart from either.
    """
    words = {w.lower() for w in _NAME_TOKENS.split(name or "") if w}
    tiers = extract_tier_tokens(name) | (words & extra)
    return tiers - {"mls"} if tiers & {"ad", "hd"} else tiers


def is_boys(gender: Optional[str]) -> bool:
    return (gender or "").upper() in ("M", "MALE", "BOYS", "B")


def squad_marks(
    name: str,
    boys: bool = False,
    tier_extra: frozenset = frozenset(),
    pre: Optional[Callable[[str], str]] = None,
) -> Dict:
    """The parts of a canonical, club-free name that tell two squads of one club apart.

    Girls Academy is a girls league, so on a boys team "GA" is the state of Georgia.
    """
    text = pre(name) if pre else name
    distinctions = extract_distinctions(text)
    tiers = tier_tokens(text, tier_extra)
    return {
        "colors": distinctions["colors"],
        "directions": distinctions["directions"],
        "team_number": distinctions["team_number"],
        "squad_codes": frozenset(t for t in (w.lower() for w in _NAME_TOKENS.split(text)) if _SQUAD_CODE.match(t)),
        "tiers": tiers - {"ga"} if boys else tiers,
    }


def squads_conflict(provider: Dict, candidate: Dict) -> bool:
    """True when the marks say two different squads.

    A squad number or squad code counts only when both names carry one: "FC Pride
    Pre-ECNL" beside "FC Pride Pre-ECNL 2" is not evidence either way to this gate.
    """
    if provider["colors"] != candidate["colors"] or provider["directions"] != candidate["directions"]:
        return True
    if provider["team_number"] and candidate["team_number"] and provider["team_number"] != candidate["team_number"]:
        return True
    if provider["squad_codes"] and candidate["squad_codes"] and provider["squad_codes"] != candidate["squad_codes"]:
        return True
    return tiers_conflict(provider["tiers"], candidate["tiers"])
