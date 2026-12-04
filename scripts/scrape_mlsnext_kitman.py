#!/usr/bin/env python3
"""Scrape MLS NEXT (Homegrown and Academy Divisions) from Kitman's public standings files.

From 2026-27 MLS NEXT publishes through Kitman Labs. Each file is ``{version, competition_season, synced_at}``
and one GET fetches a whole season: ``competition_season`` holds the events and the clubs and competitions they
name by id. Do not go back to Kitman's ``/data/schedule`` files, which stopped updating in October 2026 and lost
Flex. Writes ``<out-dir>/squads.csv``, ``games.csv`` and ``unreadable_squads.csv`` and never touches the database.

A squad is one club's team at one age in one division. A club can field a second Homegrown squad at
an age, labelled with a B ("U17B"): it plays on the base age's board and is named with a "II". A league
file decides the division (``mls-next-league`` is Homegrown, Flex included; the academy file is Academy); the
squad label ("U16", "U17B", "U16 AD") only has to agree with it. MLS NEXT is boys-only and the events
carry no gender field.

An event file (MLS NEXT Fest) holds both divisions, so each squad's division comes from its label, and its
name carries no season, so every game in it must fall inside this one. It reuses the league files' squad ids
under club names that can differ, and a squad a league file already named keeps that name. ``squads.csv``
gives each squad's ``source``: ``league`` when a league file reads it, ``event`` when only an event file does
(an invited guest club's squad, or a club's squad that plays only at the event). An event file
that cannot be read is skipped with a warning and the league files still import. The Fest's all-star selections
(``ALL_STAR_CLUBS``) are no club's team, so their squads are left out as unreadable.

Usage:
    python scripts/scrape_mlsnext_kitman.py
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass, fields, replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.models.mlsnext_kitman_keys import kitman_key, season_start_year  # noqa: E402

BASE_URL = "https://mls-assist.theintelligenceplatform.com/data/standings"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PitchRank/1.0)"}
FEEDS = (
    ("mls-next-league", "HD", {"League": 3000, "League (Pro Player Pathway)": 200, "MLS NEXT Flex": 1000}),
    ("mls-next-2-academy-division", "AD", {"Academy Division": 5000}),
)
EVENT_FEEDS = (("mls-next-fest-allstate-homegrown-division", {"Fest - Showcase": 1000}),)
ALL_STAR_CLUBS = frozenset({"Best of East", "Best of West"})
SQUAD_RE = re.compile(r"U(?P<age>13|14|15|16|17|19)(?P<suffix>B(?! AD))?(?P<ad> AD)?")
SQUAD_ID_RE = re.compile(r"[0-9]{1,9}")
SUFFIX_NUMERALS = {"B": "II"}
IN_SEASON_FROM = (9, 20)
MAX_SYNC_AGE_DAYS = 8
SQUAD_COLUMNS = [
    "provider_team_id",
    "key",
    "club_id",
    "club_name",
    "display_name",
    "age_group",
    "division",
    "suffix",
    "gender",
    "season",
    "source",
]
GAME_COLUMNS = [
    "event_id",
    "game_date",
    "status",
    "division",
    "competition",
    "age_group",
    "home_squad_id",
    "away_squad_id",
    "home_key",
    "away_key",
    "home_score",
    "away_score",
]


class ScrapeError(RuntimeError):
    """A file this scraper cannot trust: a league file's stops the run before anything is written, and ``run``
    skips an event file that raises it."""


@dataclass(frozen=True)
class Squad:
    squad_id: str
    club_id: str
    club_name: str
    age_group: str
    division: str
    suffix: str = ""

    @property
    def display_name(self) -> str:
        name = f"{self.club_name} U{self.age_group[1:]} {self.division}"
        return f"{name} {SUFFIX_NUMERALS[self.suffix]}" if self.suffix else name


def season_suffix(season: int) -> str:
    return f"{season % 100:02d}-{(season + 1) % 100:02d}"


def feed_key(stem: str, season: int, seasonal: bool = True) -> str:
    return f"{stem}-{season_suffix(season)}" if seasonal else stem


def feed_url(stem: str, season: int, seasonal: bool = True) -> str:
    return f"{BASE_URL}/{feed_key(stem, season, seasonal)}.json"


def _check_synced(synced_at: object, stem: str, today: date) -> None:
    try:
        synced = datetime.fromisoformat(str(synced_at).replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise ScrapeError(f"{stem}: unreadable synced_at ({exc})") from exc
    if (today - synced).days > MAX_SYNC_AGE_DAYS:
        raise ScrapeError(f"{stem}: last synced {synced}, over {MAX_SYNC_AGE_DAYS} days ago")


def _check_in_season(events: list[dict], stem: str, season: int) -> None:
    first, last = date(season, 8, 1).isoformat(), date(season + 1, 7, 31).isoformat()
    outside = sum(not first <= local_date(event) <= last for event in events)
    if outside:
        raise ScrapeError(f"{stem}: {outside} games fall outside the {season_suffix(season)} season")


def parse_feed(
    content: bytes, stem: str, season: int, floors: dict[str, int], today: date, seasonal: bool = True
) -> list[dict]:
    """The events of one feed, each given the club and competition records it names by id.

    The host answers an unknown file with the site's HTML at status 200. A floor counts only events whose clubs and
    competition were all found, so a file that lost a competition or whose ids stopped matching is refused. A file
    whose name carries no season (``seasonal`` false) is refused unless all its games fall inside ``season``.
    """
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise ScrapeError(f"{stem}: response is not JSON ({exc})") from exc
    body = data.get("competition_season") if isinstance(data, dict) else None
    if not isinstance(body, dict) or not isinstance(body.get("events"), list):
        raise ScrapeError(f"{stem}: no events array")
    key = feed_key(stem, season, seasonal)
    if body.get("key") != key:
        raise ScrapeError(f"{stem}: feed is season {body.get('key')!r}, not {key}")
    _check_synced(data.get("synced_at"), stem, today)
    clubs = {club.get("id"): club for club in body.get("organisations") or []}
    competitions = {competition.get("id"): competition for competition in body.get("competitions") or []}
    events = [
        {
            **event,
            "home_organisation": clubs.get(event.get("home_organisation_id")),
            "away_organisation": clubs.get(event.get("away_organisation_id")),
            "competition": competitions.get(event.get("competition_id")),
        }
        for event in body["events"]
    ]
    for name, floor in floors.items():
        found = sum(
            bool(event["home_organisation"] and event["away_organisation"])
            and (event["competition"] or {}).get("name") == name
            for event in events
        )
        if found < floor:
            raise ScrapeError(f"{stem}: {found} readable {name} events is below the floor of {floor}")
    if not seasonal:
        _check_in_season(events, stem, season)
    return events


def local_date(event: dict) -> str:
    zone = event.get("local_timezone")
    try:
        stamp = datetime.fromisoformat(str(event["start_time"]).replace("Z", "+00:00"))
        return stamp.astimezone(ZoneInfo(zone)).date().isoformat()
    except (KeyError, ValueError, TypeError) as exc:
        raise ScrapeError(f"an event has an unreadable start_time/local_timezone ({exc})") from exc


def _text(value: object, what: str) -> str:
    """``value`` as stripped text the UTF-8 CSVs can hold. JSON can carry a lone surrogate, which UTF-8 cannot
    encode."""
    text = str(value).strip()
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ScrapeError(f"{what} is not UTF-8 text") from exc
    return text


def _squad_id(value: object) -> str | None:
    """The squad id, or None unless it fits the squad part of a Kitman key (``KEY_RE``)."""
    return str(value) if SQUAD_ID_RE.fullmatch(str(value)) else None


def _score(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _side(event: dict, side: str, division: str | None) -> tuple[Squad | None, str]:
    """The squad on one side, or None with the reason it cannot be read; text the CSVs cannot hold raises
    ScrapeError. An event file (``division`` None) takes each squad's division from its label."""
    org = event.get(f"{side}_organisation") or {}
    label = str(event.get(f"{side}_squad_name") or "")
    match = SQUAD_RE.fullmatch(label)
    if match is None:
        return None, f"squad label {label!r} is not a board age"
    labelled = "AD" if match.group("ad") else "HD"
    if division is not None and labelled != division:
        return None, f"squad label {label!r} disagrees with the {division} feed"
    squad_id, club_id = _squad_id(event.get(f"{side}_squad_id")), org.get("id")
    club_name = _text(org.get("name") or "", "a club name")
    if squad_id is None or club_id is None or not club_name:
        return None, "squad id missing or club not found"
    if club_name in ALL_STAR_CLUBS:
        return None, "an all-star selection, not a club's squad"
    age_group, suffix = f"u{match.group('age')}", match.group("suffix") or ""
    return Squad(squad_id, _text(club_id, "a club id"), club_name, age_group, labelled, suffix), ""


def build(
    feeds: list[tuple[str | None, list[dict]]], season: int
) -> tuple[dict[str, Squad], list[dict], dict[str, str]]:
    """Squads by id, one game row per event, and the reason each unreadable squad id was left out.

    An event file (division None) comes after the league files; where it names a squad already held under another
    club name, the name first seen stands. A game in it takes its squads' division, "AD/HD" when they differ.
    A game is played only when it is completed and both scores are whole numbers; an event with no id, or text
    the CSVs cannot hold, raises ScrapeError.
    """
    squads: dict[str, Squad] = {}
    unreadable: dict[str, str] = {}
    games: dict[str, dict] = {}
    for division, events in feeds:
        for event in events:
            sides = {side: _side(event, side, division) for side in ("home", "away")}
            for side, (squad, why) in sides.items():
                if squad is None:
                    unreadable.setdefault(_text(event.get(f"{side}_squad_id"), "a squad id"), why)
                    continue
                prior = squads.setdefault(squad.squad_id, squad)
                renamed = division is None and prior == replace(squad, club_name=prior.club_name)
                if prior != squad and not renamed:
                    differ = ", ".join(
                        f.name for f in fields(Squad) if getattr(prior, f.name) != getattr(squad, f.name)
                    )
                    raise ScrapeError(
                        f"one squad id is listed as two squads, differing in {differ}: "
                        f"{prior.display_name} and {squad.display_name}"
                    )
            if event.get("id") is None or not str(event["id"]).strip():
                raise ScrapeError("an event has no id")
            event_id = _text(event["id"], "an event id")
            if event_id in games:
                continue
            home, away = sides["home"][0], sides["away"][0]
            scored = _score(event.get("home_score")) and _score(event.get("away_score"))
            games[event_id] = {
                "event_id": event_id,
                "game_date": local_date(event),
                "status": "played" if event.get("completed") and scored else "scheduled",
                "division": division or "/".join(sorted({squad.division for squad in (home, away) if squad})),
                "competition": _text((event.get("competition") or {}).get("name", ""), "a competition name"),
                "age_group": (home or away).age_group if (home or away) else "",
                "home_squad_id": home.squad_id if home else "",
                "away_squad_id": away.squad_id if away else "",
                "home_key": kitman_key(home.squad_id, season) if home else "",
                "away_key": kitman_key(away.squad_id, season) if away else "",
                "home_score": event["home_score"] if scored else "",
                "away_score": event["away_score"] if scored else "",
            }
    return squads, list(games.values()), unreadable


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _fetch(session, stem: str, season: int, floors: dict[str, int], today: date, seasonal: bool) -> list[dict]:
    response = session.get(feed_url(stem, season, seasonal), headers=HEADERS, timeout=60)
    response.raise_for_status()
    return parse_feed(response.content, stem, season, floors, today, seasonal)


def _public_line(text: str) -> str:
    """Feed text reaches the public Actions log and the job summary: a line break would start a workflow command of
    its own, and markup would render or break out of the summary's code span."""
    return re.sub(r"[^\w .,:;'=/()-]", "?", " ".join(text.split()))[:300]


def _skip_reason(exc: Exception, stem: str) -> str:
    why = str(exc) if isinstance(exc, (ScrapeError, requests.RequestException)) else f"{type(exc).__name__}: {exc}"
    return _public_line(why.removeprefix(f"{stem}: "))


def _played(games: list[dict]) -> int:
    return sum(g["status"] == "played" for g in games)


def run(out_dir: Path, session, today: date) -> tuple[dict[str, int], dict[str, str]]:
    """The counts, and the reason each event file that could not be read was skipped.

    The in-season check reads the league files alone, so a scored event file cannot hide league files that have no
    scores at all. Any failure reading an event file skips it, whatever its type, because the league files must still
    import.
    """
    season = season_start_year(today)
    feeds: list[tuple[str | None, list[dict]]] = [
        (division, _fetch(session, stem, season, floors, today, seasonal=True)) for stem, division, floors in FEEDS
    ]
    built = build(feeds, season)
    league_squads, league_games, _ = built
    if _played(league_games) == 0 and (today.month, today.day) >= IN_SEASON_FROM and today.year == season:
        raise ScrapeError("no scored games in an in-season feed")
    skipped: dict[str, str] = {}
    for stem, floors in EVENT_FEEDS:
        try:
            with_event = [*feeds, (None, _fetch(session, stem, season, floors, today, seasonal=False))]
            built = build(with_event, season)
        except Exception as exc:
            skipped[stem] = _skip_reason(exc, stem)
            continue
        feeds = with_event
    squads, games, unreadable = built
    played = _played(games)
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(
        out_dir / "squads.csv",
        SQUAD_COLUMNS,
        [
            {
                "provider_team_id": s.squad_id,
                "key": kitman_key(s.squad_id, season),
                "club_id": s.club_id,
                "club_name": s.club_name,
                "display_name": s.display_name,
                "age_group": s.age_group,
                "division": s.division,
                "suffix": s.suffix,
                "gender": "Male",
                "season": season,
                "source": "league" if s.squad_id in league_squads else "event",
            }
            for s in sorted(squads.values(), key=lambda s: (s.division, s.age_group, s.club_name, s.squad_id))
        ],
    )
    _write_csv(out_dir / "games.csv", GAME_COLUMNS, games)
    _write_csv(
        out_dir / "unreadable_squads.csv",
        ["squad_id", "reason"],
        [{"squad_id": sid, "reason": why} for sid, why in sorted(unreadable.items())],
    )
    return {
        "squads": len(squads),
        "unreadable_squads": len(unreadable),
        "games": len(games),
        "played": played,
        "scheduled": len(games) - played,
    }, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", type=Path, default=Path("data/mlsnext_kitman"))
    args = parser.parse_args(argv)
    try:
        counts, skipped = run(args.out_dir, requests.Session(), date.today())
    except (ScrapeError, requests.RequestException) as exc:
        print(f"ERROR: {_public_line(str(exc))}", file=sys.stderr)
        return 1
    print(" ".join(f"{key}={value}" for key, value in counts.items()))
    for stem, why in skipped.items():
        print(f"::warning::Skipped event file {stem}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
