"""Whether a GotSport or TGS id linked to a team was handed to a different squad, and the fix a
review card would propose for it.

Clubs re-register squads, and a provider sometimes gives an existing id to another squad, usually
at the Aug 1 rollover. The link keeps filing the new squad's games on last season's team.

Pure: the caller fetches the games, the provider's statements, the candidate teams and the merge
records and passes them in; nothing here reads the database or a provider, and it imports no
database or provider client.

Bands are compared by their younger birth year, never by label: a label cannot tell the two bands
filed under u19 apart. An opponent's band comes from its name only, never its stored age group,
which the imports that mislabel a team also set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Iterable, Mapping, NamedTuple, Optional, Sequence

from src.tournaments.cohort_labels import AGE_RUN, RUN_NUMBER, normalize_label, read_label
from src.utils.second_squad_guard import season_start_for
from src.utils.team_gender import stored_gender
from src.utils.team_name_utils import _UAGE_TOKEN, LEAGUE_PATTERNS
from src.utils.team_utils import calculate_age_group_from_band, extract_band_birth_year

SETTLED, UNSETTLED, NONE, UNEVALUATED = "settled", "unsettled", "none", "unevaluated"
# How a settled id was found: its own name and band, or a clash with another id on the team.
NAME_AND_BAND, CLASH = "name_and_band", "clash"

# The GotSport age lanes' minimum and ratio, counted over distinct fixtures rather than games.
MIN_FIXTURES = 2
RATIO = 3
# The fused-row scan's clash: two or more days the two ids played apart.
MIN_CLASH_DAYS = 2

YOUTH_AGES = range(7, 20)
JOB_ACTORS = frozenset({"pitchrank-bot", "cleany-auto"})
CLEANUP_ACTOR_PREFIX = "team-cleanup:"
PROTECTED_ALIAS_PROVIDERS = frozenset({"modular11", "mlsnext_kitman"})

_COHORT = re.compile(r"^u([0-9]{1,2})$")
_PROVIDER_AGE = re.compile(r"^u-?([0-9]{1,2})$", re.I)
_MLS_NEXT = re.compile(r"(?<![a-z0-9])mls[\s-]*next(?![a-z0-9])", re.I)
_PROTECTED_TOKEN = re.compile(r"(?<![A-Za-z0-9])(?:AD|HD|EA)(?![A-Za-z0-9])", re.I)
_NOT_WORD = re.compile(r"[^0-9a-z]+")
# A U-age written with a space ("GU 18/19", "U 14G"). Joined before a band is read, its range is
# not taken for a pair of birth years; only a B or G may lead it, so the club initials in
# "MK MU 12" are not read as a U-age.
_SPACED_U_AGE = re.compile(r"(?<![A-Za-z0-9])([BG]?U)\s+([0-9]{1,2})([BGMF]?)(?![0-9A-Za-z])", re.I)

_WORD = re.compile(r"[a-z]+")
# Words that name a club's tier, region or format rather than one squad. Compass
# words matter most: "RSL Arizona South" squads all carry "south".
_NOISE = frozenset(
    "boys girls boy girl soccer club academy pre ecnl npl elite premier select the and "
    "north south east west central valley mls next team".split()
)


def squad_words(name: Optional[str], club: Optional[str]) -> set:
    """Words left in a team name once club, ages, years, gender and tier words are removed.

    Words of two letters or fewer go too: they are gender affixes and state codes.
    """
    text = _UAGE_TOKEN.sub(" ", (name or "").lower())
    text = re.sub(r"[0-9]+", " ", text)
    club_words = set(_WORD.findall((club or "").lower()))
    return {w for w in _WORD.findall(text) if len(w) > 2 and w not in _NOISE and w not in club_words}


def league_words(name: Optional[str]) -> frozenset:
    """The words of every league a name states, so the squad-word test can drop them."""
    lowered, words = (name or "").lower(), set()
    for _, pattern in LEAGUE_PATTERNS:
        for match in pattern.finditer(lowered):
            words |= set(re.findall(r"[a-z]+", match.group(0)))
    return frozenset(words)


def cascade_key(game: dict) -> tuple | None:
    """The key trg_propagate_game_exclusion matches on, or None where the trigger never fires.

    Home/away-swapped copies of one fixture share a key.
    """
    home, away = game["home_team_master_id"], game["away_team_master_id"]
    if not home or not away:
        return None
    if home < away:
        return (game["game_date"], home, away, game["home_score"], game["away_score"])
    return (game["game_date"], away, home, game["away_score"], game["home_score"])


def cascade_collisions(to_exclude: list[dict], all_games: list[dict]) -> list[dict]:
    """Games outside to_exclude that the trigger would also exclude."""
    excluding_ids = {g["id"] for g in to_exclude}
    keys = {k for k in map(cascade_key, to_exclude) if k is not None}
    return [g for g in all_games if g["id"] not in excluding_ids and not g["is_excluded"] and cascade_key(g) in keys]


class Side(NamedTuple):
    opponent: Optional[str]
    event: Optional[str]
    own_score: int
    opponent_score: int


def reference_apart(a, b) -> bool:
    """Two sides of one day that the fused-row scan reads as two squads: different opponents,
    different events and different scores."""
    return (
        a.opponent != b.opponent
        and a.event != b.event
        and (a.own_score, a.opponent_score) != (b.own_score, b.opponent_score)
    )


def clash_days(mine, theirs, first: date, last: date, *, reference: bool) -> set:
    """The days two ids on one row played different opponents; `reference` also asks for
    different events and different scores, as the fused-row scan does."""
    days = set()
    for day in mine.keys() & theirs.keys():
        if not first.isoformat() <= day <= last.isoformat():
            continue
        for a in mine[day]:
            for b in theirs[day]:
                if reference_apart(a, b) if reference else a.opponent != b.opponent:
                    days.add(day)
    return days


# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Fixture:
    """One game side filed under a row of the linked team's family (or a candidate's)."""

    game_id: str
    day: str
    side: str
    row: str
    provider_team_id: str
    opponent_row: Optional[str]
    opponent: Optional[str]
    opponent_name: str = ""
    opponent_club: str = ""
    opponent_provider_team_id: str = ""
    own_score: Optional[int] = None
    opponent_score: Optional[int] = None
    event: Optional[str] = None
    match_id: Optional[str] = None
    excluded: bool = False

    @property
    def scored(self) -> bool:
        return self.own_score is not None and self.opponent_score is not None

    def as_game(self) -> dict:
        """The stored row this side belongs to, as the exclusion trigger keys it."""
        home, away = (self.row, self.opponent_row) if self.side == "home" else (self.opponent_row, self.row)
        home_score, away_score = (
            (self.own_score, self.opponent_score) if self.side == "home" else (self.opponent_score, self.own_score)
        )
        return {
            "id": self.game_id,
            "game_date": self.day,
            "home_team_master_id": home,
            "away_team_master_id": away,
            "home_score": home_score,
            "away_score": away_score,
            "is_excluded": self.excluded,
        }


@dataclass(frozen=True)
class Statement:
    """What the provider says about one of its ids now."""

    provider_team_id: str
    read_ok: bool
    name: str = ""
    raw_age: str = ""
    raw_gender: str = ""
    club: str = ""
    club_key: str = ""
    state: str = ""
    tiers: frozenset = frozenset()
    league_words: frozenset = frozenset()
    dated: Optional[str] = None


@dataclass(frozen=True)
class LinkedTeam:
    team_id: str
    family: frozenset
    name: str
    original_name: str = ""
    age_group: str = ""
    gender: str = ""
    state: str = ""
    club: str = ""
    club_key: str = ""
    league_words: frozenset = frozenset()
    provider: str = ""
    provider_team_id: str = ""
    relabel_old_age_group: Optional[str] = None
    alias_providers: frozenset = frozenset()
    owner_hold: Optional[str] = None


@dataclass(frozen=True)
class Candidate:
    """A live team that might be the incoming squad's row."""

    team_id: str
    provider: str
    club_key: str
    gender: str
    state: str
    age_group: str
    name: str
    club: str = ""
    tiers: frozenset = frozenset()
    played_aliases: frozenset = frozenset()
    fixtures: tuple = ()


@dataclass(frozen=True)
class MergeEdge:
    deprecated: str
    survivor: str
    merged_at: str
    actor: str
    reverted_at: Optional[str] = None
    automatic_lane: bool = False


@dataclass(frozen=True)
class Case:
    provider: str
    provider_team_id: str
    team: LinkedTeam
    as_of: date
    fixtures: tuple = ()
    statements: Mapping = field(default_factory=dict)
    pre_read_name: str = ""
    pre_read_league_words: frozenset = frozenset()
    pre_read_club: str = ""
    compound_alias: bool = False
    cross_provider_clash: bool = False

    @property
    def season_start(self) -> date:
        return season_start_for(self.as_of)

    @property
    def season(self) -> int:
        return self.season_start.year

    @property
    def statement(self) -> Optional[Statement]:
        return self.statements.get(self.provider_team_id)

    def fixtures_of(self, provider_team_id: str) -> list:
        return [f for f in self.fixtures if f.provider_team_id == provider_team_id]

    def team_bands(self) -> frozenset:
        return age_group_bands(self.team.relabel_old_age_group or self.team.age_group, self.season)


# --------------------------------------------------------------------------- outputs


@dataclass(frozen=True)
class Decision:
    verdict: str
    reasons: tuple = ()
    moving_id: Optional[str] = None
    path: str = ""
    checks: Mapping = field(default_factory=dict)
    evidence: Mapping = field(default_factory=dict)


@dataclass(frozen=True)
class NewTeam:
    name: str
    age_group: str
    gender: str
    club: str
    state: str


@dataclass(frozen=True)
class MergePath:
    edges: tuple = ()
    first_holder: Optional[str] = None
    reasons: tuple = ()
    revert: Optional[MergeEdge] = None


@dataclass(frozen=True)
class Proposal:
    moving_id: Optional[str] = None
    target: Optional[str] = None
    new_team: Optional[NewTeam] = None
    games: tuple = ()
    hides: tuple = ()
    target_holds: tuple = ()
    rows: frozenset = frozenset()
    collisions: tuple = ()
    rename: Optional[str] = None
    ages_decline: bool = False
    staying_id: Optional[str] = None
    merge_candidates: tuple = ()
    age_restore: Optional[str] = None
    path: MergePath = MergePath()
    freed_by: frozenset = frozenset()
    reasons: tuple = ()


# --------------------------------------------------------------------------- bands


def band_of_age(age: int, season: int) -> int:
    return season - age + 1


def age_group_bands(age_group: Optional[str], season: int) -> frozenset:
    """The bands a stored label names: u19 holds two, the U18 band being filed into it."""
    match = _COHORT.fullmatch((age_group or "").strip().lower())
    if not match:
        return frozenset()
    age = int(match.group(1))
    if age in (18, 19):
        return frozenset({band_of_age(18, season), band_of_age(19, season)})
    return frozenset({band_of_age(age, season)})


def stored_age_bands(age_group: Optional[str], season: int) -> frozenset:
    """A team row's bands, read only from a stored age of u7-u19; anything else gives none."""
    match = _COHORT.fullmatch((age_group or "").strip().lower())
    return age_group_bands(age_group, season) if match and int(match.group(1)) in YOUTH_AGES else frozenset()


def _single_u_age(name: str) -> Optional[int]:
    ages = set()
    for token in _UAGE_TOKEN.finditer(name):
        numbers = re.findall(r"[0-9]{1,2}", token.group(0))
        if len(numbers) != 1:
            return None
        ages.add(int(numbers[0]))
    return ages.pop() if len(ages) == 1 else None


def _join_spaced_u_age(match: re.Match) -> str:
    return "".join(match.groups()) if int(match.group(2)) in YOUTH_AGES else match.group(0)


def name_band(name: Optional[str], season: int, *, u_age_counts: bool) -> Optional[int]:
    """The band a name states, by its younger year: a two-year band always, a U-age only when
    the name was written for `season` (`u_age_counts`), and a lone birth year never, since it
    fits two bands."""
    text = _SPACED_U_AGE.sub(_join_spaced_u_age, name or "")
    younger = extract_band_birth_year(text, current_year=season)
    if younger:
        return younger
    if not u_age_counts:
        return None
    age = _single_u_age(text)
    return band_of_age(age, season) if age in YOUTH_AGES else None


@dataclass(frozen=True)
class NameReading:
    """The bands a name can mean, by younger year. A two-year band or a U-age names one; a lone
    birth year Y names Y and Y + 1, less either band no board holds."""

    bands: frozenset = frozenset()
    unique: bool = False


def _u_age_runs(text: str) -> list:
    """The numbers of each U-age run, read with the label grammar, so a range such as `13/14U` or
    `U13 / 14 / 15` stays one run of several ages rather than being cut to one."""
    return [
        [int(number) for number in RUN_NUMBER.findall(run.group("body"))]
        for run in AGE_RUN.finditer(text)
        if run.group("tail_u") or "u" in run.group("body").lower()
    ]


def read_name_bands(name: Optional[str], season: int, *, u_age_counts: bool) -> NameReading:
    """What a name says about its band, refusing a reading its own labels contradict.

    A U-age is read only for a name written for `season` (`u_age_counts`), and only when the name
    holds exactly one U-age of one number in u7-u19; it must then agree with a two-year band or a
    single birth year in the same name. Every spaced U-age is joined whatever its number, so an
    out-of-range `GU 20` is seen and refused rather than read as a bare 20."""
    text = normalize_label(_SPACED_U_AGE.sub(lambda match: "".join(match.groups()), name or ""))
    runs = _u_age_runs(text) if u_age_counts else []
    age = runs[0][0] if len(runs) == 1 and len(runs[0]) == 1 and runs[0][0] in YOUTH_AGES else None
    years = read_label(text, season=season).birth_years
    band = extract_band_birth_year(text, current_year=season)
    if band:
        if not calculate_age_group_from_band(band, current_year=season):
            return NameReading()
        if runs and (age is None or band_of_age(age, season) != band):
            return NameReading()
        return NameReading(frozenset({band}), True)
    if runs:
        if age is None:
            return NameReading()
        if len(years) == 1 and band_of_age(age, season) not in (min(years), min(years) + 1):
            return NameReading()
        return NameReading(frozenset({band_of_age(age, season)}), True)
    if len(years) == 1:
        year = min(years)
        bands = frozenset(b for b in (year, year + 1) if calculate_age_group_from_band(b, current_year=season))
        return NameReading(bands, False)
    return NameReading()


def mismatches(reading: NameReading, team_bands: frozenset) -> bool:
    """Whether the name states a band and none of its possible bands is one of the team's."""
    return bool(reading.bands) and bool(team_bands) and not reading.bands & team_bands


def _played(fixture: Fixture, as_of: date) -> bool:
    return fixture.scored and not fixture.excluded and fixture.day <= as_of.isoformat()


def fixture_bands(fixtures: Iterable[Fixture], first: date, last: date, season: int) -> dict:
    """(day, merge-resolved opponent) -> the opponent's band, one entry per distinct fixture.

    An opponent's name is today's, so a U-age in it counts only for games of `season`."""
    season_start = date(season, 8, 1).isoformat()
    bands = {}
    for f in fixtures:
        if not (first.isoformat() <= f.day <= last.isoformat()) or not _played(f, last):
            continue
        band = name_band(f.opponent_name, season, u_age_counts=f.day >= season_start)
        if band is not None:
            bands.setdefault((f.day, f.opponent), band)
    return bands


def count_votes(bands: Mapping, for_a: frozenset, for_b: frozenset) -> tuple:
    """Distinct fixtures voting for either set of bands."""
    a = sum(1 for band in bands.values() if band in for_a)
    b = sum(1 for band in bands.values() if band in for_b)
    return a, b


def season_band(bands: Mapping) -> Optional[int]:
    """The band at least MIN_FIXTURES fixtures vote for, at RATIO:1 over all other bands together."""
    tally = {}
    for band in bands.values():
        tally[band] = tally.get(band, 0) + 1
    total = sum(tally.values())
    for band, n in tally.items():
        if n >= MIN_FIXTURES and n >= RATIO * (total - n):
            return band
    return None


def switch_votes(
    fixtures: Iterable[Fixture], provider_team_id: str, family: frozenset, team_bands: frozenset, season: int
) -> tuple:
    """(fixtures voting for the team's bands, fixtures voting for every other band): last season's
    distinct fixtures of `provider_team_id` filed under any row of `family`."""
    own = [f for f in fixtures if f.row in family and f.provider_team_id == provider_team_id]
    bands = fixture_bands(own, date(season - 1, 8, 1), date(season, 7, 31), season)
    return count_votes(bands, team_bands, frozenset(set(bands.values()) - team_bands))


def has_switched(reading: NameReading, team_bands: frozenset, votes: tuple) -> bool:
    """Whether the id now names another band and last season played the team's band, at least
    MIN_FIXTURES fixtures at RATIO:1 over every other band together."""
    for_team, other = votes
    return mismatches(reading, team_bands) and for_team >= MIN_FIXTURES and for_team >= RATIO * other


def _season_windows(case: Case) -> tuple:
    start = case.season_start
    previous = date(start.year - 1, 8, 1)
    return (start, case.as_of), (previous, date(start.year, 7, 31))


# --------------------------------------------------------------------------- names


def fold_name(name: Optional[str], *clubs: Optional[str]) -> str:
    """A name case- and punctuation-folded, less the first club prefix it starts with."""
    text = " ".join(_NOT_WORD.sub(" ", (name or "").lower()).split())
    for club in clubs:
        prefix = " ".join(_NOT_WORD.sub(" ", (club or "").lower()).split())
        if prefix and text.startswith(prefix + " "):
            return text[len(prefix) + 1 :]
    return text


def different_squad(
    name_a: Optional[str],
    name_b: Optional[str],
    clubs: Iterable[Optional[str]] = (),
    league_words: Iterable[str] = (),
) -> Optional[bool]:
    """True when two names' squad words share none, False when they share one, None when either
    has none to compare."""
    club_text = " ".join(c or "" for c in clubs)
    dropped = set(league_words)
    a = squad_words(name_a, club_text) - dropped
    b = squad_words(name_b, club_text) - dropped
    if not a or not b:
        return None
    return not (a & b)


def provider_age(raw: Optional[str]) -> Optional[int]:
    match = _PROVIDER_AGE.fullmatch((raw or "").strip())
    return int(match.group(1)) if match else None


def protected_reason(alias_providers: Iterable[str], names: Iterable[Optional[str]]) -> Optional[str]:
    """Why an MLS NEXT, Homegrown, Academy or Elite Academy squad is left to the owner, or None.

    An ordinary ECNL or ECNL RL name is not protected here."""
    providers = sorted(set(alias_providers) & PROTECTED_ALIAS_PROVIDERS)
    if providers:
        return f"carries a {providers[0]} alias"
    for name in names:
        if _MLS_NEXT.search(name or ""):
            return f"{name!r} names MLS NEXT"
        token = _PROTECTED_TOKEN.search(name or "")
        if token:
            return f"{name!r} names {token.group(0).upper()}"
    return None


def provider_band(statement: Statement, provider: str, season: int) -> tuple:
    """(band, why not) for the provider's current statement: the band its name states, or for
    GotSport its age, agreeing where both state one."""
    from_name = name_band(statement.name, season, u_age_counts=True)
    age = provider_age(statement.raw_age) if provider == "gotsport" else None
    from_age = band_of_age(age, season) if age in YOUTH_AGES else None
    if from_name is not None and from_age is not None and from_name != from_age:
        return None, "the provider's name and age state different bands"
    band = from_name if from_name is not None else from_age
    return band, ("" if band is not None else "the provider states no band")


# --------------------------------------------------------------------------- the case


def _sides(fixtures: Iterable[Fixture], as_of: date) -> dict:
    played = {}
    for f in fixtures:
        if _played(f, as_of):
            played.setdefault(f.day, []).append(Side(f.opponent, f.event, f.own_score, f.opponent_score))
    return played


def _opponents_apart(a: Fixture, b: Fixture, season: int, season_start: str) -> bool:
    """Two opponents of one day are told apart by club or by band; unknown says nothing."""
    if a.opponent_club and b.opponent_club and a.opponent_club != b.opponent_club:
        return True
    band_a = name_band(a.opponent_name, season, u_age_counts=a.day >= season_start)
    band_b = name_band(b.opponent_name, season, u_age_counts=b.day >= season_start)
    return band_a is not None and band_b is not None and band_a != band_b


def two_squad_days(case: Case, mine: str, theirs: str, first: date, last: date) -> set:
    """Reference clash days between two ids, kept only where the two opponents are known apart by
    club or by band."""
    window = (first.isoformat(), last.isoformat())
    fx_mine = [f for f in case.fixtures_of(mine) if window[0] <= f.day <= window[1] and _played(f, last)]
    fx_theirs = [f for f in case.fixtures_of(theirs) if window[0] <= f.day <= window[1] and _played(f, last)]
    season_start = case.season_start.isoformat()
    return {
        a.day
        for a in fx_mine
        for b in fx_theirs
        if a.day == b.day and reference_apart(a, b) and _opponents_apart(a, b, case.season, season_start)
    }


def _other_ids(case: Case) -> list:
    """The provider's other ids on T. A side with no id is left out: it names no registration, and
    read as one it would clash with every game the id played that day."""
    return sorted({f.provider_team_id for f in case.fixtures if f.provider_team_id not in ("", case.provider_team_id)})


def played_since_aug_1(case: Case, provider_team_id: str) -> bool:
    """Whether the id has a scored, unexcluded game from Aug 1 through the case date."""
    start = case.season_start.isoformat()
    return any(_played(f, case.as_of) and f.day >= start for f in case.fixtures_of(provider_team_id))


def case_name(case: Case) -> tuple:
    """The provider's name for the id and its league words: the read statement's, or the logged
    one before a read."""
    statement = case.statement
    if statement is not None and statement.read_ok and statement.name:
        return statement.name, statement.league_words
    return case.pre_read_name, case.pre_read_league_words


def names_other_squad(case: Case) -> bool:
    """Whether the provider's name for the id, read or logged, shares no squad word with T's name,
    both having squad words to compare."""
    name, words = case_name(case)
    clubs = (case.team.club, case.statement.club if case.statement else case.pre_read_club)
    return different_squad(name, case.team.name, clubs, set(words) | set(case.team.league_words)) is True


def raise_case(case: Case) -> bool:
    """Whether the id is worth a card: its provider name names another squad, it clashed with
    another of the provider's ids on T since Aug 1, or T was relabelled younger since then.

    An id with no game since Aug 1 raises nothing unless T was relabelled."""
    if case.team.relabel_old_age_group:
        return True
    if not played_since_aug_1(case, case.provider_team_id):
        return False
    if names_other_squad(case):
        return True
    this_season = (case.season_start, case.as_of)
    mine = _sides(case.fixtures_of(case.provider_team_id), case.as_of)
    return any(
        clash_days(mine, _sides(case.fixtures_of(other), case.as_of), *this_season, reference=True)
        for other in _other_ids(case)
    )


def _name_and_band_checks(case: Case, band: Optional[int]) -> tuple:
    """(each check of the name-and-band path, the vote counts behind them)."""
    statement = case.statement
    team_bands = case.team_bands()
    clubs = (case.team.club, statement.club)
    words = set(statement.league_words) | set(case.team.league_words)
    now, before = _season_bands(case, case.provider_team_id)
    provider_bands = frozenset({band}) if band is not None else frozenset()
    now_p, now_t = count_votes(now, provider_bands, team_bands)
    before_p, before_t = count_votes(before, provider_bands, team_bands)
    checks = {
        "provider_states_band": band is not None,
        "band_differs": band is not None and band not in team_bands,
        "squad_words_differ": different_squad(statement.name, case.team.name, clubs, words) is True,
        "this_season_minimum": now_p + now_t >= MIN_FIXTURES,
        "this_season_none_for_team": now_t == 0,
        "last_season_minimum": before_p + before_t >= MIN_FIXTURES,
        "last_season_ratio": before_t >= RATIO * before_p,
    }
    return checks, (now_p, now_t, before_p, before_t)


def _season_bands(case: Case, provider_team_id: str) -> tuple:
    """(this season's, last season's) distinct fixtures -> opponent band, for one id."""
    (this_first, this_last), (last_first, last_last) = _season_windows(case)
    fixtures = case.fixtures_of(provider_team_id)
    return (
        fixture_bands(fixtures, this_first, this_last, case.season),
        fixture_bands(fixtures, last_first, last_last, case.season),
    )


def stepped_band(case: Case, provider_team_id: str) -> bool:
    """Whether the id's opponents sat in T's band last season and in another band since Aug 1."""
    now, before = _season_bands(case, provider_team_id)
    band_now, band_before = season_band(now), season_band(before)
    team_bands = case.team_bands()
    return band_before in team_bands and band_now is not None and band_now not in team_bands


def pair_moving_id(case: Case, a: str, b: str) -> tuple:
    """(the id that moved, why not) for two ids that clashed on T."""
    for pid in (a, b):
        now, before = _season_bands(case, pid)
        if len(now) < MIN_FIXTURES or len(before) < MIN_FIXTURES:
            return None, f"{pid} has too few band-named fixtures in one season to place it"
    stepped = [pid for pid in (a, b) if stepped_band(case, pid)]
    if len(stepped) == 1:
        return stepped[0], ""
    if len(stepped) == 2:
        return None, "both ids stepped to another band"
    own = case.team.provider_team_id if case.team.provider == case.provider else ""
    if own in (a, b):
        return (b if own == a else a), ""
    return None, "neither id stepped and neither is the team's own registration"


def _named_differently(one: Statement, other: Statement) -> bool:
    """Both registrations named, and named apart by name, age or gender."""
    if not one.name or not other.name:
        return False
    return (
        fold_name(one.name) != fold_name(other.name)
        or provider_age(one.raw_age) != provider_age(other.raw_age)
        or stored_gender(one.raw_gender) != stored_gender(other.raw_gender)
    )


def _hold_reasons(case: Case, statement: Statement, band: Optional[int]) -> list:
    """Why the evidence about `statement`'s registration is left to the owner."""
    team = case.team
    team_bands = case.team_bands()
    reasons = []
    own_band = name_band(team.name, case.season, u_age_counts=False)
    original_band = name_band(team.original_name, case.season, u_age_counts=False)
    if band is not None and own_band == band and band not in team_bands:
        reasons.append("the team's own name states the provider's band")
    if own_band is not None and original_band is not None and own_band != original_band:
        reasons.append("the team's current and original names state different bands")
    age = provider_age(statement.raw_age)
    if age is not None and age not in YOUTH_AGES:
        reasons.append(f"the provider's age U{age} is outside u7-u19")
    if not statement.name:
        reasons.append("the provider gives no name")
    if stored_gender(statement.raw_gender) is None:
        reasons.append(f"the provider's gender is {statement.raw_gender or 'missing'}")
    if team.owner_hold:
        reasons.append(f"held by the owner: {team.owner_hold}")
    protected = protected_reason(team.alias_providers, (team.name, team.original_name, statement.name))
    if protected:
        reasons.append(f"protected: {protected}")
    if statement.club_key and team.club_key and statement.club_key != team.club_key:
        reasons.append("the provider's club differs from the team's")
    if statement.state and team.state and statement.state.upper() != team.state.upper():
        reasons.append("the provider's state differs from the team's")
    if case.compound_alias:
        reasons.append("the id sits in a compound alias")
    if case.cross_provider_clash:
        reasons.append("the clash is between ids of different providers")
    season_end = date(case.season + 1, 7, 31).isoformat()
    if not statement.dated or not case.season_start.isoformat() <= statement.dated <= season_end:
        reasons.append("the provider's statement is not dated by a game this season")
    return reasons


def decide(case: Case) -> Decision:
    """Settled, unsettled with its reasons, none, or unevaluated when a provider read this needs
    failed or never ran, for one id on one team.

    The target and the merge path can still unsettle a settled decision (:func:`evaluate`), and
    so can other cases' claims (:func:`reconcile_claims`)."""
    statement = case.statement
    if statement is not None and not statement.read_ok:
        return Decision(UNEVALUATED, ("the provider read failed",))
    if not raise_case(case):
        return Decision(NONE)
    if statement is None:
        return Decision(UNEVALUATED, ("the provider was not read",))
    band, no_band = provider_band(statement, case.provider, case.season)
    checks, votes = _name_and_band_checks(case, band)
    reasons = _hold_reasons(case, statement, band)
    evidence = {"provider_band": band, "votes": votes}

    if all(checks.values()):
        path, moving = NAME_AND_BAND, case.provider_team_id
    else:
        path, moving = "", None
        this_season = (case.season_start, case.as_of)
        for other in _other_ids(case):
            days = two_squad_days(case, case.provider_team_id, other, *this_season)
            checks[f"two_clash_days:{other}"] = len(days) >= MIN_CLASH_DAYS
            if len(days) < MIN_CLASH_DAYS:
                continue
            other_statement = case.statements.get(other)
            if other_statement is None or not other_statement.read_ok:
                return Decision(
                    UNEVALUATED,
                    (f"the provider read of {other} failed or never ran",),
                    checks=checks,
                    evidence={"needs_read": other},
                )
            checks[f"named_differently:{other}"] = _named_differently(statement, other_statement)
            if not checks[f"named_differently:{other}"]:
                continue
            moved, why = pair_moving_id(case, case.provider_team_id, other)
            checks[f"moving_id_found:{other}"] = moved is not None
            if moved is None:
                reasons.append(why)
                continue
            if moving is not None and moving != moved:
                reasons.append("two ids on the team both qualify")
            path, moving = CLASH, moved
            evidence["pair"] = (case.provider_team_id, other)
        if moving is None:
            failed = [name for name, ok in checks.items() if not ok]
            reasons.append(f"the evidence does not settle it: {', '.join(failed)}" if failed else no_band)
        elif moving != case.provider_team_id:
            moving_statement = case.statements[moving]
            moving_band, _ = provider_band(moving_statement, case.provider, case.season)
            reasons += [
                f"{moving}: {why}" for why in _hold_reasons(case, moving_statement, moving_band) if why not in reasons
            ]

    if reasons:
        return Decision(UNSETTLED, tuple(reasons), moving, path, checks, evidence)
    return Decision(SETTLED, (), moving, path, checks, evidence)


# --------------------------------------------------------------------------- the fix


def _staying_fixtures(candidate: Candidate, moving_this_week: frozenset) -> tuple:
    """The candidate's fixtures once the ids carded to leave it this week have taken theirs."""
    return tuple(f for f in candidate.fixtures if f.provider_team_id not in moving_this_week)


def _candidate_clashes(fixtures: Sequence[Fixture], moving: Sequence[Fixture], moving_id: str, since: str) -> bool:
    """Whether the candidate played the moving id, or another game on a day the moving id played."""
    by_day = {}
    for f in moving:
        by_day.setdefault(f.day, []).append(f)
    for f in fixtures:
        if f.day < since or f.excluded:
            continue
        if f.opponent_provider_team_id == moving_id:
            return True
        if f.day in by_day and all(_same_game(m, f) is None for m in by_day[f.day]):
            return True
    return False


def propose_target(
    case: Case,
    moving_id: str,
    band: int,
    candidates: Iterable[Candidate],
    moving_this_week: frozenset = frozenset(),
) -> tuple:
    """(target team id, new team, why unsettled) for the incoming squad.

    The caller leaves out candidates created after the case's as-of time."""
    team, statement = case.team, case.statements[moving_id]
    gender = stored_gender(statement.raw_gender)
    since = case.season_start.isoformat()
    moving = [f for f in case.fixtures_of(moving_id) if f.day >= since and _played(f, case.as_of)]
    wanted = fold_name(statement.name, statement.club, team.club)
    matches = []
    for c in candidates:
        if c.team_id in team.family or c.provider != case.provider:
            continue
        if not team.club_key or c.club_key != team.club_key or c.gender != gender:
            continue
        if (c.state or "").upper() != (team.state or "").upper():
            continue
        if band not in age_group_bands(c.age_group, case.season):
            continue
        if fold_name(c.name, c.club, statement.club, team.club) != wanted or c.tiers != statement.tiers:
            continue
        if c.played_aliases - {moving_id} - moving_this_week:
            continue
        if _candidate_clashes(_staying_fixtures(c, moving_this_week), moving, moving_id, since):
            continue
        matches.append(c.team_id)
    if len(matches) == 1:
        return matches[0], None, ""
    if matches:
        return None, None, f"{len(matches)} existing teams fit the incoming squad"
    if not team.state:
        return None, None, "no existing team fits and the team has no state for a new one"
    age_group = calculate_age_group_from_band(band, current_year=case.season)
    if age_group is None:
        return None, None, "the provider's band is outside the youth groups"
    return None, NewTeam(statement.name, age_group.lower(), gender or "", team.club, team.state), ""


def propose_games(case: Case, moving_id: str, stepped: bool, staying_id: Optional[str]) -> tuple:
    """(scored fixtures to move, unscored fixtures to hide, why unsettled).

    This season's played fixtures move and its unscored ones, upcoming included, are hidden. A
    stepped id whose games since Aug 1 mix in T's band is unsettled.
    The season before moves only for an id that kept its band, and only when that season shows
    the two ids apart and the id's opponents then sat in the band it plays now."""
    (this_first, this_last), (last_first, last_last) = _season_windows(case)
    fixtures = case.fixtures_of(moving_id)

    def visible(first: date, last: date) -> list:
        return [f for f in fixtures if first.isoformat() <= f.day <= last.isoformat() and not f.excluded]

    moves = [f for f in visible(this_first, this_last) if f.scored]
    hides = [f for f in fixtures if f.day >= this_first.isoformat() and not f.scored and not f.excluded]
    team_bands = case.team_bands()
    now, before = _season_bands(case, moving_id)
    if stepped:
        if any(band in team_bands for band in now.values()):
            return (), (), "the id's games since Aug 1 mix in the team's own band"
        return tuple(moves), tuple(hides), ""
    if staying_id is None:
        return tuple(moves), tuple(hides), ""
    last_season = visible(last_first, last_last)
    apart = two_squad_days(case, moving_id, staying_id, last_first, last_last)
    head_to_head = any(f.opponent_provider_team_id == staying_id and f.scored for f in last_season)
    band_now = season_band(now)
    if (apart or head_to_head) and band_now is not None and season_band(before) == band_now:
        moves += [f for f in last_season if f.scored]
        hides += [f for f in last_season if not f.scored]
    return tuple(moves), tuple(hides), ""


def match_id_from_uid(provider: str, game_uid: Optional[str]) -> Optional[str]:
    """GotSport's repeat-day match id: the fifth field of a game_uid, when it is one.

    The importer suffixes a GotSport uid with the schedule id only on a day the same two teams
    met twice; a conflict path suffixes an age label instead, which is no match id."""
    parts = (game_uid or "").split(":")
    if provider != "gotsport" or len(parts) != 5:
        return None
    return parts[4] if re.fullmatch(r"[0-9]+", parts[4]) else None


def _same_game(a: Fixture, b: Fixture) -> Optional[bool]:
    """True for one game stored twice, False for one fixture stored with two scores, None for two
    different fixtures."""
    if a.match_id and b.match_id:
        if a.match_id != b.match_id:
            return None
    elif a.day != b.day or a.opponent != b.opponent:
        return None
    return (a.own_score, a.opponent_score) == (b.own_score, b.opponent_score)


def propose_hides(
    moves: Sequence[Fixture],
    hides: Sequence[Fixture],
    target_fixtures: Sequence[Fixture],
    cascade_games: Sequence[dict],
) -> tuple:
    """(moves left, hides, the target's copies, raw rows holding the games, collisions, why
    unsettled).

    A game the target or a row merged into it already shows stays there, and T's copy is hidden
    instead of moved; a hidden copy on the target does not count. Every hide is checked against
    what the exclusion trigger would also hide."""
    shown = [t for t in target_fixtures if not t.excluded]
    left, held, copies_held, problems = [], [], [], []
    for f in moves:
        copies = [t for t in shown if _same_game(f, t) is not None]
        if any(_same_game(f, t) is False for t in copies):
            problems.append(f"{f.day}: the target holds this fixture with another score")
        elif copies:
            held.append(f)
            copies_held.append(copies[0])
        else:
            left.append(f)
    hidden = list(hides) + held
    collisions = cascade_collisions([f.as_game() for f in hidden], list(cascade_games))
    if collisions:
        problems.append(f"hiding would also hide {len(collisions)} other game(s)")
    rows = frozenset(f.row for f in list(moves) + list(hides))
    return (
        tuple(left),
        tuple(hidden),
        tuple(copies_held),
        rows,
        tuple(g["id"] for g in collisions),
        "; ".join(problems),
    )


def similar_names(a: str, b: str) -> bool:
    """Folded names that are equal, or where one is the other with words added after it: a
    copied name can carry a suffix, and folding absorbs a change of format."""
    if not a or not b:
        return False
    shorter, longer = sorted((a, b), key=len)
    return longer == shorter or longer.startswith(shorter + " ")


def propose_rename(case: Case, moving_id: str) -> tuple:
    """(new name, ages decline, staying registration) for T after the move.

    Only when T wears the moving id's name: renamed to the one staying registration whose
    provider name is known and that played this season, otherwise an ages Don't apply so the age
    lanes do not relabel T from the moved squad's name."""
    team = case.team
    moving = case.statements.get(moving_id)
    staying = [
        s
        for pid, s in sorted(case.statements.items())
        if pid != moving_id and s.read_ok and s.name and played_since_aug_1(case, pid)
    ]
    staying_id = staying[0].provider_team_id if len(staying) == 1 else None
    if moving is None or not similar_names(
        fold_name(team.name, team.club), fold_name(moving.name, moving.club, team.club)
    ):
        return None, False, staying_id
    if len(staying) == 1:
        return staying[0].name, False, staying_id
    return None, True, staying_id


def find_merge_candidates(case: Case, candidates: Iterable[Candidate]) -> tuple:
    """Live rows outside T that look like T's own squad playing this season on an id of its own."""
    team, season = case.team, case.season
    bands = case.team_bands()
    names = {fold_name(n, team.club) for n in (team.name, team.original_name) if n}
    since = case.season_start.isoformat()
    return tuple(
        sorted(
            c.team_id
            for c in candidates
            if c.team_id not in team.family
            and team.club_key
            and c.club_key == team.club_key
            and c.gender == team.gender
            and age_group_bands(c.age_group, season) & bands
            and fold_name(c.name, c.club, team.club) in names
            and any(f.day >= since and f.scored for f in c.fixtures)
        )
    )


def is_job(edge: MergeEdge) -> bool:
    return edge.actor in JOB_ACTORS or (edge.actor.startswith(CLEANUP_ACTOR_PREFIX) and edge.automatic_lane)


def _active(edge: MergeEdge, as_of: str) -> bool:
    return edge.merged_at[:10] <= as_of and (edge.reverted_at is None or edge.reverted_at[:10] > as_of)


def merge_path(case: Case, moving_id: str, edges: Iterable[MergeEdge]) -> MergePath:
    """How the id reached T as of the case date: a direct link, or the merges from the row that
    held it first.

    `edges` are merge actions with their own endpoints and actors, not the merge map's current
    survivor, which a later merge rewrites. The merge records do not say which alias a merge
    moved, so the row that first held the id is the one carrying the id's games under its own
    raw id before that row's merge."""
    as_of = case.as_of.isoformat()
    team = case.team.team_id
    first_games = {}
    for f in case.fixtures_of(moving_id):
        first_games[f.row] = min(first_games.get(f.row, f.day), f.day)
    onward = {}
    for edge in sorted(edges, key=lambda e: e.merged_at):
        if _active(edge, as_of):
            onward[edge.deprecated] = edge

    def chain(row):
        hops, seen = [], set()
        while row != team and row in onward and row not in seen:
            seen.add(row)
            hops.append(onward[row])
            row = onward[row].survivor
        return hops if row == team else None

    holders = []
    for row, first in first_games.items():
        hops = chain(row)
        if row != team and hops and first < hops[0].merged_at[:10]:
            holders.append((first, row, hops))
    if not holders:
        if team in first_games:
            return MergePath()
        return MergePath(reasons=("the id's path to the team cannot be traced",))
    _, first_holder, hops = min(holders)
    reasons = tuple(f"merge by {e.actor} on {e.merged_at[:10]} is in the id's path" for e in hops if not is_job(e))
    revert = None
    for edge in hops:
        start = season_start_for(date.fromisoformat(edge.merged_at[:10]))
        end = min(date(start.year + 1, 7, 31), date.fromisoformat(edge.merged_at[:10]))
        others = [pid for pid in _other_ids(case) if pid != moving_id]
        if any(two_squad_days(case, moving_id, other, start, end) for other in others):
            revert = edge
            break
    return MergePath(tuple(hops), first_holder, reasons, revert)


def evaluate(
    case: Case,
    candidates: Iterable[Candidate] = (),
    edges: Iterable[MergeEdge] = (),
    cascade_games: Sequence[dict] = (),
    moving_this_week: frozenset = frozenset(),
) -> tuple:
    """(decision, proposal) for one case: the rule, then the fix a card would propose, whose
    problems unsettle a settled decision. A merge in the id's path that was wrong when it was made
    is proposed for revert instead of a split."""
    decision = decide(case)
    if decision.verdict in (NONE, UNEVALUATED) or decision.moving_id is None:
        return decision, Proposal(reasons=decision.reasons)
    candidates = list(candidates)
    moving_id = decision.moving_id
    statement = case.statements[moving_id]
    band, _ = provider_band(statement, case.provider, case.season)
    reasons = list(decision.reasons)
    path = merge_path(case, moving_id, edges)
    reasons += list(path.reasons)
    if path.revert is not None:
        proposal = Proposal(
            moving_id=moving_id,
            age_restore=case.team.relabel_old_age_group,
            path=path,
            reasons=tuple(dict.fromkeys(reasons)),
        )
        if proposal.reasons and decision.verdict == SETTLED:
            decision = replace(decision, verdict=UNSETTLED, reasons=proposal.reasons)
        return decision, proposal

    if decision.path == CLASH:
        a, b = decision.evidence["pair"]
        staying_id, stepped = (b if moving_id == a else a), stepped_band(case, moving_id)
    else:
        staying_id, stepped = None, True
    target, new_team, why = (None, None, "the provider states no band")
    if band is not None:
        target, new_team, why = propose_target(case, moving_id, band, candidates, moving_this_week)
    if why:
        reasons.append(why)
    moves, hides, why = propose_games(case, moving_id, stepped, staying_id)
    if why:
        reasons.append(why)
    chosen = next((c for c in candidates if c.team_id == target), None)
    target_fixtures = _staying_fixtures(chosen, moving_this_week) if chosen else ()
    moves, hides, held, rows, collisions, why = propose_hides(moves, hides, target_fixtures, cascade_games)
    if why:
        reasons.append(why)
    rename, decline, staying_registration = propose_rename(case, moving_id)
    proposal = Proposal(
        moving_id=moving_id,
        target=target,
        new_team=new_team,
        games=tuple(f.game_id for f in moves),
        hides=tuple(f.game_id for f in hides),
        target_holds=tuple(f.game_id for f in held),
        rows=rows,
        collisions=collisions,
        rename=rename,
        ages_decline=decline,
        staying_id=staying_registration,
        merge_candidates=find_merge_candidates(case, candidates),
        age_restore=case.team.relabel_old_age_group,
        path=path,
        freed_by=(chosen.played_aliases - {moving_id}) & moving_this_week if chosen else frozenset(),
        reasons=tuple(dict.fromkeys(reasons)),
    )
    if proposal.reasons and decision.verdict == SETTLED:
        decision = replace(decision, verdict=UNSETTLED, reasons=proposal.reasons)
    return decision, proposal


def unsettle(decision: Decision, proposal: Proposal, *why: str) -> tuple:
    """(decision, proposal) with `why` added to the proposal's reasons, a settled decision
    unsettled by them."""
    proposal = replace(proposal, reasons=tuple(dict.fromkeys(proposal.reasons + why)))
    if decision.verdict == SETTLED:
        decision = replace(decision, verdict=UNSETTLED, reasons=proposal.reasons)
    return decision, proposal


def reconcile_claims(results: Sequence[tuple]) -> list:
    """Unsettle settled cases that compete: two ids on one team both qualifying, or two cases
    picking one existing target. `results` holds (case, decision, proposal)."""
    by_team, by_target = {}, {}
    for i, (case, decision, proposal) in enumerate(results):
        if decision.verdict != SETTLED:
            continue
        by_team.setdefault(case.team.team_id, set()).add(proposal.moving_id)
        if proposal.target:
            by_target.setdefault(proposal.target, set()).add(i)
    out = []
    for case, decision, proposal in results:
        why = []
        if decision.verdict == SETTLED and len(by_team.get(case.team.team_id, ())) > 1:
            why.append("two ids on the team both qualify")
        if decision.verdict == SETTLED and proposal.target and len(by_target[proposal.target]) > 1:
            why.append("another case picks the same target")
        if why:
            decision, proposal = unsettle(decision, proposal, *why)
        out.append((case, decision, proposal))
    return out
