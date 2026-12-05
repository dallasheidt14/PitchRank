"""Execute the national rankings count functions against PostgreSQL.

Each function's newest defining migration (found by name) is executed whole and twice, so its
own GRANTs run as they do live and a re-apply is proven safe. The rows exercise every filter the
counts apply, and the no-argument call counts every age.
"""

import re
from uuid import uuid4

import pytest

from tests.unit.test_scrape_activity_predicate import _newest_definition

COUNT_FUNCTIONS = ("get_national_rankings_count", "get_national_active_count")

# (age_group, gender, status, power_score_final, is_deprecated)
ROWS = [
    ("u12", "Male", "Active", 0.5, False),
    ("U12", "Male", "Active", 0.5, False),
    ("12", "Male", "Not Enough Ranked Games", 0.5, False),
    ("u12", "Male", "Active", 0.5, None),
    ("u12", "Female", "Active", 0.5, False),
    ("u12", "Male", "Active", 0.5, True),
    ("u12", "Male", "Active", None, False),
    ("u12", "Male", "Inactive", 0.5, False),
    ("u18", "Male", "Active", 0.5, False),
    ("u19", "Male", "Active", 0.5, False),
    ("u13", "Male", "Active", 0.5, False),
]


@pytest.fixture(scope="module")
def database(postgres_database):
    with postgres_database("national_count_") as (connection, _):
        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE public.teams (team_id_master uuid PRIMARY KEY, is_deprecated boolean);
                CREATE TABLE public.rankings_full (
                  team_id uuid PRIMARY KEY REFERENCES public.teams (team_id_master),
                  age_group text,
                  gender text,
                  status text,
                  power_score_final double precision
                );
                CREATE INDEX idx_rankings_full_age_gender ON public.rankings_full (age_group, gender);
                GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
                GRANT SELECT ON public.teams, public.rankings_full TO anon, authenticated;
            """)
            for age_group, gender, status, power_score, deprecated in ROWS:
                team_id = str(uuid4())
                cursor.execute("INSERT INTO public.teams VALUES (%s, %s)", (team_id, deprecated))
                cursor.execute(
                    "INSERT INTO public.rankings_full VALUES (%s, %s, %s, %s, %s)",
                    (team_id, age_group, gender, status, power_score),
                )
            for path in sorted({_newest_definition(name)[0] for name in COUNT_FUNCTIONS}):
                for _ in range(2):
                    cursor.execute(path.read_text(encoding="utf-8"))
        yield connection


def count(connection, function, *args, role=None):
    with connection.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            if role:
                cursor.execute(f"SET LOCAL ROLE {role}")
            placeholders = ", ".join(["%s"] * len(args))
            cursor.execute(f"SELECT public.{function}({placeholders})", args)
            (value,) = cursor.fetchone()
            return value
        finally:
            cursor.execute("ROLLBACK")


@pytest.mark.parametrize(
    ("age", "gender", "expected"),
    [
        ("12", "M", 4),
        ("12", "B", 4),
        ("12", "", 5),
        ("12", "F", 1),
        ("12", "G", 1),
        ("19", "M", 2),
        ("18", "M", 2),
        ("13", "M", 1),
        ("", "M", 7),
        ("", "", 8),
    ],
)
def test_national_rankings_count(database, age, gender, expected):
    assert count(database, "get_national_rankings_count", age, gender) == expected


@pytest.mark.parametrize(
    ("age", "gender", "expected"),
    [
        ("12", "M", 3),
        ("12", "F", 1),
        ("12", "", 4),
        ("18", "M", 2),
        ("", "M", 6),
        ("", "", 7),
    ],
)
def test_national_active_count(database, age, gender, expected):
    assert count(database, "get_national_active_count", age, gender) == expected


@pytest.mark.parametrize(
    ("function", "expected"), [("get_national_rankings_count", 8), ("get_national_active_count", 7)]
)
def test_no_arguments_count_every_age(database, function, expected):
    assert count(database, function) == expected


@pytest.mark.parametrize("function", COUNT_FUNCTIONS)
@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_browser_roles_can_call(database, function, role):
    assert count(database, function, "12", "M", role=role) == (4 if function == "get_national_rankings_count" else 3)


@pytest.mark.parametrize("function", COUNT_FUNCTIONS)
def test_one_age_count_seeks_the_age_index(database, function):
    """The body is planned without its argument values, so its age filter reaches the index only when it
    is not OR'd with a test for an empty p_age; auto_explain logs the plan the function really ran, and
    seqscan is off because a table this small would be scanned whole whatever the filter."""
    with database.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            cursor.execute("LOAD 'auto_explain'")
            cursor.execute("SET LOCAL auto_explain.log_nested_statements = on")
            cursor.execute("SET LOCAL auto_explain.log_min_duration = 0")
            cursor.execute("SET LOCAL client_min_messages = log")
            cursor.execute("SET LOCAL enable_seqscan = off")
            del database.notices[:]
            cursor.execute(f"SELECT public.{function}('12', 'M')")
            plans = "".join(database.notices)
        finally:
            cursor.execute("ROLLBACK")
    assert re.search(r"Index Cond: \(age_group = ANY", plans), plans
