// A count that fails must throw rather than read as zero teams.
import { describe, expect, it, vi } from 'vitest';
import { serviceClientMock } from '@/test/supabase-mock';

const supabaseMock = serviceClientMock();

vi.mock('@supabase/supabase-js', () => ({
  createClient: () => supabaseMock.client,
  SupabaseClient: class {},
}));

const { api } = await import('./api');

const TIMEOUT = { code: '57014', message: 'canceling statement due to statement timeout' };

describe('getRankingsCount', () => {
  it('returns the national count the database gives', async () => {
    supabaseMock.queueRpc({ data: 10659, error: null });

    await expect(api.getRankingsCount(null, 'u12', 'M')).resolves.toBe(10659);
    expect(supabaseMock.rpc).toHaveBeenLastCalledWith('get_national_rankings_count', { p_age: '12', p_gender: 'M' });
  });

  it('returns the state count the database gives', async () => {
    supabaseMock.queueRpc({ data: 412, error: null });

    await expect(api.getRankingsCount('az', 'u12', 'F')).resolves.toBe(412);
    expect(supabaseMock.rpc).toHaveBeenLastCalledWith('get_state_rankings_count', {
      p_state: 'AZ',
      p_age: '12',
      p_gender: 'F',
    });
  });

  it.each([
    ['national', null],
    ['state', 'az'],
  ])('throws when the %s count times out', async (_, region) => {
    supabaseMock.queueRpc({ data: null, error: TIMEOUT });

    await expect(api.getRankingsCount(region, 'u12', 'M')).rejects.toMatchObject({ code: '57014' });
  });

  it('throws when the fallback count fails', async () => {
    supabaseMock.queueRpc({ data: null, error: { code: 'PGRST202', message: 'function not found' } });
    // A failed head-only request has no body, so its error carries no code or message.
    supabaseMock.queueFrom('rankings_view', { data: null, error: { message: '' }, count: null });

    await expect(api.getRankingsCount(null, 'u12', 'M')).rejects.toEqual({ message: '' });
    expect(supabaseMock.from).toHaveBeenLastCalledWith('rankings_view');
  });
});
