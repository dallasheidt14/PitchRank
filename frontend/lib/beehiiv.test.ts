import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLifecycle, subscribeFreeLead, subscribeNewsletterSignup } from './beehiiv';

const fetchMock = vi.fn();

// Answers the Beehiiv calls these helpers make and refuses anything else, and anything without the key.
// Like Beehiiv, the lookup returns custom fields only when asked to expand them.
function beehiivApi({
  existingId,
  lifecycle,
  lookupStatus,
  lookupBody,
  createStatus = 201,
  updateStatus = 200,
}: {
  existingId: string | null;
  lifecycle?: string;
  lookupStatus?: number;
  lookupBody?: unknown;
  createStatus?: number;
  updateStatus?: number;
}) {
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    if ((init?.headers as Record<string, string> | undefined)?.Authorization !== 'Bearer key_test') {
      return { ok: false, status: 401, text: async () => 'unauthorized', json: async () => ({}) };
    }
    if (method === 'GET' && url.includes('/publications/pub_test/subscriptions/by_email/')) {
      if (lookupStatus) return { ok: false, status: lookupStatus, json: async () => ({}) };
      if (lookupBody) return { ok: true, status: 200, json: async () => lookupBody };
      if (!existingId) return { ok: false, status: 404, json: async () => ({}) };
      const customFields =
        url.endsWith('?expand[]=custom_fields') && lifecycle
          ? [{ name: 'lifecycle', kind: 'string', value: lifecycle }]
          : undefined;
      return { ok: true, status: 200, json: async () => ({ data: { id: existingId, custom_fields: customFields } }) };
    }
    if (method === 'POST' && url.endsWith('/publications/pub_test/subscriptions')) {
      return { ok: createStatus < 300, status: createStatus, text: async () => 'refused', json: async () => ({}) };
    }
    if (method === 'PUT' && existingId && url.endsWith(`/publications/pub_test/subscriptions/${existingId}`)) {
      return { ok: updateStatus < 300, status: updateStatus, text: async () => 'refused', json: async () => ({}) };
    }
    throw new Error(`unexpected Beehiiv request: ${method} ${url}`);
  });
}

function sentRequests() {
  return fetchMock.mock.calls.map(([url, init]) => ({
    url: url as string,
    method: (init?.method as string | undefined) ?? 'GET',
    headers: init?.headers as Record<string, string> | undefined,
    body: init?.body ? JSON.parse(init.body as string) : undefined,
  }));
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  vi.stubEnv('BEEHIIV_API_KEY', 'key_test');
  vi.stubEnv('BEEHIIV_PUBLICATION_ID', 'pub_test');
  vi.spyOn(console, 'log').mockImplementation(() => {});
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe('subscribeNewsletterSignup', () => {
  it('adds a new email as a free lead from the newsletter, with no welcome email', async () => {
    beehiivApi({ existingId: null });

    await expect(subscribeNewsletterSignup('parent@example.com')).resolves.toBe(true);

    const requests = sentRequests();
    expect(requests.map((r) => r.method)).toEqual(['GET', 'POST']);
    const [lookup, create] = requests;
    expect(lookup.url).toBe(
      'https://api.beehiiv.com/v2/publications/pub_test/subscriptions/by_email/parent%40example.com'
    );
    expect(create.headers?.Authorization).toBe('Bearer key_test');
    expect(create.body).toEqual({
      email: 'parent@example.com',
      tier: 'free',
      utm_source: 'newsletter',
      reactivate_existing: false,
      send_welcome_email: false,
      custom_fields: [
        { name: 'source', value: 'newsletter' },
        { name: 'lifecycle', value: 'lead' },
      ],
    });
  });

  it('leaves an email Beehiiv already holds unchanged', async () => {
    beehiivApi({ existingId: 'sub_existing' });

    await expect(subscribeNewsletterSignup('member@example.com')).resolves.toBe(true);

    expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
  });

  it.each([429, 500])('creates nothing when the lookup fails with %i rather than answering 404', async (status) => {
    beehiivApi({ existingId: null, lookupStatus: status });

    await expect(subscribeNewsletterSignup('member@example.com')).resolves.toBe(false);

    expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
  });

  it('creates nothing when the lookup answers 200 without a subscriber', async () => {
    beehiivApi({ existingId: null, lookupBody: { data: {} } });

    await expect(subscribeNewsletterSignup('member@example.com')).resolves.toBe(false);

    expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
  });

  it('reports failure when Beehiiv refuses the new subscriber', async () => {
    beehiivApi({ existingId: null, createStatus: 400 });

    await expect(subscribeNewsletterSignup('parent@example.com')).resolves.toBe(false);
  });

  it.each(['BEEHIIV_API_KEY', 'BEEHIIV_PUBLICATION_ID'])('makes no request when %s is not set', async (name) => {
    vi.stubEnv(name, '');

    await expect(subscribeNewsletterSignup('parent@example.com')).resolves.toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('subscribeFreeLead', () => {
  const attrs = { teamName: 'Test FC 2014B', state: 'AZ' };

  it.each(['paid', 'trialing', 'canceling', 'past_due'])(
    "keeps a %s customer's lifecycle and says they are a customer",
    async (lifecycle) => {
      beehiivApi({ existingId: 'sub_existing', lifecycle });

      await expect(subscribeFreeLead('member@example.com', attrs)).resolves.toBe('customer');

      const [lookup, update] = sentRequests();
      expect(lookup.url).toBe(
        'https://api.beehiiv.com/v2/publications/pub_test/subscriptions/by_email/member%40example.com?expand[]=custom_fields'
      );
      expect(update.method).toBe('PUT');
      expect(update.body.custom_fields).toEqual([
        { name: 'source', value: 'report-card' },
        { name: 'team_name', value: 'Test FC 2014B' },
        { name: 'state', value: 'AZ' },
      ]);
    }
  );

  it('moves an existing non-customer to lead', async () => {
    beehiivApi({ existingId: 'sub_existing', lifecycle: 'paid_canceled' });

    await expect(subscribeFreeLead('member@example.com', attrs)).resolves.toBe('lead');

    const update = sentRequests()[1];
    expect(update.method).toBe('PUT');
    expect(update.body.custom_fields).toContainEqual({ name: 'lifecycle', value: 'lead' });
  });

  it('creates a new email as a free lead', async () => {
    beehiivApi({ existingId: null });

    await expect(subscribeFreeLead('parent@example.com', attrs)).resolves.toBe('lead');

    const create = sentRequests()[1];
    expect(create.method).toBe('POST');
    expect(create.body).toMatchObject({ email: 'parent@example.com', tier: 'free', utm_source: 'report-card' });
  });

  it('writes nothing when the lookup fails', async () => {
    beehiivApi({ existingId: null, lookupStatus: 500 });

    await expect(subscribeFreeLead('member@example.com', attrs)).resolves.toBe('failed');

    expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
  });
});

describe('setLifecycle', () => {
  it('updates the lifecycle of the subscriber the lookup found', async () => {
    beehiivApi({ existingId: 'sub_existing' });

    await expect(setLifecycle('member@example.com', 'paid_canceled')).resolves.toBe(true);

    const [, update] = sentRequests();
    expect(update.url).toBe('https://api.beehiiv.com/v2/publications/pub_test/subscriptions/sub_existing');
    expect(update.body).toEqual({ custom_fields: [{ name: 'lifecycle', value: 'paid_canceled' }] });
  });

  it('writes nothing for an email Beehiiv does not hold', async () => {
    beehiivApi({ existingId: null });

    await expect(setLifecycle('parent@example.com', 'paid_canceled')).resolves.toBe(false);

    expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
  });

  describe('unless the subscriber already has a listed lifecycle', () => {
    const paying = new Set(['paid', 'canceling']);

    it.each(['trialing', 'past_due', 'free_drip', 'lead', 'trial_canceled', 'paid_canceled'])(
      'moves a %s subscriber, reading the lifecycle in the same lookup',
      async (lifecycle) => {
        beehiivApi({ existingId: 'sub_existing', lifecycle });

        await expect(setLifecycle('member@example.com', 'paid', paying)).resolves.toBe(true);

        const [lookup, update] = sentRequests();
        expect(sentRequests()).toHaveLength(2);
        expect(lookup.url).toBe(
          'https://api.beehiiv.com/v2/publications/pub_test/subscriptions/by_email/member%40example.com?expand[]=custom_fields'
        );
        expect(update.url).toBe('https://api.beehiiv.com/v2/publications/pub_test/subscriptions/sub_existing');
        expect(update.body).toEqual({ custom_fields: [{ name: 'lifecycle', value: 'paid' }] });
      }
    );

    it('moves a subscriber who has no lifecycle yet', async () => {
      beehiivApi({ existingId: 'sub_existing' });

      await expect(setLifecycle('member@example.com', 'paid', paying)).resolves.toBe(true);

      expect(sentRequests().map((r) => r.method)).toEqual(['GET', 'PUT']);
    });

    it.each(['paid', 'canceling'])('leaves a %s subscriber as is', async (lifecycle) => {
      beehiivApi({ existingId: 'sub_existing', lifecycle });

      await expect(setLifecycle('member@example.com', 'paid', paying)).resolves.toBe(false);

      expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
    });

    it('overwrites canceling when only paid is listed', async () => {
      beehiivApi({ existingId: 'sub_existing', lifecycle: 'canceling' });

      await expect(setLifecycle('member@example.com', 'paid', new Set(['paid']))).resolves.toBe(true);

      const [, update] = sentRequests();
      expect(update.body).toEqual({ custom_fields: [{ name: 'lifecycle', value: 'paid' }] });
    });

    it('reports a write Beehiiv refused as not written', async () => {
      beehiivApi({ existingId: 'sub_existing', lifecycle: 'trialing', updateStatus: 500 });

      await expect(setLifecycle('member@example.com', 'paid', paying)).resolves.toBe(false);

      expect(sentRequests().map((r) => r.method)).toEqual(['GET', 'PUT']);
    });

    it('writes nothing when the lookup answers with an error', async () => {
      beehiivApi({ existingId: null, lookupStatus: 500 });

      await expect(setLifecycle('member@example.com', 'paid', paying)).resolves.toBe(false);

      expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
    });

    it('writes nothing when the lookup cannot reach Beehiiv', async () => {
      vi.spyOn(console, 'error').mockImplementation(() => {});
      fetchMock.mockRejectedValue(new TypeError('fetch failed'));

      await expect(setLifecycle('member@example.com', 'paid', paying)).resolves.toBe(false);

      expect(sentRequests().map((r) => r.method)).toEqual(['GET']);
    });
  });
});
