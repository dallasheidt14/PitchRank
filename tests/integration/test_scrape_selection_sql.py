"""Execute the scrape-selection SQL against PostgreSQL: the refresh's own-scrape and sighting
columns, the top-up's recent-play floor and tiers, and the active-team cooldown.

The migration that adds the two columns, then each function's newest defining migration (found
by name), are executed whole and twice, so their own REVOKE and GRANT run as they do live and a
re-apply is proven safe. Every case runs in one transaction and rolls back, so now() and
CURRENT_DATE are fixed for the inserts and the call alike; the refresh's temp table is
ON COMMIT DROP, so a case calls it once.
"""

import re
from datetime import date, timedelta
from uuid import uuid4

import pytest

from tests.unit.test_scrape_activity_predicate import (
    MIGRATIONS,
    SERVER_ONLY_RPCS,
    _executable,
    _newest_definition,
    _sql,
)

GOTSPORT_PAGE = "https://rankings.gotsport.com/teams/{}/game-history"
EVENT_PAGE = "https://system.gotsport.com/org_event/events/40000/schedules?group=1"
OPPONENT_PAGE = f"'{GOTSPORT_PAGE.format(200)}'"
ADDS_OWN_SCRAPED_AT = re.compile(
    r"(?i)alter\s+table\s+public\.teams\s+add\s+column\s+if\s+not\s+exists\s+own_scraped_at\b"
)


def migrations_to_apply():
    """The migration adding own_scraped_at, then each tested function's newest definition."""
    adds_columns = [
        path for path in sorted(MIGRATIONS.glob("*.sql")) if ADDS_OWN_SCRAPED_AT.search(_executable(_sql(path)))
    ]
    assert len(adds_columns) == 1, f"expected one migration adding own_scraped_at, found {adds_columns}"
    return sorted({adds_columns[0], *(_newest_definition(name)[0] for name in SERVER_ONLY_RPCS)})


@pytest.fixture(scope="module")
def database(postgres_database):
    with postgres_database("scrape_selection_") as (connection, _):
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE public.providers (id uuid PRIMARY KEY, code text NOT NULL UNIQUE);
                CREATE TABLE public.teams (
                  team_id_master uuid PRIMARY KEY,
                  team_name text NOT NULL,
                  provider_id uuid,
                  provider_team_id text NOT NULL,
                  age_group text NOT NULL,
                  birth_year integer,
                  is_deprecated boolean,
                  last_scraped_at timestamptz,
                  last_played_at date,
                  last_fixture_at date,
                  game_row_count integer,
                  scrape_attempts integer
                );
                CREATE TABLE public.games (
                  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                  provider_id uuid,
                  game_date date NOT NULL,
                  home_team_master_id uuid,
                  away_team_master_id uuid,
                  home_provider_id text NOT NULL,
                  away_provider_id text NOT NULL,
                  home_score integer,
                  away_score integer,
                  is_excluded boolean NOT NULL DEFAULT false,
                  source_url text,
                  created_at timestamptz
                );
                CREATE TABLE public.team_merge_map (
                  deprecated_team_id uuid PRIMARY KEY, canonical_team_id uuid NOT NULL
                );
                CREATE TABLE public.team_scrape_log (
                  team_id uuid NOT NULL, provider_id uuid NOT NULL, status varchar, scraped_at timestamptz
                );
                CREATE TABLE public.ranking_history (team_id uuid, snapshot_date date);
                GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
                -- Supabase's pg_default_acl: every new function is executable by the browser
                -- roles until a migration revokes it.
                ALTER DEFAULT PRIVILEGES IN SCHEMA public
                  GRANT EXECUTE ON FUNCTIONS TO anon, authenticated, service_role;
            """)
            for path in migrations_to_apply():
                for _ in range(2):
                    cursor.execute(path.read_text(encoding="utf-8"))
        yield connection


def run_case(connection, setup, check):
    with connection.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            context = setup(cursor)
            return check(cursor, context)
        finally:
            cursor.execute("ROLLBACK")


def scalar(cursor, query, params=()):
    cursor.execute(query, params)
    (value,) = cursor.fetchone()
    return value


def providers(cursor):
    ids = {"gotsport": str(uuid4()), "other": str(uuid4())}
    cursor.execute("INSERT INTO public.providers VALUES (%s, 'gotsport'), (%s, 'tgs')", (ids["gotsport"], ids["other"]))
    return ids


def team(cursor, provider, provider_team_id, **columns):
    """A team row the refresh and the active-team query accept unless `columns` says
    otherwise; the top-up also needs a recent `last_played_at`.

    Timestamp and date values are SQL expressions, so they are read from the database clock.
    """
    team_id = str(uuid4())
    values = {
        "team_name": "'Test FC'",
        "age_group": "'u13'",
        "is_deprecated": "false",
        "last_scraped_at": "now() - interval '30 days'",
        **columns,
    }
    names = ", ".join(values)
    cursor.execute(
        f"INSERT INTO public.teams (team_id_master, provider_id, provider_team_id, {names}) "
        f"VALUES (%s, %s, %s, {', '.join(values.values())})",
        (team_id, provider, provider_team_id),
    )
    return team_id


def game(cursor, provider, home, away, home_pid, away_pid, **columns):
    values = {
        "game_date": "CURRENT_DATE",
        "home_score": "2",
        "away_score": "1",
        "is_excluded": "false",
        "source_url": OPPONENT_PAGE,
        "created_at": "now() - interval '1 day'",
        **columns,
    }
    names = ", ".join(values)
    cursor.execute(
        f"INSERT INTO public.games (provider_id, home_team_master_id, away_team_master_id, home_provider_id, "
        f"away_provider_id, {names}) VALUES (%s, %s, %s, %s, %s, {', '.join(values.values())})",
        (provider, home, away, home_pid, away_pid),
    )


def scrape(cursor, team_id, provider, status, ago):
    cursor.execute(
        "INSERT INTO public.team_scrape_log VALUES (%s, %s, %s, now() - %s::interval)", (team_id, provider, status, ago)
    )


def merge(cursor, deprecated, canonical):
    cursor.execute("INSERT INTO public.team_merge_map VALUES (%s, %s)", (deprecated, canonical))
    cursor.execute("UPDATE public.teams SET is_deprecated = true WHERE team_id_master = %s", (deprecated,))


def refreshed(cursor, team_id, expression):
    """`expression` over the team's row after one refresh of every team."""
    cursor.execute(
        "SELECT * FROM public.refresh_team_scrape_activity(p_after => NULL, p_batch_size => 2000, p_dry_run => false)"
    )
    return scalar(cursor, f"SELECT {expression} FROM public.teams WHERE team_id_master = %s", (team_id,))


def season_start(day):
    return date(day.year if day.month >= 8 else day.year - 1, 8, 1)


def database_today(cursor):
    return scalar(cursor, "SELECT CURRENT_DATE")


# --------------------------------------------------------------------------- #
# refresh: own_scraped_at
# --------------------------------------------------------------------------- #


def own_scrape_age(database, add_rows):
    def setup(cursor):
        ids = providers(cursor)
        target = team(cursor, ids["gotsport"], "100")
        add_rows(cursor, target, ids)
        return target

    return run_case(database, setup, lambda cursor, target: refreshed(cursor, target, "now() - own_scraped_at"))


def test_an_error_scrape_is_not_our_own_scrape(database):
    def rows(cursor, target, ids):
        scrape(cursor, target, ids["gotsport"], "success", "5 days")
        scrape(cursor, target, ids["gotsport"], "error", "1 day")

    assert own_scrape_age(database, rows) == timedelta(days=5)


def test_another_providers_scrape_is_not_our_own_gotsport_scrape(database):
    def rows(cursor, target, ids):
        scrape(cursor, target, ids["gotsport"], "success", "5 days")
        scrape(cursor, target, ids["other"], "success", "1 day")

    assert own_scrape_age(database, rows) == timedelta(days=5)


def test_a_merged_away_ids_scrape_counts_for_the_survivor(database):
    def rows(cursor, target, ids):
        deprecated = team(cursor, ids["gotsport"], "101")
        merge(cursor, deprecated, target)
        scrape(cursor, deprecated, ids["gotsport"], "success", "4 days")

    assert own_scrape_age(database, rows) == timedelta(days=4)


def test_the_newest_own_scrape_wins_and_partial_counts(database):
    def rows(cursor, target, ids):
        scrape(cursor, target, ids["gotsport"], "success", "5 days")
        scrape(cursor, target, ids["gotsport"], "partial", "2 days")

    assert own_scrape_age(database, rows) == timedelta(days=2)


# --------------------------------------------------------------------------- #
# refresh: sighted_at
# --------------------------------------------------------------------------- #


def sighting(
    database,
    side,
    team_provider="gotsport",
    game_provider="gotsport",
    side_pid="100",
    merged_away=False,
    **columns,
):
    """sighted_at, as an age, for team "100" whose one game, with the team on `side`, is a
    sighting saved a day ago from opponent 200's page unless the arguments say otherwise.

    `columns` are SQL expressions for the game; `{season}` stands for this season's Aug 1.
    """

    def setup(cursor):
        ids = providers(cursor)
        target = team(cursor, ids[team_provider], "100")
        stored_under = target
        if merged_away:
            stored_under = team(cursor, ids["gotsport"], "101")
            merge(cursor, stored_under, target)
        season = season_start(database_today(cursor))
        values = {k: v.format(season=season) for k, v in columns.items()}
        if side == "home":
            game(cursor, ids[game_provider], stored_under, None, side_pid, "200", **values)
        else:
            game(cursor, ids[game_provider], None, stored_under, "200", side_pid, **values)
        return target

    return run_case(database, setup, lambda cursor, target: refreshed(cursor, target, "now() - sighted_at"))


@pytest.mark.parametrize("side", ["home", "away"])
@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": f"'{GOTSPORT_PAGE.format(100)}'"},
        {"side_pid": "999"},
        {"game_provider": "other"},
        {"home_score": "NULL", "away_score": "NULL"},
        {"home_score": "NULL"},
        {"away_score": "NULL"},
        {"is_excluded": "true"},
        {"game_date": "DATE '{season}' - 1"},
        {"game_date": "CURRENT_DATE + 1"},
        {"team_provider": "other"},
    ],
    ids=[
        "read from the row's own page",
        "the team's side carries another registration",
        "another provider's game",
        "unscored",
        "home score missing",
        "away score missing",
        "excluded",
        "before the season",
        "after today",
        "a non-GotSport row",
    ],
)
def test_a_game_that_is_not_a_sighting_is_ignored(database, side, overrides):
    assert sighting(database, side, **overrides) is None


@pytest.mark.parametrize("side", ["home", "away"])
@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"source_url": f"'{EVENT_PAGE}'"},
        {"merged_away": True},
        {"game_date": "DATE '{season}'"},
    ],
    ids=[
        "read from another team's page",
        "read from an event schedule naming no team",
        "stored under a merged-away id with the survivor's registration",
        "on the season's first day",
    ],
)
def test_a_sighting_of_this_rows_registration_counts(database, side, overrides):
    assert sighting(database, side, **overrides) == timedelta(days=1)


def test_the_newest_sighting_wins(database):
    def setup(cursor):
        ids = providers(cursor)
        target = team(cursor, ids["gotsport"], "100")
        game(cursor, ids["gotsport"], target, None, "100", "200", created_at="now() - interval '3 days'")
        game(cursor, ids["gotsport"], None, target, "300", "100", source_url=f"'{GOTSPORT_PAGE.format(300)}'")
        return target

    assert run_case(database, setup, lambda cursor, t: refreshed(cursor, t, "now() - sighted_at")) == timedelta(days=1)


def test_a_game_both_of_whose_teams_merged_into_one_counts_once(database):
    def setup(cursor):
        ids = providers(cursor)
        survivor = team(cursor, ids["gotsport"], "100")
        deprecated = team(cursor, ids["gotsport"], "300")
        merge(cursor, deprecated, survivor)
        game(cursor, ids["gotsport"], survivor, deprecated, "100", "300")
        return survivor

    assert run_case(database, setup, lambda cursor, t: refreshed(cursor, t, "game_row_count")) == 1


# --------------------------------------------------------------------------- #
# refresh: the keyset walk
# --------------------------------------------------------------------------- #


def three_teams(cursor):
    ids = providers(cursor)
    for n in range(3):
        team(cursor, ids["gotsport"], str(n))
    cursor.execute("SELECT team_id_master::text FROM public.teams ORDER BY team_id_master")
    return [row[0] for row in cursor.fetchall()]


def test_the_refresh_walk_resumes_after_the_id_it_is_given(database):
    def check(cursor, ordered):
        cursor.execute(
            "SELECT last_team_id::text FROM public.refresh_team_scrape_activity(%s, 1, false)", (ordered[0],)
        )
        return ordered, cursor.fetchall()

    ordered, returned = run_case(database, three_teams, check)
    assert returned == [(ordered[1],)]


def test_a_page_with_nothing_to_change_still_returns_its_last_id(database):
    """The caller stops on a NULL id, so a page whose values are already current must still
    hand the walk on."""

    def setup(cursor):
        ordered = three_teams(cursor)
        cursor.execute("UPDATE public.teams SET game_row_count = 0, scrape_attempts = 0")
        return ordered

    def check(cursor, ordered):
        cursor.execute(
            "SELECT rows_changed, last_team_id::text FROM public.refresh_team_scrape_activity(NULL, 1, false)"
        )
        return ordered, cursor.fetchall()

    ordered, returned = run_case(database, setup, check)
    assert returned == [(0, ordered[0])]


def test_the_refresh_walk_ends_after_the_last_team(database):
    def check(cursor, ordered):
        cursor.execute(
            "SELECT rows_changed, last_team_id FROM public.refresh_team_scrape_activity(%s, 2000, false)",
            (ordered[-1],),
        )
        return cursor.fetchall()

    assert run_case(database, three_teams, check) == [(0, None)]


# --------------------------------------------------------------------------- #
# find_topup_teams
# --------------------------------------------------------------------------- #


def topup(cursor, gotsport, limit=1000, offset=0):
    """The drainers' call, with the argument names the PostgREST payload sends."""
    cursor.execute(
        "SELECT team_id_master::text FROM public.find_topup_teams(p_provider_id => %s, "
        "p_cutoff => now() - interval '14 days', p_row_limit => %s, p_offset => %s)",
        (gotsport, limit, offset),
    )
    return [row[0] for row in cursor.fetchall()]


def test_the_top_up_keeps_only_recent_players_past_the_cutoff_that_were_not_merged_away(database):
    def setup(cursor):
        gotsport = providers(cursor)["gotsport"]
        today = database_today(cursor)
        floor = min(season_start(today), today - timedelta(days=75))
        played = {"last_played_at": f"DATE '{today - timedelta(days=5)}'"}
        return gotsport, {
            "on the floor": team(cursor, gotsport, "1", last_played_at=f"DATE '{floor}'"),
            "before the floor": team(cursor, gotsport, "2", last_played_at=f"DATE '{floor - timedelta(days=1)}'"),
            "merged away": team(cursor, gotsport, "3", is_deprecated="true", **played),
            "inside the cutoff": team(cursor, gotsport, "4", last_scraped_at="now() - interval '13 days'", **played),
        }

    def check(cursor, context):
        gotsport, teams = context
        returned = set(topup(cursor, gotsport))
        return {label for label, team_id in teams.items() if team_id in returned}

    assert run_case(database, setup, check) == {"on the floor"}


def tiered_teams(cursor):
    """Seven top-up candidates, created in the order the top-up must return them."""
    gotsport = providers(cursor)["gotsport"]

    def candidate(played_days_ago, scraped_days_ago, sighted_days_ago=None, own_days_ago=None):
        columns = {
            "last_played_at": f"CURRENT_DATE - {played_days_ago}",
            "last_scraped_at": f"now() - interval '{scraped_days_ago} days'",
        }
        if sighted_days_ago is not None:
            columns["sighted_at"] = f"now() - interval '{sighted_days_ago} days'"
        if own_days_ago is not None:
            columns["own_scraped_at"] = f"now() - interval '{own_days_ago} days'"
        return team(cursor, gotsport, str(uuid4().int)[:9], **columns)

    expected = [
        candidate(40, 20, sighted_days_ago=1, own_days_ago=20),
        candidate(40, 25, sighted_days_ago=3),
        candidate(2, 20),
        candidate(30, 22),
        candidate(40, 15),
        candidate(40, 18),
        candidate(40, 21, sighted_days_ago=10, own_days_ago=5),
    ]
    return gotsport, expected


def test_the_top_up_orders_sighted_then_played_in_30_days_then_the_rest(database):
    """Tier 0: a sighting more than a day newer than our own scrape, or with no own scrape at all. Tier 1:
    a scored game in the last 30 days, the boundary day included. Tier 2: the rest, where a
    NULL sighting and one older than our own scrape both land. Within a tier, the most
    recently scraped first."""

    def check(cursor, context):
        gotsport, expected = context
        return topup(cursor, gotsport), expected

    returned, expected = run_case(database, tiered_teams, check)
    assert returned == expected


def test_a_game_saved_by_the_run_that_scraped_the_team_is_not_a_sighting(database):
    """Clear Queue logs a batch's scrapes before importing it, so when two teams in one batch
    played each other the game is saved after both log rows, up to hours later, from one of
    the two pages. The other team's sighting is then newer than its own scrape by less than a
    day, and a sighting has to be more than a day newer to count."""

    def setup(cursor):
        gotsport = providers(cursor)["gotsport"]
        today = database_today(cursor)
        played = f"DATE '{max(today - timedelta(days=21), season_start(today))}'"
        both_scraped = team(cursor, gotsport, "100", last_scraped_at="now() - interval '16 days'")
        opponent = team(cursor, gotsport, "200", last_scraped_at="now() - interval '16 days'")
        for scraped in (both_scraped, opponent):
            scrape(cursor, scraped, gotsport, "success", "16 days")
        saved_by_that_run = "now() - interval '16 days' + interval '8 minutes'"
        game(cursor, gotsport, both_scraped, opponent, "100", "200", game_date=played, created_at=saved_by_that_run)
        sighted = team(cursor, gotsport, "300", last_scraped_at="now() - interval '18 days'")
        scrape(cursor, sighted, gotsport, "success", "20 days")
        game(cursor, gotsport, sighted, None, "300", "400", game_date=played, created_at="now() - interval '18 days'")
        cursor.execute("SELECT * FROM public.refresh_team_scrape_activity(NULL, 2000, false)")
        return gotsport, both_scraped, sighted

    def check(cursor, context):
        gotsport, both_scraped, sighted = context
        return topup(cursor, gotsport), both_scraped, sighted

    returned, both_scraped, sighted = run_case(database, setup, check)
    assert returned[0] == sighted and both_scraped in returned


def test_two_top_up_pages_are_disjoint_and_together_the_whole_list(database):
    def check(cursor, context):
        gotsport, _ = context
        return topup(cursor, gotsport, 3, 0), topup(cursor, gotsport, 4, 3), topup(cursor, gotsport)

    first, second, whole = run_case(database, tiered_teams, check)
    assert not set(first) & set(second)
    assert first + second == whole



def own_scrape_candidate(cursor, gotsport, *, own="now() - interval '20 days'", sighted="now() - interval '2 days'"):
    """A team the opponent's stamp holds inside the cutoff (scraped 2 days ago, played 5 days ago), so
    only the own-scrape arm can return it. Its own success is logged at own_scraped_at itself."""
    candidate = team(
        cursor,
        gotsport,
        str(uuid4().int)[:9],
        last_played_at="CURRENT_DATE - 5",
        last_scraped_at="now() - interval '2 days'",
        own_scraped_at=own,
        sighted_at=sighted,
    )
    if own != "NULL":
        cursor.execute(f"INSERT INTO public.team_scrape_log VALUES (%s, %s, 'success', {own})", (candidate, gotsport))
    return candidate


def own_scrape_case(database, build):
    def setup(cursor):
        ids = providers(cursor)
        return ids["gotsport"], build(cursor, ids)

    def check(cursor, context):
        gotsport, candidate = context
        return candidate in topup(cursor, gotsport)

    return run_case(database, setup, check)


def test_a_team_sighted_since_our_own_scrape_past_the_cutoff_is_returned(database):
    assert own_scrape_case(database, lambda cursor, ids: own_scrape_candidate(cursor, ids["gotsport"])) is True


@pytest.mark.parametrize("status", ["success", "partial", "error"])
def test_an_own_attempt_since_the_cutoff_holds_the_team_whatever_its_status(database, status):
    """A GotSport 404 logs 'error' and stamps the team; re-admitting it would re-scrape a dead page on
    every drainer run."""

    def build(cursor, ids):
        candidate = own_scrape_candidate(cursor, ids["gotsport"])
        scrape(cursor, candidate, ids["gotsport"], status, "2 hours")
        return candidate

    assert own_scrape_case(database, build) is False


def test_an_own_scrape_exactly_at_the_cutoff_is_not_past_it(database):
    def build(cursor, ids):
        return own_scrape_candidate(cursor, ids["gotsport"], own="now() - interval '14 days'")

    assert own_scrape_case(database, build) is False


def test_a_sighting_exactly_a_day_after_our_own_scrape_is_not_a_sighting(database):
    def build(cursor, ids):
        return own_scrape_candidate(cursor, ids["gotsport"], sighted="now() - interval '19 days'")

    assert own_scrape_case(database, build) is False


def test_an_own_attempt_exactly_at_the_cutoff_holds_the_team(database):
    def build(cursor, ids):
        candidate = own_scrape_candidate(cursor, ids["gotsport"])
        scrape(cursor, candidate, ids["gotsport"], "error", "14 days")
        return candidate

    assert own_scrape_case(database, build) is False


def test_a_failed_attempt_from_before_the_cutoff_does_not_hold_the_team(database):
    def build(cursor, ids):
        candidate = own_scrape_candidate(cursor, ids["gotsport"])
        scrape(cursor, candidate, ids["gotsport"], "error", "15 days")
        return candidate

    assert own_scrape_case(database, build) is True


def test_another_teams_recent_scrape_does_not_hold_the_team(database):
    def build(cursor, ids):
        candidate = own_scrape_candidate(cursor, ids["gotsport"])
        scrape(cursor, team(cursor, ids["gotsport"], "other"), ids["gotsport"], "success", "2 hours")
        return candidate

    assert own_scrape_case(database, build) is True


def test_a_recent_scrape_under_another_provider_does_not_hold_the_team(database):
    def build(cursor, ids):
        candidate = own_scrape_candidate(cursor, ids["gotsport"])
        scrape(cursor, candidate, ids["other"], "success", "2 hours")
        return candidate

    assert own_scrape_case(database, build) is True


@pytest.mark.parametrize("column", ["own", "sighted"])
def test_a_team_with_no_own_scrape_or_no_sighting_keeps_the_old_rule(database, column):
    def build(cursor, ids):
        return own_scrape_candidate(cursor, ids["gotsport"], **{column: "NULL"})

    assert own_scrape_case(database, build) is False

# --------------------------------------------------------------------------- #
# find_recently_active_teams
# --------------------------------------------------------------------------- #


def active(database, add_rows, cooldown_hours=None):
    """The (team, registration) rows the active-team job would queue for GotSport team "100",
    which played yesterday, after `add_rows`. `add_rows` may return the (team id, registration)
    yesterday's game is stored under instead. With no `cooldown_hours`, the function's own
    defaults apply; calls use the argument names the PostgREST payload sends."""

    def setup(cursor):
        ids = providers(cursor)
        target = team(cursor, ids["gotsport"], "100")
        home, home_pid = add_rows(cursor, target, ids) or (target, "100")
        game(cursor, ids["gotsport"], home, None, home_pid, "200", game_date="CURRENT_DATE - 1")
        return ids["gotsport"], target

    def check(cursor, context):
        gotsport, target = context
        if cooldown_hours is None:
            query, params = "public.find_recently_active_teams(p_provider_id => %s)", (gotsport,)
        else:
            query = (
                "public.find_recently_active_teams(p_provider_id => %s, p_active_window_days => 3, "
                "p_cooldown_hours => %s, p_row_limit => 2000)"
            )
            params = (gotsport, cooldown_hours)
        cursor.execute(f"SELECT team_id_master::text, provider_team_id FROM {query}", params)
        return target, cursor.fetchall()

    return run_case(database, setup, check)


def scraped_by_us(status, ago, provider="gotsport"):
    def rows(cursor, target, ids):
        scrape(cursor, target, ids[provider], status, ago)

    return rows


@pytest.mark.parametrize("status", ["success", "partial"])
def test_our_own_scrape_inside_six_days_holds_the_team_back(database, status):
    assert active(database, scraped_by_us(status, "143 hours"))[1] == []


@pytest.mark.parametrize(
    "rows",
    [
        scraped_by_us("success", "145 hours"),
        scraped_by_us("error", "1 day"),
        scraped_by_us("success", "1 day", provider="other"),
    ],
    ids=["older than six days", "an error scrape", "another provider's scrape"],
)
def test_a_scrape_that_is_not_our_own_recent_one_does_not_hold_the_team_back(database, rows):
    target, returned = active(database, rows)
    assert returned == [(target, "100")]


def test_the_caller_can_shorten_the_cooldown(database):
    target, returned = active(database, scraped_by_us("success", "143 hours"), cooldown_hours=100)
    assert returned == [(target, "100")]


def test_a_scrape_under_a_merged_away_id_holds_the_survivor_back(database):
    def rows(cursor, target, ids):
        deprecated = team(cursor, ids["gotsport"], "101")
        merge(cursor, deprecated, target)
        scrape(cursor, deprecated, ids["gotsport"], "success", "1 day")

    assert active(database, rows)[1] == []


def test_a_fresh_last_scraped_at_with_no_scrape_of_ours_does_not_hold_the_team_back(database):
    def rows(cursor, target, ids):
        cursor.execute(
            "UPDATE public.teams SET last_scraped_at = now() - interval '1 hour' WHERE team_id_master = %s", (target,)
        )

    target, returned = active(database, rows)
    assert returned == [(target, "100")]


def test_a_survivor_comes_back_with_the_registration_its_game_was_played_under(database):
    def rows(cursor, target, ids):
        deprecated = team(cursor, ids["gotsport"], "300")
        merge(cursor, deprecated, target)
        return deprecated, "300"

    target, returned = active(database, rows)
    assert returned == [(target, "300")]


# --------------------------------------------------------------------------- #
# grants
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", sorted(SERVER_ONLY_RPCS))
def test_only_service_role_can_execute(database, name):
    signature = f"public.{name}({SERVER_ONLY_RPCS[name]})"

    def check(cursor, _):
        return {
            role: scalar(cursor, "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature))
            for role in ("anon", "authenticated", "service_role")
        }

    assert run_case(database, lambda cursor: None, check) == {
        "anon": False,
        "authenticated": False,
        "service_role": True,
    }
