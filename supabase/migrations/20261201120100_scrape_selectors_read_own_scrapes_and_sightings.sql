-- The top-up and active-team selectors stop spending scrapes on teams with little to find.
--
-- Apply only after 20261201120000 is applied AND refresh_team_scrape_activity has run, since
-- find_topup_teams reads the two columns it adds and orders by them.
--
-- find_topup_teams (otherwise as in 20261121000400):
--   * skips merged-away rows, and teams whose newest scored game is older than this season's
--     Aug 1 or 75 days ago, whichever reaches further back. The 75-day bridge (owner,
--     2026-11-30) keeps August from running dry: on Aug 1 no team has a game in the new season;
--   * orders by tier, then by the order it had: 0 = a sighting of this row's registration more
--     than a day newer than our own last scrape of it, 1 = a scored game in the last 30 days,
--     2 = the rest. The day's margin is because drain_queue.py logs a batch's scrapes before
--     importing it, and the import follows the whole scrape phase: when two teams in one batch
--     played each other, the game is saved up to a few hours after both log rows, from one of
--     the two pages, and would otherwise read as a sighting of a team we had just scraped.
--   A sighting is usually 14 days old before the top-up can take its team: the importer stamps
--   last_scraped_at on both teams of every game it saves, so the game that sights a team also
--   puts it inside the p_cutoff gate (owner, 2026-11-30).
--   The floor and the tiers read CURRENT_DATE and the refreshed columns, not p_cutoff, so a
--   paging walk across midnight UTC or a refresh can move a team between pages.
--   Each page sorts every candidate, since no index supplies the tier order; the recent-play
--   floor is what keeps that inside the 8 s statement_timeout a service-role call inherits.
--   The floor also satisfies the shared predicate's 12-month branch, so that block excludes
--   nothing here; it stays byte-identical to the other two copies so they cannot drift.
--
-- find_recently_active_teams (otherwise as in 20261121000400):
--   * the cooldown counts our own GotSport success/partial scrapes in team_scrape_log, resolved
--     through team_merge_map, instead of teams.last_scraped_at, which the importer stamps on both
--     teams of every saved game. p_cooldown_hours defaults to 144 (6 days, owner 2026-11-30): a
--     queued team is scraped hours after the daily run, so a full week would still cover the run
--     a week later, and a team that plays every weekend would slide a day later each week.
--     It reads the log rather than teams.own_scraped_at, which only the daily refresh writes
--     and so lags by up to a day;
--   * becomes SECURITY DEFINER with an empty search_path and is locked to service_role, on
--     purpose. team_scrape_log's RLS hides every row from anon and authenticated, so an
--     invoker call under the anon key would read no log rows and silently drop the cooldown;
--     refusing that call is better.
--
-- Signatures are unchanged (only a default's value moves), so CREATE OR REPLACE creates no
-- overload. Every attribute is restated, and both REVOKE/GRANT pairs are written out.

CREATE OR REPLACE FUNCTION public.find_topup_teams(
    p_provider_id uuid,
    p_cutoff timestamptz,
    p_row_limit integer DEFAULT 1000,
    p_offset integer DEFAULT 0
)
RETURNS TABLE(
    team_id_master uuid,
    team_name text,
    provider_id uuid,
    provider_team_id text,
    age_group text,
    birth_year integer,
    last_scraped_at timestamptz
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
    SELECT t.team_id_master, t.team_name, t.provider_id, t.provider_team_id,
           t.age_group, t.birth_year, t.last_scraped_at
    FROM (
        SELECT tm.team_id_master, tm.team_name, tm.provider_id, tm.provider_team_id,
               tm.age_group, tm.birth_year, tm.last_scraped_at, tm.last_fixture_at,
               tm.last_played_at, tm.game_row_count, tm.scrape_attempts,
               CASE
                 WHEN tm.sighted_at IS NOT NULL
                  AND (tm.own_scraped_at IS NULL OR tm.sighted_at > tm.own_scraped_at + interval '1 day') THEN 0
                 WHEN tm.last_played_at >= CURRENT_DATE - 30 THEN 1
                 ELSE 2
               END AS scrape_tier
        FROM public.teams tm,
             (select extract(year from (now() - interval '7 months'))::int as yr) c
        WHERE tm.provider_id = find_topup_teams.p_provider_id
          AND tm.last_scraped_at < find_topup_teams.p_cutoff
          AND tm.is_deprecated = false
          AND tm.last_played_at >= LEAST(make_date(c.yr, 8, 1), CURRENT_DATE - 75)
          -- Age filters: PitchRank supports U10-U19 only.
          AND (tm.age_group IS NULL OR UPPER(TRIM(tm.age_group)) NOT IN ('U8','U-8','U9','U-9'))
          AND (tm.birth_year IS NULL OR tm.birth_year NOT IN (c.yr - 21, c.yr - 20, c.yr - 8, c.yr - 7, c.yr - 6))
        -- team_id_master breaks ties for stable OFFSET paging: last_scraped_at is stamped
        -- per run, so tie groups span thousands of rows.
        ORDER BY scrape_tier, tm.last_scraped_at DESC NULLS LAST, tm.team_id_master
    ) t
    -- Filtering outside the sorted subquery stops the predicate's ranking_history probe once
    -- the LIMIT is filled, instead of running it on every candidate team.
    -- Placeholder unknown filter.
    WHERE NOT (t.team_name = 'Unknown team' OR t.team_name = 'unknown_' || t.provider_team_id)
      AND ( -- canonical-eligibility-v1
            -- a fixture in the future, or within the last 30 days (late scores, outages)
            (t.last_fixture_at IS NOT NULL AND t.last_fixture_at >= CURRENT_DATE - 30)
            -- ranked in any snapshot in the last 30 days
         OR EXISTS (SELECT 1 FROM public.ranking_history h
                     WHERE h.team_id = t.team_id_master
                       AND h.snapshot_date >= CURRENT_DATE - 30)
            -- played recently enough
         OR (t.last_played_at IS NOT NULL
             AND t.last_played_at > CURRENT_DATE - INTERVAL '12 months')
            -- never produced a game, but not yet proven futile
         OR (COALESCE(t.game_row_count, 0) = 0 AND COALESCE(t.scrape_attempts, 0) < 10)
            -- six-month re-probe: nothing filtered stays filtered forever
         OR (t.last_scraped_at IS NULL
             OR t.last_scraped_at < NOW() - INTERVAL '6 months')
      )
    -- Must match the subquery's order, which then satisfies it with no second sort; any
    -- other order makes that sort drain the filter, probing every candidate team.
    ORDER BY t.scrape_tier, t.last_scraped_at DESC NULLS LAST, t.team_id_master
    LIMIT find_topup_teams.p_row_limit
    OFFSET find_topup_teams.p_offset;
$$;

REVOKE EXECUTE ON FUNCTION public.find_topup_teams(uuid, timestamptz, integer, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.find_topup_teams(uuid, timestamptz, integer, integer) TO service_role;

COMMENT ON FUNCTION public.find_topup_teams(uuid, timestamptz, integer, integer) IS
  'Eligible GotSport teams last scraped before p_cutoff, for the drainers to top up a short or '
  'empty queue batch. Skips merged-away rows and teams with no scored game since this season''s '
  'Aug 1 or the last 75 days, whichever is earlier; orders teams sighted more than a day after '
  'our own last scrape first, then teams that played in the last 30 days, then the rest, most '
  'recently scraped first within each.';

CREATE OR REPLACE FUNCTION public.find_recently_active_teams(
    p_provider_id uuid,
    p_active_window_days integer DEFAULT 3,
    p_cooldown_hours integer DEFAULT 144,
    p_row_limit integer DEFAULT 2000
)
RETURNS TABLE(team_id_master uuid, team_name text, provider_team_id text)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
    WITH active_masters AS (
        SELECT home_team_master_id AS master_id, home_provider_id::text AS provider_team_id
        FROM public.games
        WHERE game_date >= CURRENT_DATE - make_interval(days => find_recently_active_teams.p_active_window_days)
          AND game_date <= CURRENT_DATE
          AND is_excluded = false
          AND home_team_master_id IS NOT NULL
          AND home_provider_id IS NOT NULL
          AND provider_id = find_recently_active_teams.p_provider_id
        UNION
        SELECT away_team_master_id AS master_id, away_provider_id::text AS provider_team_id
        FROM public.games
        WHERE game_date >= CURRENT_DATE - make_interval(days => find_recently_active_teams.p_active_window_days)
          AND game_date <= CURRENT_DATE
          AND is_excluded = false
          AND away_team_master_id IS NOT NULL
          AND away_provider_id IS NOT NULL
          AND provider_id = find_recently_active_teams.p_provider_id
    ),
    resolved_masters AS (
        SELECT COALESCE(mm.canonical_team_id, am.master_id) AS master_id,
               am.provider_team_id
        FROM active_masters am
        LEFT JOIN public.team_merge_map mm ON mm.deprecated_team_id = am.master_id
    ),
    -- Every team we scraped ourselves inside the cooldown, resolved to its survivor once.
    -- Matching the log against a team's merged-away ids per row instead, as an OR ... IN
    -- (subquery) in the anti-join, re-runs that subquery for every (team, log row) pair.
    recent_own AS (
        SELECT DISTINCT COALESCE(mm.canonical_team_id, l.team_id) AS master_id
        FROM public.team_scrape_log l
        LEFT JOIN public.team_merge_map mm ON mm.deprecated_team_id = l.team_id
        WHERE l.provider_id = find_recently_active_teams.p_provider_id
          AND l.status IN ('success', 'partial')
          AND l.scraped_at >= NOW() - make_interval(hours => find_recently_active_teams.p_cooldown_hours)
    )
    SELECT DISTINCT t.team_id_master, t.team_name, rm.provider_team_id
    FROM resolved_masters rm
    JOIN public.teams t ON t.team_id_master = rm.master_id,
         (select extract(year from (now() - interval '7 months'))::int as yr) c
    WHERE t.is_deprecated = false
      AND NOT EXISTS (SELECT 1 FROM recent_own r WHERE r.master_id = t.team_id_master)
      -- Age filters: PitchRank supports U10-U19 only.
      AND (t.age_group IS NULL OR UPPER(TRIM(t.age_group)) NOT IN ('U8','U-8','U9','U-9'))
      AND (t.birth_year IS NULL OR t.birth_year NOT IN (c.yr - 21, c.yr - 20, c.yr - 8, c.yr - 7, c.yr - 6))
      -- Placeholder unknown filter.
      AND NOT (t.team_name = 'Unknown team' OR t.team_name = 'unknown_' || t.provider_team_id)
    ORDER BY t.team_id_master
    LIMIT find_recently_active_teams.p_row_limit;
$$;

REVOKE EXECUTE ON FUNCTION public.find_recently_active_teams(uuid, integer, integer, integer) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.find_recently_active_teams(uuid, integer, integer, integer) TO service_role;
