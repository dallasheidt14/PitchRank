import { describe, expect, it, vi } from 'vitest';
import { notFound, permanentRedirect } from 'next/navigation';
import type { ReactElement } from 'react';

const { mockGetRankings } = vi.hoisted(() => ({ mockGetRankings: vi.fn() }));

vi.mock('next/navigation', () => ({
  notFound: vi.fn(() => {
    throw new Error('NEXT_NOT_FOUND');
  }),
  permanentRedirect: vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  }),
}));
vi.mock('@/lib/api', () => ({
  api: {
    getRankings: mockGetRankings,
    getActiveRankingsCount: vi.fn().mockResolvedValue(2),
  },
}));
vi.mock('@/lib/cohort-seo', () => ({
  computeCohortModules: () => ({ stub: true }),
  getRelatedGuide: () => ({ slug: 'arizona-guide', title: 'Arizona Guide' }),
}));
vi.mock('@/components/RankingsPageContent', () => ({ RankingsPageContent: () => null }));
vi.mock('@/components/CohortSEOContent', () => ({ CohortSEOContent: () => null, CohortFAQ: () => null }));

import RankingsPage from '../page';
import { RankingsPageContent } from '@/components/RankingsPageContent';
import { CohortSEOContent, CohortFAQ } from '@/components/CohortSEOContent';
import { flatten } from '@/test/flatten';

// A state board's rows arrive in PowerScore order with unranked teams mixed in. Published ranks can skip a
// number (a team excluded after ranking), so position in the list is not the rank.
const STATE_BOARD = [
  { team_id_master: 't1', team_name: 'Alpha', power_score_final: 0.6, rank_in_state_final: 1 },
  { team_id_master: 't2', team_name: 'Unranked United', power_score_final: 0.55, rank_in_state_final: null },
  { team_id_master: 't3', team_name: 'Charlie', power_score_final: 0.52, rank_in_state_final: 4 },
  { team_id_master: 't4', team_name: 'Bravo', power_score_final: 0.5, rank_in_state_final: 2 },
  // A placeholder name is shown as its club, as the table shows it.
  {
    team_id_master: 't5',
    team_name: 'unknown_4482913',
    club_name: 'Aardvark SC',
    power_score_final: 0.45,
    rank_in_state_final: 5,
  },
];

// The national function returns no state rank at all.
const NATIONAL_BOARD = [
  { team_id_master: 'n1', team_name: 'Delta', power_score_final: 0.7, rank_in_cohort_final: 3 },
  { team_id_master: 'n2', team_name: 'Echo', power_score_final: 0.8, rank_in_cohort_final: 1 },
  { team_id_master: 'n3', team_name: 'Unranked Rovers', power_score_final: 0.75, rank_in_cohort_final: null },
];

async function renderBoard(region: string, rows: unknown[]) {
  mockGetRankings.mockResolvedValue(rows);
  return flatten(await RankingsPage({ params: Promise.resolve({ region, ageGroup: 'u13', gender: 'male' }) }));
}

function topList(tree: ReactElement[]): string[] {
  return tree
    .filter((el) => el.type === 'li')
    .map((el) => [(el.props as { children: unknown }).children].flat().slice(0, 3).join(''));
}

/** Each hidden-list entry as read: rank, name, the club in brackets where the list adds it, and the PowerScore. */
function topListText(tree: ReactElement[]): string[] {
  return tree
    .filter((el) => el.type === 'li')
    .map((el) =>
      [(el.props as { children: unknown }).children]
        .flat()
        .filter((part) => part !== null && part !== false)
        .join('')
    );
}

describe('RankingsPage layout', () => {
  function intro(tree: ReactElement[]) {
    return (tree.find((el) => el.type === 'p')?.props as { children?: string })?.children;
  }

  it('states the published state leader, its club, calculation date and displayed score', async () => {
    const rows = [
      { ...STATE_BOARD[2], power_score_final: 0.9 },
      { ...STATE_BOARD[0], team_name: 'U13 MLSN', club_name: 'Mesa SC', last_calculated: '2026-12-02T00:30:00Z' },
    ];
    expect(intro(await renderBoard('az', rows))).toBe(
      'As of December 2, 2026 (UTC), PitchRank ranks U13 MLSN (Mesa SC) No. 1 in Arizona for U13 boys soccer, with a PowerScore of 60.00 out of 100.'
    );
  });

  it('uses the national rank and treats zero as a valid score', async () => {
    const leader = { ...NATIONAL_BOARD[1], power_score_final: 0, last_calculated: '2026-12-02T00:30:00Z' };
    expect(intro(await renderBoard('national', [NATIONAL_BOARD[0], leader]))).toContain(
      'Echo No. 1 nationally for U13 boys soccer, with a PowerScore of 0.00 out of 100.'
    );
  });

  it.each(
    [
      [],
      [{ ...STATE_BOARD[2], last_calculated: '2026-12-02' }],
      [STATE_BOARD[0]],
      [{ ...STATE_BOARD[0], last_calculated: 'invalid' }],
      [{ ...STATE_BOARD[0], last_calculated: '2026-12-02', power_score_final: null }],
    ].map((rows) => ({ rows }))
  )('uses a neutral introduction when leader evidence is incomplete', async ({ rows }) => {
    expect(intro(await renderBoard('az', rows))).toMatch(/^Browse Arizona U13 boys soccer rankings/);
  });

  it('puts the table straight after the intro, then At a Glance, the guide and the FAQ, in that order', async () => {
    const tree = await renderBoard('az', STATE_BOARD);
    const at = (match: (el: ReactElement) => boolean) => tree.findIndex(match);

    const order = [
      at((el) => el.type === 'h1'),
      at((el) => (el.props as { className?: string }).className === 'sr-only'),
      at((el) => el.type === RankingsPageContent),
      at((el) => el.type === CohortSEOContent),
      at((el) => el.type === 'a' && (el.props as { href?: string }).href === '/blog/arizona-guide'),
      at((el) => el.type === CohortFAQ),
    ];
    expect(order.every((index) => index >= 0)).toBe(true);
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(tree.some((el) => /\border-/.test((el.props as { className?: string }).className ?? ''))).toBe(false);
  });

  it('lists only ranked teams in the hidden top list, in order of their published state rank', async () => {
    expect(topList(await renderBoard('az', STATE_BOARD))).toEqual([
      '1. Alpha',
      '2. Bravo',
      '4. Charlie',
      '5. Aardvark SC',
    ]);
  });

  it('names each team as the table does, adding its club only where the name leaves it out', async () => {
    // A U12 boys board ranked in the 2026-27 season: 2014 is the cohort's own birth year.
    const team = { age: 12, gender: 'M', state: 'AZ', last_calculated: '2026-11-30T12:00:00Z' };
    const board = [
      {
        ...team,
        team_id_master: 'a',
        team_name: 'Mesa Storm 2014 Blue',
        club_name: 'Mesa Storm',
        power_score_final: 0.6,
        rank_in_state_final: 1,
      },
      {
        ...team,
        team_id_master: 'b',
        team_name: 'U12 MLSN',
        club_name: 'Desert Valley Youth Soccer',
        league: 'MLS_NEXT_AD',
        power_score_final: 0.5,
        rank_in_state_final: 2,
      },
      {
        ...team,
        team_id_master: 'c',
        team_name: 'Phoenix Rising 2014 Black',
        club_name: 'Phoenix Rising Soccer Club',
        power_score_final: 0.4,
        rank_in_state_final: 3,
      },
    ];

    expect(topListText(await renderBoard('az', board))).toEqual([
      '1. Mesa Storm Blue — 60.00',
      '2. U12 MLSN (Desert Valley Youth Soccer) — 50.00',
      '3. Phoenix Rising SC Black — 40.00',
    ]);
  });

  it('numbers a national board by national rank', async () => {
    expect(topList(await renderBoard('national', NATIONAL_BOARD))).toEqual(['1. Echo', '3. Delta']);
  });

  // The visible <Breadcrumbs /> emits the BreadcrumbList; a second one from the page would duplicate it.
  it('emits only its own RankingTable data, no BreadcrumbList', async () => {
    const tree = await renderBoard('az', STATE_BOARD);
    // Structured data is a literal script or the output of a *Schema component, which flatten does not call.
    const ldTypes = tree
      .flatMap((el) =>
        typeof el.type === 'function' && el.type.name.endsWith('Schema')
          ? flatten((el.type as (props: unknown) => unknown)(el.props))
          : [el]
      )
      .filter((el) => el.type === 'script')
      .map(
        (el) =>
          JSON.parse((el.props as { dangerouslySetInnerHTML: { __html: string } }).dangerouslySetInnerHTML.__html)[
            '@type'
          ]
      );

    expect(ldTypes).toEqual(['RankingTable']);
  });
});

describe('RankingsPage URL validation', () => {
  const render = (region: string, ageGroup: string, gender: string) =>
    RankingsPage({ params: Promise.resolve({ region, ageGroup, gender }) });

  it.each([
    ['xx', 'u13', 'male'],
    ['az', 'u13', 'boys'],
    ['az', 'u9', 'male'],
    ['az', 'u20', 'female'],
    ['az', 'u180', 'female'],
  ])('returns not found for /rankings/%s/%s/%s', async (region, ageGroup, gender) => {
    mockGetRankings.mockResolvedValue(STATE_BOARD);
    await expect(render(region, ageGroup, gender)).rejects.toThrow('NEXT_NOT_FOUND');
    expect(notFound).toHaveBeenCalled();
  });

  it.each([
    ['AZ', 'U13', 'Male'],
    ['AZ', 'u13', 'male'],
    ['az', 'u13', 'Male'],
  ])('sends upper-case /rankings/%s/%s/%s to the lower-case board', async (region, ageGroup, gender) => {
    mockGetRankings.mockResolvedValue(STATE_BOARD);
    await expect(render(region, ageGroup, gender)).rejects.toThrow('NEXT_REDIRECT /rankings/az/u13/male');
    expect(permanentRedirect).toHaveBeenCalledWith('/rankings/az/u13/male');
  });

  it('sends a U18 URL to the U19 board in one hop', async () => {
    mockGetRankings.mockResolvedValue(STATE_BOARD);
    await expect(render('az', 'u18', 'female')).rejects.toThrow('NEXT_REDIRECT /rankings/az/u19/female');
    await expect(render('National', 'U18', 'male')).rejects.toThrow('NEXT_REDIRECT /rankings/national/u19/male');
  });

  it('renders every board the sitemap lists', async () => {
    mockGetRankings.mockResolvedValue(STATE_BOARD);
    await expect(render('national', 'u19', 'female')).resolves.toBeDefined();
    await expect(render('wy', 'u10', 'male')).resolves.toBeDefined();
  });
});

describe('RankingsPage failed fetch', () => {
  it('throws after the build so a failed refresh keeps the last good page', async () => {
    mockGetRankings.mockRejectedValue(new Error('statement timeout'));
    await expect(
      RankingsPage({ params: Promise.resolve({ region: 'national', ageGroup: 'u13', gender: 'male' }) })
    ).rejects.toThrow('statement timeout');
  });

  it('still renders an empty board during the build, which has no earlier page to keep', async () => {
    vi.stubEnv('NEXT_PHASE', 'phase-production-build');
    mockGetRankings.mockRejectedValue(new Error('statement timeout'));
    await expect(
      RankingsPage({ params: Promise.resolve({ region: 'national', ageGroup: 'u13', gender: 'male' }) })
    ).resolves.toBeDefined();
    vi.unstubAllEnvs();
  });
});
