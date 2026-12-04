/**
 * Beehiiv API client for managing subscriber tiers.
 *
 * Used by the Stripe webhook to set subscribers as "premium" or "free"
 * so the Beehiiv welcome automation can gate pitch emails.
 *
 * Uses Beehiiv's native `tier` field (not tags or custom fields).
 * Docs: https://developers.beehiiv.com/api-reference/subscriptions/put
 */

const BEEHIIV_API_URL = 'https://api.beehiiv.com/v2';

function getConfig() {
  const apiKey = process.env.BEEHIIV_API_KEY;
  const pubId = process.env.BEEHIIV_PUBLICATION_ID;
  return { apiKey, pubId };
}

/**
 * Look a Beehiiv subscriber up by email, keeping the HTTP status so a caller
 * can tell "not found" (404) from a lookup that failed. `lifecycle` is read
 * only when `withCustomFields` asks Beehiiv to include custom fields.
 */
async function lookupSubscriber(
  email: string,
  withCustomFields = false
): Promise<{ status: number; id: string | null; lifecycle: string | null }> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId) return { status: 0, id: null, lifecycle: null };

  const expand = withCustomFields ? '?expand[]=custom_fields' : '';
  const resp = await fetch(
    `${BEEHIIV_API_URL}/publications/${pubId}/subscriptions/by_email/${encodeURIComponent(email)}${expand}`,
    {
      headers: { Authorization: `Bearer ${apiKey}` },
    }
  );

  if (!resp.ok) {
    console.warn(`[beehiiv] Subscriber lookup failed (${resp.status})`);
    return { status: resp.status, id: null, lifecycle: null };
  }

  const data = await resp.json();
  const fields: { name?: string; value?: unknown }[] = data.data?.custom_fields ?? [];
  const lifecycle = fields.find((f) => f.name === 'lifecycle')?.value;
  return {
    status: resp.status,
    id: data.data?.id ?? null,
    lifecycle: typeof lifecycle === 'string' ? lifecycle : null,
  };
}

/**
 * Find a Beehiiv subscriber by email. Returns null when not found or when the lookup failed.
 */
async function findSubscriberId(email: string): Promise<string | null> {
  return (await lookupSubscriber(email)).id;
}

/**
 * Set a subscriber's tier in Beehiiv ("premium" or "free").
 * If the subscriber doesn't exist, creates them with the given tier.
 */
export async function setSubscriberTier(email: string, tier: 'premium' | 'free'): Promise<boolean> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId) {
    console.warn('[beehiiv] API key or publication ID not configured, skipping');
    return false;
  }

  try {
    const subscriberId = await findSubscriberId(email);

    if (subscriberId) {
      // Subscriber exists — update tier
      const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions/${subscriberId}`, {
        method: 'PUT',
        headers: {
          Authorization: `Bearer ${apiKey}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ tier }),
      });

      if (!resp.ok) {
        const body = await resp.text();
        console.warn(`[beehiiv] Tier update failed (${resp.status}): ${body}`);
        return false;
      }
    } else {
      // Subscriber doesn't exist — create with tier
      const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${apiKey}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ email, tier }),
      });

      if (!resp.ok) {
        const body = await resp.text();
        console.warn(`[beehiiv] Subscriber creation failed (${resp.status}): ${body}`);
        return false;
      }
    }

    console.log(`[beehiiv] Set subscriber tier to "${tier}"`);
    return true;
  } catch (err) {
    console.error(`[beehiiv] Error setting subscriber tier: ${err}`);
    return false;
  }
}

/**
 * Tag subscriber as premium in Beehiiv.
 */
export async function tagSubscriber(email: string): Promise<boolean> {
  return setSubscriberTier(email, 'premium');
}

/**
 * Remove premium status from subscriber in Beehiiv.
 */
export async function untagSubscriber(email: string): Promise<boolean> {
  return setSubscriberTier(email, 'free');
}

/**
 * Funnel stage. Written by the Stripe webhook, by the report-card and
 * newsletter routes (`lead` only), and by the report-card sequence's last
 * step (`free_drip`). Beehiiv automations route on this field; do not edit in
 * the Beehiiv UI. Spec: docs/superpowers/specs/2026-05-17-lifecycle-automation-flow.md
 */
export type Lifecycle =
  | 'lead'
  | 'free_drip'
  | 'trialing'
  | 'past_due'
  | 'canceling'
  | 'paid'
  | 'trial_canceled'
  | 'paid_canceled';

/** Lifecycles of someone who has Premium now; theirs must not be overwritten with `lead`. */
const CUSTOMER_LIFECYCLES: ReadonlySet<string> = new Set<Lifecycle>(['trialing', 'past_due', 'canceling', 'paid']);

/**
 * Set the `lifecycle` custom field on an existing Beehiiv subscriber.
 * No-op if the subscriber doesn't exist yet — the caller is responsible
 * for ensuring subscription (via tagSubscriber or subscribeFreeLead) first.
 * With `unlessAlready`, a subscriber whose current lifecycle is in it is left
 * as is. Returns true only when the field was written.
 */
export async function setLifecycle(
  email: string,
  lifecycle: Lifecycle,
  unlessAlready?: ReadonlySet<string>
): Promise<boolean> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId) {
    console.warn('[beehiiv] API key or publication ID not configured, skipping setLifecycle');
    return false;
  }

  try {
    const lookup = await lookupSubscriber(email, unlessAlready !== undefined);
    if (!lookup.id) {
      console.warn(`[beehiiv] setLifecycle: no subscriber found for ${email}`);
      return false;
    }
    if (unlessAlready && lookup.lifecycle !== null && unlessAlready.has(lookup.lifecycle)) {
      console.log(`[beehiiv] Lifecycle already "${lookup.lifecycle}", left as is`);
      return false;
    }

    const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions/${lookup.id}`, {
      method: 'PUT',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        custom_fields: [{ name: 'lifecycle', value: lifecycle }],
      }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      console.warn(`[beehiiv] setLifecycle failed (${resp.status}): ${body}`);
      return false;
    }

    console.log(`[beehiiv] Set lifecycle="${lifecycle}"`);
    return true;
  } catch (err) {
    console.error(`[beehiiv] Error setting lifecycle: ${err}`);
    return false;
  }
}

/**
 * Write a single arbitrary custom field on an existing Beehiiv subscriber.
 * Use for non-lifecycle fields like `last_failed_invoice_url`. Returns false
 * if the subscriber doesn't exist or the write fails. Non-fatal — callers
 * log and continue.
 */
export async function setSubscriberCustomField(email: string, fieldName: string, value: string): Promise<boolean> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId) {
    console.warn(`[beehiiv] API key or publication ID not configured, skipping ${fieldName}`);
    return false;
  }

  try {
    const subscriberId = await findSubscriberId(email);
    if (!subscriberId) {
      console.warn(`[beehiiv] setSubscriberCustomField: no subscriber found for ${email}`);
      return false;
    }

    const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions/${subscriberId}`, {
      method: 'PUT',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        custom_fields: [{ name: fieldName, value }],
      }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      console.warn(`[beehiiv] setSubscriberCustomField(${fieldName}) failed (${resp.status}): ${body}`);
      return false;
    }

    console.log(`[beehiiv] Set ${fieldName}`);
    return true;
  } catch (err) {
    console.error(`[beehiiv] Error setting ${fieldName}: ${err}`);
    return false;
  }
}

export interface ReportCardLeadAttrs {
  teamName?: string | null;
  clubName?: string | null;
  state?: string | null;
  ageGroup?: string | null;
  gender?: string | null;
  role?: string | null;
}

/**
 * Subscribe a report-card lead to Beehiiv as a free-tier subscriber.
 *
 * Sets utm_source=report-card and custom fields so the welcome automation
 * can branch on source and personalize Day 2+ emails with team details.
 * Creates the subscriber only when the lookup answers 404; updates the custom
 * fields of one Beehiiv already holds (returning visitor). A current customer
 * keeps their lifecycle, and the result says so, so the caller can keep them
 * out of the lead sequence.
 */
export async function subscribeFreeLead(
  email: string,
  attrs: ReportCardLeadAttrs = {}
): Promise<'lead' | 'customer' | 'failed'> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId) {
    console.warn('[beehiiv] API key or publication ID not configured, skipping report-card sync');
    return 'failed';
  }

  const customFields = [
    { name: 'source', value: 'report-card' },
    { name: 'lifecycle', value: 'lead' },
    { name: 'team_name', value: attrs.teamName ?? '' },
    { name: 'club_name', value: attrs.clubName ?? '' },
    { name: 'state', value: attrs.state ?? '' },
    { name: 'age_group', value: attrs.ageGroup ?? '' },
    { name: 'gender', value: attrs.gender ?? '' },
    { name: 'role', value: attrs.role ?? '' },
  ].filter((f) => f.value !== '');

  try {
    const lookup = await lookupSubscriber(email, true);
    const customer = lookup.lifecycle !== null && CUSTOMER_LIFECYCLES.has(lookup.lifecycle);

    if (lookup.id) {
      const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions/${lookup.id}`, {
        method: 'PUT',
        headers: {
          Authorization: `Bearer ${apiKey}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          custom_fields: customer ? customFields.filter((f) => f.name !== 'lifecycle') : customFields,
        }),
      });

      if (!resp.ok) {
        const body = await resp.text();
        console.warn(`[beehiiv] Report-card custom fields update failed (${resp.status}): ${body}`);
        return 'failed';
      }
    } else if (lookup.status !== 404) {
      return 'failed';
    } else {
      const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${apiKey}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          email,
          tier: 'free',
          utm_source: 'report-card',
          reactivate_existing: false,
          send_welcome_email: false,
          custom_fields: customFields,
        }),
      });

      if (!resp.ok) {
        const body = await resp.text();
        console.warn(`[beehiiv] Report-card subscribe failed (${resp.status}): ${body}`);
        return 'failed';
      }
    }

    console.log(`[beehiiv] Synced report-card lead (${attrs.teamName ?? 'unknown team'})`);
    return customer ? 'customer' : 'lead';
  } catch (err) {
    console.error(`[beehiiv] Error syncing report-card lead: ${err}`);
    return 'failed';
  }
}

/**
 * Add a newsletter signup to Beehiiv as a free lead, enrolling it in no
 * automation. Creates the subscriber only when the lookup answers 404, because Beehiiv documents its create as able to update an
 * email it already holds, which would reset a customer's lifecycle to `lead`.
 */
export async function subscribeNewsletterSignup(email: string): Promise<boolean> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId) {
    console.warn('[beehiiv] API key or publication ID not configured, skipping newsletter sync');
    return false;
  }

  try {
    const { status, id } = await lookupSubscriber(email);
    if (id) {
      console.log('[beehiiv] Newsletter signup already subscribed, left unchanged');
      return true;
    }
    if (status !== 404) return false;

    const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/subscriptions`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        email,
        tier: 'free',
        utm_source: 'newsletter',
        reactivate_existing: false,
        send_welcome_email: false,
        custom_fields: [
          { name: 'source', value: 'newsletter' },
          { name: 'lifecycle', value: 'lead' },
        ],
      }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      console.warn(`[beehiiv] Newsletter subscribe failed (${resp.status}): ${body}`);
      return false;
    }

    console.log('[beehiiv] Synced newsletter signup');
    return true;
  } catch (err) {
    console.error(`[beehiiv] Error syncing newsletter signup: ${err}`);
    return false;
  }
}

/**
 * Enroll an email in a Beehiiv automation via the automation-journey API.
 *
 * Works for both new and existing subscribers.
 *
 * The target automation must have an "Add by API" trigger enabled in
 * Beehiiv. Silently no-ops if API credentials or the automation ID are
 * not configured.
 */
export async function enrollInAutomation(email: string, automationId: string): Promise<boolean> {
  const { apiKey, pubId } = getConfig();
  if (!apiKey || !pubId || !automationId) return false;

  try {
    const resp = await fetch(`${BEEHIIV_API_URL}/publications/${pubId}/automations/${automationId}/journeys`, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${apiKey}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ email }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      console.warn(`[beehiiv] Automation enrollment failed (${resp.status}): ${body}`);
      return false;
    }

    console.log(`[beehiiv] Enrolled email in automation ${automationId}`);
    return true;
  } catch (err) {
    console.error(`[beehiiv] Error enrolling in automation: ${err}`);
    return false;
  }
}
