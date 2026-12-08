'use client';

import {
  Fragment,
  useDeferredValue,
  useMemo,
  useState,
  useRef,
  memo,
  useCallback,
  useEffect,
  startTransition,
} from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { RankingsTableSkeleton } from '@/components/skeletons/RankingsTableSkeleton';
import { ErrorDisplay } from '@/components/ui/ErrorDisplay';
import { useRankings } from '@/hooks/useRankings';
import {
  RANKINGS_PAGE_SIZE,
  noteTeamOpenedFromRankings,
  useRankingsViewState,
  type RankingsSortField as SortField,
  type SortDirection,
} from '@/hooks/useRankingsViewState';
import { useIsClient } from '@/hooks/useIsClient';
import { usePrefetchTeam } from '@/lib/hooks';
import { differenceInCalendarDays } from 'date-fns';
import Link from 'next/link';
import { ArrowUp, ArrowDown, ArrowUpDown, ChevronRight, Search, X } from 'lucide-react';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { InfoTooltip } from '@/components/ui/info-tooltip';
import { formatPowerScore, publishedRank } from '@/lib/utils';
import {
  boardRowMatches,
  boardTeamContext,
  boardTeamName,
  nameBoardRowsWhenIdle,
  RANK_CHANGE_PERIOD,
  searchTokens,
  spokenBoardRow,
  type BoardScope,
} from '@/lib/rankingsBoardName';
import { formatGender, genderSlug, MIN_RANKED_GAMES, POWERSCORE_DEFINITION } from '@/lib/constants';
import type { RankingRow } from '@/types/RankingRow';
import { trackRankingsViewed, trackSortUsed, trackTeamRowClicked } from '@/lib/events';
import { RankingsSchema } from '@/components/RankingsSchema';

interface RankingsTableProps {
  region: string | null; // null = national
  ageGroup: string;
  gender: 'M' | 'F' | 'B' | 'G' | null;
  initialData?: RankingRow[];
}

const ROW_GRID_COLUMNS = 'grid-cols-[56px_1fr_50px] sm:grid-cols-[120px_2fr_1fr_1fr_100px]';

/**
 * Sort button component - defined outside RankingsTable so memo() works correctly
 */
const SortButton = memo(
  ({
    field,
    label,
    srLabel,
    sortField,
    sortDirection,
    onSort,
  }: {
    field: SortField;
    label: React.ReactNode;
    /** The column's spoken name; `label` can be markup that differs by width. */
    srLabel: string;
    sortField: SortField;
    sortDirection: SortDirection;
    onSort: (field: SortField) => void;
  }) => {
    const isActive = sortField === field;
    return (
      <button
        onClick={() => onSort(field)}
        className="flex min-h-11 sm:min-h-0 items-center gap-1 hover:text-primary transition-colors duration-300 focus-visible:outline-primary focus-visible:ring-2 focus-visible:ring-primary rounded"
        aria-label={`Sort by ${srLabel}`}
      >
        {label}
        {isActive ? (
          sortDirection === 'asc' ? (
            <ArrowUp className="h-3 w-3" />
          ) : (
            <ArrowDown className="h-3 w-3" />
          )
        ) : (
          <ArrowUpDown className="h-3 w-3 opacity-50" />
        )}
      </button>
    );
  }
);
SortButton.displayName = 'SortButton';

/**
 * Get border color class for top teams - Athletic Editorial style
 */
function getRankBorderClass(rank: number | null | undefined): string {
  if (!rank) return '';

  if (rank <= 3) {
    return 'border-l-4 border-accent bg-accent/5';
  } else if (rank <= 10) {
    return 'border-l-4 border-primary/30';
  }
  return '';
}

/**
 * One board row - memoised so "Show more" and search keystrokes only render rows that changed
 */
const RankingsRow = memo(
  ({
    team,
    scope,
    index,
    href,
    rank,
    rankChange,
    sosRank,
    totalTeams,
    onPrefetch,
    onLeave,
  }: {
    team: RankingRow;
    scope: BoardScope;
    index: number;
    href: string;
    rank: number | null;
    rankChange: number | null | undefined;
    sosRank: number | null | undefined;
    totalTeams: number;
    onPrefetch: (teamId: string) => void;
    /** Saves the board's view; false when the board no longer owns the address. */
    onLeave: () => boolean;
  }) => {
    const borderClass = getRankBorderClass(rank);
    const context = boardTeamContext(team, scope);
    const isTop3 = rank != null && rank <= 3;
    const sosPct = sosRank && totalTeams > 0 ? Math.round((1 - (sosRank - 1) / totalTeams) * 100) : null;

    return (
      <Link
        href={href}
        // Next's route prefetch would request every visible row's team page, which without premium is only the redirect
        // to /upgrade.
        prefetch={false}
        draggable={false}
        data-index={index}
        data-testid={`rankings-row-${index}`}
        onMouseEnter={() => onPrefetch(team.team_id_master)}
        onClick={() => {
          trackTeamRowClicked({
            team_id_master: team.team_id_master,
            team_name: team.team_name,
            club_name: team.club_name,
            state: team.state,
            age: team.age,
            gender: team.gender,
            rank_in_cohort_final: team.rank_in_cohort_final,
            rank_in_state_final: team.rank_in_state_final ?? undefined,
          });
          // During a pending Back the board is still on screen under another page's address, and
          // this push would follow that page, not the board.
          if (onLeave()) noteTeamOpenedFromRankings(href);
        }}
        aria-label={spokenBoardRow(team, rank, rankChange)}
        className={`
          rankings-row-link touch-auto relative min-h-[60px]
          grid ${ROW_GRID_COLUMNS} border-b group
          ${isTop3 ? 'hover:bg-accent/[0.12]' : 'hover:bg-primary/[0.04]'} hover:shadow-md
          active:bg-primary/[0.10] active:scale-[0.997]
          transition-[background-color,box-shadow,opacity,transform] duration-200 ease-in-out
          hover:z-10
          ${borderClass}
        `}
      >
        <div className="px-1 sm:px-3 py-2 sm:py-3 font-semibold flex flex-col items-start justify-center gap-0.5 sm:flex-row sm:items-center sm:justify-start sm:gap-1 text-xs sm:text-base min-w-0 overflow-hidden">
          <span>{rank != null ? `#${rank}` : '—'}</span>
          {rankChange != null && rankChange !== 0 && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span
                  className={`inline-flex items-center text-xs font-medium ${rankChange > 0 ? 'text-green-700' : 'text-red-700'}`}
                >
                  {rankChange > 0 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}
                  <span>{Math.abs(rankChange)}</span>
                </span>
              </TooltipTrigger>
              <TooltipContent>
                <p>
                  {`${rankChange > 0 ? 'Up' : 'Down'} ${Math.abs(rankChange)} ${Math.abs(rankChange) === 1 ? 'spot' : 'spots'} ${RANK_CHANGE_PERIOD}`}
                </p>
              </TooltipContent>
            </Tooltip>
          )}
        </div>
        <div className="px-1 sm:px-4 py-2 sm:py-3 min-w-0 overflow-hidden flex flex-col justify-center gap-0.5">
          <span className="font-medium text-primary group-hover:text-primary/80 transition-colors duration-300 text-xs sm:text-sm line-clamp-3 break-words">
            {boardTeamName(team).label}
          </span>
          {context && (
            <div data-testid="rankings-gray-line" className="flex w-full text-xs sm:text-sm text-muted-foreground">
              {context.club && <span className="min-w-0 truncate">{context.club}</span>}
              {context.club && context.state && <span className="shrink-0 whitespace-pre"> &bull; </span>}
              {context.state && <span className="shrink-0">{context.state}</span>}
            </div>
          )}
        </div>
        <div className="px-1.5 sm:px-4 py-2 sm:py-3 text-right font-semibold flex flex-col items-end justify-center gap-0.5 sm:flex-row sm:items-center sm:justify-end text-xs sm:text-sm min-w-0 overflow-hidden">
          <span className="truncate">{formatPowerScore(team.power_score_final)}</span>
          <span className="sm:hidden inline-flex items-center text-xs font-medium text-primary">
            View
            <ChevronRight className="h-3 w-3" />
          </span>
        </div>
        <div className="hidden sm:flex px-1.5 sm:px-4 py-2 sm:py-3 text-right items-center justify-end text-xs sm:text-sm min-w-0 overflow-hidden">
          {!sosRank ? (
            <span className="truncate">—</span>
          ) : (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="truncate">#{sosRank}</span>
              </TooltipTrigger>
              <TooltipContent>
                <p>
                  #{sosRank} toughest schedule{totalTeams > 0 ? ` out of ${totalTeams} teams` : ''}
                  {sosPct != null ? ` — harder than ${sosPct}%` : ''}
                </p>
              </TooltipContent>
            </Tooltip>
          )}
        </div>
        <div className="hidden sm:flex items-center justify-end gap-1 px-2">
          <span className="text-[0.72rem] font-medium text-primary whitespace-nowrap opacity-0 translate-x-2 group-hover:opacity-100 group-hover:translate-x-0 transition-all duration-[180ms] delay-100">
            View Team
          </span>
          <ChevronRight className="h-[1.1rem] w-[1.1rem] text-muted-foreground opacity-50 group-hover:text-primary group-hover:opacity-100 group-hover:translate-x-0.5 transition-all duration-200 shrink-0" />
        </div>
      </Link>
    );
  }
);
RankingsRow.displayName = 'RankingsRow';

export function RankingsTable({ region, ageGroup, gender, initialData }: RankingsTableProps) {
  const [sortField, setSortField] = useState<SortField>('rank');
  const [sortDirection, setSortDirection] = useState<SortDirection>('asc');
  const [searchQuery, setSearchQuery] = useState('');
  const [displayCount, setDisplayCount] = useState(RANKINGS_PAGE_SIZE);
  const deferredQuery = useDeferredValue(searchQuery);
  const tableBoxRef = useRef<HTMLDivElement>(null);
  const stickyRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const pendingFocusIndexRef = useRef<number | null>(null);

  const {
    data: rankings,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useRankings(region, ageGroup, gender, initialData);
  const prefetchTeam = usePrefetchTeam();

  // Track rankings viewed when data loads
  useEffect(() => {
    if (rankings && rankings.length > 0) {
      trackRankingsViewed({
        region,
        age_group: ageGroup,
        gender,
        total_teams: rankings.length,
      });
    }
  }, [rankings, region, ageGroup, gender]);

  const getDisplayRank = useCallback((team: RankingRow) => publishedRank(team, region), [region]);
  const scope: BoardScope = region ? 'state' : 'national';

  useEffect(() => (rankings ? nameBoardRowsWhenIdle(rankings) : undefined), [rankings]);

  const getDisplaySosRank = useCallback(
    (team: RankingRow): number | null | undefined => {
      return region ? (team.sos_rank_state ?? null) : (team.sos_rank_national ?? null);
    },
    [region]
  );

  // Sort rankings using published ranks and deterministic fallbacks.
  const sortedRankings = useMemo(() => {
    if (!rankings) return [];

    const sorted = [...rankings].sort((a, b) => {
      let aValue: number | string;
      let bValue: number | string;

      switch (sortField) {
        case 'rank':
          aValue = getDisplayRank(a) ?? Infinity;
          bValue = getDisplayRank(b) ?? Infinity;
          break;
        case 'team':
          aValue = boardTeamName(a).label.toLowerCase();
          bValue = boardTeamName(b).label.toLowerCase();
          break;
        case 'powerScore':
          aValue = a.power_score_final ?? 0;
          bValue = b.power_score_final ?? 0;
          break;
        case 'sosRank':
          aValue = getDisplaySosRank(a) ?? Infinity;
          bValue = getDisplaySosRank(b) ?? Infinity;
          break;
        default:
          return 0;
      }

      if (typeof aValue === 'string' && typeof bValue === 'string') {
        return sortDirection === 'asc' ? aValue.localeCompare(bValue) : bValue.localeCompare(aValue);
      }

      const primaryCompare =
        sortDirection === 'asc' ? (aValue as number) - (bValue as number) : (bValue as number) - (aValue as number);

      if (primaryCompare !== 0) {
        return primaryCompare;
      }

      const aRank = getDisplayRank(a) ?? Number.POSITIVE_INFINITY;
      const bRank = getDisplayRank(b) ?? Number.POSITIVE_INFINITY;
      if (aRank !== bRank) {
        return aRank - bRank;
      }

      return a.team_id_master.localeCompare(b.team_id_master);
    });

    return sorted;
  }, [getDisplayRank, getDisplaySosRank, rankings, sortField, sortDirection]);

  // Every search word must appear somewhere in the row; boardRowMatches says where it looks.
  const visibleRankings = useMemo(() => {
    const tokens = searchTokens(deferredQuery);
    if (tokens.length === 0) return sortedRankings;
    return sortedRankings.filter((team) => boardRowMatches(team, tokens));
  }, [sortedRankings, deferredQuery]);

  const searchActive = deferredQuery.trim() !== '';
  const shownRankings = visibleRankings.slice(0, displayCount);
  const rankedCount = useMemo(
    () => sortedRankings.filter((team) => getDisplayRank(team) != null).length,
    [sortedRankings, getDisplayRank]
  );
  // Rank order puts every unranked team after the ranked ones, so one divider can explain the "—" below it.
  const firstUnrankedIndex =
    sortField === 'rank' && sortDirection === 'asc'
      ? shownRankings.findIndex((team) => getDisplayRank(team) == null)
      : -1;

  const listTopScrollY = useCallback((): number | null => {
    const box = tableBoxRef.current;
    const sticky = stickyRef.current;
    if (!box || !sticky) return null;
    const top = window.scrollY + box.getBoundingClientRect().top - parseFloat(getComputedStyle(sticky).top);
    return Number.isFinite(top) ? Math.max(0, Math.round(top)) : null;
  }, []);

  const persistView = useRankingsViewState({
    cohort: `${region ?? 'national'}|${ageGroup}|${gender ?? ''}`,
    view: { count: displayCount, sortField, sortDirection },
    searchActive,
    listTopScrollY,
    rowCount: shownRankings.length,
    onRestore: (saved) => {
      setDisplayCount(saved.count);
      setSortField(saved.sortField);
      setSortDirection(saved.sortDirection);
    },
  });

  // When the search bar is stuck under the header, a re-sort or a short search result would leave
  // the visitor mid-list or on the footer; bring the top of the list back up to the sticky line.
  const scrollListToTopIfStuck = useCallback(() => {
    const top = listTopScrollY();
    if (top !== null && top < window.scrollY) window.scrollTo({ top, behavior: 'instant' });
  }, [listTopScrollY]);

  const handleSearchChange = useCallback(
    (query: string) => {
      setSearchQuery(query);
      setDisplayCount(RANKINGS_PAGE_SIZE);
      scrollListToTopIfStuck();
    },
    [scrollListToTopIfStuck]
  );

  const handleSort = useCallback(
    (field: SortField) => {
      // A first tap on PowerScore shows the strongest teams first.
      const firstDirection: SortDirection = field === 'powerScore' ? 'desc' : 'asc';
      const newDirection = sortField === field ? (sortDirection === 'asc' ? 'desc' : 'asc') : firstDirection;

      // Track sort event
      trackSortUsed({
        column: field,
        direction: newDirection,
        region,
        age_group: ageGroup,
        gender,
      });

      // Re-sorting the full cohort is non-urgent; keep the tap responsive.
      startTransition(() => {
        setSortField(field);
        setSortDirection(newDirection);
      });
      persistView({ sortField: field, sortDirection: newDirection });
      scrollListToTopIfStuck();
    },
    [sortField, sortDirection, region, ageGroup, gender, persistView, scrollListToTopIfStuck]
  );

  const handleShowMore = () => {
    const nextCount = displayCount + RANKINGS_PAGE_SIZE;
    pendingFocusIndexRef.current = displayCount;
    setDisplayCount(nextCount);
    persistView({ count: nextCount });
  };

  // Move focus to the first newly shown row so keyboard users continue where the button was.
  useEffect(() => {
    const index = pendingFocusIndexRef.current;
    if (index === null) return;
    pendingFocusIndexRef.current = null;
    listRef.current?.querySelector<HTMLElement>(`[data-index="${index}"]`)?.focus({ preventScroll: true });
  }, [displayCount]);

  // Build description text
  const description = useMemo(() => {
    const parts: string[] = [];
    if (region) {
      parts.push(`Region: ${region === 'national' ? 'National' : region.toUpperCase()}`);
    }
    if (ageGroup) {
      parts.push(`Age: ${ageGroup.toUpperCase()}`);
    }
    if (gender) {
      parts.push(formatGender(gender));
    }
    return parts.join(' • ');
  }, [region, ageGroup, gender]);

  // Get last_calculated timestamp from first ranking (same for all rows)
  const lastCalculated = useMemo(() => {
    if (!rankings || rankings.length === 0) return null;
    return rankings[0].last_calculated;
  }, [rankings]);

  const isClient = useIsClient();

  // Format timestamp for display
  const formattedLastCalculated = useMemo(() => {
    if (!lastCalculated) return null;

    try {
      const date = new Date(lastCalculated);

      // Hydration must reproduce the cached server HTML, so both pin UTC and leave out the recency word.
      // Every other render uses the viewer's own date and says how long ago it was.
      // Format: "Dec 15, 2024"
      const formatted = date.toLocaleDateString('en-US', {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        timeZone: isClient ? undefined : 'UTC',
      });

      if (!isClient) return formatted;
      const diffDays = differenceInCalendarDays(new Date(), date);

      // Add recency indicator
      if (diffDays === 0) {
        return `${formatted} (today)`;
      } else if (diffDays === 1) {
        return `${formatted} (yesterday)`;
      } else if (diffDays < 7) {
        return `${formatted} (${diffDays} days ago)`;
      } else {
        return formatted;
      }
    } catch (error) {
      console.error('Error formatting last_calculated date:', error);
      return null;
    }
  }, [lastCalculated, isClient]);

  if (isLoading) return <RankingsTableSkeleton />;
  if (isError) {
    return (
      <Card>
        <CardContent className="pt-6">
          <ErrorDisplay error={error} retry={refetch} />
        </CardContent>
      </Card>
    );
  }

  if (!rankings?.length) {
    return (
      <Card>
        <CardContent className="pt-6">
          <div>No teams available — new rankings are running, check back shortly.</div>
        </CardContent>
      </Card>
    );
  }

  // Prepare top teams for schema — only include teams with a published rank
  const topTeamsForSchema = sortedRankings
    .filter((team) => getDisplayRank(team) != null)
    .slice(0, 10)
    .map((team) => ({
      teamName: boardTeamName(team).label,
      clubName: team.club_name ?? undefined,
      rank: getDisplayRank(team)!,
      powerScore: team.power_score_final ?? undefined,
      state: team.state ?? undefined,
    }));

  const rowQuery = `region=${region || 'national'}&ageGroup=${ageGroup}&gender=${genderSlug(gender) ?? 'male'}`;
  const remainingCount = visibleRankings.length - shownRankings.length;

  return (
    <>
      {/* Rankings Schema for SEO */}
      <RankingsSchema
        region={region || 'national'}
        ageGroup={ageGroup}
        gender={genderSlug(gender) ?? 'male'}
        topTeams={topTeamsForSchema}
        totalTeams={sortedRankings.length}
        lastUpdated={rankings?.[0]?.last_calculated}
      />
      {/* On phones the green header collapses to a compact strip so the list starts higher */}
      <Card data-testid="rankings-table-card" className="overflow-clip border-0 shadow-lg max-sm:gap-3 max-sm:pt-0">
        <CardHeader className="bg-gradient-to-r from-primary to-[oklch(0.28_0.08_165)] text-primary-foreground relative max-sm:flex max-sm:flex-wrap max-sm:items-center max-sm:justify-between max-sm:gap-x-3 max-sm:gap-y-1 max-sm:px-4 max-sm:py-2.5">
          <div className="absolute right-0 top-0 w-2 h-full bg-accent -skew-x-12" aria-hidden="true" />
          <CardTitle
            data-testid="rankings-title"
            className="text-3xl font-bold uppercase tracking-wide flex items-center gap-2 max-sm:sr-only"
          >
            Complete Rankings
            {/* Show loading indicator when fetching new data (but not initial load) */}
            {isFetching && !isLoading && (
              <span
                className="inline-block w-4 h-4 border-2 border-primary-foreground/30 border-t-primary-foreground rounded-full animate-spin"
                aria-label="Loading..."
              />
            )}
          </CardTitle>
          <CardDescription className="text-primary-foreground/90 text-base max-sm:hidden">
            {description}
            {formattedLastCalculated && <span className="ml-2 text-xs">• Last updated: {formattedLastCalculated}</span>}
            <span data-testid="rankings-change-note" className="block text-sm">
              Arrows show change {RANK_CHANGE_PERIOD}.
            </span>
          </CardDescription>
          <span className="sm:hidden inline-flex items-center gap-2 text-xs text-primary-foreground/90">
            {formattedLastCalculated && `Updated ${formattedLastCalculated}`}
            {isFetching && !isLoading && (
              <span
                className="inline-block w-3 h-3 border-2 border-primary-foreground/30 border-t-primary-foreground rounded-full animate-spin"
                aria-hidden="true"
              />
            )}
          </span>
          <span
            data-testid="rankings-change-note-phone"
            className="sm:hidden order-last basis-full text-xs text-primary-foreground/90"
          >
            Arrows show change {RANK_CHANGE_PERIOD}.
          </span>
          <InfoTooltip
            trigger={
              <button
                type="button"
                className="justify-self-start shrink-0 min-h-6 text-xs sm:text-sm text-primary-foreground/90 underline underline-offset-2 cursor-help"
              >
                What is PowerScore?
              </button>
            }
          >
            <p>{POWERSCORE_DEFINITION}</p>
          </InfoTooltip>
        </CardHeader>
        <CardContent className="px-2 sm:px-6">
          {sortedRankings.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-8">No rankings found for the selected filters</p>
          ) : (
            <div ref={tableBoxRef} className="rounded-md border overflow-clip">
              {/* Search and column header stick under the site header (and the phone filter bar) */}
              <div ref={stickyRef} className="sticky top-(--rankings-sticky-top) z-20 bg-background">
                <div className="border-b">
                  <div className="relative px-2 py-2 sm:px-4">
                    <Search className="absolute left-4 sm:left-6 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground pointer-events-none" />
                    <input
                      ref={searchInputRef}
                      type="search"
                      value={searchQuery}
                      onChange={(e) => handleSearchChange(e.target.value)}
                      placeholder="Search your team"
                      aria-label="Search your team"
                      className="w-full h-9 pl-9 pr-9 rounded-md border border-input bg-background text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary [&::-webkit-search-cancel-button]:hidden"
                    />
                    {searchQuery && (
                      <button
                        type="button"
                        onClick={() => {
                          handleSearchChange('');
                          searchInputRef.current?.focus();
                        }}
                        aria-label="Clear search"
                        className="absolute right-3 sm:right-5 top-1/2 -translate-y-1/2 h-6 w-6 inline-flex items-center justify-center rounded text-muted-foreground hover:text-foreground"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                </div>
                {/* Table Header */}
                <div
                  data-testid="rankings-table-header"
                  className={`grid ${ROW_GRID_COLUMNS} border-b-2 border-primary bg-secondary/50`}
                >
                  <div className="px-1 sm:px-3 sm:py-4 font-semibold text-xs sm:text-sm uppercase tracking-wide min-w-0 overflow-hidden">
                    <SortButton
                      field="rank"
                      label="Rank"
                      srLabel="Rank"
                      sortField={sortField}
                      sortDirection={sortDirection}
                      onSort={handleSort}
                    />
                  </div>
                  <div className="px-1.5 sm:px-4 sm:py-4 font-semibold text-xs sm:text-sm uppercase tracking-wide min-w-0 overflow-hidden">
                    <SortButton
                      field="team"
                      label="Team"
                      srLabel="Team"
                      sortField={sortField}
                      sortDirection={sortDirection}
                      onSort={handleSort}
                    />
                  </div>
                  <div className="px-1.5 sm:px-4 sm:py-4 font-semibold text-right text-xs sm:text-sm uppercase tracking-wide min-w-0 overflow-hidden">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <div className="min-w-0 overflow-hidden">
                          <SortButton
                            field="powerScore"
                            srLabel="PowerScore"
                            label={
                              <>
                                <span className="hidden sm:inline">PowerScore (ML Adjusted)</span>
                                <span className="sm:hidden">PS</span>
                              </>
                            }
                            sortField={sortField}
                            sortDirection={sortDirection}
                            onSort={handleSort}
                          />
                        </div>
                      </TooltipTrigger>
                      <TooltipContent>
                        <p>{POWERSCORE_DEFINITION}</p>
                      </TooltipContent>
                    </Tooltip>
                  </div>
                  <div className="hidden sm:block px-1.5 sm:px-4 sm:py-4 font-semibold text-right text-xs sm:text-sm uppercase tracking-wide min-w-0 overflow-hidden">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <div className="min-w-0 overflow-hidden">
                          <SortButton
                            field="sosRank"
                            srLabel="SOS Rank"
                            label={
                              <>
                                <span className="hidden sm:inline">SOS Rank</span>
                                <span className="sm:hidden">SOS R</span>
                              </>
                            }
                            sortField={sortField}
                            sortDirection={sortDirection}
                            onSort={handleSort}
                          />
                        </div>
                      </TooltipTrigger>
                      <TooltipContent>
                        <p>
                          Strength of Schedule — how tough the opponents are. #1 = hardest schedule in this age group.
                        </p>
                      </TooltipContent>
                    </Tooltip>
                  </div>
                  <div aria-hidden="true" className="hidden sm:block" />
                </div>
              </div>

              <div ref={listRef} className="rankings-body">
                {shownRankings.map((team, index) => {
                  const rank = getDisplayRank(team) ?? null;
                  return (
                    <Fragment key={team.team_id_master}>
                      {index === firstUnrankedIndex && (
                        <div
                          data-testid="rankings-unranked-divider"
                          className="bg-primary px-3 py-2 text-xs font-semibold text-primary-foreground"
                        >
                          Not ranked yet: fewer than {MIN_RANKED_GAMES} games in the last 12 months
                        </div>
                      )}
                      <RankingsRow
                        team={team}
                        scope={scope}
                        index={index}
                        href={`/teams/${team.team_id_master}?${rowQuery}`}
                        rank={rank}
                        rankChange={region ? (team.rank_change_state_7d ?? team.rank_change_7d) : team.rank_change_7d}
                        sosRank={getDisplaySosRank(team)}
                        totalTeams={sortedRankings.length}
                        onPrefetch={prefetchTeam}
                        onLeave={persistView}
                      />
                    </Fragment>
                  );
                })}
                {searchActive && visibleRankings.length === 0 && (
                  <div className="px-4 py-8 text-center text-sm text-muted-foreground">
                    No teams match &ldquo;{deferredQuery.trim()}&rdquo; in this cohort.
                    <button
                      type="button"
                      onClick={() => handleSearchChange('')}
                      data-testid="rankings-search-empty-clear"
                      className="block mx-auto mt-2 text-primary hover:underline"
                    >
                      Clear search
                    </button>
                  </div>
                )}
              </div>

              {visibleRankings.length > 0 && (
                <div className="flex flex-col items-center gap-2 border-t px-4 py-4 sm:flex-row sm:justify-between">
                  <p
                    role="status"
                    data-testid="rankings-showing-count"
                    className="text-sm text-muted-foreground tabular-nums"
                  >
                    Showing {shownRankings.length.toLocaleString('en-US')} of{' '}
                    {visibleRankings.length.toLocaleString('en-US')} {searchActive ? 'matches' : 'teams'}
                    {!searchActive && ` · ${rankedCount.toLocaleString('en-US')} ranked`}
                  </p>
                  {remainingCount > 0 && (
                    <button
                      type="button"
                      onClick={handleShowMore}
                      data-testid="rankings-show-more"
                      className="h-11 rounded-md border border-primary px-5 text-sm font-semibold text-primary transition-colors hover:bg-primary hover:text-primary-foreground"
                    >
                      Show {Math.min(RANKINGS_PAGE_SIZE, remainingCount).toLocaleString('en-US')} more
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </>
  );
}
