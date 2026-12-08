---
status: done
---

# Plan: Void a past-due subscriber's open invoice when they cancel

## As built

Where the build departed from the steps below, and why:

- **Names.** The guard set is a module constant, `ALREADY_CANCELING`, beside `ALREADY_PAID` and `PAYING_LIFECYCLES`, not an inline `new Set`. In `handleSubscriptionUpdated` the first retrieve is `fetched` and the post-void re-fetch is `current`.
- **Wider routing condition (code review).** The new branch reads `canceling && status !== 'trialing' && (voided || status === 'past_due' || prior.status === 'past_due')`.
  - **Live `past_due` term.** It routes a canceller Stripe still reports past due when nothing was voided. A typical case is an older unsettled bill whose stored status is still `active`, because the failure handler stood down.
  - **Trial guard.** It keeps a stale stored `past_due` from routing a trial. The app cannot reach that state today; the guard is insurance.
- **Complaint triage (docs).** `canceled_at` moves when a pending cancellation is edited, so the skill treats it only as an upper bound on the first request. It settles the order when it is earlier than the invoice. Otherwise the skill reads `previous_attributes` on the `customer.subscription.updated` event (last 30 days), or reports that the order cannot be established.
- **Escalated to the owner, not built here:**
  - a cancellation withdrawn between the failure and update deliveries leaves Dunning unsent;
  - one free period per subscription across reactivations would need stored waiver state.

## Context

The Customer Portal cancels at the end of the billing period (`mode: at_period_end`, `proration_behavior: none`, read live 2026-12-08). That suits a paying customer. It goes wrong for one whose renewal has already failed:

1. The renewal invoice is issued and the card declines, so the subscription goes `past_due`.
2. The customer cancels in the portal, and Stripe sets `cancel_at` to the end of the period that unpaid invoice opened.
3. Nothing voids the invoice. Stripe keeps retrying it until the cancel date, and the customer keeps getting "payment failed" notices for a service they already quit.

A customer email on 2026-12-08 raised this. That customer cancelled four days after a declined renewal, and the invoice had been retried four times.

Stripe has no setting that voids earlier invoices on cancellation (Stripe docs search, 2026-12-08), so the fix belongs in the webhook. When the live subscription is `past_due`, has a cancellation scheduled, and its latest invoice is still `open`, void that invoice. A paying (`active`) customer's end-of-period cancellation is unchanged.

Owner decisions (2026-12-08):
- **Access:** void the bill only. The customer keeps Premium until the cancel date they picked.
  - Voiding the most recent invoice makes Stripe recompute the subscription's status. It walks back from the newest invoice to the oldest, and the first `paid` or `uncollectible` invoice makes the subscription `active` (docs.stripe.com/billing/invoices/subscription, "Void the most recent invoice").
  - So the subscription becomes `active` whenever the previous invoice was paid. It stays non-active only if an earlier invoice is also unsettled; then the stored status is whatever Stripe reports.
  - Cost: at most one free period per past-due canceller. The owner accepted it.
- **Emails:** move the Beehiiv lifecycle to `canceling` in the same step. Today the canceling route requires `status === 'active'`, so a past-due canceller stays `past_due` in Beehiiv, and the Dunning ("update your card") emails gate on that.
- **People already stuck:** no code. After deploy, the agent lists them read-only and the owner voids their invoices in the Stripe Dashboard. That cleanup is separate from verifying this change.

## Pattern Survey

### Analogous Features
- `frontend/app/api/stripe/webhook/route.ts` `handleSubscriptionUpdated` (origin/main :889-922):
  - It re-fetches the subscription (`stripe.subscriptions.retrieve`) because Stripe delivers events at least once and out of order.
  - It computes `canceling = isCancellationScheduled(current)` and reads `prior = getPriorState(customerId)`.
  - It writes the profile with `updateUserProfile`.
  - Beehiiv routing runs only for `status === 'active'`: `canceling && !prior.canceling` routes `canceling`, and the reverse routes `paid`.
- `route.ts` `handleInvoicePaymentFailed` (:1003-1054) runs these checks before any side effect:
  - It skips re-deliveries when the stored status is already `past_due`.
  - It reads the live subscription and skips if it is `canceled`.
  - It then sets `last_failed_invoice_url`, runs `syncLifecycle('past_due')`, which enrolls the customer in Dunning, and writes `past_due` LAST as its dedupe key.
- `route.ts` `handleInvoicePaid` (:970-1000) calls `syncLifecycle` with an `unlessAlready` set, so a subscriber already at that lifecycle is not written or enrolled again.

### Reusable Utilities
- `frontend/lib/stripe/server.ts`:
  - `isCancellationScheduled` (:108) is true for `past_due` when `cancel_at` or `cancel_at_period_end` is set.
  - `mapStatusToPlan`, `extractPeriodEnd`, `updateUserProfile`.
  - The lazy `stripe` client is pinned to `2026-03-25.dahlia`. The installed `stripe` is 21.0.1, which has `invoices.retrieve` and `invoices.voidInvoice`.
- `route.ts`:
  - `getPriorState` (:54) drops the Supabase `error`, so a failed read returns `canceling=false`. Do not use it to authorize the void.
  - `syncLifecycle(customerId, lifecycle, unlessAlready?)` (:134). With `unlessAlready` it calls `setLifecycle(email, lifecycle, set)`, which returns `false` when the field was not written (Beehiiv refused it, there is no subscriber, or the lifecycle is already in the set). It then skips enrollment. Without the set it enrolls even after a failed write.
- `frontend/lib/beehiiv.ts` `setLifecycle` (:157).

### Convention Anchors
- Stripe-driven side effects are helpers inside `webhook/route.ts`, called from the handler.
- Decide from live Stripe state, not stored state.
- A Stripe write the state depends on is not wrapped in a catch. It throws, the POST returns 500, and Stripe retries.
- Beehiiv side effects are non-fatal.
- `[webhook]`-prefixed `console.*` logging. Production strips `console.log` (`next.config.ts` `removeConsole`, excluding warn/error), so a line that must be visible uses `console.warn`.
- The webhook awaits everything and uses no `after()`. Keep it that way.

### Proposed Alignment
- Gate the void purely on live Stripe state, so it is idempotent without the stored flag:
  - after a void, `latest_invoice` reads `void`, which stops a second void;
  - the gate also catches a renewal that fails while a cancellation is already scheduled, because Stripe emits `customer.subscription.updated` on the active→past_due change.
- Target only `latest_invoice`. A Portal cancellation at period end with no proration creates no invoice, so `latest_invoice` is the failed renewal. One invoice means no list, no pagination, and no partial-void state.
- Route Beehiiv with `unlessAlready: canceling` when the refreshed subscription is canceling and either this delivery voided or the stored status is still `past_due`, so a retry after a committed void still finishes the routing.
- Make `handleInvoicePaymentFailed` stand down for a subscription with a cancellation scheduled, or an invoice that is no longer `open`. `subscription.updated` then owns the past-due canceller whichever event runs first.

## Implementation Steps

0. **Branch setup (local-state hazard).** The `C:\PitchRank` checkout has historically sat on an unrelated branch with staged work in the shared index.
   - Check `git status` and `git branch --show-current`.
   - If either shows unrelated work, isolate the change in a worktree off `origin/main` (the user's worktree-discipline exception) and run vitest/tsc in a checkout that has `node_modules`.
   - Otherwise run `git checkout -b fix/void-open-invoice-on-cancel origin/main`.
   - Before editing, confirm `git diff origin/main -- frontend/app/api/stripe/webhook/route.ts` is empty.

1. **Add `voidFailedRenewalIfCanceling(sub: Stripe.Subscription): Promise<boolean>` in `frontend/app/api/stripe/webhook/route.ts`** (next to the other helpers, after `syncLifecycle`).
   - Return `false` unless `sub.status === 'past_due'` and `isCancellationScheduled(sub)`.
   - Resolve `sub.latest_invoice`: a string id or an expanded object. Return `false` if it is null.
   - Retrieve the invoice live with `stripe.invoices.retrieve`, and return `false` unless its `status === 'open'`.
   - Call `stripe.invoices.voidInvoice(id)` with no try/catch, so a failure propagates, the webhook returns 500, and Stripe retries the event.
   - Log one `console.warn` with the `[webhook]` prefix, the invoice id and the subscription id (no email), then return `true`.
   - Older open invoices on the same subscription are deliberately left alone. The owner's rule covers the bill the customer cancelled during.

2. **Call it from `handleSubscriptionUpdated`.**
   - After the existing `current` retrieve and before `getPriorState`/`updateUserProfile`, call `const voided = await voidFailedRenewalIfCanceling(current)`.
   - When `voided`, re-fetch the subscription (`stripe.subscriptions.retrieve`) and use that object for:
     - everything written: `subscription_status`, `plan`, `subscription_period_end`, `cancel_at_period_end`;
     - `canceling`;
     - the `label` log.
   - The stored status is whatever Stripe now reports. Expect `active`, but don't assert it.
   - After `updateUserProfile`, add the new routing ahead of the existing branches:
     - `if (canceling && (voided || prior.status === 'past_due')) await syncLifecycle(customerId, 'canceling', new Set(['canceling']));`
     - `canceling` is computed from the re-fetched subscription (or from `current` when nothing was voided).
     - `prior.status === 'past_due'` covers three cases:
       - a retry after a void that committed in Stripe but whose profile write failed (the stored status is still `past_due`);
       - a cancellation that was already stored before the renewal failed (`prior.canceling` true, and the stored status `past_due` written by this handler or by `handleInvoicePaymentFailed`). Today only `invoice.paid` recovers that case (route.test.ts ~:785);
       - a past-due canceller whose latest invoice was already settled or voided by hand.
     - It does not fire for a subscriber whose stored status is `active` or `trialing` and who voided nothing, which covers ordinary paying customers and trials. It does fire for a live `active` subscriber whose stored status is still `past_due` (e.g. a retry after a committed void), which is intended.
     - The `unlessAlready` set means a Beehiiv refusal (`setLifecycle` returns `false`) skips enrollment, and a repeat is a no-op.
   - Make the existing branches the `else` of that block, with their conditions and calls unchanged. A retry whose re-fetch is `active` and whose `prior.canceling` is false would otherwise match both blocks and enroll twice in one handler.
   - Withdrawn cancellation: if the re-fetch shows the cancellation withdrawn, the new block does not fire. When `prior.canceling` was true, the existing reactivation branch routes `paid`, which is the settled reactivation behaviour.
   - Residual windows, accepted:
     - **Concurrent follow-up event.** Stripe's own follow-up `subscription.updated` (past_due→active) may run concurrently. If the new call runs first, that event's active branch (no set) can enroll `canceling` a second time. Changing the active branch would alter paying customers' routing.
     - **Beehiiv write lost after the profile write.** A Beehiiv failure, or a process kill after the profile write, leaves the stored row `active` with the flag set, and no later event re-routes it. The existing paying-customer branch has the same gap today.
     - **Older unpaid invoice.** If an older invoice is still unpaid while the latest is not open, the subscriber is routed to `canceling` but Stripe keeps retrying that older invoice. This follows the owner's one-invoice rule.
     - **Failure handler already past its checks.** A `payment_failed` handler that read the subscription (no cancellation yet) and an `open` invoice, and then paused while the customer cancelled and this handler voided and routed, will still enroll Dunning and write `past_due` when it resumes. That needs the customer's cancellation to land inside one handler's few hundred milliseconds. Step 3 protects only handlers that *observe* the scheduled cancellation or the non-open invoice.
   - Retry behaviour:
     - **Void throws:** nothing is written, and Stripe's retry runs the gate again.
     - **Void succeeds, then a transient profile-write error (500):** the retry sees `latest_invoice` `void`, so there is no second void. When the stored row was `past_due`, the new block routes guarded `canceling`. When it was `active` with the flag unset (e.g. step 3 already stood down), the existing unguarded active branch routes `canceling` instead, which is the residual double-enrollment window already accepted. A *missing* profile raises "No user profile", which the POST treats as permanent and answers 200, so Stripe does not retry. The void stands, and there is no row to update.
     - **Re-delivery after full success:** the stored status is `active`, so nothing new happens.
   - Preserve:
     - the initial re-fetch and its comment;
     - the `stripe_subscription_id` field;
     - the final log line;
     - the routing comment. Extend it to cover the past-due case.

3. **Make `handleInvoicePaymentFailed` stand down for a canceller.** Inside its existing `if (subscriptionId)` block, after the live `subscriptions.retrieve` and the `canceled` skip:
   - **Cancellation scheduled:** if `isCancellationScheduled(subscription)`, return early. `subscription.updated` voids the bill and routes `canceling`. For any failure handler that observes the cancellation or the non-open invoice, the outcome no longer depends on which event runs first. The one interleaving it cannot cover is listed under step 2's residual windows.
   - **Invoice no longer open:** otherwise, retrieve the invoice live (`stripe.invoices.retrieve(invoice.id)`) and return early if its `status !== 'open'`.
   - Log each skip with `console.log`, as the existing skips do.
   - Both checks sit inside that block, because an invoice with no subscription cannot have been voided by this change. The tests that fire payment_failed without a subscription (route.test.ts :544, :1358) never reach them.
   - A failure that arrived *before* the customer cancelled has already enrolled Dunning and stored `past_due`. Step 2's `prior.status === 'past_due'` term moves them to `canceling` when they cancel.
   - Unchanged: a renewal failure with no cancellation scheduled (real Stripe objects carry `cancel_at: null`, `cancel_at_period_end: false`).

4. **Test doubles** (`frontend/app/api/stripe/webhook/__tests__/route.test.ts`, the `vi.mock('@/lib/stripe/server')` block at the top):
   - Add `invoices: { retrieve: vi.fn(), voidInvoice: vi.fn() }` with no module-level default. A test that reaches the new code must set up the invoice it expects.
   - Existing test that reaches step 3: only "still routes past_due when the failed invoice belongs to a live subscription" (~:1413), through `finalRetryInvoice` (~:1380). Make these changes:
     - give `finalRetryInvoice` a literal `id: 'in_final_retry'`;
     - add `cancel_at: null, cancel_at_period_end: false` to that test's subscription mock (without them `isCancellationScheduled` reads `undefined !== null` as scheduled);
     - stub `invoices.retrieve` for `'in_final_retry'` to return `{ id: 'in_final_retry', status: 'open' }`.
     The `it.each` above it returns at the `canceled` skip first, and the lookup-failure test rejects before the new checks.
   - New `describe('Past-due cancellation')`: install a stateful double in `beforeEach`, and restore defaults in `afterEach`. `vi.clearAllMocks()` keeps implementations, so leaving them in place would leak into later describes. The file has no `afterEach` yet, so add it to the vitest import on line 1. The `afterEach` re-installs:
     - `updateUserProfile.mockResolvedValue([{ id: '1' }])`;
     - `extractPeriodEnd.mockImplementation(() => new Date().toISOString())` (its module default, :26);
     - `subscriptions.retrieve` back to a bare `vi.fn()` default;
     - `invoices.*` back to bare.
   - In the describe's `beforeEach`, pin `extractPeriodEnd` to read the subscription it is given: `items.data[0].current_period_end` → ISO string. The module mock returns the wall clock, which would make a stored-row equality flaky and hide which snapshot was written. Give the pre- and post-void subscription snapshots different `current_period_end` values, and assert the literal post-void `subscription_period_end`.
   - The state object behind `subscriptions.retrieve`, `invoices.retrieve` and `invoices.voidInvoice`:
     - **Fresh copies:** every `retrieve` returns a deep copy, so an object the code already holds never changes under it. The pre- and post-void snapshots differ in `items.data[0].current_period_end` (see `extractPeriodEnd` above).
     - **Unknown ids:** `invoices.retrieve` rejects an id it does not hold.
     - **Voiding:** `voidInvoice` records every *attempt* before deciding. It rejects unless the status is `open` or `uncollectible`, as Stripe does. On success it sets the status to `void`, and when that invoice is the subscription's `latest_invoice` it moves the subscription from `past_due` to `active`. Two per-test options:
       - keep the subscription `past_due` after the void, for the case where an older invoice is unsettled;
       - clear `cancel_at`/`cancel_at_period_end` on the void, for the withdrawn-mid-processing case.
     - The live subscription returned by the *first* `retrieve` can be set independently of the event payload, for the live-authority case.
   - Back the Supabase profile with state: `updateUserProfile`'s mock writes into the row that `setPriorState` seeds and `getPriorState` reads, so a second delivery reads the first delivery's writes.
   - Set `BEEHIIV_CANCELING_AUTOMATION_ID = 'aut_test_canceling'` and `BEEHIIV_DUNNING_AUTOMATION_ID = 'aut_test_dunning'` in `beforeEach`, and delete them in `afterEach`. The existing automation describe (~:860-871) deletes its env vars in `beforeEach` and sets them per test. Without them `enrollInLifecycleAutomation` returns before calling `enrollInAutomation`.
   - `syncLifecycle` is module-internal and cannot be spied on. Assert routing through:
     - the mocked `setLifecycle` (exact args and call count);
     - `enrollInAutomation` (exact `('test@example.com', 'aut_test_canceling')` args and call count).
   - `route.promotion.test.ts` needs no change. It does not exercise `subscription.updated`.
   - `frontend/test/fixtures.ts` stays unchanged. The new tests use literal objects, as the existing canceling tests do.

5. **Tests** (new `describe('Past-due cancellation')` in `route.test.ts`; literal expected ids and values throughout):
   - **Past-due, cancel via `cancel_at` only** (`cancel_at_period_end: false`), open latest invoice, seeded `setPriorState({ subscription_status: 'past_due', cancel_at_period_end: false })`. With that seed both the new block and the existing active branch would match the post-void `active` re-fetch, so this case also kills the "remove the `else`" mutation (two `setLifecycle` calls instead of one). Expect:
     - exactly that invoice id is voided;
     - the profile stores `subscription_status: 'active'`, `plan: 'premium'`, `cancel_at_period_end: true`;
     - `setLifecycle` is called once with `('test@example.com', 'canceling', Set{'canceling'})`, and enrollment happens once;
     - the response is 200.
   - **Same via `cancel_at_period_end: true`:** same outcome.
   - **Stored flag already set:** a cancellation stored before the renewal failed (`setPriorState({ subscription_status: 'past_due', cancel_at_period_end: true })`), with an open latest invoice. The double keeps the subscription `past_due` after the void. Expect:
     - the invoice is voided;
     - the profile stores `subscription_status: 'past_due'`;
     - one guarded `canceling` call.
   - **Re-delivery:** POST the same event twice through the shared state. Expect:
     - both responses are 200;
     - exactly one void attempt in total, and one `setLifecycle`/enrollment in total;
     - the final stored row equals the row after the first delivery.
   - **Profile write fails after a committed void:** the first POST's `updateUserProfile` rejects, so the response is 500 while the double has already voided. The second POST makes no void attempt and routes guarded `canceling` once, through the stored `past_due` term.
   - **Active subscriber schedules cancel**, with an **open** latest invoice held in the double, so only the `past_due` check stops the void. Expect:
     - zero `voidInvoice` attempts;
     - the existing unguarded `canceling` routing runs unchanged.
     This pins "paying customers unchanged".
   - **Past-due, not canceling**, with an **open** latest invoice, so only the cancellation check stops the void: zero void attempts, no routing.
   - **Live subscription decides, not the event:** the event payload says `past_due` with a cancellation scheduled, but the first live `retrieve` shows the cancellation withdrawn, and the latest invoice is still `open`. Expect a 200 response and zero void attempts.
   - **Past-due canceling, latest invoice `paid`, `void` or `uncollectible`,** seeded stored `past_due`. Expect for each:
     - zero `voidInvoice` *attempts*;
     - a 200 response;
     - the invoice state unchanged;
     - one guarded `canceling` call, through the stored-`past_due` term.
   - **`latest_invoice` shapes:**
     - expanded `{ id: 'in_x', status: 'open' }` whose live copy is `paid`: retrieved by the literal id `'in_x'`, zero void attempts;
     - `null`: zero `invoices.*` calls.
   - **Trialing subscriber cancels:** no void.
   - **Void throws:** the response is 500, and neither `updateUserProfile` nor `setLifecycle` is called.
   - **Cancellation withdrawn mid-processing:** after the void the re-fetch shows no cancellation. With `prior.canceling` false, there is no `setLifecycle` call. With `prior.canceling` true, exactly one `setLifecycle('test@example.com', 'paid')` call through the existing reactivation branch.
   - **`setLifecycle` resolves `false`:** no `enrollInAutomation` call.
   - **payment_failed stand-down cases: common setup.**
     - Seed `setPriorState({ subscription_status: 'active', cancel_at_period_end: false })`. A stored `past_due` would return at the existing re-delivery check (route.ts ~:1013) before either new check runs.
     - Fire a subscription-linked invoice with a literal `id` and `hosted_invoice_url`.
     - Assert:
       - a 200 response;
       - the four absences: no `last_failed_invoice_url` write, no `past_due` lifecycle, no Dunning enrollment, no `past_due` profile write;
       - which lookups ran.
   - **`invoice.payment_failed` after the void:** live subscription still canceling, live invoice `void`.
   - **`invoice.payment_failed` while a cancellation is scheduled and the invoice is still `open`** (failure processed before the update). The double holds that invoice as `open`, so removing the cancellation check leads on to Dunning rather than to a rejected lookup. Assert `invoices.retrieve` was not called.
   - **`invoice.payment_failed` for a `void` invoice on a subscription with *no* cancellation scheduled** (e.g. the owner voided it by hand). This is the only case that isolates the `open` check, because the cancellation check would otherwise return first. Assert `invoices.retrieve` was called with the literal id.
   - **Existing payment_failed tests:** unchanged apart from the `finalRetryInvoice` edits in step 4.
   - **Mutation checks for the review stage.** Each must be killed by a *named new test*; collect the failing test names.
     - drop the `past_due` check;
     - drop the `isCancellationScheduled` check;
     - drop the `status === 'open'` check;
     - move the void after `updateUserProfile`;
     - drop the re-fetch;
     - route without `unlessAlready`;
     - route from the pre-void `canceling`;
     - drop the `prior.status === 'past_due'` term;
     - remove the `else` between the new block and the existing branches;
     - drop the payment_failed cancellation check;
     - drop the payment_failed `open` check.

6. **Docs.**
   - `.claude/skills/stripe-billing-data/SKILL.md`, "Cancellation timestamps" section, add two sentences:
     - when the live subscription is past_due with a cancellation scheduled, `handleSubscriptionUpdated` voids its open latest invoice;
     - Stripe then usually moves it back to `active`, so the subscriber keeps Premium until `cancel_at`.
   - Same file, "Retries are scheduled, not promised" section, add one sentence: for a subscription-linked invoice, `handleInvoicePaymentFailed` sends no Dunning when the live subscription has a cancellation scheduled or the invoice is no longer `open`. `handleSubscriptionUpdated` owns that subscriber.
   - Same file, "Reading live Stripe from a session" section, add a short paragraph on looking up one customer for a billing complaint:
     - one Supabase query joins `auth.users` to `user_profiles` by email;
     - then the Stripe calls: `GetCustomers` with `email`, `GetSubscriptions` with that `customer` and `status: 'all'`, and `GetInvoices` with that `customer`. A single customer's responses fit in one tool result, unlike the bulk lists.
     - To diagnose "charged after I cancelled", compare the subscription's `canceled_at` with the latest invoice's `created`, read `cancellation_details` for who cancelled, and read the active portal configuration's `subscription_cancel.mode` (`GetBillingPortalConfigurations`).

## Verification

- `cd frontend && npx vitest run app/api/stripe/webhook lib/stripe`. The new cases pass, and the existing canceling, reactivation, trial, stale-replay, payment-failed and idempotency cases pass unchanged.
- `npm run typecheck`, `npx eslint .`, `npx prettier --check .` (CI gates).
- Run the step 5 mutation pass. Each mutation must be killed by a named new test.
- **After deploy**, start from what the change leaves behind, not from cancellation timestamps. Editing a pending cancellation moves `canceled_at` (stripe-billing-data skill), so that field can't anchor anything.
  1. Find this change's voids. Either:
     - read the `[webhook]` void `console.warn` lines in Vercel production logs since the deploy, each carrying an invoice id and a subscription id; or
     - list Stripe invoices with `status=void` created in the last two billing periods, and keep those with `status_transitions.voided_at` after the deploy that are their subscription's `latest_invoice`.
  2. The Vercel warn line is what attributes a void to this handler. The void-invoice list only supplies candidates, because a manual Dashboard void of a latest invoice matches it too. For each attributed invoice, confirm:
     - the subscription still has a cancellation scheduled, judged the way `isCancellationScheduled` judges it (`cancel_at` set **or** `cancel_at_period_end` true). A period-end cancellation can carry `cancel_at: null`;
     - the stored `user_profiles` row equals what the webhook derives from the live subscription: `subscription_status` = Stripe `status`, `cancel_at_period_end` = `isCancellationScheduled(sub)`, and `subscription_period_end` = the item's `current_period_end` (what `extractPeriodEnd` reads);
     - the Beehiiv lifecycle reads `canceling`.
  3. Run this check **before** the owner's Dashboard cleanup of customers stuck before the deploy, so the candidate list stays small. The cleanup list is a separate read-only query and is not evidence for or against this change.
  Until a past-due subscriber cancels after the deploy, there is nothing to check. Say so rather than report success.

## Context Files

- `frontend/app/api/stripe/webhook/route.ts`: `handleSubscriptionUpdated`, `handleInvoicePaymentFailed`, `handleInvoicePaid` (`unlessAlready` use), `getPriorState`, `syncLifecycle`.
- `frontend/lib/stripe/server.ts`: `isCancellationScheduled`, `updateUserProfile`, `mapStatusToPlan`, `extractPeriodEnd`.
- `frontend/lib/beehiiv.ts`: `setLifecycle` and its return value.
- `frontend/app/api/stripe/webhook/__tests__/route.test.ts`: the mock block, `setPriorState`, the existing canceling tests (~:279, :594-:700), and the payment-failed tests.
- `.claude/skills/stripe-billing-data/SKILL.md`: the cancellation and retry rules.
