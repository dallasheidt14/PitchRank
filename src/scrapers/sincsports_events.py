"""SincSports tournament/event team discovery scraper.

Parses `teamlist.aspx?tid=X&tab=6&sub=0` — a single HTML page listing every
team participating in a tournament, grouped into per-division tables with
``Team | Club | State`` (Dec 2026 layout: ``Team | State``) columns. Complementary to
``src/scrapers/sincsports_clubs.py`` (which uses the clubs directory search);
empirically the teamlist page surfaces teams the clubs search misses.

**Coverage motivation** — spot-check against the 2026 Puri Champions Cup
(``TZ2565``) done 2026-04-24 found 332 teams listed, of which only 4 were
already in our DB after a full-grid u14 Female clubs-discovery run. The
clubs search is missing 99% of teams registered for this one tournament.

**Wire format** — a regular HTML page, not the EO callback envelope the
clubs search uses. The ``provider_team_id`` is embedded in the anchor's
``onclick="eo_Callback('cpTeamSummary', 'ILF17086'); return false;"``
attribute (second callback argument), in the ``tl-div-card`` layout's ``href``
(``/team/team.aspx?tid=X&teamid=NCM1300A73``), or, in the Dec 2026 layout, in a
``tlOpenTeam(this, 'ALM200001E')`` onclick. Age +
gender come from the division heading text immediately preceding each table:

- ``"Under 14 Girls First Division"`` → ``u14``, ``"Female"``
- ``"Under 18 Boys Second Division"`` → ``u19``, ``"Male"``  *(u18 merges
  into u19 per repo convention)*
"""

from __future__ import annotations

import logging
import random
import re
import time
from typing import FrozenSet, List, Optional

import requests
from bs4 import BeautifulSoup

from src.scrapers.sincsports_clubs import SincSportsClubsScraper, TeamRecord
from src.utils.us_states import STATE_CODE_TO_NAME

logger = logging.getLogger(__name__)

BASE_URL = "https://soccer.sincsports.com"
TEAMLIST_PATH = "/teamlist.aspx"
TEAM_PAGE_PATH = "/team/team.aspx"
# A team page SincSports refused at random, even through ZenRows (403), throttled (429),
# or ZenRows could not complete (422).
_RETRIED_STATUSES = (403, 422, 429)

# `onclick="eo_Callback('cpTeamSummary', 'ILF17086'); return false;"` → "ILF17086"
_TEAMID_RE = re.compile(
    r"eo_Callback\(\s*['\"]cpTeamSummary['\"]\s*,\s*['\"]([A-Z0-9]+)['\"]",
    re.IGNORECASE,
)
# `onclick="tlOpenTeam(this, 'ALM200001E'); return false;"` → "ALM200001E" (Dec 2026 layout)
_TLOPENTEAM_RE = re.compile(r"tlOpenTeam\(\s*this\s*,\s*['\"]([A-Z0-9]+)['\"]", re.IGNORECASE)
# `href='/team/team.aspx?tid=VELOSC&year=2026&teamid=NCM1300A73'` → "NCM1300A73"
_TEAMID_HREF_RE = re.compile(r"[?&]teamid=([A-Z0-9]+)", re.IGNORECASE)
# The Dec 2026 layout has no Club column.
_TEAMLIST_HEADERS = (["Team", "Club", "State"], ["Team", "State"])

# "Under 14 Girls First Division" → (14, None, "Girls"). Also matches the compact
# birth-year form some tournaments use, e.g. "2016 - U10 Girls Mendota 7v7"
# (RWISC) → (10, None, "Girls"). A dual-age "Under 9/10" / "U9/10" division holds
# both ages; ``age_group`` takes the lower one (younger primary cohort, matches
# SincSports convention) and ``division_ages`` keeps both.
_DIV_HEADING_RE = re.compile(
    r"\bU(?:nder)?\s*(\d{1,2})(?:/(\d{1,2}))?\s+(Boys|Girls)\b",
    re.IGNORECASE,
)

# A team page header: its age reads "09U BOYS" or "U10 GIRLS", and its club links to
# sicClub.aspx?id=NC337 or ?id=NCB54, whose first two letters are the club's state.
_TEAM_PAGE_AGE_RE = re.compile(r"(?:(\d{1,2})U|U(\d{1,2}))\s+(BOYS|GIRLS)\b", re.IGNORECASE)
_CLUB_ID_RE = re.compile(r"sicClub\.aspx\?id=([A-Z]{2})[A-Z]?\d", re.IGNORECASE)


def _team_page_field(name: str) -> re.Pattern:
    return re.compile(rf"teamHeader_{name}$")

# Canonical PitchRank age groups — `config/settings.py::AGE_GROUPS` keyset.
# Kept inline to avoid dragging the rankings stack into the scraper import chain
# (see the equivalent inline list in `scripts/discover_sincsports_teams.py`).
CANONICAL_AGE_GROUPS: FrozenSet[str] = frozenset({"u10", "u11", "u12", "u13", "u14", "u15", "u16", "u17", "u19"})


# Re-export shim — the shared helper now lives in ``_age_normalization`` so the
# Gotsport tier parser can consume it without dragging the SincSports import
# chain. SincSports' ``parse_teamlist`` still filters via ``effective_ages``
# (``CANONICAL_AGE_GROUPS`` by default), so the helper's widened ``[6, 19]``
# band is invisible here — ``u6``/``u7`` produced by the helper get filtered
# out at line 157.
from src.scrapers._age_normalization import normalize_age as _normalize_age  # noqa: E402


class SincSportsEventsScraper:
    """Scraper for tournament team lists (``teamlist.aspx``) and team pages (``team/team.aspx``).

    Reuses ``SincSportsClubsScraper``'s HTTP session (UA, retry adapter,
    throttle env vars) so both scrapers share the SINCSPORTS_* knobs and
    behave identically against the server. Exposes a pure-function parser
    (``parse_teamlist``) that unit tests can hit against the committed
    fixture without any network.
    """

    def __init__(
        self,
        delay_min: Optional[float] = None,
        delay_max: Optional[float] = None,
        timeout: Optional[int] = None,
    ):
        self._http = SincSportsClubsScraper(
            delay_min=delay_min,
            delay_max=delay_max,
            timeout=timeout,
        )
        self.session: requests.Session = self._http.session
        self.delay_min: float = self._http.delay_min
        self.delay_max: float = self._http.delay_max
        self.timeout: int = self._http.timeout
        self.max_retries: int = self._http.max_retries
        self.retry_delay: float = self._http.retry_delay
        self.errors: List[dict] = []

    def fetch_teamlist(
        self,
        tid: str,
        include_ages: Optional[FrozenSet[str]] = None,
    ) -> List[TeamRecord]:
        """Fetch one tournament's ``teamlist.aspx`` page and return parsed teams.

        ``include_ages`` defaults to ``CANONICAL_AGE_GROUPS`` — teams in
        u8/u9/adult divisions are filtered out because the downstream matcher
        would reject them anyway. Callers who want everything can pass
        ``include_ages=frozenset({"u8","u9",*CANONICAL_AGE_GROUPS})`` etc.
        """
        url = f"{BASE_URL}{TEAMLIST_PATH}?tid={tid}&tab=6&sub=0"
        logger.info(f"Fetching tournament teamlist: {url}")
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        # Mirror the clubs scraper's between-request throttle.
        time.sleep(random.uniform(self.delay_min, self.delay_max))
        return self.parse_teamlist(resp.text, include_ages=include_ages)

    def fetch_team_page(self, tid: str, teamid: str) -> Optional[TeamRecord]:
        """Fetch one team's page in a tournament and return its header as a ``TeamRecord``, else None.

        A load answered with one of ``_RETRIED_STATUSES`` is tried up to ``max_retries``
        times in all, ``retry_delay`` apart. Any other error, and the last refusal, is raised.
        """
        url = f"{BASE_URL}{TEAM_PAGE_PATH}?teamid={teamid}&sinc=N&tid={tid}"
        logger.info(f"Fetching team page: {url}")
        for attempt in range(1, self.max_retries + 1):
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code not in _RETRIED_STATUSES or attempt == self.max_retries:
                break
            logger.warning(f"HTTP {resp.status_code} for team page {teamid} on attempt {attempt}/{self.max_retries}")
            time.sleep(self.retry_delay)
        resp.raise_for_status()
        time.sleep(random.uniform(self.delay_min, self.delay_max))
        return self.parse_team_page(teamid, resp.text)

    @staticmethod
    def parse_teamlist(
        html: str,
        include_ages: Optional[FrozenSet[str]] = None,
    ) -> List[TeamRecord]:
        """Parse teamlist.aspx HTML → deduped list of ``TeamRecord``.

        Pure function — no network, safe to call on fixture content. Dedupes
        by ``provider_team_id`` (a team can technically appear in multiple
        divisions of the same tournament; the first occurrence wins, which
        is deterministic given BeautifulSoup's document order).
        """
        effective_ages = include_ages if include_ages is not None else CANONICAL_AGE_GROUPS
        soup = BeautifulSoup(html, "html.parser")
        seen: dict[str, TeamRecord] = {}

        for table in soup.find_all("table"):
            first_row = table.find("tr")
            if not first_row:
                continue
            header_cells = [c.get_text(strip=True) for c in first_row.find_all(["th", "td"])]
            if header_cells not in _TEAMLIST_HEADERS:
                continue
            club_col = header_cells.index("Club") if "Club" in header_cells else None
            state_col = header_cells.index("State")

            heading_el = table.find_previous(["h1", "h2", "h3", "h4"])
            if not heading_el:
                continue
            heading_text = heading_el.get_text(strip=True)
            heading_match = _DIV_HEADING_RE.search(heading_text)
            if not heading_match:
                continue

            age_int = int(heading_match.group(1))
            age_key = _normalize_age(age_int)
            if age_key is None or age_key not in effective_ages:
                continue
            older_age = int(heading_match.group(2) or age_int)
            gender = "Male" if heading_match.group(3).lower().startswith("b") else "Female"

            for tr in table.find_all("tr")[1:]:
                cells = tr.find_all(["th", "td"])
                if len(cells) < len(header_cells):
                    continue
                anchor = cells[0].find("a")
                if not anchor:
                    continue
                team_name = anchor.get_text(strip=True)
                if not team_name:
                    continue
                onclick = anchor.get("onclick", "") or ""
                id_match = (
                    _TEAMID_RE.search(onclick)
                    or _TLOPENTEAM_RE.search(onclick)
                    or _TEAMID_HREF_RE.search(anchor.get("href", "") or "")
                )
                if not id_match:
                    continue
                provider_team_id = id_match.group(1).upper()
                if provider_team_id in seen:
                    continue
                club_name = (cells[club_col].get_text(strip=True) or None) if club_col is not None else None
                state_code = cells[state_col].get_text(strip=True) or None
                seen[provider_team_id] = TeamRecord(
                    provider_team_id=provider_team_id,
                    team_name=team_name,
                    club_name=club_name,
                    age_group=age_key,
                    gender=gender,
                    state_code=state_code,
                    division_ages=(age_int, older_age),
                )

        return list(seen.values())

    @staticmethod
    def parse_team_page(teamid: str, html: str) -> Optional[TeamRecord]:
        """Parse a team page's header (team.aspx) into a ``TeamRecord``, else None.

        The header names the club and links it as ``sicClub.aspx?id=NC337``; a club
        id starts with its state code. ``age_group`` is the age the team registered
        under, and ``division_ages`` is empty: the page names no division.
        """
        soup = BeautifulSoup(html, "html.parser")
        name_el = soup.find(id=_team_page_field("lnkTeamName"))
        club_el = soup.find(id=_team_page_field("lnkClub"))
        age_el = soup.find(id=_team_page_field("lblAge"))
        team_name = name_el.get_text(" ", strip=True) if name_el else ""
        age_match = _TEAM_PAGE_AGE_RE.search(age_el.get_text(" ", strip=True) if age_el else "")
        age_group = _normalize_age(int(age_match.group(1) or age_match.group(2))) if age_match else None
        if not team_name or not age_group:
            return None
        club_id = _CLUB_ID_RE.search(club_el.get("href", "") if club_el else "")
        state_code = club_id.group(1).upper() if club_id else None
        return TeamRecord(
            provider_team_id=teamid.upper(),
            team_name=team_name,
            club_name=" ".join(club_el.get_text(" ", strip=True).split()) if club_el else None,
            age_group=age_group,
            gender="Male" if age_match.group(3).upper() == "BOYS" else "Female",
            state_code=state_code if state_code in STATE_CODE_TO_NAME else None,
        )
