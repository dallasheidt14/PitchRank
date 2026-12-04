-- Two more per-team signals for choosing which teams the drainers' top-up scrapes, written by
-- refresh_team_scrape_activity alongside the four it already maintains.
--
-- When the queue is empty, process_missing_games fills its batch from find_topup_teams, so every
-- slot the top-up spends on a team with nothing new is a slot lost. Two signals separate the teams
-- worth a slot:
--
--   own_scraped_at  The newest GotSport success/partial scrape of the team itself, from
--                   team_scrape_log. teams.last_scraped_at cannot answer this: the importer stamps
--                   it on both teams of every game it saves, so it moves whenever an opponent is
--                   scraped.
--   sighted_at      The newest time a game naming this row's own GotSport registration was saved
--                   from some other page. A game that reached us through an opponent's schedule
--                   since our own last scrape is the best evidence the team has games we lack.
--
-- Both read the row's whole merge group, as the existing columns do: execute_team_merge repoints
-- neither games nor team_scrape_log. Counting the group's scrapes can only make own_scraped_at too
-- new, which errs toward not calling a team sighted.
--
-- The sighting is keyed to the row's own registration (the team's side of the game carries
-- teams.provider_team_id), so a top-up scrapes the registration that was actually seen, and a
-- game read from the team's own page is never a sighting of it.
--
-- The refresh's signature and return type are unchanged, so CREATE OR REPLACE creates no overload;
-- every attribute is restated, and so are the REVOKE and GRANT. Nothing reads the new columns
-- until the selectors are replaced in the next migration, so this one is safe to apply, and the
-- refresh safe to run, on their own.

-- Adding a column takes ACCESS EXCLUSIVE on teams. Queued behind an open transaction, that lock
-- would hold every site read and scraper write behind it, so give up instead and retry.
SET LOCAL lock_timeout = '1s';

ALTER TABLE public.teams ADD COLUMN IF NOT EXISTS own_scraped_at timestamptz;
ALTER TABLE public.teams ADD COLUMN IF NOT EXISTS sighted_at timestamptz;

COMMENT ON COLUMN public.teams.own_scraped_at IS
  'Newest GotSport success or partial team_scrape_log row for this team or any team merged into '
  'it. Written only by refresh_team_scrape_activity; NULL when the refresh has not run for the '
  'team or it has no such scrape.';

COMMENT ON COLUMN public.teams.sighted_at IS
  'Newest games.created_at of a scored, non-excluded GotSport game dated from this season''s '
  'Aug 1 through today, in which this team (or a team merged into it) is the side carrying this '
  'row''s own provider_team_id, saved from a page other than that registration''s own. NULL for '
  'non-GotSport rows. Written only by refresh_team_scrape_activity.';

CREATE OR REPLACE FUNCTION public.refresh_team_scrape_activity(
  p_after uuid DEFAULT NULL,
  p_batch_size integer DEFAULT 2000,
  p_dry_run boolean DEFAULT false
)
RETURNS TABLE (rows_changed integer, last_team_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_changed integer := 0;
  v_last uuid;
  v_gotsport uuid;
  v_season_start date := make_date(extract(year from (now() - interval '7 months'))::int, 8, 1);
BEGIN
  SELECT p.id INTO v_gotsport FROM public.providers p WHERE p.code = 'gotsport';

  CREATE TEMP TABLE _tmp_team_scrape_activity ON COMMIT DROP AS
  WITH batch AS (
    SELECT t.team_id_master, t.provider_id, t.provider_team_id
    FROM public.teams t
    WHERE p_after IS NULL OR t.team_id_master > p_after
    ORDER BY t.team_id_master
    LIMIT p_batch_size
  ),
  -- Each canonical team in the page, plus every deprecated id that merged into
  -- it, so the aggregates below see the merged-away history too.
  sources AS (
    SELECT b.team_id_master AS canonical_id, b.team_id_master AS source_id
    FROM batch b
    UNION
    SELECT m.canonical_team_id, m.deprecated_team_id
    FROM public.team_merge_map m
    JOIN batch b ON b.team_id_master = m.canonical_team_id
  ),
  -- One row per game and side. When a merge pulls both endpoints of a game onto one
  -- canonical team, both arms match, and they differ in side_pid, so game_agg counts
  -- DISTINCT game ids rather than rows.
  game_rows AS (
    SELECT s.canonical_id, g.id AS game_id, g.game_date, g.home_score, g.away_score,
           g.provider_id, g.created_at, g.is_excluded, g.source_url,
           g.home_provider_id::text AS side_pid
    FROM sources s
    JOIN public.games g ON g.home_team_master_id = s.source_id
    UNION
    SELECT s.canonical_id, g.id, g.game_date, g.home_score, g.away_score,
           g.provider_id, g.created_at, g.is_excluded, g.source_url,
           g.away_provider_id::text AS side_pid
    FROM sources s
    JOIN public.games g ON g.away_team_master_id = s.source_id
  ),
  -- Excluded games count here, unlike in sighted: an excluded game still shows the team
  -- exists and plays, which is all these three columns answer.
  game_agg AS (
    SELECT gr.canonical_id,
           MAX(gr.game_date) FILTER (
             WHERE gr.home_score IS NOT NULL AND gr.away_score IS NOT NULL
           ) AS last_played_at,
           MAX(gr.game_date) AS last_fixture_at,
           COUNT(DISTINCT gr.game_id) AS game_row_count
    FROM game_rows gr
    GROUP BY gr.canonical_id
  ),
  log_agg AS (
    SELECT s.canonical_id, COUNT(*) AS non_error_attempts,
           MAX(l.scraped_at) FILTER (
             WHERE l.provider_id = v_gotsport AND l.status IN ('success', 'partial')
           ) AS own_scraped_at
    FROM sources s
    JOIN public.team_scrape_log l ON l.team_id = s.source_id
    WHERE l.status <> 'error'
    GROUP BY s.canonical_id
  ),
  -- An event-schedule URL names no team, so its parsed id is NULL and the game counts as
  -- read from another page. That makes the rule depend on the team-page URL
  -- src/scrapers/gotsport.py writes (rankings.gotsport.com/teams/<id>/game-history): if that
  -- shape changes, every game read from a team's own page counts as a sighting of it.
  sighted AS (
    SELECT gr.canonical_id, MAX(gr.created_at) AS sighted_at
    FROM game_rows gr
    JOIN batch b ON b.team_id_master = gr.canonical_id
    WHERE b.provider_id = v_gotsport
      AND gr.provider_id = v_gotsport
      AND gr.home_score IS NOT NULL AND gr.away_score IS NOT NULL
      AND NOT gr.is_excluded
      AND gr.game_date BETWEEN v_season_start AND CURRENT_DATE
      AND gr.side_pid = b.provider_team_id
      AND substring(gr.source_url from 'gotsport\.com/teams/([0-9]+)') IS DISTINCT FROM b.provider_team_id
    GROUP BY gr.canonical_id
  )
  SELECT b.team_id_master,
         g.last_played_at,
         g.last_fixture_at,
         COALESCE(g.game_row_count, 0)::integer     AS game_row_count,
         COALESCE(l.non_error_attempts, 0)::integer AS scrape_attempts,
         l.own_scraped_at,
         s.sighted_at
  FROM batch b
  LEFT JOIN game_agg g ON g.canonical_id = b.team_id_master
  LEFT JOIN log_agg  l ON l.canonical_id = b.team_id_master
  LEFT JOIN sighted  s ON s.canonical_id = b.team_id_master;

  -- The page's last id, not the last id CHANGED: the caller advances on this,
  -- so a page where nothing moved must still carry the walk forward.
  --
  -- ORDER BY ... LIMIT 1 rather than MAX(): PostgreSQL has no max(uuid) aggregate,
  -- and the error is a plan-time 42883 that fails the whole call.
  SELECT b.team_id_master INTO v_last
  FROM pg_temp._tmp_team_scrape_activity b
  ORDER BY b.team_id_master DESC
  LIMIT 1;

  IF p_dry_run THEN
    SELECT COUNT(*) INTO v_changed
    FROM pg_temp._tmp_team_scrape_activity b
    JOIN public.teams t ON t.team_id_master = b.team_id_master
    WHERE (t.last_played_at, t.last_fixture_at, t.game_row_count, t.scrape_attempts, t.own_scraped_at, t.sighted_at)
          IS DISTINCT FROM
          (b.last_played_at, b.last_fixture_at, b.game_row_count, b.scrape_attempts, b.own_scraped_at, b.sighted_at);
  ELSE
    UPDATE public.teams t
    SET last_played_at  = b.last_played_at,
        last_fixture_at = b.last_fixture_at,
        game_row_count  = b.game_row_count,
        scrape_attempts = b.scrape_attempts,
        own_scraped_at  = b.own_scraped_at,
        sighted_at      = b.sighted_at
    FROM pg_temp._tmp_team_scrape_activity b
    WHERE t.team_id_master = b.team_id_master
      AND (t.last_played_at, t.last_fixture_at, t.game_row_count, t.scrape_attempts, t.own_scraped_at, t.sighted_at)
          IS DISTINCT FROM
          (b.last_played_at, b.last_fixture_at, b.game_row_count, b.scrape_attempts, b.own_scraped_at, b.sighted_at);

    GET DIAGNOSTICS v_changed = ROW_COUNT;
  END IF;

  RETURN QUERY SELECT v_changed, v_last;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.refresh_team_scrape_activity(uuid, integer, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.refresh_team_scrape_activity(uuid, integer, boolean) TO service_role;

COMMENT ON FUNCTION public.refresh_team_scrape_activity(uuid, integer, boolean) IS
  'Recompute teams.last_played_at / last_fixture_at / game_row_count / scrape_attempts / '
  'own_scraped_at / sighted_at for one keyset page of teams after p_after, from games and '
  'team_scrape_log, both resolved through team_merge_map. Returns the number of rows whose values '
  'changed and the page''s last team_id_master; p_dry_run returns the count without writing. Called '
  'in a loop by scripts/refresh_team_scrape_activity.py — one whole-table call would be '
  'cancelled by the 8s statement_timeout a service-role PostgREST request inherits.';
