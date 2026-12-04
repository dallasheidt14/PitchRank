import { afterEach, describe, expect, it, vi } from 'vitest';
import { permanentRedirect } from 'next/navigation';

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
    getRankings: vi.fn().mockResolvedValue([]),
    getRankingsCount: vi.fn().mockResolvedValue(0),
  },
}));
vi.mock('@/components/Breadcrumbs', () => ({ Breadcrumbs: () => null }));

import AgeGroupPage, { generateStaticParams, revalidate } from '../page';
import { api } from '@/lib/api';
import { flatten } from '@/test/flatten';

const render = (ageGroup: string) => AgeGroupPage({ params: Promise.resolve({ ageGroup }) });

/** The text of the element whose own strings include `marker`, its pieces joined as rendered. */
function lineWith(tree: ReturnType<typeof flatten>, marker: string): string | undefined {
  return tree
    .map((el) => [(el.props as { children?: unknown }).children].flat())
    .map((children) => children.filter((c) => typeof c === 'string').join(''))
    .find((text) => text.includes(marker));
}

function ageLinks(tree: ReturnType<typeof flatten>): string[] {
  return tree
    .map((el) => (el.props as { href?: unknown }).href)
    .filter((href): href is string => typeof href === 'string' && href.startsWith('/rankings/age/'));
}

describe('AgeGroupPage', () => {
  it.each(['u18', 'U18'])('sends /rankings/age/%s to the U19 page', async (ageGroup) => {
    await expect(render(ageGroup)).rejects.toThrow('NEXT_REDIRECT /rankings/age/u19');
    expect(permanentRedirect).toHaveBeenCalledWith('/rankings/age/u19');
  });

  it("shows top teams' PowerScores on the boards' 0-100 scale, boys and girls", async () => {
    const topTeam = [
      {
        team_id_master: 'team-1',
        team_name: 'Futboltech U12 Liverpool',
        club_name: 'Futboltech',
        state: 'NJ',
        power_score_final: 0.4892,
        rank_in_cohort_final: 1,
      },
    ] as Awaited<ReturnType<typeof api.getRankings>>;
    vi.mocked(api.getRankings).mockResolvedValueOnce(topTeam).mockResolvedValueOnce(topTeam);

    const cells = flatten(await render('u12'))
      .filter((el) => el.type === 'td')
      .map((el) => (el.props as { children?: unknown }).children);

    expect(cells.filter((cell) => cell === '48.92')).toHaveLength(2);
  });

  it('names each top team as the boards do, with its club beneath only where the name leaves it out', async () => {
    const team = { age: 12, gender: 'M', last_calculated: '2026-11-30T12:00:00Z', rank_in_cohort_final: 1 };
    const top = [
      {
        ...team,
        team_id_master: 'union',
        team_name: 'Philadelphia Union Juniors U12 2014',
        club_name: 'Philadelphia Union',
        state: 'PA',
        power_score_final: 0.6,
      },
      {
        ...team,
        team_id_master: 'mlsn',
        team_name: 'U12 MLSN',
        club_name: 'Desert Valley Youth Soccer',
        league: 'MLS_NEXT_AD',
        state: 'AZ',
        power_score_final: 0.5,
      },
    ] as Awaited<ReturnType<typeof api.getRankings>>;
    vi.mocked(api.getRankings).mockResolvedValueOnce(top).mockResolvedValueOnce([]);

    const tree = flatten(await render('u12'));
    const text = (className: string) =>
      tree
        .filter((el) => el.type === 'span' && (el.props as { className?: string }).className === className)
        .map((el) => (el.props as { children?: unknown }).children);

    expect(text('min-w-0 break-words')).toEqual(['Philadelphia Union Juniors', 'U12 MLSN']);
    expect(text('block text-xs text-muted-foreground truncate')).toEqual(['Desert Valley Youth Soccer']);
  });

  it('prints the boys count as boys and the girls count as girls', async () => {
    const byGender = async (_region?: string | null, _age?: string, gender?: string | null) =>
      gender === 'M' ? 10659 : 8123;
    vi.mocked(api.getRankingsCount).mockImplementationOnce(byGender).mockImplementationOnce(byGender);

    expect(lineWith(flatten(await render('u12')), 'Boys teams')).toBe('10,659 Boys teams • 8,123 Girls teams');
  });

  it("does not prefetch the top teams' pages, which a signed-out visitor is only redirected from", async () => {
    const top = [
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
    ] as Awaited<ReturnType<typeof api.getRankings>>;
    vi.mocked(api.getRankings).mockResolvedValueOnce(top).mockResolvedValueOnce(top);

    const teamLinks = flatten(await render('u12')).filter((el) =>
      String((el.props as { href?: unknown }).href).startsWith('/teams/')
    );

    expect(teamLinks).toHaveLength(2);
    expect(teamLinks.every((el) => (el.props as { prefetch?: unknown }).prefetch === false)).toBe(true);
  });

  it('links U17 straight on to U19 and never to the U18 page', async () => {
    const links = ageLinks(flatten(await render('u17')));

    expect(links).toContain('/rankings/age/u19');
    expect(links).not.toContain('/rankings/age/u18');
  });
});

describe('AgeGroupPage failed fetch', () => {
  afterEach(() => {
    vi.mocked(api.getRankings).mockResolvedValue([]);
    vi.mocked(api.getRankingsCount).mockResolvedValue(0);
  });

  it.each(['M', 'F'])(
    'throws when the %s top-teams fetch fails, so a failed refresh keeps the last good page',
    async (failing) => {
      vi.mocked(api.getRankings).mockImplementation(async (_region, _age, gender) => {
        if (gender === failing) throw new Error('statement timeout');
        return [];
      });
      await expect(render('u12')).rejects.toThrow('statement timeout');
    }
  );

  it.each(['M', 'F'])(
    'throws when the %s team-count fetch fails, so a failed refresh keeps the last good page',
    async (failing) => {
      vi.mocked(api.getRankingsCount).mockImplementation(async (_region, _age, gender) => {
        if (gender === failing) throw new Error('statement timeout');
        return 100;
      });
      await expect(render('u12')).rejects.toThrow('statement timeout');
    }
  );

  it('caches each page for an hour, which is what keeps the last good page through a failed refresh', () => {
    expect(revalidate).toBe(3600);
  });

  it('prerenders no age page, so a database timeout during the build cannot fail the deploy', async () => {
    expect(await generateStaticParams()).toEqual([]);
  });
});
