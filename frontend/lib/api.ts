import { createClient, SupabaseClient } from '@supabase/supabase-js';
import { AppError } from './errors';
import { resolveMergedTeamIds } from './team-merge';

// Vanilla Supabase client for public data queries (rankings, teams, games).
// Uses createClient (not createBrowserClient) because this module is imported
// by both Server Components and Client Components. No auth/cookies needed.
// Lazy Proxy defers creation until first property access at runtime.
let _supabase: SupabaseClient | null = null;
function getSupabase(): SupabaseClient {
  if (!_supabase) {
    _supabase = createClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!);
  }
  return _supabase;
}
const supabase = new Proxy({} as SupabaseClient, {
  get(_, prop) {
    const client = getSupabase();
    const value = client[prop as keyof SupabaseClient];
    if (typeof value === 'function') {
      return (value as (...args: unknown[]) => unknown).bind(client);
    }
    return value;
  },
});
import { MLS_NEXT_PROVIDER_CODES, normalizeAgeGroup } from './utils';
import type {
  Team,
  Game,
  TeamTrajectory,
  GameWithTeams,
  GameExplainability,
  GameProviderIds,
  TeamWithRanking,
  RankHistoryPoint,
} from './types';
import type { RankingRow } from '@/types/RankingRow';
import type { MatchPredictionResponse } from './matchPredictionService';
import type { TeamPredictive } from '@/types/TeamPredictive';

// The public key reads teams and games through column grants (20261121000100) that leave out the
// provider-id columns: a `*` select fails, and every column named here must be in that grant.
const TEAM_COLUMNS =
  'id, team_id_master, team_name, club_name, league, distinction, state, state_code, age_group, birth_year, gender, created_at, updated_at, last_scraped_at, is_deprecated';
const GAME_COLUMNS =
  'id, home_team_master_id, away_team_master_id, home_score, away_score, result, game_date, competition, division_name, event_name, venue, provider_id, scraped_at, created_at, ml_overperformance, is_excluded';

function isMissingNationalRankingsRpc(error: { code?: string | null } | null): boolean {
  return error?.code === 'PGRST202';
}

// rankings_full.gender values vary across upstream sources ("Male"/"Female"
// from canonical pipeline, "Boys"/"Girls" from older imports). Collapse to
// the M/F codes the UI expects. Returns null if the input is empty/unknown
// so the caller can fall back to the team-row gender.
function normalizeRankingsFullGender(raw: string | null | undefined): 'M' | 'F' | null {
  if (raw === 'Male' || raw === 'Boys' || raw === 'M') return 'M';
  if (raw === 'Female' || raw === 'Girls' || raw === 'F') return 'F';
  return null;
}

/**
 * API functions for interacting with Supabase
 * These functions wrap Supabase queries and can be used with React Query
 * All functions are fully typed using TypeScript interfaces
 */

export const api = {
  /**
   * Get rankings filtered by region, age group, and gender
   * @param region - State code (2 letters) or null/undefined for national rankings
   * @param ageGroup - Age group filter (e.g., 'u10', 'u11') - will be normalized to integer
   * @param gender - Gender filter ('M', 'F', 'B', 'G')
   * @returns Array of RankingRow objects
   */
  async getRankings(
    region?: string | null,
    ageGroup?: string,
    gender?: 'M' | 'F' | 'B' | 'G' | null,
    options?: { limit?: number }
  ): Promise<RankingRow[]> {
    const BATCH_SIZE = 1000;
    const allResults: RankingRow[] = [];
    let offset = 0;
    let hasMore = true;

    let normalizedAge: number | null = null;
    if (ageGroup) {
      normalizedAge = normalizeAgeGroup(ageGroup);
    }

    const fetchLimit = options?.limit;

    // State rankings: use get_state_rankings RPC (filters before ROW_NUMBER — no timeout)
    if (region) {
      while (hasMore) {
        const batchSize = fetchLimit ? Math.min(fetchLimit - allResults.length, BATCH_SIZE) : BATCH_SIZE;

        const { data, error } = await supabase.rpc('get_state_rankings', {
          p_state: region.toUpperCase(),
          p_age: normalizedAge !== null ? String(normalizedAge) : '',
          p_gender: gender || '',
          p_limit: batchSize,
          p_offset: offset,
        });

        if (error) {
          console.error('Error fetching state rankings via RPC:', error);
          throw error;
        }

        if (!data || data.length === 0) {
          hasMore = false;
        } else {
          allResults.push(...(data as RankingRow[]));
          if (data.length < batchSize) {
            hasMore = false;
          } else if (fetchLimit && allResults.length >= fetchLimit) {
            hasMore = false;
          } else {
            offset += batchSize;
          }
        }
      }
      return allResults;
    }

    // National rankings: use get_national_rankings RPC so large cohorts do not
    // scan rankings_view in repeated 1000-row batches.
    while (hasMore) {
      const batchSize = fetchLimit ? Math.min(fetchLimit - allResults.length, BATCH_SIZE) : BATCH_SIZE;

      const rpcResult = await supabase.rpc('get_national_rankings', {
        p_age: normalizedAge !== null ? String(normalizedAge) : '',
        p_gender: gender || '',
        p_limit: batchSize,
        p_offset: offset,
      });

      if (rpcResult.error && !isMissingNationalRankingsRpc(rpcResult.error)) {
        console.error('Error fetching national rankings via RPC:', rpcResult.error);
        throw rpcResult.error;
      }

      let data = rpcResult.data as RankingRow[] | null;

      if (rpcResult.error && isMissingNationalRankingsRpc(rpcResult.error)) {
        let fallbackQuery = supabase
          .from('rankings_view')
          .select('*')
          .in('status', ['Active', 'Not Enough Ranked Games']);

        if (normalizedAge !== null) {
          fallbackQuery = fallbackQuery.eq('age', normalizedAge);
        }

        if (gender) {
          fallbackQuery = fallbackQuery.eq('gender', gender);
        }

        const fallbackResult = await fallbackQuery
          .order('rank_in_cohort_final', { ascending: true, nullsFirst: false })
          .order('team_id_master', { ascending: true })
          .range(offset, offset + batchSize - 1);

        if (fallbackResult.error) {
          console.error('Error fetching national rankings fallback from rankings_view:', fallbackResult.error);
          throw fallbackResult.error;
        }

        data = fallbackResult.data as RankingRow[] | null;
      }

      if (!data || data.length === 0) {
        hasMore = false;
      } else {
        allResults.push(...(data as RankingRow[]));
        if (data.length < batchSize) {
          hasMore = false;
        } else if (fetchLimit && allResults.length >= fetchLimit) {
          hasMore = false;
        } else {
          offset += batchSize;
        }
      }
    }

    return allResults;
  },

  /**
   * Count a cohort's teams (state or national count RPC; national falls back to a rankings_view head count). Throws
   * when the lookup fails, so a failed count is never read as zero teams.
   */
  async getRankingsCount(
    region?: string | null,
    ageGroup?: string,
    gender?: 'M' | 'F' | 'B' | 'G' | null
  ): Promise<number> {
    let normalizedAge: number | null = null;
    if (ageGroup) {
      normalizedAge = normalizeAgeGroup(ageGroup);
    }

    // State rankings: use get_state_rankings_count RPC (avoids state_rankings_view timeout)
    if (region) {
      const { data, error } = await supabase.rpc('get_state_rankings_count', {
        p_state: region.toUpperCase(),
        p_age: normalizedAge !== null ? String(normalizedAge) : '',
        p_gender: gender || '',
      });

      if (error) {
        console.error('Error fetching state rankings count via RPC:', error);
        throw error;
      }
      return (data as number) ?? 0;
    }

    // National rankings: use get_national_rankings_count RPC for a direct count.
    const rpcResult = await supabase.rpc('get_national_rankings_count', {
      p_age: normalizedAge !== null ? String(normalizedAge) : '',
      p_gender: gender || '',
    });

    if (rpcResult.error && !isMissingNationalRankingsRpc(rpcResult.error)) {
      console.error('Error fetching national rankings count via RPC:', rpcResult.error);
      throw rpcResult.error;
    }

    if (rpcResult.error && isMissingNationalRankingsRpc(rpcResult.error)) {
      let fallbackQuery = supabase
        .from('rankings_view')
        .select('*', { count: 'exact', head: true })
        .in('status', ['Active', 'Not Enough Ranked Games']);

      if (normalizedAge !== null) {
        fallbackQuery = fallbackQuery.eq('age', normalizedAge);
      }
      if (gender) {
        fallbackQuery = fallbackQuery.eq('gender', gender);
      }

      const fallbackResult = await fallbackQuery;

      if (fallbackResult.error) {
        console.error('Error fetching national rankings count fallback from rankings_view:', fallbackResult.error);
        throw fallbackResult.error;
      }

      return fallbackResult.count ?? 0;
    }

    return (rpcResult.data as number) ?? 0;
  },

  /**
   * Count Active teams in a cohort (excludes 'Not Enough Ranked Games').
   * Used for the cohort "active teams" figure, which would otherwise be the
   * page's top-2,000 fetch cap rather than the true cohort size.
   * Returns null when the lookup fails, so callers can distinguish a failed
   * lookup from a genuine zero-active cohort.
   */
  async getActiveRankingsCount(
    region?: string | null,
    ageGroup?: string,
    gender?: 'M' | 'F' | 'B' | 'G' | null
  ): Promise<number | null> {
    let normalizedAge: number | null = null;
    if (ageGroup) {
      normalizedAge = normalizeAgeGroup(ageGroup);
    }

    if (region) {
      const { data, error } = await supabase.rpc('get_state_active_count', {
        p_state: region.toUpperCase(),
        p_age: normalizedAge !== null ? String(normalizedAge) : '',
        p_gender: gender || '',
      });

      if (error) {
        console.error('Error fetching state active count via RPC:', error);
        return null;
      }
      return (data as number) ?? 0;
    }

    const { data, error } = await supabase.rpc('get_national_active_count', {
      p_age: normalizedAge !== null ? String(normalizedAge) : '',
      p_gender: gender || '',
    });

    if (error) {
      console.error('Error fetching national active count via RPC:', error);
      return null;
    }
    return (data as number) ?? 0;
  },

  /**
   * Get a single team by team_id_master UUID with ranking data
   * @param id - team_id_master UUID
   * @returns TeamWithRanking object (Team + Ranking data from rankings_view)
   */
  async getTeam(id: string): Promise<TeamWithRanking> {
    // Phase 1: Fetch team data, ranking views, and merge map in parallel.
    // `rankings_full` is load-bearing: a fallback source when `state_rankings_view`
    // times out (its ROW_NUMBER window scans all rows). See the deprecated-team
    // skip + RPC fallback below at lines ~290.
    // `mlsNextAliasResult` is a HEAD count-only query — only the boolean
    // `count > 0` is used for `has_modular11_alias`.
    const [teamResult, rankingResult, stateRankResult, mergeResult, rankingsFullResult, mlsNextAliasResult] =
      await Promise.all([
        supabase.from('teams').select(TEAM_COLUMNS).eq('team_id_master', id).maybeSingle(),
        supabase.from('rankings_view').select('*').eq('team_id_master', id).maybeSingle(),
        supabase.from('state_rankings_view').select('*').eq('team_id_master', id).maybeSingle(),
        supabase.from('team_merge_map').select('deprecated_team_id').eq('canonical_team_id', id),
        supabase.from('rankings_full').select('*').eq('team_id', id).maybeSingle(),
        supabase
          .from('team_alias_map')
          .select('id, providers!inner(code)', { count: 'exact', head: true })
          .eq('team_id_master', id)
          .in('providers.code', MLS_NEXT_PROVIDER_CODES),
      ]);

    const { data: teamData, error: teamError } = teamResult;
    const { data: rankingData, error: rankingError } = rankingResult;
    const { data: stateRankData, error: stateRankError } = stateRankResult;

    if (teamError) {
      console.error('[api.getTeam] Error:', teamError.message);
      throw teamError;
    }

    if (!teamData) {
      throw new Error(`Team with id ${id} not found`);
    }

    if (rankingError) {
      console.warn('[api.getTeam] rankings_view error, continuing without ranking data:', rankingError.message);
    }
    if (stateRankError) {
      console.warn(
        '[api.getTeam] state_rankings_view error, continuing without state ranking data:',
        stateRankError.message
      );
    }

    // Fallback: If either view returned no data, try rankings_full and/or state rank RPC.
    // state_rankings_view commonly times out because its ROW_NUMBER window function
    // requires scanning all rows. The RPC computes state rank via COUNT on rankings_full
    // using FLOAT8 > FLOAT8 comparison (no PostgREST FLOAT8→NUMERIC precision bug).
    // Skip fallbacks for deprecated teams — they are intentionally excluded from views.
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let rankingsFullData: Record<string, any> | null = null;
    let stateRankFallback: { state_rank: number; sos_rank_state: number } | null = null;

    if (!teamData?.is_deprecated) {
      if (!rankingsFullResult.error && rankingsFullResult.data) {
        rankingsFullData = rankingsFullResult.data;
      }

      if (!stateRankData) {
        const stateRankRpcResult = await supabase.rpc('get_team_state_rank', { p_team_id: id }).maybeSingle();
        if (!stateRankRpcResult.error && stateRankRpcResult.data) {
          stateRankFallback = stateRankRpcResult.data as { state_rank: number; sos_rank_state: number };
        }
      }
    }

    // Resolve merged team IDs so total games include games from deprecated teams
    const teamIdsForGameCount = [id];
    if (mergeResult.data && mergeResult.data.length > 0) {
      mergeResult.data.forEach((merge: { deprecated_team_id: string }) => {
        if (merge.deprecated_team_id) {
          teamIdsForGameCount.push(merge.deprecated_team_id);
        }
      });
    }

    // Phase 2: Fetch games data (depends on merge map resolution)
    const gameOrConditions = teamIdsForGameCount
      .map((teamId) => `home_team_master_id.eq.${teamId},away_team_master_id.eq.${teamId}`)
      .join(',');

    const { data: gamesData } = await supabase
      .from('games')
      .select('home_team_master_id, away_team_master_id, home_score, away_score')
      .or(gameOrConditions)
      .eq('is_excluded', false)
      .not('home_score', 'is', null)
      .not('away_score', 'is', null);

    // Calculate total games count and win/loss/draw record from completed games
    const totalGamesCount = gamesData?.length ?? 0;
    let calculatedWins = 0;
    let calculatedLosses = 0;
    let calculatedDraws = 0;

    const teamIdSet = new Set(teamIdsForGameCount);

    if (gamesData && gamesData.length > 0) {
      gamesData.forEach((game) => {
        if (game.home_score !== null && game.away_score !== null) {
          const isHome = teamIdSet.has(game.home_team_master_id);
          const teamScore = isHome ? game.home_score : game.away_score;
          const opponentScore = isHome ? game.away_score : game.home_score;

          if (teamScore > opponentScore) {
            calculatedWins++;
          } else if (teamScore < opponentScore) {
            calculatedLosses++;
          } else {
            calculatedDraws++;
          }
        }
      });
    }

    const calculatedWinPercentage =
      totalGamesCount > 0 ? ((calculatedWins + calculatedDraws * 0.5) / totalGamesCount) * 100 : null;

    const team: Team = {
      id: teamData.id,
      team_id_master: teamData.team_id_master,
      team_name: teamData.team_name,
      club_name: teamData.club_name,
      league: teamData.league ?? null,
      distinction: teamData.distinction ?? null,
      state: teamData.state,
      state_code: teamData.state_code,
      age_group: teamData.age_group,
      birth_year: teamData.birth_year,
      gender: teamData.gender as 'Male' | 'Female',
      created_at: teamData.created_at,
      updated_at: teamData.updated_at,
      last_scraped_at: teamData.last_scraped_at,
    };

    // Merge ranking data if available (match TeamWithRanking contract)
    const age =
      rankingData?.age ??
      (rankingsFullData?.age_group ? normalizeAgeGroup(rankingsFullData.age_group) : null) ??
      (team.age_group ? normalizeAgeGroup(team.age_group) : null);

    const genderFromRankings =
      rankingData?.gender ?? normalizeRankingsFullGender(rankingsFullData?.gender as string | null | undefined);
    const gender =
      genderFromRankings ??
      ((team.gender === 'Male' ? 'M' : team.gender === 'Female' ? 'F' : 'M') as 'M' | 'F' | 'B' | 'G');

    const powerScoreFinal =
      rankingData?.power_score_final ??
      rankingData?.power_score ??
      stateRankData?.power_score_final ??
      stateRankData?.power_score ??
      rankingsFullData?.power_score_final ??
      null;

    const glickoRating =
      rankingData?.glicko_rating ?? stateRankData?.glicko_rating ?? rankingsFullData?.glicko_rating ?? null;

    const glickoRd = rankingData?.glicko_rd ?? stateRankData?.glicko_rd ?? rankingsFullData?.glicko_rd ?? null;

    const glickoVolatility =
      rankingData?.glicko_volatility ?? stateRankData?.glicko_volatility ?? rankingsFullData?.glicko_volatility ?? null;

    const sosNorm =
      rankingData?.sos_norm ??
      rankingData?.strength_of_schedule ??
      stateRankData?.sos_norm ??
      rankingsFullData?.sos_norm ??
      null;

    const offenseNorm =
      rankingData?.offense_norm ??
      rankingData?.offense ??
      stateRankData?.offense_norm ??
      stateRankData?.offense ??
      rankingsFullData?.off_norm ??
      null;

    const defenseNorm =
      rankingData?.defense_norm ??
      rankingData?.defense ??
      stateRankData?.defense_norm ??
      stateRankData?.defense ??
      rankingsFullData?.def_norm ??
      null;

    const rankInCohortFinal =
      rankingData?.rank_in_cohort_final ??
      rankingData?.national_rank ??
      stateRankData?.rank_in_cohort_final ??
      stateRankData?.national_rank ??
      rankingsFullData?.rank_in_cohort_final ??
      null;

    const sosNormState = stateRankData?.sos_norm_state ?? rankingsFullData?.sos_norm ?? null;

    // Use rank_in_state_final and sos_rank_state directly from the view.
    // The view's ROW_NUMBER() compares FLOAT8 to FLOAT8 (same type, no precision issues).
    // Previously, COUNT queries with .gt('power_score_final', X) caused a FLOAT8 vs NUMERIC
    // comparison bug: PostgreSQL casts the FLOAT8 column to NUMERIC for comparison, revealing
    // hidden binary precision (e.g., 0.497134135753087 as FLOAT8 is actually 0.49713413575308703
    // in full precision). This caused teams to count against themselves, inflating their rank by 1.
    const rankInStateFinal: number | null =
      stateRankData?.rank_in_state_final ?? stateRankData?.state_rank ?? stateRankFallback?.state_rank ?? null;
    const sosRankState: number | null =
      stateRankData?.sos_rank_state ??
      stateRankData?.state_sos_rank ??
      rankingData?.sos_rank_state ??
      stateRankFallback?.sos_rank_state ??
      null;

    const gamesPlayed =
      rankingData?.games_played ??
      rankingData?.games ??
      stateRankData?.games_played ??
      stateRankData?.games ??
      rankingsFullData?.games_played ??
      0;

    const winsValue = rankingData?.wins ?? stateRankData?.wins ?? rankingsFullData?.wins ?? calculatedWins;

    const lossesValue = rankingData?.losses ?? stateRankData?.losses ?? rankingsFullData?.losses ?? calculatedLosses;

    const drawsValue = rankingData?.draws ?? stateRankData?.draws ?? rankingsFullData?.draws ?? calculatedDraws;

    const winPctValue =
      rankingData?.win_percentage ??
      rankingData?.win_pct ??
      stateRankData?.win_percentage ??
      stateRankData?.win_pct ??
      calculatedWinPercentage;

    const teamWithRanking: TeamWithRanking = {
      team_id_master: team.team_id_master,
      team_name: team.team_name,
      club_name: team.club_name,
      league: team.league,
      distinction: team.distinction,
      has_modular11_alias: (mlsNextAliasResult.count ?? 0) > 0,
      state: rankingData?.state ?? team.state_code,
      age: age,
      gender: gender,
      status: rankingData?.status ?? rankingsFullData?.status ?? null,
      power_score_final: powerScoreFinal,
      glicko_rating: glickoRating,
      glicko_rd: glickoRd,
      glicko_volatility: glickoVolatility,
      sos_norm: sosNorm,
      sos_norm_state: sosNormState,
      sos_rank_national: rankingData?.sos_rank_national ?? rankingData?.national_sos_rank ?? null,
      sos_rank_state: sosRankState,
      offense_norm: offenseNorm,
      defense_norm: defenseNorm,
      rank_in_cohort_final: rankInCohortFinal,
      rank_in_state_final: rankInStateFinal,
      games_played: gamesPlayed,
      last_scraped_at: team.last_scraped_at ?? null,
      wins: winsValue,
      losses: lossesValue,
      draws: drawsValue,
      win_percentage: winPctValue,
      total_games_played: totalGamesCount,
      total_wins: calculatedWins,
      total_losses: calculatedLosses,
      total_draws: calculatedDraws,
    };

    return teamWithRanking;
  },

  /**
   * Get team trajectory - performance over time periods
   * This aggregates games into time periods to show trends
   * @param id - team_id_master UUID
   * @param periodDays - Number of days per period (default: 30)
   * @returns Array of trajectory data points
   */
  async getTeamTrajectory(id: string, periodDays: number = 30): Promise<TeamTrajectory[]> {
    // Resolve merged team IDs so trajectory includes games from deprecated teams
    const teamIdsToQuery = [id];
    const { data: mergedTeams } = await supabase
      .from('team_merge_map')
      .select('deprecated_team_id')
      .eq('canonical_team_id', id);
    if (mergedTeams) {
      mergedTeams.forEach((merge: { deprecated_team_id: string }) => {
        if (merge.deprecated_team_id) teamIdsToQuery.push(merge.deprecated_team_id);
      });
    }

    // Build OR conditions for all team IDs (canonical + merged)
    const orConditions = teamIdsToQuery
      .map((teamId) => `home_team_master_id.eq.${teamId},away_team_master_id.eq.${teamId}`)
      .join(',');

    // Scheduled fixtures carry null scores and would otherwise open a trailing period
    // with no results in it, which the chart draws as a goal differential of exactly zero.
    const { data: games, error: gamesError } = await supabase
      .from('games')
      .select(GAME_COLUMNS)
      .or(orConditions)
      .eq('is_excluded', false)
      .not('home_score', 'is', null)
      .not('away_score', 'is', null)
      .order('game_date', { ascending: true });

    if (gamesError) {
      console.error('Error fetching team games for trajectory:', gamesError);
      throw gamesError;
    }

    if (!games || games.length === 0) {
      return [];
    }

    // Build a Set of all team IDs for this team (canonical + merged)
    const teamIdSet = new Set(teamIdsToQuery);

    // Group games into time periods and calculate metrics
    const trajectory: TeamTrajectory[] = [];
    const sortedGames = (games as Game[]).sort(
      (a, b) => new Date(a.game_date).getTime() - new Date(b.game_date).getTime()
    );

    let periodStart = new Date(sortedGames[0].game_date);
    let periodGames: Game[] = [];
    const periodEndOf = (start: Date) => new Date(start.getTime() + periodDays * 24 * 60 * 60 * 1000).toISOString();

    for (const game of sortedGames) {
      const gameDate = new Date(game.game_date);
      const daysDiff = (gameDate.getTime() - periodStart.getTime()) / (1000 * 60 * 60 * 24);

      if (daysDiff >= periodDays && periodGames.length > 0) {
        // Calculate metrics for this period
        const metrics = calculatePeriodMetrics(periodGames, id, teamIdSet);
        trajectory.push({
          team_id: id,
          period_start: periodStart.toISOString(),
          period_end: periodEndOf(periodStart),
          ...metrics,
        });

        // Start new period
        periodStart = gameDate;
        periodGames = [game];
      } else {
        periodGames.push(game);
      }
    }

    // Add final period
    if (periodGames.length > 0) {
      const metrics = calculatePeriodMetrics(periodGames, id, teamIdSet);
      trajectory.push({
        team_id: id,
        period_start: periodStart.toISOString(),
        period_end: periodEndOf(periodStart),
        ...metrics,
      });
    }

    return trajectory;
  },

  /**
   * Get games for a specific team
   * @param id - team_id_master UUID
   * @param limit - Maximum number of games to return (default: 50)
   * @returns Object with games array and lastScrapedAt date
   */
  async getTeamGames(
    id: string,
    limit: number = 50
  ): Promise<{
    games: GameWithTeams[];
    lastScrapedAt: string | null;
  }> {
    // Step 1: Resolve team ID to canonical (in case this team was merged)
    let canonicalTeamId = id;
    const { data: mergeData } = await supabase
      .from('team_merge_map')
      .select('canonical_team_id')
      .eq('deprecated_team_id', id)
      .maybeSingle();

    if (mergeData?.canonical_team_id) {
      canonicalTeamId = mergeData.canonical_team_id;
    }

    // Step 2: Get all deprecated team IDs that merge into this canonical team
    const { data: mergedTeams } = await supabase
      .from('team_merge_map')
      .select('deprecated_team_id')
      .eq('canonical_team_id', canonicalTeamId);

    // Build list of all team IDs to query (canonical + all deprecated teams merged into it)
    const teamIdsToQuery = [canonicalTeamId];
    if (mergedTeams && mergedTeams.length > 0) {
      mergedTeams.forEach((merge: { deprecated_team_id: string }) => {
        if (merge.deprecated_team_id) {
          teamIdsToQuery.push(merge.deprecated_team_id);
        }
      });
    }

    // Safety check: ensure we have at least one team ID to query
    if (teamIdsToQuery.length === 0) {
      return { games: [], lastScrapedAt: null };
    }

    // Step 3: Query games for all team IDs (canonical + merged teams)
    // Build OR conditions for all team IDs
    const orConditions = teamIdsToQuery
      .map((teamId) => `home_team_master_id.eq.${teamId},away_team_master_id.eq.${teamId}`)
      .join(',');

    // Exclude future games — they belong in the Upcoming Games view.
    const now = new Date();
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;

    const { data: games, error: gamesError } = await supabase
      .from('games')
      .select(GAME_COLUMNS)
      .or(orConditions)
      .eq('is_excluded', false)
      .lte('game_date', today)
      .order('game_date', { ascending: false })
      .limit(limit);

    if (gamesError) {
      console.error('[api.getTeamGames] Error:', gamesError.message);
      throw gamesError;
    }

    if (!games || games.length === 0) {
      return { games: [], lastScrapedAt: null };
    }

    // Find the most recent scraped_at date
    const mostRecentScrapedAt = games.reduce(
      (latest, game) => {
        if (!game.scraped_at) return latest;
        if (!latest) return game.scraped_at;
        return new Date(game.scraped_at) > new Date(latest) ? game.scraped_at : latest;
      },
      null as string | null
    );

    // Get team names for home and away teams
    const teamIds = new Set<string>();
    games.forEach((game: Game) => {
      if (game.home_team_master_id) teamIds.add(game.home_team_master_id);
      if (game.away_team_master_id) teamIds.add(game.away_team_master_id);
    });

    // Step 4: Resolve all team IDs through merge map (for opponents that may be deprecated)
    const teamIdsArray = Array.from(teamIds);
    const { data: mergeMaps } = await supabase
      .from('team_merge_map')
      .select('deprecated_team_id, canonical_team_id')
      .in('deprecated_team_id', teamIdsArray);

    // Create a map of deprecated -> canonical
    const mergeMap = new Map<string, string>();
    if (mergeMaps) {
      mergeMaps.forEach((merge: { deprecated_team_id: string; canonical_team_id: string }) => {
        mergeMap.set(merge.deprecated_team_id, merge.canonical_team_id);
      });
    }

    // Resolve all team IDs to their canonical forms
    const resolvedTeamIds = new Set<string>();
    teamIdsArray.forEach((teamId) => {
      const canonicalId = mergeMap.get(teamId) || teamId;
      resolvedTeamIds.add(canonicalId);
    });

    // Fetch team names for canonical teams
    const { data: teams, error: teamsError } = await supabase
      .from('teams')
      .select('team_id_master, team_name, club_name')
      .in('team_id_master', Array.from(resolvedTeamIds));

    if (teamsError) {
      // Continue without team names rather than failing
    }

    const teamNameMap = new Map<string, string>();
    const teamClubMap = new Map<string, string | null>();
    const teamIdResolutionMap = new Map<string, string>(); // Maps original ID -> canonical ID

    // Build resolution map
    teamIdsArray.forEach((teamId) => {
      const canonicalId = mergeMap.get(teamId) || teamId;
      teamIdResolutionMap.set(teamId, canonicalId);
    });

    // Build name maps using canonical IDs
    teams?.forEach((team: { team_id_master: string; team_name: string; club_name: string | null }) => {
      teamNameMap.set(team.team_id_master, team.team_name);
      teamClubMap.set(team.team_id_master, team.club_name);
    });

    // Enrich games with team names and club names, resolving through merges
    const enrichedGames = games.map((game: Game) => {
      // Resolve team IDs to canonical forms
      const homeCanonicalId = game.home_team_master_id
        ? teamIdResolutionMap.get(game.home_team_master_id) || game.home_team_master_id
        : null;
      const awayCanonicalId = game.away_team_master_id
        ? teamIdResolutionMap.get(game.away_team_master_id) || game.away_team_master_id
        : null;

      return {
        ...game,
        // Update team IDs to canonical forms for links
        home_team_master_id: homeCanonicalId,
        away_team_master_id: awayCanonicalId,
        // Use canonical IDs to get team names
        home_team_name: homeCanonicalId ? teamNameMap.get(homeCanonicalId) : undefined,
        away_team_name: awayCanonicalId ? teamNameMap.get(awayCanonicalId) : undefined,
        home_team_club_name: homeCanonicalId ? teamClubMap.get(homeCanonicalId) : undefined,
        away_team_club_name: awayCanonicalId ? teamClubMap.get(awayCanonicalId) : undefined,
      };
    }) as GameWithTeams[];

    // Deduplicate games that represent the same physical match
    // (e.g., scraped from both teams' schedules). Same date + same two teams + same scores.
    const seen = new Set<string>();
    const deduplicatedGames = enrichedGames.filter((game) => {
      const teams = [game.home_team_master_id, game.away_team_master_id].sort();
      const scores =
        game.home_team_master_id && teams[0] === game.home_team_master_id
          ? [game.home_score, game.away_score]
          : [game.away_score, game.home_score];
      const key = `${game.game_date}|${teams[0]}|${teams[1]}|${scores[0]}|${scores[1]}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });

    // Second pass: remove games with Unknown (null) opponents when a linked version
    // of the same game exists. This handles the case where a match is scraped from
    // both teams' schedules with different provider IDs — after linking one copy,
    // the other may still have a null opponent and generates a different dedup key.
    const finalGames = deduplicatedGames.filter((game) => {
      const hasNullOpponent = !game.home_team_master_id || !game.away_team_master_id;
      if (!hasNullOpponent) return true;

      // Check if a fully-linked version of this game exists in the list
      const sortedScores = [game.home_score, game.away_score].sort((a, b) => (a ?? 0) - (b ?? 0)).join('-');
      return !deduplicatedGames.some((other) => {
        if (other === game) return false;
        if (!other.home_team_master_id || !other.away_team_master_id) return false;
        if (other.game_date !== game.game_date) return false;
        const otherSortedScores = [other.home_score, other.away_score].sort((a, b) => (a ?? 0) - (b ?? 0)).join('-');
        return sortedScores === otherSortedScores;
      });
    });

    return {
      games: finalGames,
      lastScrapedAt: mostRecentScrapedAt,
    };
  },

  /**
   * Get upcoming (future) games for a team, sorted by date ascending.
   * @param id - team_id_master UUID
   * @param limit - Maximum number of games to return (default: 25)
   */
  async getTeamUpcomingGames(id: string, limit: number = 25): Promise<{ games: GameWithTeams[] }> {
    // Resolve canonical team + merged deprecated IDs (mirrors getTeamGames)
    let canonicalTeamId = id;
    const { data: mergeData } = await supabase
      .from('team_merge_map')
      .select('canonical_team_id')
      .eq('deprecated_team_id', id)
      .maybeSingle();
    if (mergeData?.canonical_team_id) canonicalTeamId = mergeData.canonical_team_id;

    const { data: mergedTeams } = await supabase
      .from('team_merge_map')
      .select('deprecated_team_id')
      .eq('canonical_team_id', canonicalTeamId);

    const teamIdsToQuery = [canonicalTeamId];
    if (mergedTeams && mergedTeams.length > 0) {
      mergedTeams.forEach((m: { deprecated_team_id: string }) => {
        if (m.deprecated_team_id) teamIdsToQuery.push(m.deprecated_team_id);
      });
    }
    if (teamIdsToQuery.length === 0) return { games: [] };

    const orConditions = teamIdsToQuery
      .map((tid) => `home_team_master_id.eq.${tid},away_team_master_id.eq.${tid}`)
      .join(',');

    const now = new Date();
    const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;

    const { data: games, error: gamesError } = await supabase
      .from('games')
      .select(GAME_COLUMNS)
      .or(orConditions)
      .eq('is_excluded', false)
      .gt('game_date', today)
      .order('game_date', { ascending: true })
      .limit(limit);

    if (gamesError) {
      console.error('[api.getTeamUpcomingGames] Error:', gamesError.message);
      throw gamesError;
    }
    if (!games || games.length === 0) return { games: [] };

    // Resolve opponent IDs through merge map and fetch team names
    const teamIds = new Set<string>();
    games.forEach((g: Game) => {
      if (g.home_team_master_id) teamIds.add(g.home_team_master_id);
      if (g.away_team_master_id) teamIds.add(g.away_team_master_id);
    });
    const teamIdsArray = Array.from(teamIds);

    const { data: mergeMaps } = await supabase
      .from('team_merge_map')
      .select('deprecated_team_id, canonical_team_id')
      .in('deprecated_team_id', teamIdsArray);
    const mergeMap = new Map<string, string>();
    (mergeMaps || []).forEach((m: { deprecated_team_id: string; canonical_team_id: string }) => {
      mergeMap.set(m.deprecated_team_id, m.canonical_team_id);
    });

    const resolvedTeamIds = new Set<string>();
    teamIdsArray.forEach((tid) => resolvedTeamIds.add(mergeMap.get(tid) || tid));

    const { data: teams } = await supabase
      .from('teams')
      .select('team_id_master, team_name, club_name')
      .in('team_id_master', Array.from(resolvedTeamIds));

    const teamNameMap = new Map<string, string>();
    const teamClubMap = new Map<string, string | null>();
    (teams || []).forEach((t: { team_id_master: string; team_name: string; club_name: string | null }) => {
      teamNameMap.set(t.team_id_master, t.team_name);
      teamClubMap.set(t.team_id_master, t.club_name);
    });

    const enriched = games.map((game: Game) => {
      const homeCanonical = game.home_team_master_id
        ? mergeMap.get(game.home_team_master_id) || game.home_team_master_id
        : null;
      const awayCanonical = game.away_team_master_id
        ? mergeMap.get(game.away_team_master_id) || game.away_team_master_id
        : null;
      return {
        ...game,
        home_team_master_id: homeCanonical,
        away_team_master_id: awayCanonical,
        home_team_name: homeCanonical ? teamNameMap.get(homeCanonical) : undefined,
        away_team_name: awayCanonical ? teamNameMap.get(awayCanonical) : undefined,
        home_team_club_name: homeCanonical ? teamClubMap.get(homeCanonical) : undefined,
        away_team_club_name: awayCanonical ? teamClubMap.get(awayCanonical) : undefined,
      };
    }) as GameWithTeams[];

    return { games: enriched };
  },

  /**
   * Get common opponents between two teams
   * @param team1Id - First team's team_id_master UUID
   * @param team2Id - Second team's team_id_master UUID
   * @returns Array of common opponents with game results
   */
  async getCommonOpponents(
    team1Id: string,
    team2Id: string
  ): Promise<
    Array<{
      opponent_id: string;
      opponent_name: string;
      team1_result: 'W' | 'L' | 'D' | null;
      team2_result: 'W' | 'L' | 'D' | null;
      team1_score: number | null;
      team2_score: number | null;
      opponent_score_team1: number | null;
      opponent_score_team2: number | null;
      game_date: string;
    }>
  > {
    // Resolve merged team IDs so we find games from deprecated teams too
    const resolveTeamIds = async (teamId: string): Promise<string[]> => {
      const ids = [teamId];
      const { data: mergedTeams } = await supabase
        .from('team_merge_map')
        .select('deprecated_team_id')
        .eq('canonical_team_id', teamId);
      if (mergedTeams) {
        mergedTeams.forEach((merge: { deprecated_team_id: string }) => {
          if (merge.deprecated_team_id) ids.push(merge.deprecated_team_id);
        });
      }
      return ids;
    };

    const [team1Ids, team2Ids] = await Promise.all([resolveTeamIds(team1Id), resolveTeamIds(team2Id)]);

    const team1IdSet = new Set(team1Ids);
    const team2IdSet = new Set(team2Ids);

    // Build OR conditions for all team IDs
    const team1OrConditions = team1Ids
      .map((id) => `home_team_master_id.eq.${id},away_team_master_id.eq.${id}`)
      .join(',');
    const team2OrConditions = team2Ids
      .map((id) => `home_team_master_id.eq.${id},away_team_master_id.eq.${id}`)
      .join(',');

    // Get all games for team1 and team2 in parallel. Only the newest row per opponent
    // is kept below, so a scheduled fixture left in would not sit alongside the real
    // meeting — it would sort above it and replace it, leaving the card with no score.
    const [team1Result, team2Result] = await Promise.all([
      supabase
        .from('games')
        .select(GAME_COLUMNS)
        .or(team1OrConditions)
        .eq('is_excluded', false)
        .not('home_score', 'is', null)
        .not('away_score', 'is', null)
        .order('game_date', { ascending: false }),
      supabase
        .from('games')
        .select(GAME_COLUMNS)
        .or(team2OrConditions)
        .eq('is_excluded', false)
        .not('home_score', 'is', null)
        .not('away_score', 'is', null)
        .order('game_date', { ascending: false }),
    ]);

    if (team1Result.error) {
      console.error('Error fetching team1 games:', team1Result.error);
      throw team1Result.error;
    }
    if (team2Result.error) {
      console.error('Error fetching team2 games:', team2Result.error);
      throw team2Result.error;
    }

    // Collect all opponent IDs from both teams' games for merge resolution
    const allOpponentIds = new Set<string>();
    const collectOpponents = (games: Game[], teamIdSet: Set<string>) => {
      games.forEach((game) => {
        if (game.home_team_master_id && !teamIdSet.has(game.home_team_master_id)) {
          allOpponentIds.add(game.home_team_master_id);
        }
        if (game.away_team_master_id && !teamIdSet.has(game.away_team_master_id)) {
          allOpponentIds.add(game.away_team_master_id);
        }
      });
    };
    collectOpponents(team1Result.data as Game[], team1IdSet);
    collectOpponents(team2Result.data as Game[], team2IdSet);

    // Resolve opponent IDs through merge map (deprecated -> canonical)
    const opponentIdsArray = Array.from(allOpponentIds);
    const { data: opponentMerges } =
      opponentIdsArray.length > 0
        ? await supabase
            .from('team_merge_map')
            .select('deprecated_team_id, canonical_team_id')
            .in('deprecated_team_id', opponentIdsArray)
        : { data: null };

    const opponentMergeMap = new Map<string, string>();
    if (opponentMerges) {
      opponentMerges.forEach((merge: { deprecated_team_id: string; canonical_team_id: string }) => {
        opponentMergeMap.set(merge.deprecated_team_id, merge.canonical_team_id);
      });
    }

    // Helper to resolve an opponent ID to its canonical form
    const resolveOpponentId = (id: string): string => opponentMergeMap.get(id) || id;

    // Find common opponents using canonical IDs
    const team1Opponents = new Map<string, Game>();
    (team1Result.data as Game[]).forEach((game) => {
      const isTeam1Home = game.home_team_master_id ? team1IdSet.has(game.home_team_master_id) : false;
      const rawOpponentId = isTeam1Home ? game.away_team_master_id : game.home_team_master_id;
      if (!rawOpponentId) return;
      const canonicalOpponentId = resolveOpponentId(rawOpponentId);
      // Exclude team2 as an opponent
      if (team2IdSet.has(rawOpponentId) || canonicalOpponentId === team2Id) return;
      if (!team1Opponents.has(canonicalOpponentId)) {
        team1Opponents.set(canonicalOpponentId, game);
      }
    });

    const team2Opponents = new Map<string, Game>();
    (team2Result.data as Game[]).forEach((game) => {
      const isTeam2Home = game.home_team_master_id ? team2IdSet.has(game.home_team_master_id) : false;
      const rawOpponentId = isTeam2Home ? game.away_team_master_id : game.home_team_master_id;
      if (!rawOpponentId) return;
      const canonicalOpponentId = resolveOpponentId(rawOpponentId);
      // Exclude team1 as an opponent
      if (team1IdSet.has(rawOpponentId) || canonicalOpponentId === team1Id) return;
      if (!team2Opponents.has(canonicalOpponentId)) {
        team2Opponents.set(canonicalOpponentId, game);
      }
    });

    // Find intersection
    const commonOpponentIds = Array.from(team1Opponents.keys()).filter((id) => team2Opponents.has(id));

    // Get team names using canonical IDs
    const { data: teams } =
      commonOpponentIds.length > 0
        ? await supabase.from('teams').select('team_id_master, team_name').in('team_id_master', commonOpponentIds)
        : { data: null };

    const teamMap = new Map<string, string>();
    teams?.forEach((team: { team_id_master: string; team_name: string }) => {
      teamMap.set(team.team_id_master, team.team_name);
    });

    // Build result
    return commonOpponentIds.map((opponentId) => {
      const team1Game = team1Opponents.get(opponentId)!;
      const team2Game = team2Opponents.get(opponentId)!;

      const team1IsHome = team1Game.home_team_master_id ? team1IdSet.has(team1Game.home_team_master_id) : false;
      const team2IsHome = team2Game.home_team_master_id ? team2IdSet.has(team2Game.home_team_master_id) : false;

      const team1Score = team1IsHome ? team1Game.home_score : team1Game.away_score;
      const team1OpponentScore = team1IsHome ? team1Game.away_score : team1Game.home_score;
      const team2Score = team2IsHome ? team2Game.home_score : team2Game.away_score;
      const team2OpponentScore = team2IsHome ? team2Game.away_score : team2Game.home_score;

      const getResult = (teamScore: number | null, oppScore: number | null): 'W' | 'L' | 'D' | null => {
        if (teamScore === null || oppScore === null) return null;
        if (teamScore > oppScore) return 'W';
        if (teamScore < oppScore) return 'L';
        return 'D';
      };

      return {
        opponent_id: opponentId,
        opponent_name: teamMap.get(opponentId) || 'Unknown',
        team1_result: getResult(team1Score, team1OpponentScore),
        team2_result: getResult(team2Score, team2OpponentScore),
        team1_score: team1Score,
        team2_score: team2Score,
        opponent_score_team1: team1OpponentScore,
        opponent_score_team2: team2OpponentScore,
        game_date: team1Game.game_date,
      };
    });
  },

  /**
   * Get predictive match result data for a team
   * @param teamId - team_id_master UUID
   * @returns TeamPredictive object or null if not available
   */
  async getPredictive(teamId: string): Promise<TeamPredictive | null> {
    const { data, error } = await supabase
      .from('team_predictive_view')
      .select('*')
      .eq('team_id_master', teamId)
      .maybeSingle();

    if (error) {
      // Gracefully handle errors (view may not exist in staging/local)
      console.warn('[api.getPredictive] Error fetching predictive data:', error);
      return null;
    }

    // Return null if no data (prevents ComparePanel crash)
    if (!data) return null;

    return data as TeamPredictive;
  },

  /**
  /**
   * Get enhanced match prediction with explanations
   * @param teamAId - First team's team_id_master UUID
   * @param teamBId - Second team's team_id_master UUID
   * @returns Prediction with explanations
   */
  async getMatchPrediction(teamAId: string, teamBId: string): Promise<MatchPredictionResponse | null> {
    const response = await fetch('/api/match-prediction', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ teamAId, teamBId }),
    });

    const payload = (await response.json().catch(() => null)) as
      | { error?: string; code?: string }
      | MatchPredictionResponse
      | null;

    if (!response.ok) {
      const message =
        payload && typeof payload === 'object' && 'error' in payload && payload.error
          ? payload.error
          : 'Failed to generate match prediction';

      const code = payload && 'code' in payload ? payload.code : undefined;
      if (response.status === 422 && code !== 'prediction_metadata_conflict') {
        return null;
      }

      throw new AppError(message, code ?? 'match_prediction_failed', response.status);
    }

    return payload as MatchPredictionResponse;
  },

  /**
   * Get persisted explainability breakdowns for a team's visible games.
   * Server route only; the browser never reads the table directly.
   */
  async getGameExplainability(teamId: string, gameIds: string[]): Promise<GameExplainability[]> {
    const uniqueGameIds = Array.from(new Set(gameIds.filter(Boolean)));
    if (uniqueGameIds.length === 0) {
      return [];
    }

    const response = await fetch(`/api/game-explainability/${teamId}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ gameIds: uniqueGameIds }),
    });

    const payload = (await response.json().catch(() => null)) as {
      error?: string;
      breakdowns?: GameExplainability[];
    } | null;

    if (!response.ok) {
      const message =
        payload && typeof payload === 'object' && 'error' in payload && payload.error
          ? payload.error
          : 'Failed to load game explainability';
      throw new AppError(message, 'game_explainability_failed', response.status);
    }

    return Array.isArray(payload?.breakdowns) ? payload.breakdowns : [];
  },

  /**
   * Get the provider ids of the given games.
   * Admin-only server route; the public key cannot read these columns.
   */
  async getGameProviderIds(gameIds: string[]): Promise<GameProviderIds[]> {
    const uniqueGameIds = Array.from(new Set(gameIds.filter(Boolean)));
    if (uniqueGameIds.length === 0) {
      return [];
    }

    const response = await fetch('/api/game-provider-ids', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ gameIds: uniqueGameIds }),
    });

    const payload = (await response.json().catch(() => null)) as {
      error?: string;
      games?: GameProviderIds[];
    } | null;

    if (!response.ok) {
      const message =
        payload && typeof payload === 'object' && 'error' in payload && payload.error
          ? payload.error
          : 'Failed to load game provider ids';
      throw new AppError(message, 'game_provider_ids_failed', response.status);
    }

    return Array.isArray(payload?.games) ? payload.games : [];
  },

  /**
   * Get rankings for multiple teams by their team_id_master UUIDs
   * @param teamIds - Array of team_id_master UUIDs
   * @returns Map of team_id_master to ranking data
   */
  async getTeamRankings(teamIds: string[]): Promise<
    Map<
      string,
      {
        power_score_final: number;
        rank_in_cohort_final: number;
        sos_norm: number;
      }
    >
  > {
    if (teamIds.length === 0) {
      return new Map();
    }

    const { data, error } = await supabase
      .from('rankings_view')
      .select('team_id_master, power_score_final, rank_in_cohort_final, sos_norm')
      .in('team_id_master', teamIds);

    if (error) {
      console.error('[api.getTeamRankings] Error fetching rankings:', error);
      throw error;
    }

    const rankingsMap = new Map<
      string,
      {
        power_score_final: number;
        rank_in_cohort_final: number;
        sos_norm: number;
      }
    >();

    data?.forEach(
      (ranking: {
        team_id_master: string;
        power_score_final: number;
        rank_in_cohort_final: number;
        sos_norm: number;
      }) => {
        rankingsMap.set(ranking.team_id_master, {
          power_score_final: ranking.power_score_final,
          rank_in_cohort_final: ranking.rank_in_cohort_final,
          sos_norm: ranking.sos_norm,
        });
      }
    );

    return rankingsMap;
  },

  /**
   * The free facts about one team, for the pricing page to name the team a parent tapped.
   * Returns null when the team is unranked or unknown, so the caller shows nothing.
   */
  async getPaywallTeamPreview(teamId: string): Promise<{
    team_name: string;
    club_name: string | null;
    age: number | null;
    gender: string | null;
    rank_in_cohort_final: number | null;
  } | null> {
    const { data, error } = await supabase
      .from('rankings_view')
      .select('team_name, club_name, age, gender, rank_in_cohort_final')
      .eq('team_id_master', teamId)
      .maybeSingle();

    if (error) {
      console.error('[api.getPaywallTeamPreview] Error:', error.message);
      return null;
    }
    return data;
  },

  /**
   * Get database statistics for the homepage
   * @returns Object with totalGames and totalTeams counts
   */
  async getDbStats(): Promise<{ totalGames: number; totalTeams: number }> {
    // Read the daily-refreshed homepage_stats cache via get_db_stats(); an exact
    // count over ~1.3M games can't finish under the anon role's 3s statement
    // timeout, so it must be precomputed off the request path.
    const { data, error } = await supabase.rpc('get_db_stats');

    if (error) {
      console.error('Error fetching db stats via RPC:', error);
      throw error;
    }

    const stats = Array.isArray(data) ? data[0] : data;

    return {
      totalGames: Number(stats?.total_games) || 0,
      totalTeams: Number(stats?.total_teams) || 0,
    };
  },

  /**
   * Get ranking history snapshots for a team (weekly Monday snapshots, up to 12 months)
   * Returns data points aligned to Mondays for the rank history chart
   * @param id - team_id_master UUID
   * @returns Array of RankHistoryPoint sorted oldest-to-newest
   */
  async getRankHistory(id: string): Promise<RankHistoryPoint[]> {
    // Go back 12 months
    const cutoff = new Date();
    cutoff.setFullYear(cutoff.getFullYear() - 1);
    const cutoffStr = cutoff.toISOString().split('T')[0];

    // Read history for the canonical team AND every team merged into it. ranking_history is
    // keyed by the raw team_id and a merge never rewrites those rows, so a freshly merged
    // team otherwise shows an empty chart: its own snapshots are filed under absorbed ids.
    const { canonicalTeamId, teamIdList } = await resolveMergedTeamIds(supabase, id);

    const { data, error } = await supabase
      .from('ranking_history')
      .select('team_id, snapshot_date, rank_in_cohort, rank_in_cohort_ml, rank_in_cohort_final')
      .in('team_id', teamIdList)
      .gte('snapshot_date', cutoffStr)
      .order('snapshot_date', { ascending: true });

    if (error) {
      console.error('[api.getRankHistory] Error:', error.message);
      throw error;
    }

    if (!data || data.length === 0) return [];

    // Two teams can hold a snapshot for the same week — the weeks before a merge have one
    // row per team. The dedupe below keeps whichever it sees first, so order the canonical
    // team ahead of its absorbed ones and let the surviving team's own rank win.
    (data as Array<{ team_id: string; snapshot_date: string }>).sort((a, b) =>
      a.snapshot_date === b.snapshot_date
        ? Number(b.team_id === canonicalTeamId) - Number(a.team_id === canonicalTeamId)
        : a.snapshot_date.localeCompare(b.snapshot_date)
    );

    // Exclude the Glicko-2 engine cutover window (Apr 1–10, 2026) — transient
    // ranks during this period are noise from the engine swap, not real movement.
    const ENGINE_CUTOVER_START = '2026-04-01';
    const ENGINE_CUTOVER_END = '2026-04-10';

    // Filter to only Monday snapshots (day 1) and dedupe by week
    const seen = new Set<string>();
    const points: RankHistoryPoint[] = [];

    for (const row of data as Array<{
      snapshot_date: string;
      rank_in_cohort: number;
      rank_in_cohort_ml: number | null;
      rank_in_cohort_final: number | null;
    }>) {
      if (row.snapshot_date >= ENGINE_CUTOVER_START && row.snapshot_date <= ENGINE_CUTOVER_END) {
        continue;
      }

      // Find the Monday of this snapshot's week
      const d = new Date(row.snapshot_date + 'T00:00:00');
      const day = d.getUTCDay(); // 0=Sun, 1=Mon, ...
      const diff = day === 0 ? -6 : 1 - day; // shift to Monday
      d.setUTCDate(d.getUTCDate() + diff);
      const mondayKey = d.toISOString().split('T')[0];

      if (seen.has(mondayKey)) continue;
      seen.add(mondayKey);

      points.push({
        snapshot_date: mondayKey,
        rank: row.rank_in_cohort_final ?? row.rank_in_cohort_ml ?? row.rank_in_cohort,
      });
    }

    return points;
  },
};

/**
 * Helper function to calculate metrics for a period of games
 * @param teamIdSet - Set of all team IDs belonging to this team (canonical + merged)
 */
function calculatePeriodMetrics(
  games: Game[],
  teamId: string,
  teamIdSet?: Set<string>
): Omit<TeamTrajectory, 'team_id' | 'period_start' | 'period_end'> {
  const idSet = teamIdSet || new Set([teamId]);
  let wins = 0;
  let losses = 0;
  let draws = 0;
  let goalsFor = 0;
  let goalsAgainst = 0;

  games.forEach((game) => {
    const isHome = game.home_team_master_id ? idSet.has(game.home_team_master_id) : false;
    const teamScore = isHome ? game.home_score : game.away_score;
    const opponentScore = isHome ? game.away_score : game.home_score;

    if (teamScore !== null && opponentScore !== null) {
      goalsFor += teamScore;
      goalsAgainst += opponentScore;

      if (teamScore > opponentScore) {
        wins++;
      } else if (teamScore < opponentScore) {
        losses++;
      } else {
        draws++;
      }
    }
  });

  const gamesPlayed = wins + losses + draws;
  // Use same formula as main win percentage: (wins + draws * 0.5) / total * 100
  const winPercentage = gamesPlayed > 0 ? ((wins + draws * 0.5) / gamesPlayed) * 100 : 0;
  const avgGoalsFor = gamesPlayed > 0 ? goalsFor / gamesPlayed : 0;
  const avgGoalsAgainst = gamesPlayed > 0 ? goalsAgainst / gamesPlayed : 0;

  return {
    games_played: gamesPlayed,
    wins,
    losses,
    draws,
    goals_for: goalsFor,
    goals_against: goalsAgainst,
    win_percentage: winPercentage,
    avg_goals_for: avgGoalsFor,
    avg_goals_against: avgGoalsAgainst,
  };
}
