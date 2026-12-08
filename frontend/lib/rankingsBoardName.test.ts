import { afterEach, describe, expect, it, vi } from 'vitest';
import { makeRankingRow } from '@/test/fixtures';

const { namings } = vi.hoisted(() => ({ namings: { count: 0 } }));

vi.mock('@/lib/rankingsDisplayName', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/rankingsDisplayName')>();
  return {
    ...real,
    rankingsName: (...args: Parameters<typeof real.rankingsName>) => {
      namings.count++;
      return real.rankingsName(...args);
    },
  };
});

import type { RankingRow } from '@/types/RankingRow';
import {
  boardRowMatches,
  boardTeamContext,
  boardTeamName,
  clubBesideName,
  nameBoardRowsWhenIdle,
  searchTokens,
  spokenBoardRow,
} from './rankingsBoardName';

afterEach(() => {
  namings.count = 0;
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const ordinary = () => makeRankingRow({ team_name: 'SOCA 2014 Pre-ECNL Blue', club_name: 'SOCA', state: 'va' });
const needsClub = () =>
  makeRankingRow({
    team_name: 'U12 MLSN',
    club_name: 'Desert Valley Youth Soccer',
    league: 'MLS_NEXT_AD',
    state: 'AZ',
    power_score_final: 0.6,
  });
const shortenedClub = () =>
  makeRankingRow({ team_name: 'Phoenix Rising 2014 Black', club_name: 'Phoenix Rising Soccer Club', state: 'AZ' });
const placeholder = () => makeRankingRow({ team_name: 'unknown_42', club_name: 'Mesa FC', state: 'AZ' });
const noState = () => makeRankingRow({ team_name: 'Kalamata FC - Kalamata FC', club_name: 'Kalamata FC', state: 'J ' });

describe('boardTeamName', () => {
  it("reads the season from the ranking run: a cohort's class year leaves the line only in its own season", () => {
    const team = { team_name: 'Mesa Storm 2033 Blue', club_name: 'Mesa Storm', age: 12 };

    expect(boardTeamName(makeRankingRow({ ...team, last_calculated: '2026-08-24T12:00:00Z' })).label).toBe(
      'Mesa Storm Blue'
    );
    expect(boardTeamName(makeRankingRow({ ...team, last_calculated: '2026-07-27T12:00:00Z' })).label).toBe(
      'Mesa Storm 2033 Blue'
    );
  });

  it("falls back to the clock's season when the row carries no ranking time", () => {
    const team = { team_name: 'Mesa Storm 2033 Blue', club_name: 'Mesa Storm', age: 12, last_calculated: null };
    vi.useFakeTimers({ toFake: ['Date'] });

    vi.setSystemTime(new Date(2026, 10, 15));
    expect(boardTeamName(makeRankingRow(team as Partial<RankingRow>)).label).toBe('Mesa Storm Blue');
    vi.setSystemTime(new Date(2026, 2, 15));
    expect(boardTeamName(makeRankingRow(team as Partial<RankingRow>)).label).toBe('Mesa Storm 2033 Blue');
  });

  it('names a fetched row once, however often the board asks', () => {
    const row = makeRankingRow({ team_name: 'Mesa Storm 2014 Blue', club_name: 'Mesa Storm' });

    const first = boardTeamName(row);
    const again = boardTeamName(row);

    expect(again).toBe(first);
    expect(namings.count).toBe(1);
  });
});

describe('clubBesideName and boardTeamContext', () => {
  it('shows nothing under an ordinary name on a state board, and the state alone on the national board', () => {
    expect(boardTeamContext(ordinary(), 'state')).toBeNull();
    expect(boardTeamContext(ordinary(), 'national')).toEqual({ club: null, state: 'VA' });
  });

  it('shows the club and state once under a name that leaves the club out, on both boards', () => {
    const shown = { club: 'Desert Valley Youth Soccer', state: 'AZ' };

    expect(boardTeamContext(needsClub(), 'state')).toEqual(shown);
    expect(boardTeamContext(needsClub(), 'national')).toEqual(shown);
  });

  it('names no club beside a name that already shows it, shortened or whole', () => {
    expect(boardTeamName(shortenedClub()).label).toBe('Phoenix Rising SC Black');
    expect(clubBesideName(shortenedClub())).toBeNull();
    expect(boardTeamName(placeholder()).label).toBe('Mesa FC');
    expect(boardTeamContext(placeholder(), 'state')).toBeNull();
    expect(boardTeamContext(placeholder(), 'national')).toEqual({ club: null, state: 'AZ' });
    const shortened = makeRankingRow({
      team_name: 'unknown_4482913',
      club_name: 'Aardvark Athletic Club',
      state: 'AZ',
    });
    expect(boardTeamName(shortened).label).toBe('Aardvark AC');
    expect(clubBesideName(shortened)).toBeNull();
  });

  it('leaves out a stored state that is not a state code', () => {
    expect(boardTeamContext(noState(), 'national')).toBeNull();
  });
});

describe('spokenBoardRow', () => {
  it('reads the shown name, then the club only where the row shows it beside the name', () => {
    expect(spokenBoardRow(ordinary(), 4, null)).toBe('Rank 4, SOCA Pre-ECNL Blue, VA, PowerScore 50.00');
    expect(spokenBoardRow(ordinary(), 4, 0)).toBe('Rank 4, SOCA Pre-ECNL Blue, VA, PowerScore 50.00');
    expect(spokenBoardRow(needsClub(), 1, 2)).toBe(
      "Rank 1, up 2 since last week's rankings, U12 MLSN, Desert Valley Youth Soccer, AZ, PowerScore 60.00"
    );
    expect(spokenBoardRow(shortenedClub(), 3, -1)).toBe(
      "Rank 3, down 1 since last week's rankings, Phoenix Rising SC Black, AZ, PowerScore 50.00"
    );
  });

  it('reads the shown name as shown, and a state only when it is a state code', () => {
    const shownLikePlaceholder = makeRankingRow({
      team_name: 'unknown_123 (AZ)',
      club_name: 'Independent Teams',
      state: 'AZ',
    });

    expect(boardTeamName(shownLikePlaceholder).label).toBe('unknown_123');
    expect(spokenBoardRow(shownLikePlaceholder, 2, null)).toBe('Rank 2, unknown_123, AZ, PowerScore 50.00');
    expect(spokenBoardRow(noState(), null, null)).toBe('Not ranked yet, Kalamata FC, PowerScore 50.00');
  });
});

describe('boardRowMatches', () => {
  const find = (query: string, overrides: Partial<RankingRow>) =>
    boardRowMatches(makeRankingRow({ age: 12, ...overrides }), searchTokens(query));

  it('finds a team by its registration, club, league or distinction without naming it', () => {
    const row = makeRankingRow({
      team_name: 'Mesa Storm 2014 Blue',
      club_name: 'Mesa Storm Soccer Club',
      league: 'ECNL_RL',
      distinction: 'iii|navy',
    });

    expect(boardRowMatches(row, searchTokens('mesa storm 2014'))).toBe(true);
    expect(boardRowMatches(row, searchTokens('storm soccer club'))).toBe(true);
    expect(boardRowMatches(row, searchTokens('ECNL RL'))).toBe(true);
    expect(boardRowMatches(row, searchTokens('navy 3'))).toBe(true);
    expect(namings.count).toBe(0);
  });

  it('rules a team out without naming it when a word could not come from its shown name', () => {
    const rows = Array.from({ length: 20 }, (_, i) =>
      makeRankingRow({ team_id_master: `t${i}`, team_name: `Tucson Rush 2014 Blue ${i}`, club_name: 'Tucson Rush' })
    );

    expect(rows.filter((row) => boardRowMatches(row, searchTokens('olney rangers')))).toEqual([]);
    expect(rows.filter((row) => boardRowMatches(row, searchTokens('olney sa')))).toEqual([]);
    expect(namings.count).toBe(0);
  });

  it('finds the short forms, age markers and punctuation that only the shown name carries', () => {
    expect(
      find('Penn Fusion SA', {
        team_name: 'Penn Fusion Soccer Academy Pre-ECNL',
        club_name: 'Penn Fusion Soccer Academy',
      })
    ).toBe(true);
    expect(find('Beach FC White', { team_name: 'Beach Futbol Club White', club_name: 'Beach Futbol Club' })).toBe(true);
    expect(find('Orlando City YS', { team_name: 'U12 Pre-ECNL', club_name: 'Orlando City Youth Soccer' })).toBe(true);
    expect(find('San Diego Surf SC', { team_name: 'Del Mar - Hoyos', club_name: 'San Diego Surf Soccer Club' })).toBe(
      true
    );
    expect(find('U12 808FC', { team_name: '12UG - 808FC Gold', club_name: '808 Futbol Club', gender: 'F' })).toBe(true);
    expect(find('JOM SC, NFP', { team_name: 'JOM SC 14/15 SELECT', club_name: 'JOM Soccer Club, NFP' })).toBe(true);
    expect(find('gold 12gi', { team_name: 'Gold/U12 Gİstanbul', club_name: null, gender: 'F' })).toBe(true);
    expect(find('u12g', { team_name: 'Gold/U12 Gİstanbul', club_name: null, gender: 'F' })).toBe(true);
    expect(find('stanbul', { team_name: 'Gold/U12 Gİstanbul', club_name: null, gender: 'F' })).toBe(true);
    expect(find('gold 12 blue', { team_name: 'Gold/U12 Gİstanbul', club_name: null, gender: 'F' })).toBe(false);
    expect(boardTeamName(makeRankingRow({ team_name: '10M', club_name: null, age: 17 })).label).toBe('10B');
    expect(find('b', { team_name: '10M', club_name: null, age: 17 })).toBe(true);
    // dotted capital I lower-cases to i and a combining dot, so a letter the name glues before it reads beside an i
    expect(boardTeamName(makeRankingRow({ team_name: '10Mİzmir', club_name: null })).label).toBe('10Bİzmir');
    expect(find('bi', { team_name: '10Mİzmir', club_name: null })).toBe(true);
    expect(
      boardTeamName(makeRankingRow({ team_name: 'Mesa Storm AZ Arizonaİ Blue', club_name: 'Mesa Storm' })).label
    ).toBe('Mesa Storm AZİ Blue');
    expect(find('azi', { team_name: 'Mesa Storm AZ Arizonaİ Blue', club_name: 'Mesa Storm' })).toBe(true);
  });

  it('finds a placeholder registration by the name composed from its club, short forms included', () => {
    expect(find('Aardvark AC', { team_name: 'unknown_4482913', club_name: 'Aardvark Athletic Club' })).toBe(true);
    expect(find('Aardvark AC', { team_name: 'Aardvark 2014', club_name: 'Aardvark Athletic Club' })).toBe(false);
  });

  it('still needs every word', () => {
    expect(
      find('Penn Fusion SA Olney', { team_name: 'Penn Fusion Soccer Academy', club_name: 'Penn Fusion Soccer Academy' })
    ).toBe(false);
  });
});

describe('nameBoardRowsWhenIdle', () => {
  const board = () =>
    Array.from({ length: 30 }, (_, i) =>
      makeRankingRow({ team_id_master: `team-${i}`, team_name: `Mesa Storm 2014 Blue ${i}`, club_name: 'Mesa Storm' })
    );

  it('names the rest of a board in idle slices, as long as each slice leaves time', () => {
    const slices: IdleRequestCallback[] = [];
    vi.stubGlobal('requestIdleCallback', (run: IdleRequestCallback) => slices.push(run));
    vi.stubGlobal('cancelIdleCallback', vi.fn());
    const rows = board();
    let budget = 0;
    const deadline = { didTimeout: false, timeRemaining: () => (budget-- > 0 ? 5 : 0) };

    nameBoardRowsWhenIdle(rows);
    expect(namings.count).toBe(0);

    budget = 10;
    slices.shift()!(deadline);
    expect(namings.count).toBe(10);

    budget = 100;
    slices.shift()!(deadline);
    expect(namings.count).toBe(30);
    expect(slices).toHaveLength(0);
  });

  it('stops naming when the board goes away, after the first slice as before it', () => {
    const slices: IdleRequestCallback[] = [];
    const cancel = vi.fn();
    let handles = 0;
    vi.stubGlobal('requestIdleCallback', (run: IdleRequestCallback) => {
      slices.push(run);
      return ++handles;
    });
    vi.stubGlobal('cancelIdleCallback', cancel);
    let budget = 10;
    const deadline = { didTimeout: false, timeRemaining: () => (budget-- > 0 ? 5 : 0) };

    const stopEarly = nameBoardRowsWhenIdle(board());
    stopEarly();
    expect(cancel).toHaveBeenLastCalledWith(1);

    const stop = nameBoardRowsWhenIdle(board());
    slices.pop()!(deadline);
    stop();
    expect(cancel).toHaveBeenLastCalledWith(3);
  });

  it('takes short turns between tasks where the browser has no idle callback', () => {
    vi.useFakeTimers();
    vi.stubGlobal('requestIdleCallback', undefined);
    const rows = board();

    nameBoardRowsWhenIdle(rows);
    expect(namings.count).toBe(0);
    vi.runAllTimers();

    expect(namings.count).toBe(30);
    expect(rows.every((row) => boardTeamName(row).label.startsWith('Mesa Storm Blue'))).toBe(true);
    expect(namings.count).toBe(30);
  });

  it('stops taking turns when the board goes away', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    vi.stubGlobal('requestIdleCallback', undefined);
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => (now += 3));

    const stop = nameBoardRowsWhenIdle(board());
    vi.advanceTimersToNextTimer();
    expect(namings.count).toBe(2);
    stop();
    vi.runAllTimers();

    expect(namings.count).toBe(2);
  });
});
