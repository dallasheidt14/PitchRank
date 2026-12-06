import { describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({
  notFound: vi.fn(() => {
    throw new Error('NEXT_NOT_FOUND');
  }),
}));
vi.mock('@/lib/api', () => ({
  api: {
    getRankings: vi.fn(),
    getRankingsCount: vi.fn().mockResolvedValue(3),
  },
}));
vi.mock('@/lib/stats', () => ({ getPublicStats: vi.fn().mockResolvedValue({ totalTeams: 1000, totalGames: 5000 }) }));
vi.mock('@/components/Breadcrumbs', () => ({ Breadcrumbs: () => null }));

import StateOverviewPage, { generateMetadata } from '../page';
import { api } from '@/lib/api';
import { flatten } from '@/test/flatten';

describe('StateOverviewPage', () => {
  it.each(['az', 'wy'])('labels national coverage in the %s search description', async (region) => {
    const metadata = await generateMetadata({ params: Promise.resolve({ region }) });
    expect(metadata.description).toContain('teams nationwide');
  });

  it('names each previewed team as the boards do', async () => {
    vi.mocked(api.getRankings).mockResolvedValue([
      {
        team_id_master: 'southeast',
        team_name: 'Southeast U12 Boys Black',
        club_name: 'Next Level Soccer',
        state: 'AZ',
        age: 12,
        gender: 'M',
        last_calculated: '2026-11-30T12:00:00Z',
        power_score_final: 0.6,
      },
    ] as Awaited<ReturnType<typeof api.getRankings>>);

    const names = flatten(await StateOverviewPage({ params: Promise.resolve({ region: 'az' }) }))
      .filter(
        (el) => el.type === 'span' && (el.props as { className?: string }).className === 'line-clamp-2 break-words'
      )
      .map((el) => (el.props as { children?: unknown }).children);

    expect(names).toHaveLength(6);
    expect(new Set(names)).toEqual(new Set(['Next Level Soccer Southeast Black']));
  });
});

describe('StateOverviewPage team links', () => {
  it("does not prefetch the previewed teams' pages, which a signed-out visitor is only redirected from", async () => {
    vi.mocked(api.getRankings).mockResolvedValue([
      {
        team_id_master: 'team-1',
        team_name: 'Futboltech U12 Liverpool',
        club_name: 'Futboltech',
        state: 'NJ',
        age: 12,
        gender: 'M',
        last_calculated: '2026-11-30T12:00:00Z',
        power_score_final: 0.5,
        rank_in_cohort_final: 1,
      },
    ] as Awaited<ReturnType<typeof api.getRankings>>);

    const teamLinks = flatten(await StateOverviewPage({ params: Promise.resolve({ region: 'az' }) })).filter((el) =>
      String((el.props as { href?: unknown }).href).startsWith('/teams/')
    );

    expect(teamLinks).toHaveLength(6);
    expect(teamLinks.every((el) => (el.props as { prefetch?: unknown }).prefetch === false)).toBe(true);
  });
});
