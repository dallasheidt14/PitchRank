"""Pin the canonical scrape-eligibility predicate and the migrations around it.

CI executes the top-up, active-team and refresh functions through
tests/integration/test_scrape_selection_sql.py. The text assertions here guard what that
cannot: the three copies of the predicate staying identical, the branches staying joined by
OR, the filter staying out of the two producers that must never carry it, the shape of the
functions nothing executes, and the grants every later migration could change.

Everything here resolves functions by NAME across every migration and reads the newest
definition of each. Pinning to specific migration filenames looks equivalent and is not:
functions in this repo are superseded by new files rather than edited in place, so a
path-pinned guard silently stops covering its function the moment anyone redefines it —
which is exactly the change it exists to catch.
"""

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from tests.unit.test_public_column_grants_migration import BROWSER, _function_grantees  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"

# The three functions that must carry the rule, and the two that must never.
# find_recently_active_teams and the yesterday-games job are the only automated
# producers that can re-enqueue a team that has started playing again; filtering
# either is what would make this a one-way door. The job selects in Python, so
# test_enqueue_yesterday_games guards it there; find_yesterday_null_score_teams
# stays listed because it is still deployed and the job mirrors its filters.
GATED_FUNCTIONS = ("find_stale_teams", "find_discovery_teams", "find_topup_teams")
REVIVAL_FUNCTIONS = ("find_recently_active_teams", "find_yesterday_null_score_teams")

REFRESH_FUNCTION = "refresh_team_scrape_activity"
COLUMNS_MIGRATION = MIGRATIONS / "20260827100000_add_teams_scrape_activity_columns.sql"

ANCHOR = "-- canonical-eligibility-v1"
# The anchor opens the block, so match it there rather than anywhere it is named —
# migration headers explain the convention and mention it in prose too.
ANCHORED_OPEN = re.compile(r"AND\s*\(\s*" + re.escape(ANCHOR))


def _sql(path: Path) -> str:
    """Read a migration with /* */ comments stripped.

    Line comments are deliberately kept: the anchor the extraction depends on is one.
    Use this for LOCATING things. For asserting that SQL *does* something, go through
    `_executable` — see below.
    """
    return re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)


def _executable(text: str) -> str:
    """`text` with `--` line comments removed, leaving only SQL the server runs.

    Behavioural assertions must go through this. A substring check against
    comment-preserving text is satisfied by a commented-out clause: writing
    `-- WHERE l.status <> 'error'` leaves valid SQL that silently stops excluding
    error rows, while every raw-substring assertion stays green.
    """
    return re.sub(r"--[^\n]*", "", text)


def _create_function(name_pattern: str) -> re.Pattern:
    """A CREATE OR REPLACE FUNCTION header for a name matching `name_pattern`, captured as group 1."""
    return re.compile(rf"(?is)create\s+or\s+replace\s+function\s+(?:public\.)?({name_pattern})\s*\(")


def _function_bodies(sql: str, name: str) -> list[str]:
    """Every dollar-quoted body defined for `name` in this SQL text."""
    bodies = []
    for match in _create_function(re.escape(name)).finditer(sql):
        start = sql.index("$$", match.end())
        end = sql.index("$$", start + 2)
        bodies.append(sql[start : end + 2])
    return bodies


def _create_statement(sql: str, name: str) -> str:
    """The last whole CREATE statement for `name` in this SQL text, header through closing `$$`.

    A file can define several functions, so anything read from a function's header (its return
    columns, say) must come from its own statement rather than the first match in the file.
    """
    start = list(_create_function(re.escape(name)).finditer(sql))[-1].start()
    body_start = sql.index("$$", start)
    return sql[start : sql.index("$$", body_start + 2) + 2]


def _newest_definition(name: str) -> tuple[Path, str]:
    """The migration that most recently defines `name`, and that body.

    Filenames are timestamp-prefixed, so sorting them is chronological order.
    """
    hits = [p for p in sorted(MIGRATIONS.glob("*.sql")) if _function_bodies(_sql(p), name)]
    assert hits, f"no migration defines {name}"
    return hits[-1], _function_bodies(_sql(hits[-1]), name)[-1]


def _paren_block(sql: str, open_idx: int) -> str:
    """The text from the `(` at `open_idx` through its matching `)`.

    A first-closing-paren regex cannot do this: the blocks it serves nest parens in
    EXISTS subqueries, COALESCE calls and INTERVAL expressions.
    """
    depth = 0
    i = open_idx
    while i < len(sql):
        char = sql[i]
        if char == "'":
            i = sql.index("'", i + 1) + 1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return sql[open_idx : i + 1]
        i += 1
    raise AssertionError(f"unbalanced parentheses after offset {open_idx}")


def _predicate_blocks(sql: str) -> list[str]:
    """Every anchored predicate in `sql`, each extracted to its matching paren."""
    return [_paren_block(sql, sql.index("(", anchor.start())) for anchor in ANCHORED_OPEN.finditer(sql)]


def _cte(body: str, name: str) -> str:
    """One CTE's own text, so an assertion about it cannot be satisfied by another CTE."""
    match = re.search(rf"\b{re.escape(name)} AS \(", body)
    assert match, f"no CTE named {name}"
    return _paren_block(body, match.end() - 1)


def _normalize(block: str) -> str:
    return "\n".join(line.rstrip() for line in block.splitlines())


def _flat(block: str) -> str:
    return re.sub(r"\s+", " ", block)


def _bare(block: str) -> str:
    """Flattened, with the -- commentary removed, so structure can be matched."""
    stripped = re.sub(r"--[^\n]*", "", block)
    return re.sub(r"\s+", " ", stripped).strip()


def _live_copies() -> list[str]:
    """The one predicate copy inside each gated function's newest definition."""
    copies = []
    for name in GATED_FUNCTIONS:
        _, body = _newest_definition(name)
        blocks = _predicate_blocks(body)
        assert len(blocks) == 1, f"{name} carries {len(blocks)} copies of the predicate, expected 1"
        copies.append(blocks[0])
    return copies


# --------------------------------------------------------------------------- #
# The predicate itself
# --------------------------------------------------------------------------- #


def test_every_gated_function_carries_exactly_one_copy():
    assert len(_live_copies()) == len(GATED_FUNCTIONS)


def test_no_other_function_carries_a_copy():
    """A copy anywhere outside the gated functions is drift the identity test
    below cannot see, because it only compares the copies it knows about.

    Counted against every definition of the gated functions, superseded ones
    included, because redefining one in a new migration adds a copy to the tree
    without adding one to the database.
    """
    total = 0
    gated = 0
    for path in sorted(MIGRATIONS.glob("*.sql")):
        sql = _sql(path)
        total += len(_predicate_blocks(sql))
        gated += sum(len(_predicate_blocks(body)) for name in GATED_FUNCTIONS for body in _function_bodies(sql, name))
    assert total == gated, f"{total - gated} copies of the predicate sit outside the gated functions"


def test_all_live_copies_are_identical():
    normalized = {_normalize(block) for block in _live_copies()}
    assert len(normalized) == 1, "the canonical eligibility predicate has drifted between copies"


def test_the_branches_are_joined_by_or():
    """Load-bearing, and not implied by the branch tests below: flipping the four
    top-level ORs to ANDs uniformly leaves every branch assertion passing while
    making the predicate unsatisfiable for every row, so all three functions
    return nothing and production scraping stops. The integration suite executes only
    find_topup_teams' copy, and its fixtures let some single flips through.
    """
    shape = re.compile(
        r"^\( "
        r"\(t\.last_fixture_at IS NOT NULL AND t\.last_fixture_at >= CURRENT_DATE - 30\) "
        r"OR EXISTS \(SELECT 1 FROM public\.ranking_history h "
        r"WHERE h\.team_id = t\.team_id_master AND h\.snapshot_date >= CURRENT_DATE - 30\) "
        r"OR \(t\.last_played_at IS NOT NULL AND t\.last_played_at > CURRENT_DATE - INTERVAL '12 months'\) "
        r"OR \(COALESCE\(t\.game_row_count, 0\) = 0 AND COALESCE\(t\.scrape_attempts, 0\) < 10\) "
        r"OR \(t\.last_scraped_at IS NULL OR t\.last_scraped_at < NOW\(\) - INTERVAL '6 months'\) "
        r"\)$"
    )
    for block in _live_copies():
        assert shape.match(_bare(block)), f"predicate shape changed:\n{_bare(block)}"


def test_every_copy_has_the_fixture_grace_branch():
    for block in _live_copies():
        assert re.search(
            r"t\.last_fixture_at IS NOT NULL AND t\.last_fixture_at >= CURRENT_DATE - 30",
            _flat(block),
        )


def test_every_copy_has_the_recently_ranked_branch():
    for block in _live_copies():
        assert re.search(
            r"EXISTS \(\s?SELECT 1 FROM public\.ranking_history h "
            r"WHERE h\.team_id = t\.team_id_master "
            r"AND h\.snapshot_date >= CURRENT_DATE - 30\s?\)",
            _flat(block),
        )


def test_every_copy_has_the_twelve_month_dormancy_branch():
    """Strictly greater-than, so the boundary day itself is dormant in all three."""
    for block in _live_copies():
        assert re.search(
            r"t\.last_played_at IS NOT NULL AND t\.last_played_at > CURRENT_DATE - INTERVAL '12 months'",
            _flat(block),
        )


def test_every_copy_has_the_never_productive_branch():
    """game_row_count, not last_played_at IS NULL: the latter would also capture
    the teams whose only rows are unscored or in the future."""
    for block in _live_copies():
        assert re.search(
            r"COALESCE\(t\.game_row_count, 0\) = 0 AND COALESCE\(t\.scrape_attempts, 0\) < 10",
            _flat(block),
        )


def test_every_copy_has_the_six_month_reprobe_branch():
    """Includes IS NULL deliberately: a never-scraped team with game rows would
    otherwise match no branch and be excluded permanently."""
    for block in _live_copies():
        assert re.search(
            r"t\.last_scraped_at IS NULL OR t\.last_scraped_at < NOW\(\) - INTERVAL '6 months'",
            _flat(block),
        )


def test_the_revival_producers_do_not_carry_the_predicate():
    for name in REVIVAL_FUNCTIONS:
        path, body = _newest_definition(name)
        assert ANCHOR not in body, f"{name}, newest definition in {path.name}, carries the eligibility predicate"


# --------------------------------------------------------------------------- #
# The placeholder-name clause
# --------------------------------------------------------------------------- #

# Every scrape-eligibility function skips a team with no real name, in both spellings that name
# has had. SQL `=` is case-sensitive, so the literal must be the stored name exactly.
PLACEHOLDER_FUNCTIONS = (
    "get_teams_to_scrape_limited",
    "get_scrape_eligibility_counts",
    "find_recently_active_teams",
    "find_stale_teams",
    "find_topup_teams",
    "find_discovery_teams",
)
PLACEHOLDER_CLAUSE = "NOT (t.team_name = 'Unknown team' OR t.team_name = 'unknown_' || t.provider_team_id)"
LEGACY_NAME = "'unknown_' ||"


def _defined_functions() -> set[str]:
    pattern = _create_function(r"\w+")
    return {m.group(1).lower() for p in MIGRATIONS.glob("*.sql") for m in pattern.finditer(_sql(p))}


def test_every_scrape_function_skips_both_placeholder_names():
    for name in PLACEHOLDER_FUNCTIONS:
        path, body = _newest_definition(name)
        assert _flat(_executable(body)).count(PLACEHOLDER_CLAUSE) == 1, (
            f"{name}, newest definition in {path.name}, does not skip both placeholder names exactly once"
        )


def test_no_function_reads_the_old_placeholder_name_alone():
    """A clause naming only unknown_<provider_team_id> lets every renamed team through."""
    for name in _defined_functions():
        path, body = _newest_definition(name)
        rest = _flat(_executable(body)).replace(PLACEHOLDER_CLAUSE, "")
        assert LEGACY_NAME not in rest, f"{name}, newest definition in {path.name}, reads the old placeholder name alone"


# --------------------------------------------------------------------------- #
# find_discovery_teams
# --------------------------------------------------------------------------- #


def test_discovery_signature_is_unchanged():
    """Adding or retyping an argument creates a second function beside this one instead
    of replacing it, leaving the old body live."""
    path, _ = _newest_definition("find_discovery_teams")
    sql = _flat(_executable(_sql(path)))
    assert "find_discovery_teams( p_provider_id uuid, p_row_limit integer DEFAULT 1000 )" in sql
    assert "RETURNS TABLE(team_id_master uuid, team_name text, provider_team_id text)" in sql


def test_discovery_reads_fixture_dates_instead_of_aggregating_games():
    """Aggregating every games row per call is whole-table work inside an 8s RPC
    budget; teams.last_fixture_at already carries both facts the query needs: whether a
    future fixture exists, and whether one fell in the last 90 days."""
    body = _bare(_discovery_body())
    assert not re.search(r"\bgames\b", body), f"find_discovery_teams reads games again:\n{body}"


def test_discovery_filters_and_sorts_candidates_before_the_predicate_reads_them():
    """The predicate probes ranking_history once per team it sees, so it filters the
    sorted subquery and the LIMIT stops it early. Moved inside, or with the outer order
    differing from the inner one, it runs for every candidate team. Pinned whole
    because no other test guards the scope filters or the ANDs joining them."""
    body = _bare(_discovery_body())
    expected_opening = (
        "$$ SELECT t.team_id_master, t.team_name, t.provider_team_id FROM ( "
        "SELECT tm.*, COALESCE(tm.last_fixture_at >= CURRENT_DATE - 90, false) AS has_recent "
        "FROM teams tm, (select extract(year from (now() - interval '7 months'))::int as yr) c "
        "WHERE tm.is_deprecated = false "
        "AND tm.provider_id = find_discovery_teams.p_provider_id "
        "AND (tm.last_fixture_at IS NULL OR tm.last_fixture_at <= CURRENT_DATE) "
        "AND (tm.age_group IS NULL OR UPPER(TRIM(tm.age_group)) NOT IN ('U8','U-8','U9','U-9')) "
        "AND (tm.birth_year IS NULL OR tm.birth_year NOT IN (c.yr - 21, c.yr - 20, c.yr - 8, c.yr - 7, c.yr - 6)) "
        "ORDER BY has_recent DESC, tm.last_scraped_at ASC NULLS FIRST ) t "
        "WHERE NOT (t.team_name = 'Unknown team' OR t.team_name = 'unknown_' || t.provider_team_id) "
        "AND ( (t.last_fixture_at"
    )
    assert body.startswith(expected_opening), f"find_discovery_teams' subquery shape changed:\n{body}"
    assert body.endswith(
        ") ORDER BY t.has_recent DESC, t.last_scraped_at ASC NULLS FIRST LIMIT find_discovery_teams.p_row_limit; $$"
    ), f"find_discovery_teams no longer ends by ordering and limiting the filtered rows:\n{body}"


# --------------------------------------------------------------------------- #
# find_topup_teams
# --------------------------------------------------------------------------- #


def test_topup_signature_takes_an_absolute_cutoff_and_an_offset():
    path, _ = _newest_definition("find_topup_teams")
    sql = _flat(_sql(path))
    assert "p_cutoff timestamptz" in sql
    assert "p_row_limit integer DEFAULT 1000" in sql
    assert "p_offset integer DEFAULT 0" in sql


def test_topup_filters_and_sorts_candidates_before_the_predicate_reads_them():
    """Pinned whole, so the ANDs joining the filters and the tier conditions are guarded too.

    The shape is find_discovery_teams': the predicate's ranking_history probe filters a
    sorted subquery so the LIMIT stops it early, and the outer order must repeat the inner
    one, or a second sort above the predicate drains it. team_id_master ends both orders
    because last_scraped_at is stamped per run, so tie groups span thousands of rows and
    OFFSET paging without a unique key repeats or skips them. Every parameter is consumed:
    PostgreSQL accepts one declared and ignored, and a cutoff recomputed as
    `NOW() - INTERVAL '14 days'` would re-evaluate membership between pages."""
    body = _bare(_topup_body())
    expected_opening = (
        "$$ SELECT t.team_id_master, t.team_name, t.provider_id, t.provider_team_id, "
        "t.age_group, t.birth_year, t.last_scraped_at FROM ( "
        "SELECT tm.team_id_master, tm.team_name, tm.provider_id, tm.provider_team_id, "
        "tm.age_group, tm.birth_year, tm.last_scraped_at, tm.last_fixture_at, "
        "tm.last_played_at, tm.game_row_count, tm.scrape_attempts, "
        "CASE WHEN tm.sighted_at IS NOT NULL "
        "AND (tm.own_scraped_at IS NULL OR tm.sighted_at > tm.own_scraped_at + interval '1 day') THEN 0 "
        "WHEN tm.last_played_at >= CURRENT_DATE - 30 THEN 1 ELSE 2 END AS scrape_tier "
        "FROM public.teams tm LEFT JOIN (SELECT DISTINCT l.team_id FROM public.team_scrape_log l "
        "WHERE l.provider_id = find_topup_teams.p_provider_id "
        "AND l.scraped_at >= find_topup_teams.p_cutoff) recent ON recent.team_id = tm.team_id_master, "
        "(select extract(year from (now() - interval '7 months'))::int as yr) c "
        "WHERE tm.provider_id = find_topup_teams.p_provider_id "
        "AND ( tm.last_scraped_at < find_topup_teams.p_cutoff "
        "OR ( tm.own_scraped_at < find_topup_teams.p_cutoff "
        "AND tm.sighted_at > tm.own_scraped_at + interval '1 day' "
        "AND recent.team_id IS NULL ) ) "
        "AND tm.is_deprecated = false "
        "AND tm.last_played_at >= LEAST(make_date(c.yr, 8, 1), CURRENT_DATE - 75) "
        "AND (tm.age_group IS NULL OR UPPER(TRIM(tm.age_group)) NOT IN ('U8','U-8','U9','U-9')) "
        "AND (tm.birth_year IS NULL OR tm.birth_year NOT IN (c.yr - 21, c.yr - 20, c.yr - 8, c.yr - 7, c.yr - 6)) "
        "ORDER BY scrape_tier, tm.last_scraped_at DESC NULLS LAST, tm.team_id_master ) t "
        "WHERE NOT (t.team_name = 'Unknown team' OR t.team_name = 'unknown_' || t.provider_team_id) "
        "AND ( (t.last_fixture_at"
    )
    assert body.startswith(expected_opening), f"find_topup_teams' subquery shape changed:\n{body}"
    assert body.endswith(
        ") ORDER BY t.scrape_tier, t.last_scraped_at DESC NULLS LAST, t.team_id_master "
        "LIMIT find_topup_teams.p_row_limit OFFSET find_topup_teams.p_offset; $$"
    ), f"find_topup_teams no longer ends by ordering and paging the filtered rows:\n{body}"


def test_topup_returns_exactly_the_columns_the_scrape_path_reads():
    from scripts.drain_queue import _TEAM_KEYS

    path, _ = _newest_definition("find_topup_teams")
    statement = _create_statement(_sql(path), "find_topup_teams")
    returns = re.search(r"RETURNS TABLE\((.*?)\)\s*LANGUAGE", _flat(statement)).group(1)
    columns = [part.strip().split()[0] for part in returns.split(",")]
    assert columns == list(_TEAM_KEYS)


# --------------------------------------------------------------------------- #
# find_recently_active_teams
# --------------------------------------------------------------------------- #


def _active_body() -> str:
    _, body = _newest_definition("find_recently_active_teams")
    return _executable(body)


def test_active_team_cooldown_counts_our_own_scrapes_not_last_scraped_at():
    """The importer stamps last_scraped_at on both teams of every saved game, so a
    cooldown on it holds a team back whenever an opponent's page is read, as if we had
    scraped the team ourselves. team_scrape_log, resolved to the survivor, is the record
    of our own scrapes."""
    body = _flat(_active_body())
    assert "last_scraped_at" not in body
    assert _flat(_cte(body, "recent_own")) == (
        "( SELECT DISTINCT COALESCE(mm.canonical_team_id, l.team_id) AS master_id "
        "FROM public.team_scrape_log l "
        "LEFT JOIN public.team_merge_map mm ON mm.deprecated_team_id = l.team_id "
        "WHERE l.provider_id = find_recently_active_teams.p_provider_id "
        "AND l.status IN ('success', 'partial') "
        "AND l.scraped_at >= NOW() - make_interval(hours => find_recently_active_teams.p_cooldown_hours) )"
    )


def test_active_team_cooldown_is_an_anti_join_on_resolved_ids():
    """Matching the log against each team's merged-away ids inside the anti-join, as an
    OR ... IN (subquery), re-runs that subquery once per (team, log row) pair."""
    body = _flat(_active_body())
    assert "AND NOT EXISTS (SELECT 1 FROM recent_own r WHERE r.master_id = t.team_id_master)" in body
    assert " IN (SELECT" not in body


def test_active_team_returns_the_registration_the_game_carried():
    """A merge survivor can hold several GotSport registrations; the one to scrape is the
    one the recent game was played under, not whichever teams.provider_team_id names."""
    assert "SELECT DISTINCT t.team_id_master, t.team_name, rm.provider_team_id" in _flat(_active_body())


def test_active_team_cooldown_defaults_to_six_days_and_reads_the_log_as_definer():
    """Pins the owner's six-day default and the definer rights the log read needs:
    team_scrape_log's RLS hides every row from the browser roles, so an invoker call under
    the anon key would silently drop the cooldown."""
    path, _ = _newest_definition("find_recently_active_teams")
    statement = _flat(_executable(_create_statement(_sql(path), "find_recently_active_teams")))
    assert "p_cooldown_hours integer DEFAULT 144," in statement
    assert "LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$" in statement


# --------------------------------------------------------------------------- #
# The columns and the refresh
# --------------------------------------------------------------------------- #


def test_all_four_columns_are_added_idempotently():
    sql = _sql(COLUMNS_MIGRATION)
    for column, type_name in (
        ("last_played_at", "DATE"),
        ("last_fixture_at", "DATE"),
        ("game_row_count", "INTEGER"),
        ("scrape_attempts", "INTEGER"),
    ):
        assert f"ADD COLUMN IF NOT EXISTS {column} {type_name}" in sql
        assert f"COMMENT ON COLUMN teams.{column}" in sql


def _refresh_body() -> str:
    _, body = _newest_definition(REFRESH_FUNCTION)
    return _executable(body)


def _discovery_body() -> str:
    _, body = _newest_definition("find_discovery_teams")
    return _executable(body)


def _topup_body() -> str:
    _, body = _newest_definition("find_topup_teams")
    return _executable(body)


def _refresh_update_statement() -> str:
    """The batch UPDATE alone, so assertions about it cannot be satisfied by prose."""
    body = _refresh_body()
    start = body.index("UPDATE public.teams t")
    return body[start : body.index(";", start) + 1]


def test_refresh_pages_by_keyset_rather_than_running_whole_table():
    """A function cannot raise its own statement_timeout — PostgreSQL arms that
    timer once per top-level command — and a service-role PostgREST request
    inherits an 8s budget, so a single whole-table call is cancelled every run."""
    body = _refresh_body()
    assert "p_after" in body and "LIMIT p_batch_size" in body
    assert "SET LOCAL statement_timeout" not in body, (
        "SET LOCAL cannot extend the timer already armed for this call; it reads as a "
        "guard while providing none"
    )


def test_refresh_returns_the_pages_last_id_so_the_caller_can_advance():
    path, _ = _newest_definition(REFRESH_FUNCTION)
    assert "RETURNS TABLE (rows_changed integer, last_team_id uuid)" in _sql(path)

    body = _flat(_refresh_body())
    # Over the whole page, not over the rows that changed: a page where nothing
    # moved must still carry the walk forward or the caller loops forever.
    assert "SELECT b.team_id_master INTO v_last" in body
    assert "ORDER BY b.team_id_master DESC LIMIT 1" in body
    # PostgreSQL has no max(uuid); reaching for it raises 42883 at plan time and
    # fails the entire call.
    assert "MAX(b.team_id_master)" not in body


def test_refresh_counts_a_game_once_when_a_merge_pulls_both_endpoints_together():
    """When a merge pulls both endpoints of a game onto one canonical team, both endpoint
    joins match it, and the two rows differ in the side's registration, so the id is
    carried and game_row_count counts it DISTINCT."""
    body = _flat(_refresh_body())
    assert "g.id AS game_id" in body
    assert "COUNT(DISTINCT gr.game_id) AS game_row_count" in _flat(_cte(body, "game_agg"))


def test_refresh_keys_the_batch_off_teams():
    """A games-driven key set cannot emit a row for a zero-game team, which is
    exactly the cohort the never-productive branch exists to describe."""
    body = _flat(_refresh_body())
    assert "FROM batch b LEFT JOIN game_agg g ON g.canonical_id = b.team_id_master" in body
    assert "LEFT JOIN log_agg l ON l.canonical_id = b.team_id_master" in body
    assert "LEFT JOIN sighted s ON s.canonical_id = b.team_id_master" in body


def test_refresh_materialises_counts_as_zero_not_null():
    body = _flat(_refresh_body())
    assert "COALESCE(g.game_row_count, 0)::integer" in body
    assert "COALESCE(l.non_error_attempts, 0)::integer" in body


def test_refresh_gathers_merged_away_ids_before_aggregating():
    """A merge repoints neither games nor team_scrape_log, so a page that reads
    only its canonical ids undercounts every team that has absorbed one."""
    body = _flat(_refresh_body())
    assert "FROM public.team_merge_map m JOIN batch b ON b.team_id_master = m.canonical_team_id" in body
    assert "JOIN public.games g ON g.home_team_master_id = s.source_id" in body
    assert "JOIN public.games g ON g.away_team_master_id = s.source_id" in body
    assert "JOIN public.team_scrape_log l ON l.team_id = s.source_id" in body


def test_refresh_separates_played_from_scheduled():
    """last_played_at is scored games only and last_fixture_at is every row; that
    difference is what separates the 12-month dormancy branch from the 30-day
    grace. Dropping the FILTER makes dormancy match any recent fixture and the
    whole rule no-ops; adding one to last_fixture_at kills the grace branch."""
    body = _flat(_refresh_body())
    assert (
        "MAX(gr.game_date) FILTER ( WHERE gr.home_score IS NOT NULL AND gr.away_score IS NOT NULL ) "
        "AS last_played_at" in body
    )
    assert "MAX(gr.game_date) AS last_fixture_at" in body


def test_refresh_excludes_error_rows_from_the_attempt_count():
    """Bulk consumers persist WAF blocks and 404s as status='error'; counting them
    would let transient failures retire a live team as never-productive."""
    assert "WHERE l.status <> 'error'" in _flat(_refresh_body())


REFRESHED_COLUMNS = (
    "last_played_at",
    "last_fixture_at",
    "game_row_count",
    "scrape_attempts",
    "own_scraped_at",
    "sighted_at",
)
STORED_TUPLE = "(" + ", ".join(f"t.{c}" for c in REFRESHED_COLUMNS) + ")"
COMPUTED_TUPLE = "(" + ", ".join(f"b.{c}" for c in REFRESHED_COLUMNS) + ")"


def test_refresh_only_writes_rows_whose_values_moved():
    """Asserted against the UPDATE statement itself. A file-wide substring check
    is satisfied by the migration's own header comment and cannot fail. A column
    left out of the comparison is written only when another one moves."""
    update = _flat(_refresh_update_statement())
    assert f"{STORED_TUPLE} IS DISTINCT FROM {COMPUTED_TUPLE}" in update
    for column in REFRESHED_COLUMNS:
        assert re.search(rf"\b{column} = b\.{column}\b", update), f"the UPDATE no longer sets {column}"


def test_refresh_dry_run_counts_without_writing():
    body = _refresh_body()
    dry_branch = body[body.index("IF p_dry_run THEN") : body.index("ELSE")]
    assert "SELECT COUNT(*) INTO v_changed" in dry_branch
    assert f"{STORED_TUPLE} IS DISTINCT FROM {COMPUTED_TUPLE}" in _flat(dry_branch)
    assert "UPDATE" not in dry_branch.upper()


def test_refresh_carries_each_sides_registration_with_its_own_join():
    """The sighting is keyed on the team's side of the game, so the home arm must carry
    the home registration and the away arm the away one."""
    game_rows = _flat(_cte(_refresh_body(), "game_rows"))
    assert (
        "g.home_provider_id::text AS side_pid FROM sources s "
        "JOIN public.games g ON g.home_team_master_id = s.source_id" in game_rows
    )
    assert (
        "g.away_provider_id::text AS side_pid FROM sources s "
        "JOIN public.games g ON g.away_team_master_id = s.source_id" in game_rows
    )


def test_refresh_own_scrape_counts_only_our_gotsport_scrapes_that_reached_the_provider():
    """An error row is a scrape that never read the page (a WAF block, a timeout), and
    another provider's scrape says nothing about the GotSport page."""
    body = _flat(_refresh_body())
    assert "SELECT p.id INTO v_gotsport FROM public.providers p WHERE p.code = 'gotsport';" in body
    assert _flat(_cte(body, "log_agg")) == (
        "( SELECT s.canonical_id, COUNT(*) AS non_error_attempts, "
        "MAX(l.scraped_at) FILTER ( WHERE l.provider_id = v_gotsport AND l.status IN ('success', 'partial') ) "
        "AS own_scraped_at FROM sources s "
        "JOIN public.team_scrape_log l ON l.team_id = s.source_id "
        "WHERE l.status <> 'error' "
        "GROUP BY s.canonical_id )"
    )


def test_refresh_sighting_is_this_rows_registration_read_from_another_page():
    """Pinned whole so the ANDs are guarded too. The side must carry the row's own
    registration, so the top-up scrapes the registration that was seen; the source page
    must not be that registration's, so the team's own scrape is not a sighting of it;
    and CURRENT_DATE bounds it, because a scored row dated in the future is not
    evidence the team played."""
    body = _flat(_refresh_body())
    assert "v_season_start date := make_date(extract(year from (now() - interval '7 months'))::int, 8, 1);" in body
    assert _flat(_cte(body, "sighted")) == (
        "( SELECT gr.canonical_id, MAX(gr.created_at) AS sighted_at FROM game_rows gr "
        "JOIN batch b ON b.team_id_master = gr.canonical_id "
        "WHERE b.provider_id = v_gotsport "
        "AND gr.provider_id = v_gotsport "
        "AND gr.home_score IS NOT NULL AND gr.away_score IS NOT NULL "
        "AND NOT gr.is_excluded "
        "AND gr.game_date BETWEEN v_season_start AND CURRENT_DATE "
        "AND gr.side_pid = b.provider_team_id "
        r"AND substring(gr.source_url from 'gotsport\.com/teams/([0-9]+)') IS DISTINCT FROM b.provider_team_id "
        "GROUP BY gr.canonical_id )"
    )


# --------------------------------------------------------------------------- #
# Server-only RPCs
# --------------------------------------------------------------------------- #

# Each is SECURITY DEFINER, so EXECUTE alone decides who can run it with the owner's rights.
# Name -> argument types, in the form _function_grantees compares.
SERVER_ONLY_RPCS = {
    "find_topup_teams": "uuid, timestamptz, integer, integer",
    "refresh_team_scrape_activity": "uuid, integer, boolean",
    "find_recently_active_teams": "uuid, integer, integer, integer",
}


@pytest.mark.parametrize("name", sorted(SERVER_ONLY_RPCS))
def test_no_browser_role_can_execute_a_server_only_rpc(name):
    """Replays every migration's CREATE, DROP, GRANT and REVOKE in order, so a later file that
    re-grants the function, grouped or schema-wide, or drops and re-creates it with the default
    grants fails here."""
    granted = _function_grantees(name, SERVER_ONLY_RPCS[name])
    assert granted is not None, f"no migration creates {name}({SERVER_ONLY_RPCS[name]})"
    assert not granted & {"public", *BROWSER}, f"{name} is executable by {sorted(granted)}"


@pytest.mark.parametrize("name", sorted(SERVER_ONLY_RPCS))
def test_the_newest_definition_restates_the_lockdown(name):
    """CREATE OR REPLACE keeps whatever ACL the function had, so the file that last defines it
    restates both statements, each matched whole through its `;`."""
    path, _ = _newest_definition(name)
    sql = _sql(path)
    statement = _create_statement(sql, name)
    after = _flat(_executable(sql[sql.rindex(statement) + len(statement) :]))
    signature = f"public.{name}({SERVER_ONLY_RPCS[name]})"
    assert after.count(f"REVOKE EXECUTE ON FUNCTION {signature} FROM PUBLIC, anon, authenticated;") == 1, (
        f"{path.name} does not revoke {name} from every browser role exactly once"
    )
    assert after.count(f"GRANT EXECUTE ON FUNCTION {signature} TO service_role;") == 1, (
        f"{path.name} does not grant {name} to service_role exactly once"
    )


@pytest.mark.parametrize("name", sorted(SERVER_ONLY_RPCS))
def test_no_later_migration_touches_a_server_only_rpc(name):
    """_function_grantees reads the grant forms it knows; a later file can also grant with no
    argument list, spell a type another way, grant ON ROUTINE, or drop the function and create
    it plainly with the default grants. Any later mention fails here, so a new migration that
    touches one of these functions has to widen this guard on purpose."""
    path, _ = _newest_definition(name)
    mention = re.compile(rf"(?i)\b{name}\b")
    later = [
        p.name for p in sorted(MIGRATIONS.glob("*.sql")) if p.name > path.name and mention.search(_executable(_sql(p)))
    ]
    assert not later, f"{later} touch {name} after its newest definition in {path.name}; check its body and grants"
