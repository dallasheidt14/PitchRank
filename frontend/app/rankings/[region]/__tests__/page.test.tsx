import { afterEach, describe, expect, it, vi } from 'vitest';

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
vi.mock('@/lib/stats', () => ({ getPublicStats: vi.fn().mockResolvedValue({ totalTeams: 1000 }) }));
vi.mock('@/components/Breadcrumbs', () => ({ Breadcrumbs: () => null }));

import StateOverviewPage, { generateStaticParams, revalidate } from '../page';
import { api } from '@/lib/api';
import { flatten } from '@/test/flatten';

/** The text of the element whose own strings include `marker`, its pieces joined as rendered. */
function lineWith(tree: ReturnType<typeof flatten>, marker: string): string | undefined {
  return tree
    .map((el) => [(el.props as { children?: unknown }).children].flat())
    .map((children) => children.filter((c) => typeof c === 'string').join(''))
    .find((text) => text.includes(marker));
}

describe('StateOverviewPage', () => {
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

describe('StateOverviewPage counts', () => {
  afterEach(() => {
    vi.mocked(api.getRankingsCount).mockResolvedValue(3);
  });

  it('prints the boys count as boys and the girls count as girls', async () => {
    vi.mocked(api.getRankings).mockResolvedValue([]);
    vi.mocked(api.getRankingsCount).mockImplementation(async (_region, _age, gender) =>
      gender === 'M' ? 10659 : 8123
    );

    const tree = flatten(await StateOverviewPage({ params: Promise.resolve({ region: 'national' }) }));

    expect(lineWith(tree, 'Boys teams')).toBe('10,659 Boys teams • 8,123 Girls teams (U12 division)');
  });
});

describe('StateOverviewPage failed fetch', () => {
  const render = () => StateOverviewPage({ params: Promise.resolve({ region: 'national' }) });

  afterEach(() => {
    vi.mocked(api.getRankingsCount).mockResolvedValue(3);
  });

  it.each([
    ['u12', 'M'],
    ['u12', 'F'],
    ['u13', 'M'],
    ['u13', 'F'],
    ['u14', 'M'],
    ['u14', 'F'],
  ])(
    'throws when the %s %s top-teams fetch fails, so a failed refresh keeps the last good page',
    async (failingAge, failingGender) => {
      vi.mocked(api.getRankings).mockImplementation(async (_region, age, gender) => {
        if (age === failingAge && gender === failingGender) throw new Error('statement timeout');
        return [];
      });
      await expect(render()).rejects.toThrow('statement timeout');
    }
  );

  it.each(['M', 'F'])(
    'throws when the %s team-count fetch fails, so a failed refresh keeps the last good page',
    async (failing) => {
      vi.mocked(api.getRankings).mockResolvedValue([]);
      vi.mocked(api.getRankingsCount).mockImplementation(async (_region, _age, gender) => {
        if (gender === failing) throw new Error('statement timeout');
        return 100;
      });
      await expect(render()).rejects.toThrow('statement timeout');
    }
  );

  it('caches each page for an hour, which is what keeps the last good page through a failed refresh', () => {
    expect(revalidate).toBe(3600);
  });

  it('prerenders no state page, so a database timeout during the build cannot fail the deploy', async () => {
    expect(await generateStaticParams()).toEqual([]);
  });
});
