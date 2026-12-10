"""Execute the scheduled-job check's SQL against PostgreSQL, exactly as the script sends it.

Each case runs in one transaction on one cursor and rolls back: PostgreSQL's now() is then the
same for the inserts and the query, so a row placed at exactly a window's edge tests which window
owns it, and a SET LOCAL override cannot outlive its case.
"""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from scripts import check_scheduled_jobs as job

UTC = timezone.utc
START = "2026-11-23 12:30+00"
MONDAY = date(2026, 11, 23)


@pytest.fixture(scope="module")
def database(postgres_database):
    with postgres_database("scheduled_jobs_check_") as (connection, _):
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE public.rankings_full (team_id uuid, last_calculated timestamptz);
                CREATE TABLE public.ranking_history (team_id uuid, snapshot_date date);
                CREATE TABLE public.providers (id uuid PRIMARY KEY, code text);
                CREATE TABLE public.build_logs (provider_id uuid, started_at timestamptz, parameters jsonb);
                CREATE TABLE public.games (
                  provider_id uuid, created_at timestamptz, game_date date,
                  home_score integer, away_score integer, is_excluded boolean
                );
                CREATE TABLE public.scrape_requests (
                  status text, processed_at timestamptz, requested_at timestamptz, completed_at timestamptz
                );
                CREATE TABLE public.reddit_pulse_weeks (
                  week text PRIMARY KEY, run_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL,
                  total_calls int NOT NULL, failed_calls int NOT NULL, spend_usd numeric(8,5) NOT NULL,
                  monid_balance_usd numeric(8,4), topics jsonb NOT NULL DEFAULT '[]'
                );
            """)
        yield connection


def run_case(connection, setup, query, *, start=START):
    with connection.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            if start is not None:
                cursor.execute("SET LOCAL pitchrank.ranking_start = %s", (start,))
            setup(cursor)
            cursor.execute(query)
            names = [column.name for column in cursor.description]
            rows = cursor.fetchall()
        finally:
            cursor.execute("ROLLBACK")
    assert len(rows) == 1
    return dict(zip(names, rows[0]))


def published(cursor, count, at):
    cursor.execute(
        "INSERT INTO public.rankings_full SELECT gen_random_uuid(), %s FROM generate_series(1, %s)", (at, count)
    )


def snapshot(cursor, count, day):
    cursor.execute(
        "INSERT INTO public.ranking_history SELECT gen_random_uuid(), %s FROM generate_series(1, %s)", (day, count)
    )


FRESH = datetime(2026, 11, 24, 3, 56, tzinfo=UTC)


def publication(connection, setup, **kwargs):
    return run_case(connection, setup, job.PUBLICATION_SQL, **kwargs)


def test_a_fresh_publication_near_its_snapshot_is_complete(database):
    def setup(cursor):
        published(cursor, 997, FRESH)
        snapshot(cursor, 1000, MONDAY - timedelta(days=4))

    result = publication(database, setup)

    assert result["read_only"] == "off"
    assert result["complete"] is True
    assert (result["row_count"], result["stale_rows"], result["previous_snapshot_rows"]) == (997, 0, 1000)
    assert result["previous_snapshot_date"] == MONDAY - timedelta(days=4)


@pytest.mark.parametrize(
    "rows, stale",
    [([FRESH] * 9 + [datetime(2026, 11, 23, 12, 29, tzinfo=UTC)], 1), ([FRESH] * 9 + [None], 1)],
    ids=["refreshed before the start", "never refreshed"],
)
def test_a_row_the_run_did_not_refresh_is_not_complete(database, rows, stale):
    def setup(cursor):
        for at in rows:
            cursor.execute("INSERT INTO public.rankings_full VALUES (gen_random_uuid(), %s)", (at,))
        snapshot(cursor, 10, MONDAY - timedelta(days=4))

    result = publication(database, setup)

    assert (result["stale_rows"], result["complete"]) == (stale, False)


def test_an_empty_table_is_not_complete(database):
    result = publication(database, lambda cursor: snapshot(cursor, 10, MONDAY - timedelta(days=4)))

    assert (result["row_count"], result["complete"]) == (0, False)


def test_ninety_four_percent_of_the_snapshot_is_not_complete(database):
    def setup(cursor):
        published(cursor, 94, FRESH)
        snapshot(cursor, 100, MONDAY - timedelta(days=4))

    assert publication(database, setup)["complete"] is False


def test_a_run_that_crossed_midnight_is_compared_with_the_week_before(database):
    """The run's own snapshot is dated Monday, the day it started; its rows were published on
    Tuesday. Comparing with Monday's snapshot would pass a run that lost two fifths of its teams."""

    def setup(cursor):
        published(cursor, 90, datetime(2026, 11, 24, 3, 0, tzinfo=UTC))
        snapshot(cursor, 90, MONDAY)
        snapshot(cursor, 150, MONDAY - timedelta(days=7))

    result = publication(database, setup)

    assert result["previous_snapshot_date"] == MONDAY - timedelta(days=7)
    assert result["complete"] is False


def test_with_no_earlier_snapshot_nothing_is_complete(database):
    def setup(cursor):
        published(cursor, 10, FRESH)
        snapshot(cursor, 10, MONDAY)

    result = publication(database, setup)

    assert result["previous_snapshot_rows"] is None and result["complete"] is False


@pytest.mark.parametrize(
    "clock, start",
    [
        ("2026-11-23 06:41+00", datetime(2026, 11, 16, 12, 30, tzinfo=UTC)),
        ("2026-11-23 12:29:59+00", datetime(2026, 11, 16, 12, 30, tzinfo=UTC)),
        ("2026-11-23 12:30+00", datetime(2026, 11, 23, 12, 30, tzinfo=UTC)),
        ("2026-11-25 15:00+00", datetime(2026, 11, 23, 12, 30, tzinfo=UTC)),
    ],
    ids=["Monday morning", "a second before", "the start itself", "Wednesday"],
)
def test_the_default_start_is_the_latest_monday_half_past_noon_at_or_before_now(database, clock, start):
    """The clock is stopped by a `now()` that shadows the built-in: with pg_catalog listed after
    its schema on the search path, the query's unqualified `now()` resolves to it. Both are dropped
    with the transaction."""

    def setup(cursor):
        cursor.execute("CREATE SCHEMA test_clock")
        cursor.execute(
            "CREATE FUNCTION test_clock.now() RETURNS timestamptz LANGUAGE sql STABLE "
            f"AS $$ SELECT timestamptz '{clock}' $$"
        )
        cursor.execute("SET LOCAL search_path = test_clock, pg_catalog, public")

    assert publication(database, setup, start=None)["ranking_start"] == start


def provider(cursor, code):
    provider_id = str(uuid4())
    cursor.execute("INSERT INTO public.providers VALUES (%s, %s)", (provider_id, code))
    return provider_id


def test_a_dry_run_build_row_is_not_a_heartbeat(database):
    def setup(cursor):
        real, dry = provider(cursor, "real"), provider(cursor, "dry")
        cursor.execute(
            "INSERT INTO public.build_logs VALUES (%s, now() - interval '1 day', '{\"dry_run\": false}'),"
            " (%s, now() - interval '1 day', '{\"dry_run\": true}'), (%s, now() - interval '2 days', '{}')",
            (real, dry, dry),
        )

    result = run_case(database, setup, job.BUILD_HEARTBEAT_QUERY, start=None)

    beats = {r["code"]: r["last_logged"] for r in result["heartbeats"]}
    assert set(beats) == {"real", "dry"}
    assert beats["dry"] < beats["real"]


def test_new_games_fall_in_the_window_that_owns_each_edge(database):
    def setup(cursor):
        code = provider(cursor, "edges")
        for interval in (
            "7 days",
            "10 days",
            "14 days",
            "15 days",
            "18 days",
            "21 days",
            "21 days 1 second",
            "42 days",
            "42 days 1 second",
        ):
            cursor.execute(f"INSERT INTO public.games VALUES (%s, now() - interval '{interval}')", (code,))

    result = run_case(database, setup, job.GAME_WINDOWS_QUERY, start=None)

    (counts,) = result["game_windows"]
    assert counts == {"code": "edges", "last_week": 1, "week_before": 2, "week_before_that": 3, "baseline_4_weeks": 5}


def games_played(cursor, code, *rows):
    for days_ago, home, away, hidden in rows:
        cursor.execute(
            "INSERT INTO public.games (provider_id, game_date, home_score, away_score, is_excluded)"
            f" VALUES (%s, {job.ARIZONA_TODAY} - %s, %s, %s, %s)",
            (code, days_ago, home, away, hidden),
        )


def test_a_game_counts_as_played_from_eight_to_twenty_eight_days_ago(database):
    def setup(cursor):
        games_played(
            cursor,
            provider(cursor, "played"),
            (7, None, None, False),
            (8, None, None, False),
            (8, 2, None, False),
            (8, None, 1, None),
            (8, None, None, True),
            (20, 3, 1, False),
            (28, 0, 0, False),
            (29, None, None, False),
        )
        games_played(cursor, provider(cursor, "other"), (10, 1, 0, False), (12, 2, 2, False), (14, 0, 3, False))

    result = run_case(database, setup, job.UNSCORED_GAMES_QUERY, start=None)

    assert result["unscored_games"] == [
        {"code": "other", "played": 3, "unscored": 0},
        {"code": "played", "played": 5, "unscored": 3},
    ]


def test_game_ages_count_in_arizona_days(database):
    """At the daily check's 06:41 UTC it is still the previous day in Arizona, so a game eight
    Arizona days old is nine UTC days old. Each date holds a different number of games, so a window
    a day late or a day early counts differently. The clock is stopped as in the ranking-start test."""

    def setup(cursor):
        cursor.execute("CREATE SCHEMA test_clock")
        cursor.execute(
            "CREATE FUNCTION test_clock.now() RETURNS timestamptz LANGUAGE sql STABLE "
            "AS $$ SELECT timestamptz '2026-12-03 06:41+00' $$"
        )
        cursor.execute("SET LOCAL search_path = test_clock, pg_catalog, public")
        code = provider(cursor, "arizona")
        for day, games in (("2026-11-25", 1), ("2026-11-24", 2), ("2026-11-04", 4), ("2026-11-03", 8)):
            for _ in range(games):
                cursor.execute("INSERT INTO public.games (provider_id, game_date) VALUES (%s, %s)", (code, day))

    result = run_case(database, setup, job.UNSCORED_GAMES_QUERY, start=None)

    assert result["unscored_games"] == [{"code": "arizona", "played": 6, "unscored": 6}]


def queue(database, *rows):
    def setup(cursor):
        for status, processed, requested, completed in rows:
            cursor.execute(
                "INSERT INTO public.scrape_requests VALUES (%s, now() - %s::interval, now() - %s::interval,"
                " now() - %s::interval)",
                (status, processed, requested, completed),
            )

    return run_case(database, setup, job.SCRAPE_QUEUE_QUERY, start=None)


def test_a_request_is_stuck_after_six_hours_in_processing(database):
    result = queue(
        database,
        ("processing", "6 hours 1 minute", "7 hours", "1 year"),
        ("processing", "30 hours", "31 hours", "1 year"),
        ("processing", "5 hours 59 minutes", "7 hours", "1 year"),
        ("completed", "40 hours", "41 hours", "8 hours"),
    )

    with database.cursor() as cursor:
        cursor.execute("SELECT now()")
        (now,) = cursor.fetchone()
    assert result["stuck_processing"] == 2
    assert now - timedelta(hours=31) < result["oldest_stuck_claimed"] < now - timedelta(hours=29)


def test_a_request_in_processing_under_six_hours_is_not_stuck(database):
    result = queue(database, ("processing", "5 hours 59 minutes", "7 hours", "1 year"))

    assert (result["stuck_processing"], result["oldest_stuck_claimed"]) == (0, None)


@pytest.mark.parametrize(
    "status, completed, recent",
    [
        ("completed", "5 hours 59 minutes", True),
        ("completed", "6 hours 1 minute", False),
        ("failed", "1 minute", False),
    ],
)
def test_only_a_recent_completed_request_is_progress(database, status, completed, recent):
    assert queue(database, (status, "7 hours", "8 hours", completed))["completed_recently"] is recent


def test_the_oldest_pending_request_is_reported(database):
    result = queue(
        database,
        ("pending", "1 hour", "3 hours", "1 year"),
        ("pending", "1 hour", "5 hours", "1 year"),
        ("completed", "9 hours", "10 hours", "8 hours"),
    )

    with database.cursor() as cursor:
        cursor.execute("SELECT now()")
        (now,) = cursor.fetchone()
    assert now - timedelta(hours=6) < result["oldest_pending_requested"] < now - timedelta(hours=4)


def reddit_pulse_role(cursor, *settings, limit=3, login=True):
    """The login, created inside the case's transaction when this cluster has none, so the rollback
    removes it; role changes are transactional."""
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = 'reddit_pulse'")
    if not cursor.fetchone():
        cursor.execute("CREATE ROLE reddit_pulse NOLOGIN")
    cursor.execute("ALTER ROLE reddit_pulse RESET ALL")
    for setting in settings:
        cursor.execute(f"ALTER ROLE reddit_pulse SET {setting}")
    cursor.execute(f"ALTER ROLE reddit_pulse CONNECTION LIMIT {limit}")
    cursor.execute(f"ALTER ROLE reddit_pulse {'LOGIN' if login else 'NOLOGIN'}")


HEALTHY_SETTINGS = ("statement_timeout = '30s'", "idle_in_transaction_session_timeout = '60s'")
PULSE_NOW = datetime(2026, 11, 25, 15, 0, tzinfo=UTC)


def test_an_empty_pulse_table_reads_as_one_row_of_nulls(database):
    result = run_case(
        database,
        lambda cursor: reddit_pulse_role(
            cursor, "statement_timeout = '30s'", "idle_in_transaction_session_timeout = '60s'"
        ),
        job.REDDIT_PULSE_QUERY,
        start=None,
    )

    assert result == {
        "read_only": "off",
        "latest_week": None,
        "latest_run_at": None,
        "latest_status": None,
        "latest_failed": None,
        "latest_total": None,
        "latest_balance": None,
        "role_config": "idle_in_transaction_session_timeout=60s;statement_timeout=30s",
        "role_conn_limit": 3,
        "role_can_login": True,
        "role_password_expired": False,
        "role_db_overrides": 0,
    }
    assert job.reddit_pulse_findings(result, PULSE_NOW) == [
        job.Finding("reddit_pulse", "Reddit Pulse has never run", "", job.own_run_link())
    ]


def test_the_newest_pulse_week_by_run_time_wins(database):
    def setup(cursor):
        reddit_pulse_role(cursor)
        cursor.execute(
            "INSERT INTO public.reddit_pulse_weeks (week, run_at, status, total_calls, failed_calls, spend_usd,"
            " monid_balance_usd) VALUES"
            " ('2026-W51', now() - interval '3 days', 'complete', 15, 0, 0.004, 9.5),"
            " ('2026-W50', now() - interval '1 day', 'incomplete', 16, 2, 0.0052, NULL)"
        )

    result = run_case(database, setup, job.REDDIT_PULSE_QUERY, start=None)

    with database.cursor() as cursor:
        cursor.execute("SELECT now()")
        (now,) = cursor.fetchone()
    assert (result["latest_week"], result["latest_status"], result["latest_failed"], result["latest_total"]) == (
        "2026-W50",
        "incomplete",
        2,
        16,
    )
    assert result["latest_balance"] is None
    assert now - timedelta(days=2) < result["latest_run_at"] < now
    assert (result["role_config"], result["role_conn_limit"], result["role_can_login"]) == ("", 3, True)


def pulse_login_texts(result):
    return [f.text for f in job.reddit_pulse_findings(result, PULSE_NOW) if "login" in f.text]


def test_a_changed_connection_limit_is_read_and_reported(database):
    result = run_case(
        database, lambda cursor: reddit_pulse_role(cursor, *HEALTHY_SETTINGS, limit=10), job.REDDIT_PULSE_QUERY,
        start=None,
    )

    assert result["role_conn_limit"] == 10
    assert pulse_login_texts(result) == ["The Reddit Pulse database login's limits were changed"]


def test_a_per_database_override_of_the_login_is_read_and_reported(database):
    def setup(cursor):
        reddit_pulse_role(cursor, *HEALTHY_SETTINGS)
        cursor.execute("SELECT quote_ident(current_database())")
        (name,) = cursor.fetchone()
        cursor.execute(f"ALTER ROLE reddit_pulse IN DATABASE {name} SET statement_timeout = 0")

    result = run_case(database, setup, job.REDDIT_PULSE_QUERY, start=None)

    assert result["role_config"] == "idle_in_transaction_session_timeout=60s;statement_timeout=30s"
    assert result["role_db_overrides"] == 1
    assert pulse_login_texts(result) == ["The Reddit Pulse database login's limits were changed"]


def test_a_database_wide_setting_is_not_counted_as_an_override_of_the_login(database):
    """ALTER DATABASE ... SET is stored in pg_db_role_setting too, with setrole 0; it binds every
    login, so it is not this login's limits changing."""

    def setup(cursor):
        reddit_pulse_role(cursor, *HEALTHY_SETTINGS)
        cursor.execute("SELECT quote_ident(current_database())")
        (name,) = cursor.fetchone()
        cursor.execute(f"ALTER DATABASE {name} SET work_mem = '8MB'")

    result = run_case(database, setup, job.REDDIT_PULSE_QUERY, start=None)

    assert result["role_db_overrides"] == 0
    assert pulse_login_texts(result) == []


@pytest.mark.parametrize(
    "valid_until, expired",
    [("2000-01-01 00:00+00", True), ("infinity", False), ("2999-01-01 00:00+00", False), (None, False)],
)
def test_a_password_past_its_valid_until_time_is_read_and_reported(database, valid_until, expired):
    def setup(cursor):
        reddit_pulse_role(cursor, *HEALTHY_SETTINGS)
        if valid_until is not None:
            cursor.execute("ALTER ROLE reddit_pulse VALID UNTIL %s", (valid_until,))
            return
        cursor.execute("SELECT rolvaliduntil FROM pg_roles WHERE rolname = 'reddit_pulse'")
        if cursor.fetchone()[0] is not None:
            pytest.skip("this cluster's reddit_pulse role has a VALID UNTIL time, which SQL cannot clear")

    result = run_case(database, setup, job.REDDIT_PULSE_QUERY, start=None)

    assert result["role_password_expired"] is expired
    texts = ["The Reddit Pulse database login's password has expired"] if expired else []
    assert pulse_login_texts(result) == texts


def test_a_login_that_cannot_log_in_is_read_and_reported(database):
    result = run_case(
        database, lambda cursor: reddit_pulse_role(cursor, *HEALTHY_SETTINGS, login=False), job.REDDIT_PULSE_QUERY,
        start=None,
    )

    assert result["role_can_login"] is False
    assert pulse_login_texts(result) == ["The Reddit Pulse database login cannot log in"]


def test_a_missing_pulse_login_reads_as_null_role_columns(database):
    with database.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = 'reddit_pulse'")
        if cursor.fetchone():
            pytest.skip("this cluster has a reddit_pulse role")

    result = run_case(database, lambda cursor: None, job.REDDIT_PULSE_QUERY, start=None)

    role = ("role_config", "role_conn_limit", "role_can_login", "role_password_expired", "role_db_overrides")
    assert [result[column] for column in role] == [None, None, None, None, None]
