# CLAUDE.md — PitchRank Frontend

> Next.js 16 + React 19 + TypeScript 5.9 + Tailwind v4

---

## Quick Reference

| Item           | Value                                   |
| -------------- | --------------------------------------- |
| **Framework**  | Next.js 16.2.6 (App Router)             |
| **React**      | 19.2.1 (Server Components by default)   |
| **TypeScript** | 5.9.3 (strict mode)                     |
| **Styling**    | Tailwind CSS v4, shadcn/ui (Radix), CVA |
| **State**      | TanStack React Query v5                 |
| **Auth**       | Supabase Auth (SSR cookies)             |
| **Payments**   | Stripe (checkout + portal)              |
| **Charts**     | Recharts v3                             |
| **Search**     | Server-side, Postgres pg_trgm           |
| **Unit Tests** | Vitest (happy-dom)                      |
| **E2E Tests**  | Playwright v1.58                        |
| **Path alias** | `@/*` → project root                    |
| **Domain**     | www.pitchrank.io                        |

---

## Commands

Seven checks gate a merge; five of them are here. CI invokes the binaries directly
(`npx eslint .`, `npx prettier --check .`) rather than these scripts, but they are
equivalent — an agent grepping `ci.yml` for a script name will not find one.

```bash
cd frontend           # every command below runs from here; there is no root package.json

npm run dev           # Dev server
npm run build         # Production build
npm run lint          # ESLint — CI gate
npm run format        # Prettier (write)
npm run format:check  # Prettier (check only) — CI gate
npm run typecheck     # tsc --noEmit — CI gate
npm run test          # Unit tests (Vitest, run once) — CI gate
npm run generate-llms # Regenerate public/llms.txt; CI gates on it being unchanged
npm run analyze       # Bundle analysis (set ANALYZE=true)
npm run test:watch    # Unit tests (watch mode)
npm run test:coverage # Needs `npm i -D @vitest/coverage-v8` first (not installed)
npm run test:e2e      # All Playwright E2E tests — not a CI gate, and it targets
                      # production unless PLAYWRIGHT_BASE_URL is set
npm run test:e2e:smoke  # Smoke tests only
npm run test:e2e:api    # API tests only
```

---

## Directory Structure

```
frontend/
├── app/                    # App Router pages
│   ├── layout.tsx          # Root layout (Providers, Nav, Footer)
│   ├── providers.tsx       # SiteProviders: Tooltip provider + global rejection handler
│   ├── data-providers.tsx  # DataProviders (per section) + RankingsDataProviders (one per browser session)
│   ├── page.tsx            # Home page
│   ├── rankings/           # Rankings routes
│   │   ├── page.tsx        # National rankings
│   │   ├── [region]/       # State rankings
│   │   └── [region]/[ageGroup]/[gender]/  # Filtered
│   ├── teams/[id]/         # Team detail (ISR, revalidate: 3600)
│   ├── compare/            # Team comparison (premium)
│   ├── watchlist/          # Watched teams (premium)
│   ├── blog/[slug]/        # Blog posts
│   ├── mission-control/    # Admin dashboard
│   ├── upgrade/            # Premium upgrade funnel
│   ├── embed/club/[clubId]/ # Embeddable widget
│   ├── login/ signup/ forgot-password/ reset-password/
│   ├── sitemap.ts          # Dynamic sitemap
│   └── api/                # API routes (see below)
├── components/             # React components
│   ├── ui/                 # shadcn/ui primitives
│   ├── auth/               # Shared auth page chrome (AuthCardShell)
│   ├── mission-control/    # Admin panel components
│   ├── infographics/       # Canvas-rendered infographics
│   ├── insights/           # AI insights (premium)
│   └── skeletons/          # Loading states
├── hooks/                  # Custom React hooks
├── lib/                    # Utilities, API client, types
│   ├── api/                # Shared route utilities (table under "API Route Auth")
│   ├── supabase/           # Supabase client (client.ts, server.ts, admin.ts)
│   ├── stripe/             # Stripe client + server
│   ├── insights/           # AI insight generators
│   ├── email/              # Resend email templates
│   ├── api.ts              # Core API functions (50KB+)
│   ├── types.ts            # Domain TypeScript types
│   ├── hooks.ts            # React Query hooks
│   ├── utils.ts            # cn(), formatPowerScore(), etc.
│   ├── errors.ts           # AppError, isNetworkError()
│   ├── constants.ts        # US_STATES, etc.
│   ├── analytics.ts        # GA4 helpers
│   └── events.ts           # Typed GA4 event trackers (`track*`)
├── types/                  # Specialized TypeScript types
├── e2e/                    # Playwright test specs
└── middleware.ts           # Auth guard + session refresh
```

---

## API Routes

### Public

- `GET /api/rankings/national?age=12&gender=M&limit=1000&offset=0`
- `GET /api/rankings/state?state=CA&age=12&gender=M&limit=1000&offset=0`
- `GET /api/teams/search?q=FC%20Dallas` (rate limited: 120 req/min per IP)
- `GET /api/match-prediction` (read-only effective calibration, deployment revision and synthetic probes; no private data)

### Auth

- `GET /auth/callback` — OAuth/PKCE handler; hands emailed `token_hash` links to `/auth/confirm`
- `GET /auth/confirm` — renders an emailed link without redeeming it; the POST behind its button (a Server Action) does the redemption
- `POST /logout` — sign-out handler at `app/logout/route.ts`; it sits outside `/api`, so middleware still runs on it

### Premium

- `GET /api/watchlist` / `POST /api/watchlist/add` / `POST /api/watchlist/remove`
- `GET /api/insights/[teamId]`
- `POST /api/scrape-missing-game`

### Billing

- `POST /api/stripe/checkout` (optionalAuth: signed-out visitors can check out before they have an account; rate limited 5 req/min per IP)
- `POST /api/stripe/checkout-login` (public: the Stripe session id plus the checkout browser's cookie is the proof, see pitfall 20; requires `Content-Type: application/json`; rate limited 10 req/min per IP)
- `POST /api/stripe/sync` (optionalAuth: a signed-out buyer proves the purchase with the Stripe session id; rate limited 5 req/min per IP)
- `POST /api/stripe/portal` (requireAuth)
- `POST /api/stripe/webhook` (Stripe signature, no user auth)

### Admin (requireAdmin)

- `GET|POST /api/mission-control/*`
  - `/api/mission-control/cleanup` backs the weekly team cleanup's review page, and its saves are what
    `scripts/team_cleanup/collect.py --from-db` collects. That reads them only once the run's `owner_done_at` is
    set, and refuses a choice from the automatic lane or an older build, which is why `decisions` writes only
    owner-lane cards of each stage's newest build and refuses every save after `done`. `undo` files a pending
    `team_cleanup_requests` row for one lane of a stage of the run in review or the last finished run, which
    `scripts/team_cleanup/advance.py` runs once the lane has applied; the table allows one pending request per lane
- `GET /api/team-aliases/[teamId]`
- `GET|POST|DELETE /api/team-merge/*`
- `POST /api/announcements` (inserts with the service client; the browser roles hold no write on the table)

### Data Operations (requireAdmin)

- `POST /api/link-opponent` / `POST /api/unlink-opponent`
- `POST /api/create-team`
- `GET /api/process-missing-games` (CRON_SECRET)

### Public

- `GET /api/announcements` (intentionally public, limit clamped to 50)
- `GET /api/promotion` (intentionally public: the current sale from `lib/promotions.server.ts` plus the server's clock; never the coupon id; cached `s-maxage=30`)
- `POST /api/newsletter` (requires `Content-Type: application/json`; rate limited: 5 req/min per IP)
- `POST /api/matchbalance-inquiry` (requires `Content-Type: application/json`; honeypot + 2s dwell floor answer a silent 201; rate limited 5 req/hour per IP after validation)

---

## Key Patterns

### Supabase Client

```typescript
// Browser (singleton) — use in client components
import { createClientSupabase } from '@/lib/supabase/client';
const supabase = createClientSupabase();

// Server — use in API routes and server components
import { createServerSupabase } from '@/lib/supabase/server';
const supabase = await createServerSupabase();
```

### API Route Auth

```typescript
// Admin-only routes (mission control, team management)
import { requireAdmin } from '@/lib/supabase/admin';
const auth = await requireAdmin();
if (auth.error) return auth.error;

// Premium routes (watchlist, insights) — also returns authenticated supabase client
import { requirePremium } from '@/lib/api/requirePremium';
const auth = await requirePremium();
if (auth.error) return auth.error;
const { user, supabase } = auth;
```

| Utility                              | File                        | Purpose                                                    |
| ------------------------------------ | --------------------------- | ---------------------------------------------------------- |
| `requireAuth()`                      | `lib/api/requireAuth.ts`    | Auth only (any signed-in user), returns supabase client    |
| `requirePremium()`                   | `lib/api/requirePremium.ts` | Auth + premium/admin plan check, returns supabase client   |
| `requireAdmin()`                     | `lib/supabase/admin.ts`     | Auth + admin plan check                                    |
| `optionalAuth()`                     | `lib/api/optionalAuth.ts`   | Resolves the user if signed in, never errors               |
| `parseJsonBody()`                    | `lib/api/parseJsonBody.ts`  | Safe JSON body parsing with error response                 |
| `checkRateLimit()` / `getClientIp()` | `lib/api/rateLimit.ts`      | In-memory IP-based rate limiting                           |
| `resolveDefaultWatchlist()`          | `lib/api/watchlist.ts`      | The `is_default` watchlist, else the newest one, else null |
| `promoteWaitingScrapeRequest()`      | `lib/api/scrapeQueue.ts`    | Promotes a team's waiting scrape after the queue refuses   |

A public POST route has two gaps the helpers above do not close. `request.json()` and `parseJsonBody()` parse a body sent as plain text, which a page on another site can post from its visitors' browsers with no CORS preflight, so check for `Content-Type: application/json` first (a 415 otherwise; `/api/matchbalance-inquiry` does). And cap a string's length before `isValidEmail()`: its pattern backtracks quadratically on long malformed input.

### React Query

```typescript
// Default config (app/data-providers.tsx — `DataProviders`; providers.tsx holds the
// Tooltip provider only). Mounted per section by the teams/[id], compare, watchlist,
// infographics and (internal)/analytics layouts, not by the root layout. The rankings
// layout uses `RankingsDataProviders` instead: one client for the browser session (pitfall 15).
staleTime: 5 * 60 * 1000    // 5 min (rankings update weekly)
gcTime: 10 * 60 * 1000      // 10 min
refetchOnWindowFocus: false
retry: network errors 3x, others 1x (exponential backoff)

// Nearly every hook overrides staleTime — lib/hooks.ts sets 2 min (team-games,
// game-explainability), 15 min (team, trajectory, match-prediction) and 30 min
// (rank-history, common-opponents); useRankings uses 2 min.

// Query keys
['rankings', region, ageGroup, gender]
['team', id]
['team-trajectory', id, periodDays]
['team-games', id, limit]
['rank-history', id]
```

`useTeamSearch` is not a React Query hook, so the nav search doesn't pull React Query into
the anonymous bundle. It keeps each response in a module-level cache until a full reload, and
nothing evicts one: `refetch` only retries a failed search. `/api/teams/search` calls the
`search_teams` RPC, which is granted to `service_role` only so the rate-limited route stays
its one door; a grant to `anon` would let anyone holding the public key skip the limit.

### Custom Hooks

| Hook              | Purpose                                               |
| ----------------- | ----------------------------------------------------- |
| `useUser()`       | Auth state, profile, session, `hasPremiumAccess()`    |
| `useRankings()`   | Paginated rankings via API routes                     |
| `useTeamSearch()` | Server-side team search as the user types             |
| `useWebVitals()`  | Core Web Vitals reporting (`hooks/usePerformance.ts`) |

### Component Patterns

```typescript
// Client component (interactive)
'use client'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'

// shadcn/ui with CVA variants
<Button variant="default" size="sm">Click</Button>

// Memoize components rendered many times (the rows in RankingsTable)
const RankingsRow = memo(({ team, onPrefetch, onLeave }) => ...)

// Long lists render a page at a time with "Show more" (RankingsTable: 100 per page) and
// scroll the window, not an inner box: the Back restore saves window.scrollY (pitfall 15)
```

### Error Handling

```typescript
import { isNetworkError, getErrorMessage } from '@/lib/errors'

// Section-level error boundaries (don't crash entire page)
<SectionErrorBoundary fallback={<ErrorDisplay />}>
  <RankingsTable />
</SectionErrorBoundary>
```

---

## Design System

### Colors (OKLch)

- **Primary**: Forest Green `oklch(0.38 0.1 163)` / `#0B5345`
- **Accent**: Electric Yellow `oklch(0.88 0.18 90)` / `#F4D03F`
- **Background**: Pure White
- **Win**: Green | **Loss**: Red | **Draw**: Yellow

### Fonts

- **Display**: Oswald (athletic headlines), applied with `font-display`. There is no `font-oswald` class:
  Tailwind builds font-family utilities only from `--font-*` theme tokens, and `--font-oswald` is next/font's
  variable rather than a token, so the class compiles to nothing and non-heading text keeps the body font
  (h1-h6 get Oswald from a base rule regardless). Only weights 600 and 700 are loaded (`app/layout.tsx`); a
  lighter weight renders at 600.
- **Body**: DM Sans
- **Mono**: JetBrains Mono (stats/data)

### Utility

```typescript
import { cn } from '@/lib/utils'; // clsx + tailwind-merge
cn('base-class', condition && 'conditional-class');
```

---

## Naming Conventions

| Thing      | Convention                     | Example                      |
| ---------- | ------------------------------ | ---------------------------- |
| Components | PascalCase                     | `RankingsTable.tsx`          |
| Files      | kebab-case (except components) | `lib/utils.ts`               |
| Functions  | camelCase                      | `formatPowerScore()`         |
| Constants  | UPPER_SNAKE                    | `US_STATES`                  |
| DB columns | snake_case                     | `team_name`                  |
| Age groups | Integer                        | `10`, `12`, `14` (not 'u10') |
| Gender     | Single letter                  | `'M'`, `'F'`, `'B'`, `'G'`   |
| States     | 2-letter lowercase             | `'ca'`, `'ny'`               |
| Events     | snake_case                     | `rankings_viewed`            |

---

## Middleware (Auth Flow)

1. Redirect non-www → www.pitchrank.io (301)
2. Catch OAuth `?code=` / `?token_hash=` → `/auth/callback`, except a `token_hash` already on `/auth/confirm` — that page holds it unredeemed so mail scanners can't spend it
3. Refresh Supabase session cookie
4. Protected routes (`/watchlist`, `/compare`, `/teams`) → check auth
5. Premium routes → check `user_profiles.plan` = `premium` or `admin`
6. Redirect logged-in users away from `/login`, `/signup`

Every redirect built after step 3 goes through `redirectWithSession`, which carries the
refreshed cookies onto it. A bare `NextResponse.redirect` starts an empty response, so a
rotated refresh token never reaches the browser and the user arrives signed out on the next
request — fixed once in 4bf752fd0, lost again in e5730a194, and now held by a
`no-restricted-syntax` rule scoped to this file in `eslint.config.mjs`. Steps 1-2 run before
the Supabase client exists and opt out with an `eslint-disable-next-line` naming that reason.

### A `?code=` cannot be gated behind an interstitial, and does not need to be

Step 2's exemption is deliberately narrow — `token_hash` only. Do not extend the
render-then-confirm treatment to a PKCE `code`; it cannot work here, for two independent
reasons, both verified against installed source on 2026-09-08.

`@supabase/ssr` 0.9.0 `createBrowserClient` hardcodes `flowType: "pkce"` and
`detectSessionInUrl: isBrowser()` **after** spreading caller options, so neither is
overridable. `@supabase/auth-js` 2.100.1 `_isPKCECallback` fires on
`!!(params.code && verifier)`, and `parseParametersFromURL` reads `url.searchParams` — a
query-string `code` is detected, not just a hash fragment. The root layout renders
`Navigation` → `useUser` → `createClientSupabase()` on **every** route, so any page that
displays a `?code=` exchanges it on load, before a button can be pressed.

Second, `middleware.ts` funnels a bare `code` on `/auth/confirm` back to `/auth/callback`;
routing it the other way is an infinite redirect loop, which the comment there already says.

The threat model is also narrower than it looks: the auto-exchange needs the verifier from
_that browser's_ storage, so a mail scanner cannot redeem a `code` at all. What spends one
early is the recipient's own browser or prefetcher — a reliability bug, not takeover. The
effective fix is to stop issuing `code`-shaped recovery links: point the Supabase dashboard
email templates at `token_hash`, which routes every reset through the interstitial that
already works. That is a hosted setting, not code.

---

## SEO

- Dynamic OG images: `opengraph-image.tsx`, `twitter-image.tsx`
- Structured data components: `RankingsSchema`, `TeamSchema`, `BlogPostSchema`, `BlogFAQSchema`, `BreadcrumbSchema`.
  The visible `Breadcrumbs` emits its own BreadcrumbList, so a page that renders it must not add `BreadcrumbSchema` too
- Dynamic sitemap: `app/sitemap.ts`
- Canonical URLs in page metadata
- `robots.noindex` for auth-gated pages
- A page's `openGraph` replaces the root layout's wholesale, `images` included, so a page that sets `openGraph` must list the image again or its shared link has none

---

## Content Authoring

- Every blog post edit (MDX frontmatter or TSX `BlogPost` object) must bump `modifiedDate` to the current date.
- Format is ISO-8601 UTC: `'YYYY-MM-DDT00:00:00Z'` (e.g. `'2026-05-04T00:00:00Z'`). Bare `YYYY-MM-DD` triggers Google Rich Results Test "missing timezone" warnings.
- For new blog posts, set both `date` and `modifiedDate` to the publish date.
- Convention checked at PR review — no lint rule or pre-commit hook.

---

## Content Generation

### llms.txt

`frontend/public/llms.txt` is a generated content map for AI engines (ChatGPT, Claude, Perplexity, Gemini) following the [llms.txt convention](https://llmstxt.org/). Regenerate after any blog post change or `STATE_PILLAR_SLUGS` edit:

```bash
npm run generate-llms   # writes to public/llms.txt
```

The script (`scripts/generate-llms-txt.ts`) reuses `getAllBlogPosts()` from `lib/blog.tsx` and `STATE_PILLAR_SLUGS` from `lib/cohort-seo.ts`, so the output stays in sync with the live site. CI fails the PR if the committed file is stale (`frontend-llms-drift` job in `.github/workflows/ci.yml`).

---

## Performance

- ISR for team pages (revalidate: 3600s)
- Rankings table renders 100 rows per "Show more"; on `/rankings/[region]/[ageGroup]/[gender]` the top 100
  arrive in the server HTML (the `/rankings` landing fetches client-side)
- `React.memo()` on expensive components
- Optimized imports: recharts, lucide-react, date-fns
- Brand icons (Twitter, Facebook, Instagram, LinkedIn): use `components/ui/brand-icons.tsx` (removed from lucide-react v1)
- Bundle analysis: `ANALYZE=true npm run build`
- Core Web Vitals tracking via `WebVitalsReporter`

---

## Environment Variables

### Public (browser-visible)

```
NEXT_PUBLIC_SUPABASE_URL
NEXT_PUBLIC_SUPABASE_ANON_KEY
NEXT_PUBLIC_GA_MEASUREMENT_ID
NEXT_PUBLIC_META_PIXEL_ID
NEXT_PUBLIC_GOOGLE_ADS_CONVERSION_ID
NEXT_PUBLIC_SITE_URL          # BASE_URL falls back to https://www.pitchrank.io (apex 301s to www)
NEXT_PUBLIC_STRIPE_PRICE_MONTHLY
NEXT_PUBLIC_STRIPE_PRICE_YEARLY
```

### Server-only

```
SUPABASE_SERVICE_ROLE_KEY
STRIPE_SECRET_KEY
STRIPE_WEBHOOK_SECRET
GA_API_SECRET
RESEND_API_KEY
```

---

## Testing

### Unit Tests (Vitest)

- Config: `vitest.config.ts` (happy-dom environment, `@` path alias)
- Test location: `*.test.ts(x)` colocated beside the module under test (`lib/movers.test.ts`, `components/RecentMovers.test.tsx`); API route and page tests live in a `__tests__/` dir beside the route or page (`app/api/stripe/webhook/__tests__/route.test.ts`, `app/teams/[id]/__tests__/page.test.tsx`)
- Shared fixtures, setup, and mocks live in `test/` (`test/fixtures.ts`, `test/setup.ts`, `test/supabase-mock.ts`,
  and `test/flatten.ts` for walking a server component's returned element tree). Checks that span many files live
  there too and take their file list from `test/component-sources.ts`, so every one scans the same non-test
  component files
- `test/supabase-mock.ts` exports two Supabase doubles and they are not interchangeable. `queryBuilder`/`serviceClientMock` replay a canned result and ignore the filters they are handed, which suits a route that just needs rows back. A test guarding a filter needs `filteringClientMock`, which applies the filters it is given the way PostgREST does (its doc comment lists what it models) and throws on what it does not model. Written against the canned builder, a filter guard keeps passing after the filter is deleted. `filteringClientMock` also runs `.single()` eagerly where a real builder fires only when awaited, so it cannot show whether a route's queries overlap: a test pinning concurrency needs a wrapper whose `single()` returns a lazy thenable, and must be checked by serializing each wave and confirming it fails
- Mock Stripe/Supabase with `vi.mock()` and `vi.hoisted()` for hoisted mock refs
- `flatten` lists the elements a server component returns, but it never calls a child component, so whatever a child renders is invisible to it. A guard about output a child could emit (JSON-LD from a `*Schema` component, say) has to call those children itself; see the board page test
- Read JSON-LD from the element's raw `dangerouslySetInnerHTML.__html`, not from a rendered `<script>`'s `textContent`: happy-dom decodes HTML entities there, which crawlers never do, so an entity-escaped answer would compare equal
- A `useUser` double must hand over the profile after the first render, as the real hook does (it starts `null` and fetches): one that returns it at mount lets an effect that only runs at mount pass a test it would fail in production. See the member tests in `app/upgrade/page.test.tsx`
- `vi.stubGlobal('location', { ...window.location, assign })` copies nothing from happy-dom's `Location`, whose fields live on its prototype, so the stub holds only what you list; add `search` yourself when the code under test reads it
- CI: `frontend-test` job in `.github/workflows/ci.yml`

### E2E Tests (Playwright)

- Base URL: `https://pitchrank.io` (live site)
- Tags: `@smoke` (quick regression), `@api` (no browser)
- Selectors: prefer `data-testid` attributes
- Retry helper for transient network failures
- Projects: chromium (desktop), mobile-chrome (Pixel 5), api (request-only)
- Against `next dev`, pass `--workers=1`: parallel workers time out on dev compiles and report
  failures that pass when run one at a time
- Specs are `e2e/*.spec.ts`, so a grep over `*.test.*` misses them when you look for tests pinning a
  value you are changing. They target the live site, so a spec updated for new behaviour fails until
  that change deploys

---

## Common Pitfalls

1. **`'use client'` only when needed** — Server components are default, only add directive for interactivity
2. **Age groups are integers in frontend** — `12` not `'u12'` or `'U12'`
3. **Gender is single letter** — `'M'`/`'F'` not `'Male'`/`'Female'`
4. **Supabase client singleton** — Never create multiple browser clients (auth state duplication)
5. **API routes over direct Supabase** — Prefer `/api/rankings/*` over direct Supabase in browser for caching
6. **Paginate growing scans** — the PostgREST cap is 200,000 rows against the hosted project (measured 2026-09-09; an unbounded `games` select returned exactly 200,000, `content-range: 0-199999/*`) but 1,000 under a local `supabase start`, which `supabase/config.toml` pins. Page anything unbounded regardless, and read `content-range` before blaming a row cap for missing data
7. **Premium gating** — Check `hasPremiumAccess()` before rendering premium features
8. **ISR revalidation** — Team pages cache for 1 hour; don't expect instant updates
9. **Age 0 and null state are real** — `teams.age_group` includes the literal `'u0'`, and thousands of teams have `state_code = NULL`. `useTeamSearch` maps an unresolved cohort to `age: 0`, so guard on truthiness; `age != null` renders "U0"
10. **Search rows share `TeamRowSubtitle`** — `GlobalSearch`, `TeamSelector`, and `UnknownOpponentLink` all consume `useTeamSearch` and render their club/state/cohort line through `components/TeamRowSubtitle.tsx`, paired with `spokenTeamMeta` for the `aria-label`. Change the row's second line there, not in a component. The name line, `highlightMatch` and the "Showing close matches" label are still copied per component, so those do need the grep. Two more callers fetch `/api/teams/search` themselves and copy the label too: `ScopedTeamSelector`, a fourth near-clone (IMP-123), and `MergeTeamsDialog`
11. **Never redeem an emailed one-time token on GET** — mail scanners fetch every link before the recipient sees it, so a GET that calls `verifyOtp`/`exchangeCodeForSession` spends the token and locks the customer out. Redeem behind a POST (`/auth/confirm`). Next also aliases `HEAD` to the `GET` handler unless `HEAD` is exported, so any route handler with side effects needs its own `HEAD`.
12. **Credential-bearing URLs must be in `SECRET_QUERY_PATHS`** — a page that renders with `token_hash`, `session_id`, or similar in its URL leaks it to analytics: gtag and fbevents read `document.location` for the document's lifetime. Add the path to `SECRET_QUERY_PATHS` (tags skip it) and the param to `SECRET_QUERY_PARAMS` (both in `lib/constants.ts`). Clearing the address bar with `replaceState` does not make such a page safe for a tag, because the browser's navigation entry keeps the original URL for the document's lifetime.
13. **Display a team with `teamDisplayName`, not `composeTeamDisplay`** — the registered `team_name` is what tells a club's squads apart, and most ranked teams record no league, so composing from `club_name` renders a whole cohort of one club identically. `composeTeamDisplay` is no rescue for an `unknown_<provider_team_id>` name either: each of its guards returns the raw `team_name`, which is why `teamDisplayName` skips them and composes from the club itself. That legacy form is the only placeholder `teamDisplayName` recognises (`lib/utils.ts` is hash-pinned by `compareFormulaPin.json` for the Compare research), so a team named "Unknown team" (`src/utils/placeholder_team_names.py`) displays that name even when it has a club. Pair it with `composeTeamMeta` where the cohort matters, and never append `U{age}` to a registered name yourself. A test fixture must therefore distinguish rows by `team_name`, not `club_name`. The rankings pages are the exception: the boards (state and national), their server-rendered top list, Rising/Falling and the age and state overview pages show `boardTeamName` from `lib/rankingsBoardName.ts`, which keeps MLS NEXT rows as `teamDisplayName` shows them and gives a team one name on its state and national boards, with the club beside it from `clubBesideName`. Everything else stays on `teamDisplayName`.
14. **`headers()` in `next.config.ts` is last-wins** — every matching rule applies, so a per-route override of a key the catch-all `/(.*)` also sets must be listed _after_ it or the catch-all silently wins.
15. **The rankings list's place on Back lives on the history entry, not in storage** — `hooks/useRankingsViewState.ts` writes the shown count, sort and scroll position into `history.state`, so Back/Forward restore them and a fresh visit (a new entry) starts at the top 100. It writes only when Next's `__NA` marker is present: Back to an entry without it makes the App Router hard-reload. Back from a team page remounts the rankings layout, and a fresh query client would show a skeleton or only the server seed, too short a page to scroll back into, which is why the rankings layout uses `RankingsDataProviders` (a browser-session query client) instead of `DataProviders` — keep user-scoped keys like `['watchlist']` out of it: the client outlives a sign-out, which navigates client-side. WebKit then restores the scroll itself; Chromium and Firefox do not, so the hook's frame callback scrolls to the saved position, and that callback is the restore path in most browsers, not a backstop. While Back is still loading, the outgoing board stays mounted under the destination's URL, so every write checks that the URL is still the board's own. The team page's Back to Rankings button can only reach that saved place by going back to the same entry (`router.push` makes a new one), so a row click notes its link (only while the board owns the address: during a pending Back the push would follow the other page), the team page marks its own entry when it matches, and the button calls `router.back()` only on a marked entry; anything else opens the board fresh. Every team page mount also stamps its entry and never marks a stamped one: a Ctrl/Cmd-click or an interrupted navigation leaves a note pending, and a Back into an older entry at the same URL must not claim it. A `popstate` listener cannot do this job, because React renders the restored page and runs its mount effects inside Next's own `popstate` handler, before any listener added later. The button ignores taps while its `router.back()` is pending and clears that on `popstate`/`pageshow` once the marked entry is current again. A filter change on the board rewrites that entry with `router.replace`, so Back, a filter change, then Forward to a marked team page returns to the board as last shown, as the browser's Back would; that is intended.
16. **`dark:` classes are inert on this light-only site** — Tailwind v4's default `dark:` variant
    follows the OS `prefers-color-scheme`, which would put light text on the white page for visitors in
    OS dark mode. `globals.css` redefines it with `@custom-variant dark` to apply only under a
    `.dark` class, and nothing sets one. Don't remove that line without shipping a dark theme.
17. **`@layer base` loses to every utility class** — a floor written in `@layer base` (such as the
    16px input size that stops iOS zooming) is overridden by any `text-*` utility on the element.
    A rule that must win goes outside the layers, as the input-size rule in `globals.css` does.
18. **Dialogs scroll, so nothing inside one may float out of it** — `ui/dialog.tsx` caps
    `DialogContent` at the viewport height with `overflow-y-auto`, which clips any absolutely
    positioned child that is not portaled (a search dropdown, a popover built by hand). Render such
    results in the normal flow, as `UnknownOpponentLink` does, or use a Radix primitive that portals.
19. **Leave `behavior` off a page scroll; pass `scrollBehavior()` for a list** — `globals.css` makes
    the page smooth and switches to instant under reduced motion, but an explicit
    `behavior: 'smooth'` overrides that. So `scrollIntoView` on the page omits `behavior`. Scrolling
    inside a list box (search results, selectors) gets no smoothness from that rule, so pass
    `behavior: scrollBehavior()` from `lib/utils.ts`.
20. **Only `/api/stripe/checkout-login` grants a session without mailbox or password proof** — it may
    reach only an account a guest checkout just created, from the browser that started that checkout:
    a complete, settled guest session; an HttpOnly `checkout_browser` cookie whose SHA-256 matches the
    session's `browser_key_hash`, both set by the checkout route; `app_metadata.checkout_session_id`
    matching the session, which only the webhook writes and only on an account it created;
    `last_sign_in_at` empty; the account under 30 minutes old; and no other account signed in on that
    browser. The session id alone cannot grant a session, because it sits in Stripe's hosted checkout URL. An
    account that existed before the checkout has no marker, so the route cannot reach it.
21. **The predictor's source files are hash-pinned** — `createFormulaRuntime` in
    `lib/compareFormulaResearch.ts` hashes every file in `PREDICTOR_SOURCE_FILES` and
    `PREDICTOR_INPUT_SOURCE_FILES` (`lib/predictionSourceInventory.ts`: `matchPredictionService.ts`,
    `matchPredictor.ts`, `constants.ts` and `utils.ts` among them) against `lib/compareFormulaPin.json`,
    and throws "Collecting predictor source differs from pinned v8" on any change, failing the Compare
    research tests. Put a new shared value in its own module (as `lib/feedbackDwell.ts` does), and change
    what a pinned function is given from its caller (a route passing a different client) rather than
    editing the file.
22. **`useUser` is not a shared context** — every component that calls it runs its own `getSession`,
    profile fetch and auth listener. The header mounts `GlobalSearch` twice (phone and desktop), so a
    component that calls `useUser` inside it, such as a modal, should mount only while it is in use.
23. **Server code never imports from a `'use client'` module** — route handlers compile in Next's RSC
    layer, where every export of a client module becomes a stub that throws when called ("Attempted
    to call X() from the server but X is on the client"; reproduced on next@16.2.6). A pure helper
    such as `hasPremiumAccess` in `hooks/useUser.ts` is therefore unusable in an API route. Vitest
    does not apply that transform, so a route's own tests stay green; `test/server-imports.test.ts`
    follows every route handler's imports and fails on any `'use client'` module it reaches. Put
    shared pure logic in a module with no directive (as `lib/plan.ts` is) and import that from both
    sides.
24. **Client code runs on every browser `browserslist` in `package.json` names** — down to Safari and
    iOS 15.4 and Chrome, Edge and Firefox 93. Check a newer web API against MDN's compatibility data
    before using it in the browser; Next does not polyfill it. `AbortSignal.timeout`, which needs
    Safari 16 or Chrome 103, threw before `fetch` ran, so the sale banner silently never appeared on
    older devices; a hand-set `AbortController` timer works everywhere. Server-only code runs on Node
    and is exempt. Regex syntax counts too: lookbehind (`(?<=`, `(?<!`) arrived in Safari 16.4, and a lookbehind
    regex literal stops the whole chunk from parsing, while tsc, eslint and vitest all pass on Node. Build such
    patterns from strings behind a feature check (as `lib/rankingsDisplayName.ts` does) and test with
    `test/noLookbehind.ts`. Client output that differs by engine also mismatches the server HTML, so React redraws.
25. **The React Hooks lint plugin's purity rule refuses `Date.now()` during render** — read the clock in a
    `useSyncExternalStore` snapshot (as `useInCampaignPeriod` does) or in an effect.
26. **Work a route does after responding goes through Next's `after()`** — Vercel freezes the
    function once it responds, so a bare promise (`void x()`, `x().catch(...)`) stalls or dies and its write is
    lost with no error. Pass the promise, or an `async` callback, to `after()`; awaiting before the response also works.
27. **A page that signs the browser in leaves with a full page load** (`window.location.assign`), as `/login`,
    `/reset-password` and `/upgrade/success` do. Next's client route cache keeps the redirect a team link got
    while signed out (middleware's `/upgrade?next=…`) for about five minutes, and `router.refresh()` clears only
    the segment cache (checked in next@16.2.6's `segment-cache` and `refresh-reducer`), so `router.push` after a
    sign-in can replay the paywall to a paying member without asking the server. A full load also gives the
    layout's `useUser` (the header) the new session when the sign-in happened in a server action.
28. **An ISR page throws when its data fetch fails; it never renders the failure as empty** — a caught error
    rendered as zero teams is what ISR caches for the whole `revalidate` window, while a throw keeps serving the
    last good page and retries later. A page whose fetch can time out also stays out of `generateStaticParams`
    (return `[]`, which in Next 16 still caches each page after its first visit; omitting the function renders it on
    every request): a prerender that throws fails the build, and the build's mass prerender is when the database
    times out. The age and state hubs (`app/rankings/age/[ageGroup]`, `app/rankings/[region]`) follow this.
29. **Tailwind v4's `translate-*`, `scale-*` and `rotate-*` set their own CSS properties, not `transform`** —
    `transition-transform` lists all four, but an arbitrary list must name the one that moves
    (`transition-[translate,visibility]`), or the change snaps with no error. Class-name tests cannot see this,
    because happy-dom applies no CSS; check the motion in a browser.
