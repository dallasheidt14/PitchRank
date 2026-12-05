-- find_topup_teams: admit a sighted team once our own last scrape of it is older than p_cutoff.
--
-- Supersedes 20261201120100, which gated every team on teams.last_scraped_at. The importer stamps
-- that on both teams of every game it saves, so the game that sights a team held it out of the
-- top-up for 14 days, emptying tier 0.
--
-- A second arm admits a team when:
--   * own_scraped_at (our newest success/partial scrape as of the daily refresh) is before p_cutoff;
--   * sighted_at is more than a day after it, the tier-0 condition, so this arm admits only tier 0;
--   * team_scrape_log holds no row of any status for this team and provider at or after p_cutoff,
--     which also catches attempts the refresh has not folded into own_scraped_at yet.
-- Every status counts: a GotSport 404 logs 'error' but stamps last_scraped_at, so a
-- success/partial-only guard would re-admit a dead page, first in tier 0, on every drainer run.
-- The guard reads the log, not last_scraped_at, which an older import can move backward. It is not
-- merge-resolved: a scrape logged under a merged-away id was of that id's own registration. It
-- bounds this arm only. A NULL own_scraped_at or sighted_at makes the arm NULL, leaving the first.
--
-- The guard LEFT JOINs the window's log rows, read once through idx_scrape_date. Probing each
-- candidate's history reads the heap per candidate and runs cold close to the 8 s statement_timeout.
-- The body is planned generically with p_cutoff unknown, so the planner sizes the window at a third
-- of the log; past work_mem a hashed NOT IN degrades to a re-scan per candidate, while a hash join
-- spills to disk.
--
-- p_cutoff stays the only time input. Tiers, floor, age filters, canonical predicate, both ORDER BYs
-- and paging are unchanged. The signature is unchanged, so CREATE OR REPLACE creates no overload;
-- every attribute, the REVOKE and the GRANT are restated, and the COMMENT is rewritten.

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
        FROM public.teams tm
        LEFT JOIN (SELECT DISTINCT l.team_id FROM public.team_scrape_log l
                    WHERE l.provider_id = find_topup_teams.p_provider_id
                      AND l.scraped_at >= find_topup_teams.p_cutoff) recent
               ON recent.team_id = tm.team_id_master,
             (select extract(year from (now() - interval '7 months'))::int as yr) c
        WHERE tm.provider_id = find_topup_teams.p_provider_id
          AND ( tm.last_scraped_at < find_topup_teams.p_cutoff
             OR ( tm.own_scraped_at < find_topup_teams.p_cutoff
              AND tm.sighted_at > tm.own_scraped_at + interval '1 day'
              AND recent.team_id IS NULL ) )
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
  'Eligible GotSport teams for the drainers to top up a short or empty queue batch: teams last '
  'scraped before p_cutoff, plus teams sighted more than a day after our own last scrape when that '
  'scrape and every own attempt logged in team_scrape_log are before p_cutoff. Skips merged-away '
  'rows and teams with no scored game since this season''s Aug 1 or the last 75 days, whichever is '
  'earlier; orders sighted teams first, then teams that played in the last 30 days, then the rest, '
  'most recently scraped first within each.';
