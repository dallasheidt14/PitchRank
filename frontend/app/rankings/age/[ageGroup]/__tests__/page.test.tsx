import { describe, expect, it, vi } from 'vitest';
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

import AgeGroupPage from '../page';
import { api } from '@/lib/api';
import { flatten } from '@/test/flatten';

const render = (ageGroup: string) => AgeGroupPage({ params: Promise.resolve({ ageGroup }) });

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

  it.each([
    [6170, 3021, '6,170 Boys teams • 3,021 Girls teams'],
    [6170, 0, '6,170 Boys teams'],
    [0, 3021, '3,021 Girls teams'],
    [0, 0, null],
  ])('shows %i boys and %i girls as %j, leaving out a count that came back zero', async (boys, girls, line) => {
    const countFor = async (_region?: string | null, _age?: string, gender?: string | null) =>
      gender === 'M' ? boys : gender === 'F' ? girls : NaN;
    vi.mocked(api.getRankingsCount).mockImplementationOnce(countFor).mockImplementationOnce(countFor);

    const countLines = flatten(await render('u12'))
      .filter(
        (el) =>
          el.type === 'p' && (el.props as { className?: unknown }).className === 'text-sm text-muted-foreground mt-2'
      )
      .map((el) =>
        [(el.props as { children?: unknown }).children]
          .flat()
          .filter((c) => typeof c === 'string' || typeof c === 'number')
          .join('')
      );

    expect(countLines).toEqual(line === null ? [] : [line]);
  });

  it('links U17 straight on to U19 and never to the U18 page', async () => {
    const links = ageLinks(flatten(await render('u17')));

    expect(links).toContain('/rankings/age/u19');
    expect(links).not.toContain('/rankings/age/u18');
  });
});
