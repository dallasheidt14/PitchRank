import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { NextRequest } from 'next/server';

const { insert, sendWelcomeEmail, subscribeNewsletterSignup, after } = vi.hoisted(() => ({
  insert: vi.fn(async (_rows: unknown[]) => ({ error: null as { code: string } | null })),
  sendWelcomeEmail: vi.fn(async (_email: string) => true),
  subscribeNewsletterSignup: vi.fn(async (_email: string) => true),
  after: vi.fn((_task: Promise<unknown> | (() => Promise<unknown>)) => {}),
}));

vi.mock('next/server', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/server')>()),
  after,
}));
vi.mock('@/lib/supabase/server', () => ({
  createServerSupabase: vi.fn(async () => ({ from: (_table: string) => ({ insert }) })),
}));
vi.mock('@/lib/email', () => ({ sendWelcomeEmail }));
vi.mock('@/lib/beehiiv', () => ({ subscribeNewsletterSignup }));
vi.mock('@/lib/api/rateLimit', () => ({ checkRateLimit: () => true, getClientIp: () => '203.0.113.1' }));

const { POST } = await import('../route');

// A null content type sends a Blob with no type, which a browser posts with no Content-Type header.
const callRoute = (body: Record<string, unknown>, contentType: string | null = 'application/json') =>
  POST(
    new Request('http://localhost/api/newsletter', {
      method: 'POST',
      headers: contentType === null ? {} : { 'content-type': contentType },
      body: contentType === null ? new Blob([JSON.stringify(body)]) : JSON.stringify(body),
    }) as unknown as NextRequest
  );

const afterTasks = () => after.mock.calls.map(([task]) => (typeof task === 'function' ? task() : task));

describe('POST /api/newsletter', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  it('adds a new signup to Beehiiv, handing it and the welcome email to after()', async () => {
    const sync = Promise.resolve(true);
    subscribeNewsletterSignup.mockReturnValueOnce(sync);

    const res = await callRoute({ email: 'Parent@Example.com' });

    expect(res.status).toBe(201);
    expect(subscribeNewsletterSignup).toHaveBeenCalledWith('parent@example.com');
    expect(sendWelcomeEmail).toHaveBeenCalledWith('parent@example.com');
    const tasks = afterTasks();
    expect(tasks).toHaveLength(2);
    expect(tasks).toContain(sync);
    for (const task of tasks) expect(task).toBeInstanceOf(Promise);
  });

  it('retries the Beehiiv sync, with no second welcome email, when the email is already signed up', async () => {
    insert.mockResolvedValueOnce({ error: { code: '23505' } });
    const sync = Promise.resolve(true);
    subscribeNewsletterSignup.mockReturnValueOnce(sync);

    const res = await callRoute({ email: 'parent@example.com' });

    expect(res.status).toBe(409);
    expect(subscribeNewsletterSignup).toHaveBeenCalledWith('parent@example.com');
    const tasks = afterTasks();
    expect(tasks).toHaveLength(1);
    expect(tasks).toContain(sync);
    expect(sendWelcomeEmail).not.toHaveBeenCalled();
  });

  it.each([['text/plain'], ['text/plain; x=application/json'], [null]])(
    'refuses a body that is not JSON (%s), so another site cannot sign visitors up',
    async (contentType) => {
      const res = await callRoute({ email: 'parent@example.com' }, contentType);

      expect(res.status).toBe(415);
      expect(insert).not.toHaveBeenCalled();
      expect(subscribeNewsletterSignup).not.toHaveBeenCalled();
      expect(after).not.toHaveBeenCalled();
    }
  );

  it.each(['application/json; charset=utf-8', 'Application/JSON'])('accepts JSON sent as %s', async (contentType) => {
    const res = await callRoute({ email: 'parent@example.com' }, contentType);

    expect(res.status).toBe(201);
  });

  it('refuses an email longer than 254 characters before checking its pattern', async () => {
    const res = await callRoute({ email: `${'a'.repeat(250)}@example.com` });

    expect(res.status).toBe(400);
    expect(insert).not.toHaveBeenCalled();
  });

  it('adds nobody to Beehiiv when the signup could not be stored', async () => {
    insert.mockResolvedValueOnce({ error: { code: '42P01' } });

    const res = await callRoute({ email: 'parent@example.com' });

    expect(res.status).toBe(503);
    expect(subscribeNewsletterSignup).not.toHaveBeenCalled();
    expect(after).not.toHaveBeenCalled();
  });
});
