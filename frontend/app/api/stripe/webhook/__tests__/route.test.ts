import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import type Stripe from 'stripe';

// Mock next/headers before importing the route
vi.mock('next/headers', () => ({
  headers: vi.fn(),
}));

// Mock the stripe module
vi.mock('@/lib/stripe/server', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/stripe/server')>();
  return {
    ...actual,
    stripe: {
      webhooks: {
        constructEvent: vi.fn(),
      },
      subscriptions: {
        retrieve: vi.fn(),
        cancel: vi.fn().mockResolvedValue({ id: 'sub_123', status: 'canceled' }),
      },
      invoices: {
        retrieve: vi.fn(),
        voidInvoice: vi.fn(),
      },
      customers: {
        retrieve: vi.fn().mockResolvedValue({ id: 'cus_123', email: 'test@example.com' }),
        update: vi.fn().mockResolvedValue({ id: 'cus_123' }),
      },
    },
    extractPeriodEnd: vi.fn(() => new Date().toISOString()),
    updateUserProfile: vi.fn().mockResolvedValue([{ id: '1' }]),
  };
});

// Mock the Beehiiv client — assert lifecycle routing without hitting the API
vi.mock('@/lib/beehiiv', () => ({
  tagSubscriber: vi.fn().mockResolvedValue(true),
  untagSubscriber: vi.fn().mockResolvedValue(true),
  setLifecycle: vi.fn().mockResolvedValue(true),
  setSubscriberCustomField: vi.fn().mockResolvedValue(true),
  enrollInAutomation: vi.fn().mockResolvedValue(true),
}));

vi.mock('@/lib/notifications/admin', () => ({
  notifyAdmin: vi.fn().mockResolvedValue(true),
}));

vi.mock('@/lib/analyticsServer', () => ({
  sendSubscriptionCompleted: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('@/lib/email/password-setup', () => ({
  sendPasswordSetupEmail: vi.fn().mockResolvedValue(true),
}));

vi.mock('@/lib/email/returning-subscriber', () => ({
  sendReturningSubscriberEmail: vi.fn().mockResolvedValue(true),
}));

vi.mock('@/lib/email/duplicate-subscription', () => ({
  sendDuplicateSubscriptionEmail: vi.fn().mockResolvedValue(true),
}));

// Mock @supabase/supabase-js (used directly in webhook route for admin client).
// Builder supports both:
//   - update(...).eq(...).select() → returns rows for updateUserProfile-style writes
//   - select(...).eq(...).maybeSingle() → returns one row for getPriorState reads
//
// Tests override priorStateRow to control what getPriorState reads back.
let priorStateRow: Record<string, unknown> | null = null;
function setPriorState(row: Record<string, unknown> | null) {
  priorStateRow = row;
}

// When set, successive .maybeSingle() calls consume this queue instead of
// priorStateRow — lets a test return different rows for the customer-ID
// lookup vs the email lookup in handleCheckoutCompleted.
let maybeSingleQueue: Array<Record<string, unknown> | null> | null = null;
function queueMaybeSingle(rows: Array<Record<string, unknown> | null>) {
  maybeSingleQueue = rows;
}
function nextMaybeSingle() {
  return maybeSingleQueue && maybeSingleQueue.length > 0 ? maybeSingleQueue.shift()! : priorStateRow;
}

// hashed_token the mocked admin generateLink returns. Set to null to simulate
// Supabase returning no link (one of the set-password failure modes).
let generateLinkHashedToken: string | null = 'test-hashed-token';
const mockCreateUser = vi
  .fn()
  .mockResolvedValue({ data: { user: { id: 'new-user-id', email: 'test@example.com' } }, error: null });
const mockUpdateUserById = vi.fn().mockResolvedValue({ data: { user: {} }, error: null });
function setGenerateLinkHashedToken(value: string | null) {
  generateLinkHashedToken = value;
}

vi.mock('@supabase/supabase-js', () => ({
  createClient: vi.fn(() => ({
    from: vi.fn(() => {
      const builder: Record<string, unknown> = {
        update: vi.fn().mockReturnThis(),
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockImplementation(() => Promise.resolve({ data: nextMaybeSingle(), error: null })),
        then: undefined,
      };
      // For .eq() chains that terminate in a second .select() (updateUserProfile pattern), including a
      // signed-out link guarded by a further .eq()/.is() on the Stripe ids it read.
      const filtered: Record<string, unknown> = {
        select: vi.fn().mockResolvedValue({ data: [{ id: '1' }], error: null }),
        maybeSingle: vi.fn().mockImplementation(() => Promise.resolve({ data: nextMaybeSingle(), error: null })),
      };
      filtered.eq = vi.fn().mockReturnValue(filtered);
      filtered.is = vi.fn().mockReturnValue(filtered);
      builder.eq = vi.fn().mockReturnValue(filtered);
      return builder;
    }),
    auth: {
      admin: {
        createUser: (...args: unknown[]) => mockCreateUser(...args),
        updateUserById: (...args: unknown[]) => mockUpdateUserById(...args),
        generateLink: vi.fn().mockImplementation(() =>
          Promise.resolve({
            data: { properties: generateLinkHashedToken ? { hashed_token: generateLinkHashedToken } : {} },
          })
        ),
      },
    },
  })),
}));

import { POST } from '../route';
import { headers } from 'next/headers';
import { stripe, updateUserProfile, extractPeriodEnd } from '@/lib/stripe/server';
import { tagSubscriber, setLifecycle, setSubscriberCustomField, enrollInAutomation } from '@/lib/beehiiv';
import { sendReturningSubscriberEmail } from '@/lib/email/returning-subscriber';
import { sendDuplicateSubscriptionEmail } from '@/lib/email/duplicate-subscription';
import { sendPasswordSetupEmail } from '@/lib/email/password-setup';
import { notifyAdmin } from '@/lib/notifications/admin';
import { sendSubscriptionCompleted } from '@/lib/analyticsServer';

function makeRequest(body = ''): Request {
  return new Request('http://localhost/api/stripe/webhook', {
    method: 'POST',
    body,
  });
}

describe('POST /api/stripe/webhook', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    maybeSingleQueue = null;
    // Reset env vars
    process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_secret';
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://test.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'test-service-role-key';
  });

  it('returns 400 when stripe-signature header is missing', async () => {
    vi.mocked(headers).mockResolvedValue(new Map([]) as unknown as Awaited<ReturnType<typeof headers>>);

    const res = await POST(makeRequest());

    expect(res.status).toBe(400);
    const body = await res.json();
    expect(body.error).toContain('Missing stripe-signature header');
  });

  it('returns 500 when webhook secret is not configured', async () => {
    delete process.env.STRIPE_WEBHOOK_SECRET;

    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_test']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const res = await POST(makeRequest());

    expect(res.status).toBe(500);
    const body = await res.json();
    expect(body.error).toBe('Webhook not configured');
  });

  it('returns 400 with generic message on signature verification failure', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_invalid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    vi.mocked(stripe.webhooks.constructEvent).mockImplementation(() => {
      throw new Error('No signatures found matching the expected signature for payload');
    });

    const res = await POST(makeRequest('bad body'));

    expect(res.status).toBe(400);
    const body = await res.json();
    // Should NOT leak the raw Stripe error message
    expect(body.error).toBe('Webhook signature verification failed');
    expect(body.error).not.toContain('No signatures found');
  });

  it('returns 200 for known event types', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      type: 'customer.subscription.deleted',
      data: {
        object: {
          id: 'sub_123',
          customer: 'cus_123',
          status: 'canceled',
        } as unknown as Stripe.Subscription,
      },
    } as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.received).toBe(true);
  });

  it('returns 500 on transient errors so Stripe retries', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      id: 'evt_transient',
      type: 'customer.subscription.deleted',
      data: {
        object: {
          id: 'sub_123',
          customer: 'cus_123',
          status: 'canceled',
        } as unknown as Stripe.Subscription,
      },
    } as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);
    vi.mocked(updateUserProfile).mockRejectedValueOnce(new Error('DB connection timeout'));

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(500);
    const body = await res.json();
    expect(body.error).toBe('Webhook handler failed');
  });

  it('returns 200 on permanent errors (missing user) to stop retries', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      id: 'evt_permanent',
      type: 'customer.subscription.deleted',
      data: {
        object: {
          id: 'sub_123',
          customer: 'cus_orphan',
          status: 'canceled',
        } as unknown as Stripe.Subscription,
      },
    } as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);
    vi.mocked(updateUserProfile).mockRejectedValueOnce(
      new Error('No user profile found for Stripe customer cus_orphan')
    );

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.error).toBe('Permanent webhook error');
  });

  it('tracks cancel_at_period_end on subscription updates', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      id: 'evt_cancel_pending',
      type: 'customer.subscription.updated',
      data: {
        object: {
          id: 'sub_123',
          customer: 'cus_123',
          status: 'active',
          cancel_at: null,
          cancel_at_period_end: true,
          items: { data: [{ current_period_end: 1735689600 }] },
        } as unknown as Stripe.Subscription,
      },
    } as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);
    // The handler re-fetches current state instead of trusting the payload
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: true,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);
    vi.mocked(updateUserProfile).mockResolvedValueOnce([{ id: '1' }]);

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(200);
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ cancel_at_period_end: true })
    );
  });

  it('cancels anonymous trial checkout for a returning subscriber instead of charging', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      id: 'evt_returning_trial',
      type: 'checkout.session.completed',
      data: {
        object: {
          id: 'cs_returning',
          customer: 'cus_new',
          subscription: 'sub_new',
          payment_status: 'no_payment_required',
        } as unknown as Stripe.Checkout.Session,
      },
    } as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_new',
      status: 'trialing',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    // First maybeSingle: lookup by new stripe_customer_id → no profile (anonymous path).
    // Second maybeSingle: lookup by email → existing account WITH billing history.
    queueMaybeSingle([
      null,
      { id: 'user-returning', stripe_customer_id: 'cus_old', stripe_subscription_id: 'sub_old' },
    ]);

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(200);
    // The trial subscription is canceled — never converted to a charge.
    expect(vi.mocked(stripe.subscriptions.cancel)).toHaveBeenCalledWith('sub_new');
    // User is told to log in and re-subscribe; admin is notified.
    expect(vi.mocked(sendReturningSubscriberEmail)).toHaveBeenCalledWith('test@example.com');
    expect(vi.mocked(sendDuplicateSubscriptionEmail)).not.toHaveBeenCalled();
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('Returning subscriber'));
    // The profile keeps its existing billing state, and no lifecycle
    // routing fires for the canceled checkout.
    expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it.each([['trialing'], ['active']])(
    'sends the set-password email, not re-subscribe, when the profile is still %s',
    async (profileStatus) => {
      vi.mocked(headers).mockResolvedValue(
        new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
      );

      const fakeEvent = {
        id: 'evt_duplicate_trial',
        type: 'checkout.session.completed',
        data: {
          object: {
            id: 'cs_duplicate',
            customer: 'cus_second',
            subscription: 'sub_second',
            payment_status: 'no_payment_required',
          } as unknown as Stripe.Checkout.Session,
        },
      } as Stripe.Event;

      vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);
      vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
        id: 'sub_second',
        status: 'trialing',
        cancel_at: null,
        cancel_at_period_end: false,
        items: { data: [{ current_period_end: 1735689600 }] },
      } as unknown as Stripe.Response<Stripe.Subscription>);

      // Lookup by the second stripe_customer_id → no profile (anonymous path).
      // Lookup by email → an account still on a live subscription.
      queueMaybeSingle([
        null,
        {
          id: 'user-duplicate',
          stripe_customer_id: 'cus_first',
          stripe_subscription_id: 'sub_first',
          subscription_status: profileStatus,
        },
      ]);

      const res = await POST(makeRequest('valid body'));

      expect(res.status).toBe(200);
      expect(vi.mocked(stripe.subscriptions.cancel)).toHaveBeenCalledWith('sub_second');
      // They already hold Premium — telling them to re-subscribe would
      // dead-end at /upgrade, so they get the set-password link instead.
      expect(vi.mocked(sendDuplicateSubscriptionEmail)).toHaveBeenCalledWith('test@example.com');
      expect(vi.mocked(sendReturningSubscriberEmail)).not.toHaveBeenCalled();
      expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('Duplicate checkout blocked'));
      // The first subscription keeps the profile; the duplicate never touches it.
      expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
      expect(vi.mocked(sendSubscriptionCompleted)).not.toHaveBeenCalled();
      expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
      expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
    }
  );

  it('keeps the re-subscribe email for a past_due profile, whose billing still needs fixing', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      id: 'evt_past_due_trial',
      type: 'checkout.session.completed',
      data: {
        object: {
          id: 'cs_past_due',
          customer: 'cus_second',
          subscription: 'sub_second',
          payment_status: 'no_payment_required',
        } as unknown as Stripe.Checkout.Session,
      },
    } as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_second',
      status: 'trialing',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    queueMaybeSingle([
      null,
      {
        id: 'user-past-due',
        stripe_customer_id: 'cus_first',
        stripe_subscription_id: 'sub_first',
        subscription_status: 'past_due',
      },
    ]);

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(200);
    expect(vi.mocked(stripe.subscriptions.cancel)).toHaveBeenCalledWith('sub_second');
    // past_due maps to premium for access, but /upgrade still accepts a new
    // checkout, so re-subscribing is a real fix and the set-password email
    // would wrongly tell them nothing is wrong with their billing.
    expect(vi.mocked(sendReturningSubscriberEmail)).toHaveBeenCalledWith('test@example.com');
    expect(vi.mocked(sendDuplicateSubscriptionEmail)).not.toHaveBeenCalled();
  });

  it('returns 200 for unknown event types (acknowledge receipt)', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    const fakeEvent = {
      type: 'some.unknown.event',
      data: { object: {} },
    } as unknown as Stripe.Event;

    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue(fakeEvent);

    const res = await POST(makeRequest('valid body'));

    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.received).toBe(true);
  });
});

describe('Beehiiv lifecycle routing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    maybeSingleQueue = null;
    process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_secret';
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://test.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'test-service-role-key';
    setPriorState(null);
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );
  });

  function fireEvent(type: string, object: Record<string, unknown>): Promise<Response> {
    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue({
      id: `evt_${type}`,
      type,
      data: { object },
    } as unknown as Stripe.Event);
    return POST(makeRequest('valid body'));
  }

  it('routes trial_canceled when subscription deleted from trialing state', async () => {
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });

    await fireEvent('customer.subscription.deleted', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'canceled',
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'trial_canceled');
  });

  it('routes paid_canceled when subscription deleted from active state', async () => {
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });

    await fireEvent('customer.subscription.deleted', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'canceled',
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid_canceled');
  });

  it('routes past_due when invoice payment fails', async () => {
    await fireEvent('invoice.payment_failed', {
      customer: 'cus_123',
      hosted_invoice_url: 'https://invoice.stripe.com/i/test_abc',
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'past_due');
    expect(vi.mocked(setSubscriberCustomField)).toHaveBeenCalledWith(
      'test@example.com',
      'last_failed_invoice_url',
      'https://invoice.stripe.com/i/test_abc'
    );
  });

  it('routes paid_canceled on charge.refunded', async () => {
    // A profile holds the customer; a refund on a customer no profile holds is skipped.
    setPriorState({ id: '1' });

    await fireEvent('charge.refunded', {
      id: 'ch_123',
      customer: 'cus_123',
      refunded: true,
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid_canceled');
  });

  it('skips charge.refunded for guest checkouts without a customer', async () => {
    await fireEvent('charge.refunded', { id: 'ch_guest', customer: null, refunded: true });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('ignores partial refunds (charge.refunded false)', async () => {
    // Linked, so only the partial-refund guard can keep the lifecycle unchanged.
    setPriorState({ id: '1' });

    await fireEvent('charge.refunded', { id: 'ch_partial', customer: 'cus_123', refunded: false });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('acknowledges trial_will_end without writing lifecycle', async () => {
    await fireEvent('customer.subscription.trial_will_end', {
      id: 'sub_123',
      customer: 'cus_123',
    });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('routes canceling when cancel_at_period_end flips true', async () => {
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: true,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('customer.subscription.updated', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: true,
      items: { data: [{ current_period_end: 1735689600 }] },
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'canceling');
  });

  it('routes canceling when the cancellation is scheduled through cancel_at alone', async () => {
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('customer.subscription.updated', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    });

    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ cancel_at_period_end: true })
    );
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'canceling');
  });

  it('routes paid when cancel_at_period_end flips false (reactivation)', async () => {
    setPriorState({ subscription_status: 'active', cancel_at_period_end: true });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('customer.subscription.updated', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid');
  });

  it('marks a trial cancellation without sending the paid canceling sequence', async () => {
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      customer: 'cus_123',
      status: 'trialing',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('customer.subscription.updated', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'trialing',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    });

    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ cancel_at_period_end: true })
    );
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it('writes current subscription state when a stale update event replays', async () => {
    setPriorState({ subscription_status: 'canceled', cancel_at_period_end: false });
    // The replayed event claims active, but Stripe's current truth is canceled.
    // An ended subscription keeps its cancellation fields; it is not canceling.
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      customer: 'cus_123',
      status: 'canceled',
      cancel_at: 1735689600,
      cancel_at_period_end: true,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('customer.subscription.updated', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    });

    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ subscription_status: 'canceled', plan: 'free', cancel_at_period_end: false })
    );
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('records a converted trial as paid although the subscription update already stored active', async () => {
    // Stripe sends the trialing → active update about an hour before it charges the card.
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 699,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid', new Set(['paid', 'canceling']));
  });

  it('does not touch the lifecycle on an invoice that charged nothing', async () => {
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 0,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it.each(['past_due', 'canceled'])('does not touch the lifecycle while the subscription is %s', async (status) => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status,
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 699,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('records a charged subscriber with a scheduled cancellation as canceling', async () => {
    // The stored flag was set while the subscription was not active. The subscription update routes this case
    // too; this test pins the invoice.paid path alone.
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: true });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 699,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith(
      'test@example.com',
      'canceling',
      new Set(['paid', 'canceling'])
    );
  });

  it('leaves the stored cancel_at_period_end to subscription updates when an invoice is paid', async () => {
    // Storing it here would swallow the transition the subscription update
    // compares against in order to start the canceling sequence.
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.not.objectContaining({ cancel_at_period_end: expect.anything() })
    );
  });

  it('recovers lifecycle to paid when past_due invoice succeeds on retry', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 699,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid', new Set(['paid', 'canceling']));
  });
});

describe('Beehiiv automation enrollment', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    maybeSingleQueue = null;
    process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_secret';
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://test.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'test-service-role-key';
    // Clear all lifecycle automation env vars between tests
    for (const key of [
      'BEEHIIV_TRIAL_AUTOMATION_ID',
      'BEEHIIV_PAID_AUTOMATION_ID',
      'BEEHIIV_TRIAL_CANCEL_AUTOMATION_ID',
      'BEEHIIV_PAID_CANCEL_AUTOMATION_ID',
      'BEEHIIV_DUNNING_AUTOMATION_ID',
      'BEEHIIV_CANCELING_AUTOMATION_ID',
    ]) {
      delete process.env[key];
    }
    setPriorState(null);
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );
  });

  function fireEvent(type: string, object: Record<string, unknown>): Promise<Response> {
    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue({
      id: `evt_${type}`,
      type,
      data: { object },
    } as unknown as Stripe.Event);
    return POST(makeRequest('valid body'));
  }

  it('enrolls in trial automation when checkout completes with trialing status', async () => {
    process.env.BEEHIIV_TRIAL_AUTOMATION_ID = 'aut_test_trial';
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'trialing',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_trial');
  });

  it('skips enrollment when the automation env var is not set', async () => {
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });

    await fireEvent('customer.subscription.deleted', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'canceled',
    });

    // lifecycle should still be written, but no enrollment without BEEHIIV_TRIAL_CANCEL_AUTOMATION_ID
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'trial_canceled');
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it('enrolls in trial-cancel automation when set and trial canceled', async () => {
    process.env.BEEHIIV_TRIAL_CANCEL_AUTOMATION_ID = 'aut_test_trial_cancel';
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });

    await fireEvent('customer.subscription.deleted', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'canceled',
    });

    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_trial_cancel');
  });

  it('enrolls a converted trial in the paid automation when its first charge is paid', async () => {
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 699,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_paid');
  });

  it('does not enroll when a charge leaves the lifecycle unwritten', async () => {
    // `false` covers both a lifecycle already reading paid and a failed Beehiiv write.
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(setLifecycle).mockResolvedValueOnce(false);
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    const res = await fireEvent('invoice.paid', {
      customer: 'cus_123',
      amount_paid: 699,
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(res.status).toBe(200);
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid', new Set(['paid', 'canceling']));
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it('enrolls a direct-to-paid buyer whose invoice.paid already stored active', async () => {
    // invoice.paid ran first but found no Beehiiv subscriber, so checkout's write is the first.
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    setPriorState({ id: '1', subscription_status: 'active', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid', new Set(['paid']));
    // The guarded write finds no subscriber unless the premium tag has created it first.
    expect(vi.mocked(tagSubscriber).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(setLifecycle).mock.invocationCallOrder[0]
    );
    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_paid');
  });

  it('does not enroll a direct-to-paid buyer whose lifecycle already reads paid', async () => {
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    setPriorState({ id: '1', subscription_status: null, cancel_at_period_end: false });
    vi.mocked(setLifecycle).mockResolvedValueOnce(false);
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid', new Set(['paid']));
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it('does not start Paid Drip from a checkout whose subscription has already ended', async () => {
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    setPriorState({ id: '1', subscription_status: 'canceled', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'canceled',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalledWith('test@example.com', 'paid', new Set(['paid']));
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it('flags async payment failure without provisioning anything', async () => {
    await fireEvent('checkout.session.async_payment_failed', {
      id: 'cs_failed',
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'unpaid',
    });

    expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('Async payment failed'));
  });

  it('skips fulfillment when checkout session is unpaid', async () => {
    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'unpaid',
    });

    // An async payment method completed checkout but hasn't settled yet — the
    // route must defer activation entirely (no profile write, no Beehiiv routing,
    // and no subscription fetch) until checkout.session.async_payment_succeeded.
    expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
    expect(vi.mocked(stripe.subscriptions.retrieve)).not.toHaveBeenCalled();
    expect(vi.mocked(sendSubscriptionCompleted)).not.toHaveBeenCalled();
  });

  it('fulfills async payments via checkout.session.async_payment_succeeded', async () => {
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    // A profile already exists for this customer (authenticated checkout path)
    setPriorState({ id: '1', subscription_status: null });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.async_payment_succeeded', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    // The async-success event runs the same fulfillment handler as a synchronous
    // checkout — the existing profile is activated to premium.
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ plan: 'premium' })
    );
  });

  it('routes a checkout that arrives after the cancellation into the canceling sequence', async () => {
    process.env.BEEHIIV_CANCELING_AUTOMATION_ID = 'aut_test_canceling';
    process.env.BEEHIIV_PAID_AUTOMATION_ID = 'aut_test_paid';
    setPriorState({ id: '1', subscription_status: null });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'active',
      cancel_at: 1735689600,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.async_payment_succeeded', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    // It stores the flag, so the later subscription update will not see a
    // transition; the canceling sequence has to start here instead.
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ cancel_at_period_end: true })
    );
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'canceling');
    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_canceling');
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalledWith('test@example.com', 'aut_test_paid');
  });
});

describe('Idempotency on Stripe webhook re-delivery', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    maybeSingleQueue = null;
    process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_secret';
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://test.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'test-service-role-key';
    for (const key of [
      'BEEHIIV_TRIAL_AUTOMATION_ID',
      'BEEHIIV_PAID_AUTOMATION_ID',
      'BEEHIIV_TRIAL_CANCEL_AUTOMATION_ID',
      'BEEHIIV_PAID_CANCEL_AUTOMATION_ID',
      'BEEHIIV_DUNNING_AUTOMATION_ID',
      'BEEHIIV_CANCELING_AUTOMATION_ID',
    ]) {
      delete process.env[key];
    }
    setPriorState(null);
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );
  });

  function fireEvent(type: string, object: Record<string, unknown>): Promise<Response> {
    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue({
      id: `evt_${type}`,
      type,
      data: { object },
    } as unknown as Stripe.Event);
    return POST(makeRequest('valid body'));
  }

  it('skips trial enrollment when checkout re-delivers and status is unchanged', async () => {
    process.env.BEEHIIV_TRIAL_AUTOMATION_ID = 'aut_test_trial';
    // Existing profile already in 'trialing' state → this is a re-delivery
    setPriorState({ id: '1', subscription_status: 'trialing', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'trialing',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'paid',
    });

    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
    // Lifecycle write still fires (idempotent upsert)
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'trialing');
  });

  it('counts a signed-in buyer whose status another webhook already wrote', async () => {
    setPriorState({ id: '1', subscription_status: 'trialing', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'trialing',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'no_payment_required',
    });

    expect(vi.mocked(sendSubscriptionCompleted)).toHaveBeenCalledTimes(1);
  });

  it('leaves a live subscriber alone when a blocked duplicate is delivered again', async () => {
    // Lookup by the duplicate customer finds nothing; lookup by email finds the subscriber.
    queueMaybeSingle([
      null,
      {
        id: 'user-live',
        stripe_customer_id: 'cus_first',
        stripe_subscription_id: 'sub_first',
        subscription_status: 'active',
      },
    ]);
    // The first delivery cancelled it, so this one reads as canceled.
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_second',
      status: 'canceled',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    const res = await fireEvent('checkout.session.completed', {
      customer: 'cus_second',
      subscription: 'sub_second',
      payment_status: 'no_payment_required',
    });

    expect(res.status).toBe(200);
    expect(vi.mocked(stripe.customers.update)).not.toHaveBeenCalled();
    expect(vi.mocked(notifyAdmin)).not.toHaveBeenCalled();
    expect(vi.mocked(sendSubscriptionCompleted)).not.toHaveBeenCalled();
  });

  function retrieveSubscription(status: string) {
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_second',
      status,
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);
  }

  const checkoutForCustomerSecond = {
    customer: 'cus_second',
    subscription: 'sub_second',
    payment_status: 'no_payment_required',
  };

  it('does not count a checkout whose subscription has already ended', async () => {
    setPriorState({ id: '1', subscription_status: null, cancel_at_period_end: false });
    retrieveSubscription('canceled');

    await fireEvent('checkout.session.completed', checkoutForCustomerSecond);

    expect(vi.mocked(sendSubscriptionCompleted)).not.toHaveBeenCalled();
  });

  it('still links an ended subscription to an account that has never been billed', async () => {
    queueMaybeSingle([
      null,
      { id: 'user-new', stripe_customer_id: null, stripe_subscription_id: null, subscription_status: null },
    ]);
    retrieveSubscription('canceled');

    await fireEvent('checkout.session.completed', checkoutForCustomerSecond);

    expect(vi.mocked(stripe.customers.update)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(sendSubscriptionCompleted)).not.toHaveBeenCalled();
  });

  it('still links a live subscription to an account with past billing', async () => {
    queueMaybeSingle([
      null,
      {
        id: 'user-returning',
        stripe_customer_id: 'cus_first',
        stripe_subscription_id: null,
        subscription_status: 'canceled',
      },
    ]);
    retrieveSubscription('active');

    await fireEvent('checkout.session.completed', checkoutForCustomerSecond);

    expect(vi.mocked(stripe.customers.update)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(sendSubscriptionCompleted)).toHaveBeenCalledTimes(1);
  });

  it("counts a new subscription once in Analytics, under the visitor's id from checkout", async () => {
    setPriorState({ id: '1', subscription_status: null, cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'trialing',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);

    await fireEvent('checkout.session.completed', {
      customer: 'cus_123',
      subscription: 'sub_123',
      payment_status: 'no_payment_required',
      metadata: { ga_client_id: '123.456' },
    });

    expect(vi.mocked(sendSubscriptionCompleted)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(sendSubscriptionCompleted)).toHaveBeenCalledWith('123.456');
  });

  it('skips Beehiiv sync when subscription.deleted re-delivers (already canceled)', async () => {
    process.env.BEEHIIV_TRIAL_CANCEL_AUTOMATION_ID = 'aut_test_trial_cancel';
    process.env.BEEHIIV_PAID_CANCEL_AUTOMATION_ID = 'aut_test_paid_cancel';
    // Prior state already canceled — first delivery already ran
    setPriorState({ subscription_status: 'canceled', cancel_at_period_end: false });

    await fireEvent('customer.subscription.deleted', {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'canceled',
    });

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  it('skips Dunning enrollment when payment_failed re-delivers (already past_due)', async () => {
    process.env.BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning';
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });

    const res = await fireEvent('invoice.payment_failed', {
      customer: 'cus_123',
      parent: { subscription_details: { subscription: 'sub_123' } },
    });

    expect(res.status).toBe(200);
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(stripe.subscriptions.retrieve)).not.toHaveBeenCalled();
  });

  it('pins payment_failed ordering: invoice URL → Dunning enroll → DB status', async () => {
    // Regression guard for codex P1 review on PRs #800/#802:
    //   - setSubscriberCustomField MUST run before enrollInAutomation so the
    //     first dunning email renders the per-invoice URL (not portal fallback).
    //   - updateUserProfile (subscription_status='past_due') MUST run AFTER
    //     enrollInAutomation so a mid-flight timeout doesn't orphan a
    //     past_due record that never enrolled (Stripe retry would early-return
    //     on prior.status === 'past_due').
    process.env.BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning';
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });

    await fireEvent('invoice.payment_failed', {
      customer: 'cus_123',
      hosted_invoice_url: 'https://invoice.stripe.com/i/test_ordering',
    });

    const fieldOrder = vi.mocked(setSubscriberCustomField).mock.invocationCallOrder[0];
    const enrollOrder = vi.mocked(enrollInAutomation).mock.invocationCallOrder[0];
    const profileOrder = vi.mocked(updateUserProfile).mock.invocationCallOrder.at(-1) ?? 0;

    expect(fieldOrder).toBeLessThan(enrollOrder);
    expect(enrollOrder).toBeLessThan(profileOrder);
  });

  const finalRetryInvoice = {
    id: 'in_final_retry',
    customer: 'cus_123',
    hosted_invoice_url: 'https://invoice.stripe.com/i/test_final_retry',
    parent: { subscription_details: { subscription: 'sub_123' } },
  };

  // 'canceled': the deletion was handled first. 'trialing': this event was, so only Stripe knows it ended.
  it.each(['canceled', 'trialing'])(
    'leaves an ended subscriber alone on the final failed retry (stored status %s)',
    async (storedStatus) => {
      process.env.BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning';
      setPriorState({ subscription_status: storedStatus, cancel_at_period_end: false });
      vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
        id: 'sub_123',
        status: 'canceled',
      } as unknown as Stripe.Response<Stripe.Subscription>);

      const res = await fireEvent('invoice.payment_failed', finalRetryInvoice);

      expect(res.status).toBe(200);
      expect(vi.mocked(stripe.subscriptions.retrieve)).toHaveBeenCalledWith('sub_123');
      expect(vi.mocked(setSubscriberCustomField)).not.toHaveBeenCalled();
      expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
      expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
      expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
    }
  );

  it('asks Stripe to retry, changing nothing, when the subscription lookup fails', async () => {
    process.env.BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning';
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockRejectedValueOnce(new Error('connection reset'));

    const res = await fireEvent('invoice.payment_failed', finalRetryInvoice);

    expect(res.status).toBe(500);
    expect(vi.mocked(setSubscriberCustomField)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
    expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
  });

  it('still routes past_due when the failed invoice belongs to a live subscription', async () => {
    process.env.BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning';
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_123',
      status: 'past_due',
      cancel_at: null,
      cancel_at_period_end: false,
    } as unknown as Stripe.Response<Stripe.Subscription>);
    vi.mocked(stripe.invoices.retrieve).mockResolvedValueOnce({
      id: 'in_final_retry',
      status: 'open',
    } as unknown as Stripe.Response<Stripe.Invoice>);

    await fireEvent('invoice.payment_failed', finalRetryInvoice);

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'past_due');
    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_dunning');
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(expect.anything(), 'cus_123', {
      subscription_status: 'past_due',
    });
  });
});

describe('Past-due cancellation', () => {
  const PERIOD_END_BEFORE = 1798761600; // 2027-01-01
  const PERIOD_END_AFTER = 1801440000; // 2027-02-01
  const RENEWAL = 'in_renewal';
  const GUARD = new Set(['canceling']);

  interface FakeInvoice {
    id: string;
    status: string;
  }

  // Live Stripe state behind the doubles. Every read returns a copy, so an object the handler
  // already holds never changes under it.
  let live: {
    subscription: Record<string, unknown> & { items: { data: Array<{ current_period_end: number }> } };
    invoices: Map<string, FakeInvoice>;
    voidAttempts: string[];
    keepPastDueOnVoid: boolean;
    withdrawOnVoid: boolean;
    voidError: Error | null;
  };

  function subscription(overrides: Record<string, unknown> = {}) {
    return {
      id: 'sub_123',
      customer: 'cus_123',
      status: 'past_due',
      cancel_at: 1798761600,
      cancel_at_period_end: false,
      latest_invoice: RENEWAL,
      items: { data: [{ current_period_end: PERIOD_END_BEFORE }] },
      ...overrides,
    };
  }

  function setLive(sub: ReturnType<typeof subscription>, invoices: FakeInvoice[] = [{ id: RENEWAL, status: 'open' }]) {
    live.subscription = structuredClone(sub);
    live.invoices = new Map(invoices.map((inv) => [inv.id, { ...inv }]));
  }

  beforeEach(() => {
    vi.clearAllMocks();
    maybeSingleQueue = null;
    process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_secret';
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://test.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'test-service-role-key';
    for (const key of [
      'BEEHIIV_TRIAL_AUTOMATION_ID',
      'BEEHIIV_PAID_AUTOMATION_ID',
      'BEEHIIV_TRIAL_CANCEL_AUTOMATION_ID',
      'BEEHIIV_PAID_CANCEL_AUTOMATION_ID',
      'BEEHIIV_DUNNING_AUTOMATION_ID',
      'BEEHIIV_CANCELING_AUTOMATION_ID',
    ]) {
      delete process.env[key];
    }
    process.env.BEEHIIV_CANCELING_AUTOMATION_ID = 'aut_test_canceling';
    process.env.BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning';
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );

    live = {
      subscription: subscription(),
      invoices: new Map(),
      voidAttempts: [],
      keepPastDueOnVoid: false,
      withdrawOnVoid: false,
      voidError: null,
    };
    setLive(subscription());

    vi.mocked(stripe.subscriptions.retrieve).mockImplementation((async (id: string) => {
      if (id !== live.subscription.id) throw new Error(`No such subscription: '${id}'`);
      return structuredClone(live.subscription);
    }) as unknown as typeof stripe.subscriptions.retrieve);
    vi.mocked(stripe.invoices.retrieve).mockImplementation((async (id: string) => {
      const invoice = live.invoices.get(id);
      if (!invoice) throw new Error(`No such invoice: '${id}'`);
      return { ...invoice };
    }) as unknown as typeof stripe.invoices.retrieve);
    vi.mocked(stripe.invoices.voidInvoice).mockImplementation((async (id: string) => {
      live.voidAttempts.push(id);
      if (live.voidError) throw live.voidError;
      const invoice = live.invoices.get(id);
      if (!invoice) throw new Error(`No such invoice: '${id}'`);
      if (invoice.status !== 'open' && invoice.status !== 'uncollectible') {
        throw new Error(`You can only void open or uncollectible invoices (this one is ${invoice.status})`);
      }
      invoice.status = 'void';
      const latest = live.subscription.latest_invoice as string | { id: string } | null;
      if ((typeof latest === 'string' ? latest : latest?.id) === id) {
        if (!live.keepPastDueOnVoid) live.subscription.status = 'active';
        if (live.withdrawOnVoid) {
          live.subscription.cancel_at = null;
          live.subscription.cancel_at_period_end = false;
        }
        live.subscription.items.data[0].current_period_end = PERIOD_END_AFTER;
      }
      return { ...invoice };
    }) as unknown as typeof stripe.invoices.voidInvoice);

    // The stored profile: updateUserProfile writes the row getPriorState reads.
    vi.mocked(updateUserProfile).mockImplementation(async (_client, _customerId, updates) => {
      priorStateRow = { ...priorStateRow, ...updates };
      return [{ id: '1' }];
    });
    vi.mocked(extractPeriodEnd).mockImplementation((sub) =>
      new Date(sub.items.data[0].current_period_end * 1000).toISOString()
    );
  });

  afterEach(() => {
    vi.mocked(updateUserProfile).mockResolvedValue([{ id: '1' }]);
    vi.mocked(extractPeriodEnd).mockImplementation(() => new Date().toISOString());
    vi.mocked(stripe.subscriptions.retrieve).mockReset();
    vi.mocked(stripe.invoices.retrieve).mockReset();
    vi.mocked(stripe.invoices.voidInvoice).mockReset();
    delete process.env.BEEHIIV_CANCELING_AUTOMATION_ID;
    delete process.env.BEEHIIV_DUNNING_AUTOMATION_ID;
    setPriorState(null);
  });

  function fireEvent(type: string, object: Record<string, unknown>): Promise<Response> {
    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue({
      id: `evt_${type}`,
      type,
      data: { object },
    } as unknown as Stripe.Event);
    return POST(makeRequest('valid body'));
  }

  function fireUpdate(): Promise<Response> {
    return fireEvent('customer.subscription.updated', subscription());
  }

  function expectGuardedCancelingOnce() {
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'canceling', GUARD);
    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(enrollInAutomation)).toHaveBeenCalledWith('test@example.com', 'aut_test_canceling');
  }

  it.each([
    ['cancel_at alone', { cancel_at: 1798761600, cancel_at_period_end: false }],
    ['cancel_at_period_end', { cancel_at: null, cancel_at_period_end: true }],
  ])('voids the failed renewal and routes canceling when scheduled through %s', async (_, schedule) => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    setLive(subscription(schedule));

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expect(live.invoices.get(RENEWAL)?.status).toBe('void');
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(expect.anything(), 'cus_123', {
      stripe_subscription_id: 'sub_123',
      subscription_status: 'active',
      plan: 'premium',
      subscription_period_end: '2027-02-01T00:00:00.000Z',
      cancel_at_period_end: true,
    });
    expectGuardedCancelingOnce();
  });

  it('routes canceling through the guard after a void even when the stored status is still active', async () => {
    // The update that stored past_due has not been handled yet.
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expectGuardedCancelingOnce();
  });

  it('routes a canceller Stripe still reports past_due although nothing was voided', async () => {
    // An older bill keeps the subscription past_due; the failure handler stood down, so nothing stored past_due.
    setPriorState({ subscription_status: 'active', cancel_at_period_end: true });
    setLive(subscription(), [{ id: RENEWAL, status: 'void' }]);

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([]);
    expectGuardedCancelingOnce();
  });

  it('does not route a canceling trial whose stored status is past_due', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    setLive(subscription({ status: 'trialing' }));

    await fireUpdate();

    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('stores the status Stripe reports when the subscription stays past_due after the void', async () => {
    // The cancellation was stored before the renewal failed, and an older bill keeps it past_due.
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: true });
    live.keepPastDueOnVoid = true;

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expect(vi.mocked(updateUserProfile)).toHaveBeenCalledWith(
      expect.anything(),
      'cus_123',
      expect.objectContaining({ subscription_status: 'past_due', cancel_at_period_end: true })
    );
    expectGuardedCancelingOnce();
  });

  it('voids and routes once when the same update is delivered twice', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });

    const first = await fireUpdate();
    const rowAfterFirst = { ...priorStateRow };
    const second = await fireUpdate();

    expect(first.status).toBe(200);
    expect(second.status).toBe(200);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expectGuardedCancelingOnce();
    expect(priorStateRow).toEqual(rowAfterFirst);
  });

  it('finishes the routing on the retry when the profile write fails after the void', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    vi.mocked(updateUserProfile).mockRejectedValueOnce(new Error('connection reset'));

    const first = await fireUpdate();

    expect(first.status).toBe(500);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();

    const second = await fireUpdate();

    expect(second.status).toBe(200);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expectGuardedCancelingOnce();
  });

  it('leaves a paying subscriber who cancels to the existing canceling route', async () => {
    setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    setLive(subscription({ status: 'active' }));

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([]);
    expect(vi.mocked(stripe.invoices.retrieve)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'canceling');
  });

  it('voids nothing for a past-due subscriber with no cancellation scheduled', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    setLive(subscription({ cancel_at: null, cancel_at_period_end: false }));

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([]);
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('decides from the live subscription, not the event payload', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    // The event says canceling; Stripe now says the cancellation was withdrawn.
    setLive(subscription({ cancel_at: null, cancel_at_period_end: false }));

    const res = await fireEvent('customer.subscription.updated', subscription());

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([]);
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it.each(['paid', 'void', 'uncollectible'])(
    'does not void a latest invoice that is %s, and still routes canceling',
    async (status) => {
      setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
      setLive(subscription(), [{ id: RENEWAL, status }]);

      const res = await fireUpdate();

      expect(res.status).toBe(200);
      expect(live.voidAttempts).toEqual([]);
      expect(live.invoices.get(RENEWAL)?.status).toBe(status);
      expectGuardedCancelingOnce();
    }
  );

  it('reads an expanded latest invoice live, by its id', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    setLive(subscription({ latest_invoice: { id: 'in_x', status: 'open' } }), [{ id: 'in_x', status: 'paid' }]);

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(vi.mocked(stripe.invoices.retrieve)).toHaveBeenCalledWith('in_x');
    expect(live.voidAttempts).toEqual([]);
  });

  it('makes no invoice call when the subscription has no latest invoice', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    setLive(subscription({ latest_invoice: null }));

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(vi.mocked(stripe.invoices.retrieve)).not.toHaveBeenCalled();
    expect(vi.mocked(stripe.invoices.voidInvoice)).not.toHaveBeenCalled();
  });

  it('voids nothing for a trial that cancels', async () => {
    setPriorState({ subscription_status: 'trialing', cancel_at_period_end: false });
    setLive(subscription({ status: 'trialing' }));

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([]);
  });

  it('asks Stripe to retry, writing nothing, when the void fails', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    live.voidError = new Error('connection reset');

    const res = await fireUpdate();

    expect(res.status).toBe(500);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('routes nothing when the cancellation is withdrawn while the void runs', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    live.withdrawOnVoid = true;

    const res = await fireUpdate();

    expect(res.status).toBe(200);
    expect(live.voidAttempts).toEqual([RENEWAL]);
    expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
  });

  it('routes paid when a stored cancellation is withdrawn while the void runs', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: true });
    live.withdrawOnVoid = true;

    await fireUpdate();

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'paid');
  });

  it('does not enroll when Beehiiv refuses the lifecycle write', async () => {
    setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false });
    vi.mocked(setLifecycle).mockResolvedValueOnce(false);

    await fireUpdate();

    expect(vi.mocked(setLifecycle)).toHaveBeenCalledWith('test@example.com', 'canceling', GUARD);
    expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
  });

  describe('a payment failure for a canceller', () => {
    const failedRenewal = {
      id: RENEWAL,
      customer: 'cus_123',
      hosted_invoice_url: 'https://invoice.stripe.com/i/test_renewal',
      parent: { subscription_details: { subscription: 'sub_123' } },
    };

    function expectNoDunning(res: Response) {
      expect(res.status).toBe(200);
      expect(vi.mocked(setSubscriberCustomField)).not.toHaveBeenCalled();
      expect(vi.mocked(setLifecycle)).not.toHaveBeenCalled();
      expect(vi.mocked(enrollInAutomation)).not.toHaveBeenCalled();
      expect(vi.mocked(updateUserProfile)).not.toHaveBeenCalled();
    }

    beforeEach(() => {
      // A stored past_due would return at the re-delivery check before the cancellation and invoice-status checks run.
      setPriorState({ subscription_status: 'active', cancel_at_period_end: false });
    });

    it('sends no Dunning after the bill was voided', async () => {
      setLive(subscription({ status: 'active' }), [{ id: RENEWAL, status: 'void' }]);

      expectNoDunning(await fireEvent('invoice.payment_failed', failedRenewal));
      expect(vi.mocked(stripe.subscriptions.retrieve)).toHaveBeenCalledWith('sub_123');
    });

    it('sends no Dunning when the failure is handled before the cancellation update', async () => {
      setLive(subscription(), [{ id: RENEWAL, status: 'open' }]);

      expectNoDunning(await fireEvent('invoice.payment_failed', failedRenewal));
      expect(vi.mocked(stripe.invoices.retrieve)).not.toHaveBeenCalled();
    });

    it.each(['void', 'paid', 'uncollectible'])(
      'sends no Dunning for a %s bill on a subscription not set to cancel',
      async (status) => {
        setLive(subscription({ status: 'active', cancel_at: null, cancel_at_period_end: false }), [
          { id: RENEWAL, status },
        ]);

        expectNoDunning(await fireEvent('invoice.payment_failed', failedRenewal));
        expect(vi.mocked(stripe.invoices.retrieve)).toHaveBeenCalledWith(RENEWAL);
      }
    );
  });
});

describe('Set-password email failure alerts an admin', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    maybeSingleQueue = null;
    process.env.STRIPE_WEBHOOK_SECRET = 'whsec_test_secret';
    process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://test.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'test-service-role-key';
    setPriorState(null);
    setGenerateLinkHashedToken('test-hashed-token');
    vi.mocked(headers).mockResolvedValue(
      new Map([['stripe-signature', 'sig_valid']]) as unknown as Awaited<ReturnType<typeof headers>>
    );
  });

  // New anonymous checkout: no profile by customer-id, none by email → the
  // route creates a user and tries to send the set-password email.
  function fireNewSignup(sessionOverrides: Record<string, unknown> = {}): Promise<Response> {
    queueMaybeSingle([null, null]);
    vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
      id: 'sub_new',
      status: 'active',
      cancel_at: null,
      cancel_at_period_end: false,
      items: { data: [{ current_period_end: 1735689600 }] },
    } as unknown as Stripe.Response<Stripe.Subscription>);
    vi.mocked(stripe.webhooks.constructEvent).mockReturnValue({
      id: 'evt_new_signup',
      type: 'checkout.session.completed',
      data: {
        object: {
          id: 'cs_new',
          customer: 'cus_new',
          subscription: 'sub_new',
          payment_status: 'paid',
          ...sessionOverrides,
        },
      },
    } as unknown as Stripe.Event);
    return POST(makeRequest('valid body'));
  }

  it('counts a brand-new guest who pays straight away', async () => {
    await fireNewSignup();

    expect(vi.mocked(sendSubscriptionCompleted)).toHaveBeenCalledTimes(1);
  });

  it('alerts admin and returns 200 when the set-password email send fails', async () => {
    vi.mocked(sendPasswordSetupEmail).mockResolvedValueOnce(false);

    const res = await fireNewSignup();

    expect(res.status).toBe(200);
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('Set-password email FAILED'));
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('email send failed'));
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('test@example.com'));
  });

  it('does not alert when the set-password email sends successfully', async () => {
    vi.mocked(sendPasswordSetupEmail).mockResolvedValueOnce(true);

    const res = await fireNewSignup();

    expect(res.status).toBe(200);
    expect(vi.mocked(sendPasswordSetupEmail)).toHaveBeenCalled();
    expect(vi.mocked(notifyAdmin)).not.toHaveBeenCalledWith(expect.stringContaining('Set-password email FAILED'));
  });

  it('emails a set-password link through /auth/confirm, which does not redeem on GET', async () => {
    vi.mocked(sendPasswordSetupEmail).mockResolvedValueOnce(true);

    await fireNewSignup();

    const [, setupUrl] = vi.mocked(sendPasswordSetupEmail).mock.calls.at(-1)!;
    expect(setupUrl).toContain('/auth/confirm?token_hash=test-hashed-token&type=recovery&next=/reset-password');
    expect(setupUrl).not.toContain('/auth/callback');
  });

  it('alerts admin and returns 200 when the set-password email throws', async () => {
    vi.mocked(sendPasswordSetupEmail).mockRejectedValueOnce(new Error('Resend unavailable'));

    const res = await fireNewSignup();

    expect(res.status).toBe(200);
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('Set-password email FAILED'));
  });

  it('alerts admin and returns 200 when no setup link can be generated', async () => {
    setGenerateLinkHashedToken(null);

    const res = await fireNewSignup();

    expect(res.status).toBe(200);
    expect(vi.mocked(sendPasswordSetupEmail)).not.toHaveBeenCalled();
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('Set-password email FAILED'));
    expect(vi.mocked(notifyAdmin)).toHaveBeenCalledWith(expect.stringContaining('no setup link generated'));
  });

  describe('marking the account this checkout created', () => {
    const TEAM_PATH = '/teams/11111111-1111-1111-1111-111111111111';

    it('flags it as an anonymous-checkout account when creating it', async () => {
      await fireNewSignup();

      expect(mockCreateUser).toHaveBeenCalledWith(
        expect.objectContaining({ email: 'test@example.com', app_metadata: { anonymous_checkout: true } })
      );
    });

    it('marks it after the set-password email, with the session and the tapped team', async () => {
      await fireNewSignup({ metadata: { anonymous_checkout: 'true', return_to: TEAM_PATH } });

      expect(mockUpdateUserById).toHaveBeenCalledTimes(1);
      expect(mockUpdateUserById).toHaveBeenCalledWith('new-user-id', {
        app_metadata: { checkout_session_id: 'cs_new', return_to: TEAM_PATH },
      });
      expect(vi.mocked(sendPasswordSetupEmail).mock.invocationCallOrder[0]).toBeLessThan(
        mockUpdateUserById.mock.invocationCallOrder[0]
      );
    });

    it('marks it when the email send fails', async () => {
      vi.mocked(sendPasswordSetupEmail).mockResolvedValueOnce(false);

      await fireNewSignup();

      expect(mockUpdateUserById).toHaveBeenCalledWith('new-user-id', {
        app_metadata: { checkout_session_id: 'cs_new' },
      });
    });

    it('marks it when the email attempt throws', async () => {
      vi.mocked(sendPasswordSetupEmail).mockRejectedValueOnce(new Error('resend down'));

      await fireNewSignup();

      expect(mockUpdateUserById).toHaveBeenCalledTimes(1);
    });

    it('marks it when no setup link could be generated', async () => {
      setGenerateLinkHashedToken(null);

      await fireNewSignup();

      expect(mockUpdateUserById).toHaveBeenCalledTimes(1);
    });

    it('leaves out a stored path that is not a team page', async () => {
      await fireNewSignup({ metadata: { anonymous_checkout: 'true', return_to: '//evil.example' } });

      expect(mockUpdateUserById).toHaveBeenCalledWith('new-user-id', {
        app_metadata: { checkout_session_id: 'cs_new' },
      });
    });

    it('still answers 200 when the mark cannot be written, so Stripe does not retry', async () => {
      mockUpdateUserById.mockResolvedValueOnce({ data: { user: null }, error: { code: 'unexpected_failure' } });
      vi.spyOn(console, 'error').mockImplementation(() => {});

      const res = await fireNewSignup();

      expect(res.status).toBe(200);
      vi.mocked(console.error).mockRestore();
    });

    it.each<[string, Array<Record<string, unknown> | null>, string]>([
      ['a signed-in checkout', [{ id: 'user-1', subscription_status: null }], 'active'],
      [
        'a checkout linked to an existing account',
        [null, { id: 'user-2', stripe_customer_id: null, stripe_subscription_id: null, subscription_status: null }],
        'active',
      ],
      [
        'a blocked second trial',
        [
          null,
          { id: 'user-3', stripe_customer_id: 'cus_old', stripe_subscription_id: null, subscription_status: 'active' },
        ],
        'trialing',
      ],
      [
        'a re-delivered blocked checkout',
        [
          null,
          { id: 'user-3', stripe_customer_id: 'cus_old', stripe_subscription_id: null, subscription_status: 'active' },
        ],
        'canceled',
      ],
    ])('marks nothing on %s', async (_name, rows, status) => {
      queueMaybeSingle(rows);
      vi.mocked(stripe.subscriptions.retrieve).mockResolvedValueOnce({
        id: 'sub_new',
        status,
        cancel_at: null,
        cancel_at_period_end: false,
        items: { data: [{ current_period_end: 1735689600 }] },
      } as unknown as Stripe.Response<Stripe.Subscription>);
      vi.mocked(stripe.webhooks.constructEvent).mockReturnValue({
        id: 'evt_other',
        type: 'checkout.session.completed',
        data: { object: { id: 'cs_new', customer: 'cus_new', subscription: 'sub_new', payment_status: 'paid' } },
      } as unknown as Stripe.Event);

      await POST(makeRequest('valid body'));

      expect(mockUpdateUserById).not.toHaveBeenCalled();
    });
  });
});
