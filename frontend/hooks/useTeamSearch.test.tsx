import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import React, { act, useEffect } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { cohortOf, useTeamSearch, type SearchCohort } from './useTeamSearch';
import type { RankingRow } from '@/types/RankingRow';

type HookResult = ReturnType<typeof useTeamSearch>;

const team = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  team_id_master: id,
  team_name: name,
  club_name: 'Rebels SC',
  age_group: 'u13',
  gender: 'Female',
  state_code: 'CA',
  state: 'California',
  league: null,
  distinction: null,
  is_ranked: true,
  ...extra,
});

interface Deferred {
  url: string;
  signal: AbortSignal | undefined;
  resolve: (body: unknown) => void;
  fail: (status: number) => void;
}

let pending: Deferred[] = [];
let latest: HookResult | null = null;
let root: Root | null = null;
let container: HTMLDivElement | null = null;
// Real fetch rejects once its signal aborts; switch off to model a response that resolved first.
let honourAbort = true;

interface ProbeProps {
  query: string;
  limit: number;
  excludeId?: string | null;
  cohort?: SearchCohort | null;
}

function Probe({ query, limit, excludeId, cohort }: ProbeProps) {
  const result = useTeamSearch(query, { limit, excludeId, cohort });
  useEffect(() => {
    latest = result;
  });
  return null;
}

async function render(query: string, limit = 2, excludeId?: string | null, cohort?: SearchCohort | null) {
  await act(async () => {
    root!.render(React.createElement(Probe, { query, limit, excludeId, cohort }));
  });
}

async function advance(ms: number) {
  await act(async () => {
    vi.advanceTimersByTime(ms);
  });
}

async function settleDebounce() {
  await advance(250);
}

async function flush(step: () => void) {
  await act(async () => {
    step();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

async function respond(index: number, teams: unknown[], match = 'exact') {
  await flush(() => pending[index].resolve({ teams, match }));
}

async function fail(index: number, status: number) {
  await flush(() => pending[index].fail(status));
}

// Responses are cached for the page lifetime, so each test searches words no other test uses.
describe('useTeamSearch', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    pending = [];
    latest = null;
    honourAbort = true;
    // Each call parks until the test resolves it, so responses can arrive in any order.
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (url: string, init?: { signal?: AbortSignal }) =>
          new Promise((resolve, reject) => {
            if (honourAbort) {
              init?.signal?.addEventListener('abort', () =>
                reject(new DOMException('The operation was aborted.', 'AbortError'))
              );
            }
            pending.push({
              url,
              signal: init?.signal,
              resolve: (body) => resolve({ ok: true, status: 200, json: async () => body }),
              fail: (status) => resolve({ ok: false, status, json: async () => ({ error: 'nope' }) }),
            });
          })
      )
    );
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    container?.remove();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('fetches the route once typing pauses and maps rows to RankingRow', async () => {
    await render('rebels u13 g');
    expect(fetch).not.toHaveBeenCalled();

    await settleDebounce();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(pending[0].url).toBe('/api/teams/search?q=rebels+u13+g&limit=3');
    expect(latest!.isLoading).toBe(true);

    await respond(0, [team('t1', 'Rebels SC 2014 Premier', { gender: 'Male', age_group: 'u18' })]);

    expect(latest!.isLoading).toBe(false);
    expect(latest!.results).toHaveLength(1);
    expect(latest!.results[0]).toMatchObject({
      team_id_master: 't1',
      team_name: 'Rebels SC 2014 Premier',
      club_name: 'Rebels SC',
      state: 'CA',
      age: 19,
      gender: 'M',
      rank_in_cohort_final: 0,
    });
  });

  it('maps a girls team to F', async () => {
    await render('rebels girls');
    await settleDebounce();
    await respond(0, [team('t1', 'Rebels SC 2014 Girls')]);

    expect(latest!.results[0].gender).toBe('F');
  });

  it('waits for typing to pause before fetching', async () => {
    await render('solar');
    await advance(150);
    expect(fetch).not.toHaveBeenCalled();

    await advance(100);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('drops the excluded team and still shows the full limit', async () => {
    await render('rebels', 2, 't2');
    await settleDebounce();
    await respond(0, [team('t1', 'A'), team('t2', 'B'), team('t3', 'C')]);

    expect(latest!.results.map((r) => r.team_id_master)).toEqual(['t1', 't3']);
  });

  it('trims the extra row the route sends when nothing is excluded', async () => {
    await render('rangers', 2);
    await settleDebounce();
    await respond(0, [team('t1', 'A'), team('t2', 'B'), team('t3', 'C')]);

    expect(latest!.results.map((r) => r.team_id_master)).toEqual(['t1', 't2']);
  });

  it("shows nothing from the last query while the next one loads, so Enter can't pick it", async () => {
    await render('dynamo');
    await settleDebounce();
    await respond(0, [team('t1', 'Dynamo')]);
    expect(latest!.results).toHaveLength(1);

    await render('dynamo u13');
    expect(latest!.results).toEqual([]);
    expect(latest!.isLoading).toBe(true);

    await settleDebounce();
    expect(latest!.results).toEqual([]);
    expect(latest!.isLoading).toBe(true);
  });

  it('clears the results when the query drops under two characters', async () => {
    await render('strikers');
    await settleDebounce();
    await respond(0, [team('t1', 'Strikers')]);

    await render('s');
    await settleDebounce();

    expect(latest!.results).toEqual([]);
    expect(latest!.isLoading).toBe(false);
  });

  it('aborts the request a newer query replaces', async () => {
    await render('rov');
    await settleDebounce();
    await render('rovers');
    await settleDebounce();

    expect(pending[0].signal!.aborted).toBe(true);
    expect(pending[1].signal!.aborted).toBe(false);
  });

  it('keeps the newest query when an older response arrives last', async () => {
    honourAbort = false;
    await render('rowdies');
    await settleDebounce();
    await render('rowdies fc');
    await settleDebounce();
    expect(pending).toHaveLength(2);

    await respond(1, [team('new', 'Rowdies FC')]);
    await respond(0, [team('old', 'Rowdies')]);

    expect(latest!.results.map((r) => r.team_id_master)).toEqual(['new']);
  });

  it('ignores an older request that fails after a newer one succeeded', async () => {
    honourAbort = false;
    await render('galaxy');
    await settleDebounce();
    await render('galaxy fc');
    await settleDebounce();

    await respond(1, [team('new', 'Galaxy FC')]);
    await fail(0, 429);

    expect(latest!.isError).toBe(false);
    expect(latest!.isLoading).toBe(false);
    expect(latest!.results.map((r) => r.team_id_master)).toEqual(['new']);
  });

  it('reports a failed search as an error, then fetches again on refetch', async () => {
    await render('surf sc');
    await settleDebounce();
    await fail(0, 429);

    expect(latest!.isError).toBe(true);
    expect(latest!.error!.message).toBe('Search failed (429)');
    expect(latest!.isLoading).toBe(false);
    expect(latest!.results).toEqual([]);

    await act(async () => {
      latest!.refetch();
    });
    expect(latest!.isLoading).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(2);

    await respond(1, [team('t1', 'Surf SC')]);

    expect(latest!.isError).toBe(false);
    expect(latest!.results.map((r) => r.team_id_master)).toEqual(['t1']);
  });

  it('reuses the response for a query typed again', async () => {
    await render('sporting');
    await settleDebounce();
    await respond(0, [team('t1', 'Sporting')]);
    await render('sporting kc');
    await settleDebounce();
    await respond(1, [team('t2', 'Sporting KC')]);

    await render('sporting');
    await settleDebounce();
    await flush(() => {});

    expect(fetch).toHaveBeenCalledTimes(2);
    expect(latest!.results.map((r) => r.team_id_master)).toEqual(['t1']);
  });

  it('does not fetch under two characters', async () => {
    await render('r');
    await settleDebounce();

    expect(fetch).not.toHaveBeenCalled();
    expect(latest!.results).toEqual([]);
    expect(latest!.isLoading).toBe(false);
  });

  it('reports the match pass from the route', async () => {
    await render('rebles');
    await settleDebounce();
    await respond(0, [team('t1', 'Rebels')], 'similar');

    expect(latest!.match).toBe('similar');
  });

  describe('with a cohort to list first', () => {
    const u13Girls: SearchCohort = { age: 13, gender: 'F' };

    it('reads fifty rows, however small the limit', async () => {
      await render('legends', 2, null, u13Girls);
      await settleDebounce();

      expect(pending[0].url).toBe('/api/teams/search?q=legends&limit=50');
    });

    it('still reads one past a limit above fifty', async () => {
      await render('legends fc', 60, null, u13Girls);
      await settleDebounce();

      expect(pending[0].url).toBe('/api/teams/search?q=legends+fc&limit=61');
    });

    // The route's order follows no name, id or age order, so sorting either part by one shows.
    it('lists the cohort first, each part in the route order, then cuts to the limit', async () => {
      await render('albion', 4, null, u13Girls);
      await settleDebounce();
      await respond(0, [
        team('y-u14-girls', 'Yorba', { age_group: 'u14' }),
        team('z-u13-girls', 'Zeta'),
        team('b-u12-girls', 'Bravo', { age_group: 'u12' }),
        team('m-u13-boys', 'Mike', { gender: 'Male' }),
        team('a-u13-girls', 'Alpha'),
      ]);

      expect(latest!.results.map((r) => r.team_id_master)).toEqual([
        'z-u13-girls',
        'a-u13-girls',
        'y-u14-girls',
        'b-u12-girls',
      ]);
    });

    it('re-reads a query already shown once a cohort arrives, and lists a team from past the old rows first', async () => {
      await render('slammers', 15);
      await settleDebounce();
      const others = Array.from({ length: 16 }, (_, i) => team(`other-${i}`, `Other ${i}`, { age_group: 'u15' }));
      await respond(0, others);
      expect(latest!.results).toHaveLength(15);

      await render('slammers', 15, null, u13Girls);
      await settleDebounce();
      expect(fetch).toHaveBeenCalledTimes(2);
      expect(pending[1].url).toBe('/api/teams/search?q=slammers&limit=50');
      expect(latest!.isLoading).toBe(true);
      expect(latest!.results).toEqual([]);

      await respond(1, [...others, team('mine', 'Mine'), team('u14-girls', 'Fourteen', { age_group: 'u14' })]);
      expect(latest!.results.slice(0, 2).map((r) => r.team_id_master)).toEqual(['mine', 'other-0']);

      await render('slammers', 15, null, { age: 14, gender: 'F' });
      await settleDebounce();
      expect(fetch).toHaveBeenCalledTimes(2);
      expect(latest!.results.slice(0, 2).map((r) => r.team_id_master)).toEqual(['u14-girls', 'other-0']);
    });

    it('puts every gender of the age first when no gender is known', async () => {
      await render('blues', 3, null, { age: 13, gender: null });
      await settleDebounce();
      await respond(0, [
        team('u12-girls', 'A', { age_group: 'u12' }),
        team('u13-boys', 'B', { gender: 'Male' }),
        team('u13-girls', 'C'),
      ]);

      expect(latest!.results.map((r) => r.team_id_master)).toEqual(['u13-boys', 'u13-girls', 'u12-girls']);
    });

    it('leaves the excluded team out of the cohort rows', async () => {
      await render('pateadores', 2, 'u13-girls-1', u13Girls);
      await settleDebounce();
      await respond(0, [
        team('u12-girls', 'A', { age_group: 'u12' }),
        team('u13-girls-1', 'B'),
        team('u13-girls-2', 'C'),
      ]);

      expect(latest!.results.map((r) => r.team_id_master)).toEqual(['u13-girls-2', 'u12-girls']);
    });
  });
});

describe('cohortOf', () => {
  const row = (age: number, gender: RankingRow['gender']) => ({ age, gender }) as RankingRow;

  it("is the selected team's age and gender", () => {
    expect(cohortOf(row(13, 'F'))).toEqual({ age: 13, gender: 'F' });
    expect(cohortOf(row(19, 'M'))).toEqual({ age: 19, gender: 'M' });
  });

  it('is none for no team, or a team whose age is unresolved', () => {
    expect(cohortOf(null)).toBeNull();
    expect(cohortOf(undefined)).toBeNull();
    expect(cohortOf(row(0, 'M'))).toBeNull();
  });
});
