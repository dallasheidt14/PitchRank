import type { RankingRow } from '@/types/RankingRow';
import { MIN_RANKED_GAMES } from '@/lib/constants';
import { boardTeamName, clubBesideName } from '@/lib/rankingsBoardName';

export interface CohortModuleData {
  totalTeams: number;
  positioningHook: string;
  topClubs: Array<{ name: string; count: number }>;
  risers: Array<{ teamId: string; teamName: string; clubName: string | null; change: number }>;
  fallers: Array<{ teamId: string; teamName: string; clubName: string | null; change: number }>;
  lastGameDate: string | null;
  lastCalculated: string | null;
  locationText: string;
  ageGroupDisplay: string;
  genderDisplay: string;
  genderLabel: string;
  isNational: boolean;
  region: string;
  /** Raw URL-safe gender param ('male' or 'female') for link construction */
  genderSlug: string;
}

function getPositioningHook(count: number): string {
  if (count >= 500) return 'one of the deepest groups in the country';
  if (count >= 200) return 'a strong competitive group';
  if (count >= 50) return 'a growing group';
  return 'an emerging group';
}

export function computeCohortModules(
  teams: RankingRow[],
  activeCount: number | null,
  locationText: string,
  ageGroupDisplay: string,
  genderDisplay: string,
  isNational: boolean,
  region: string,
  genderSlug: string
): CohortModuleData {
  // activeCount is the true Active cohort size; `teams` is only the top-2,000
  // fetch, so teams.length undercounts large cohorts. null means the count
  // lookup failed → fall back to teams.length; a genuine 0 is preserved.
  const totalTeams = activeCount ?? teams.length;
  const positioningHook = getPositioningHook(totalTeams);

  // Top clubs by team count in this cohort
  const clubCounts = new Map<string, number>();
  for (const team of teams) {
    if (team.club_name) {
      clubCounts.set(team.club_name, (clubCounts.get(team.club_name) ?? 0) + 1);
    }
  }
  const topClubs = [...clubCounts.entries()]
    .sort((a, b) => b[1] - a[1])
    .slice(0, 5)
    .map(([name, count]) => ({ name, count }));

  // Biggest movers — use state rank change for state pages, national for national
  const rankChangeField = isNational ? 'rank_change_7d' : 'rank_change_state_7d';
  const activeTeams = teams.filter((t) => t.status === 'Active' && (t.total_games_played ?? 0) >= 8);

  const risers = activeTeams
    .filter((t) => (t[rankChangeField] ?? 0) > 0)
    .sort((a, b) => (b[rankChangeField] ?? 0) - (a[rankChangeField] ?? 0))
    .slice(0, 3)
    .map((t) => ({
      teamId: t.team_id_master,
      teamName: boardTeamName(t).label,
      clubName: clubBesideName(t),
      change: t[rankChangeField]!,
    }));

  const fallers = activeTeams
    .filter((t) => (t[rankChangeField] ?? 0) < 0)
    .sort((a, b) => (a[rankChangeField] ?? 0) - (b[rankChangeField] ?? 0))
    .slice(0, 3)
    .map((t) => ({
      teamId: t.team_id_master,
      teamName: boardTeamName(t).label,
      clubName: clubBesideName(t),
      change: t[rankChangeField]!,
    }));

  // Most recent game date across all teams in cohort
  let lastGameDate: string | null = null;
  for (const team of teams) {
    if (team.last_game && (!lastGameDate || team.last_game > lastGameDate)) {
      lastGameDate = team.last_game;
    }
  }

  const lastCalculated = teams[0]?.last_calculated ?? null;
  // formatGender returns "Boys"/"Girls", not "Male"/"Female"
  const genderLabel = genderDisplay === 'Boys' || genderDisplay === 'Male' ? 'boys' : 'girls';

  return {
    totalTeams,
    positioningHook,
    topClubs,
    risers,
    fallers,
    lastGameDate,
    lastCalculated,
    locationText,
    ageGroupDisplay,
    genderDisplay,
    genderLabel,
    isNational,
    region,
    genderSlug,
  };
}

/**
 * States that have a pillar blog post.
 * Returns the blog slug and display title, or null if no pillar exists.
 */
export const STATE_PILLAR_SLUGS: Record<string, { slug: string; title: string }> = {
  az: { slug: 'arizona-youth-soccer-rankings-guide', title: 'Arizona Youth Soccer Rankings Guide' },
  ca: { slug: 'california-youth-soccer-rankings-guide', title: 'California Youth Soccer Rankings Guide' },
  co: { slug: 'colorado-youth-soccer-rankings-guide', title: 'Colorado Youth Soccer Rankings Guide' },
  ct: { slug: 'connecticut-youth-soccer-rankings-guide', title: 'Connecticut Youth Soccer Rankings Guide' },
  fl: { slug: 'florida-youth-soccer-rankings-guide', title: 'Florida Youth Soccer Rankings Guide' },
  ga: { slug: 'georgia-youth-soccer-rankings-guide', title: 'Georgia Youth Soccer Rankings Guide' },
  ia: { slug: 'iowa-youth-soccer-rankings-guide', title: 'Iowa Youth Soccer Rankings Guide' },
  id: { slug: 'idaho-youth-soccer-rankings-guide', title: 'Idaho Youth Soccer Rankings Guide' },
  il: { slug: 'illinois-youth-soccer-rankings-guide', title: 'Illinois Youth Soccer Rankings Guide' },
  in: { slug: 'indiana-youth-soccer-rankings-guide', title: 'Indiana Youth Soccer Rankings Guide' },
  ks: { slug: 'kansas-youth-soccer-rankings-guide', title: 'Kansas Youth Soccer Rankings Guide' },
  ky: { slug: 'kentucky-youth-soccer-rankings-guide', title: 'Kentucky Youth Soccer Rankings Guide' },
  ma: { slug: 'massachusetts-youth-soccer-rankings-guide', title: 'Massachusetts Youth Soccer Rankings Guide' },
  md: { slug: 'maryland-youth-soccer-rankings-guide', title: 'Maryland Youth Soccer Rankings Guide' },
  mi: { slug: 'michigan-youth-soccer-rankings-guide', title: 'Michigan Youth Soccer Rankings Guide' },
  mn: { slug: 'minnesota-youth-soccer-rankings-guide', title: 'Minnesota Youth Soccer Rankings Guide' },
  mo: { slug: 'missouri-youth-soccer-rankings-guide', title: 'Missouri Youth Soccer Rankings Guide' },
  nv: { slug: 'nevada-youth-soccer-rankings-guide', title: 'Nevada Youth Soccer Rankings Guide' },
  nj: { slug: 'new-jersey-youth-soccer-rankings-guide', title: 'New Jersey Youth Soccer Rankings Guide' },
  ny: { slug: 'new-york-youth-soccer-rankings-guide', title: 'New York Youth Soccer Rankings Guide' },
  nc: { slug: 'north-carolina-youth-soccer-rankings-guide', title: 'North Carolina Youth Soccer Rankings Guide' },
  oh: { slug: 'ohio-youth-soccer-rankings-guide', title: 'Ohio Youth Soccer Rankings Guide' },
  ok: { slug: 'oklahoma-youth-soccer-rankings-guide', title: 'Oklahoma Youth Soccer Rankings Guide' },
  or: { slug: 'oregon-youth-soccer-rankings-guide', title: 'Oregon Youth Soccer Rankings Guide' },
  pa: { slug: 'pennsylvania-youth-soccer-rankings-guide', title: 'Pennsylvania Youth Soccer Rankings Guide' },
  sc: { slug: 'south-carolina-youth-soccer-rankings-guide', title: 'South Carolina Youth Soccer Rankings Guide' },
  tn: { slug: 'tennessee-youth-soccer-rankings-guide', title: 'Tennessee Youth Soccer Rankings Guide' },
  tx: { slug: 'texas-youth-soccer-rankings-guide', title: 'Texas Youth Soccer Rankings Guide' },
  ut: { slug: 'utah-youth-soccer-rankings-guide', title: 'Utah Youth Soccer Rankings Guide' },
  va: { slug: 'virginia-youth-soccer-rankings-guide', title: 'Virginia Youth Soccer Rankings Guide' },
  wa: { slug: 'washington-youth-soccer-rankings-guide', title: 'Washington Youth Soccer Rankings Guide' },
  wi: { slug: 'wisconsin-youth-soccer-rankings-guide', title: 'Wisconsin Youth Soccer Rankings Guide' },
};

export function getRelatedGuide(stateCode: string): { slug: string; title: string } | null {
  return STATE_PILLAR_SLUGS[stateCode.toLowerCase()] ?? null;
}

/**
 * Build FAQ items for this cohort's ranking page.
 */
export function buildCohortFAQ(data: CohortModuleData): Array<{ question: string; answer: string }> {
  const { totalTeams, locationText, ageGroupDisplay, genderLabel, isNational } = data;
  const scope = isNational ? 'nationally' : `in ${locationText}`;

  return [
    {
      question: `How many ${ageGroupDisplay} ${genderLabel} soccer teams are there ${scope}?`,
      answer: `PitchRank tracks ${totalTeams.toLocaleString()} active ${ageGroupDisplay} ${genderLabel} teams ${scope} across all competitive leagues.`,
    },
    {
      question: `How often do ${isNational ? 'national' : locationText} ${ageGroupDisplay} ${genderLabel} rankings update?`,
      answer: `Weekly every Monday as new game results come in. A team needs ${MIN_RANKED_GAMES} games in the last 12 months to get a rank.`,
    },
    {
      question: `Which leagues are tracked for ${isNational ? 'national' : locationText} ${ageGroupDisplay} ${genderLabel} rankings?`,
      answer:
        'EDP, ECNL, MLS Next, NPL, US Youth Soccer state leagues, showcases, and friendlies \u2014 every competitive game we can find.',
    },
  ];
}
