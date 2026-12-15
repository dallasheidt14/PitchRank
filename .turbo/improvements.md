# Improvements

Out-of-scope improvement opportunities captured during work sessions.

Every entry carries an `ID` (stable, never reused) and a `Status`:

| Status | Meaning | Also required |
|--------|---------|---------------|
| `open` | Still wanted, nobody has done it | — |
| `done` | Shipped | `Refs` — the PR, branch or commit |
| `deferred` | Deliberately not now | `Trigger` — what would make it now |
| `dropped` | Will not do | `Refs` — why |

A deferred entry has no closing reference, it has a resumption condition, so it carries
a `Trigger` rather than a `Refs`.

`done` and `dropped` entries move to `.turbo/improvements-archive.md` so this file
stays the list of live work. `tests/unit/test_improvements_backlog.py` pins the
vocabulary; the `sweep-improvements` skill does the periodic pass.

### Extract one shared highlightMatch and settle which yellow is the brand yellow

- **ID**: IMP-079
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/components/GlobalSearch.tsx:19-49`, `TeamSelector.tsx:23-52`, `UnknownOpponentLink.tsx:51-80`, `ScopedTeamSelector.tsx:26-50`
- **Why**: `escapeRegex` and `highlightMatch` are copy-pasted into all four search components. Three copies are verbatim and use `bg-yellow-200 px-1`; ScopedTeamSelector uses `bg-[#F4D03F]/40 px-0.5` — Electric Yellow, the accent CLAUDE.md names as the design-system token. So the one brand-correct copy is precisely the one nobody editing the others will find, and search highlighting looks different depending on which box you are in. Extracting a single `highlightMatch` into `lib/` collapses the 4-way fork and forces the color question to be answered once.
- **Noted**: 2026-08-18
- **Update (2026-10-12)**: `escapeRegex` is now exported from `frontend/lib/utils.ts` (the search route uses it); the four component copies remain.

### Converge MergeTeamsDialog's team metadata line onto composeTeamMeta

- **ID**: IMP-080
- **Status**: open
- **Type**: plan
- **Category**: readability
- **Where**: `frontend/components/MergeTeamsDialog.tsx:263-267`, `frontend/lib/utils.ts` (composeTeamMeta)
- **Why**: The dialog renders `[age_group, gender, state_code].filter(Boolean).join(' • ')` → "u14 • Male • AZ", while the search dropdowns now render "AZ • U14 Boys". Opposite field order, raw DB values instead of display values. An admin who finds a team in nav search then opens the merge dialog on it sees two different labels for the same team, immediately before confirming an irreversible merge. Not a one-line swap: the dialog declares its own local `Team` interface fed by `/api/teams/search` (`age_group: string`, `gender: 'Male'|'Female'`, `state_code`), whereas `composeTeamMeta` takes the `RankingRow` shape (`age: number`, `gender: 'M'|'F'|'B'|'G'`, `state`). Normalize at that component's fetch boundary the way `hooks/useTeamSearch.ts` already does, then call the shared helper — do not widen `composeTeamMeta` to accept both shapes.
- **Noted**: 2026-08-18

### Cover UnknownOpponentLink's search rows with a component test

- **ID**: IMP-082
- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `frontend/components/UnknownOpponentLink.tsx:549-552`, new `frontend/components/UnknownOpponentLink.test.tsx`
- **Why**: The only rendering logic in the three-dropdown family no test exercises. Its subtitle is not a copy of the other two — it prefixes a highlighted `club_name` and uses a three-armed `{team.club_name && meta ? ' • ' : ''}` separator, so `GlobalSearch.test.tsx` cannot reach it. Three reviewers flagged it, and both genuine defects found in the 2026-08-18 review (a literal `U0`, a double bullet) lived in this file. ~70 lines on the `ComparePanel.test.tsx` pattern: mock `@/hooks/useTeamSearch`, `useQueryClient`, and `ui/dialog`+`select` as passthroughs; two fixtures (club_name + state:null + age:0 → no trailing bullet; club_name:null + populated meta → no leading bullet). Reviewers explicitly agreed `TeamSelector` does NOT need its own test — its row is behaviourally identical to GlobalSearch's.
- **Noted**: 2026-08-18
- **Update (2026-09-08)**: Verified — no `UnknownOpponentLink.test.tsx` exists. But the subtitle logic this guarded moved into shared `TeamRowSubtitle.tsx` (used at `UnknownOpponentLink.tsx:551,676`), which `GlobalSearch.test.tsx:60,137-170` and `TeamSelector.test.tsx` now exercise. The remaining gap is narrower than written: nothing tests UnknownOpponentLink's own opponent-resolution flow.
- **Update (2026-10-12)**: `frontend/components/UnknownOpponentLink.test.tsx` covers the search box: the hook call (`{ limit: 10, excludeId }`), the "Showing close matches" label, arrow-key scrolling, and no new-team offer for a one-letter query. Linking to or creating the opponent is still untested.

### Give TeamSelector and UnknownOpponentLink the combobox roles GlobalSearch has

- **ID**: IMP-083
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/components/TeamSelector.tsx:234-248`, `frontend/components/UnknownOpponentLink.tsx:537-557`; reference in `frontend/components/GlobalSearch.tsx:236-247`
- **Why**: GlobalSearch implements the full combobox pattern (`role="combobox"` + `aria-controls` on the input, `role="listbox"` on the container, `role="option"` + `aria-selected` per row). The other two carry `aria-autocomplete="list"` and `aria-expanded` with no `role="combobox"` to make those valid, and their rows have no role and no `aria-selected` despite tracking the same `selectedIndex` and painting the same `bg-accent` highlight. After the 2026-08-18 label/subtitle unification the three row bodies are otherwise near-identical, so this now reads as drift. Concrete cost: `GlobalSearch.test.tsx` selects rows via `querySelectorAll('[role="option"]')`, so anyone copying it to cover TeamSelector gets zero matches — a vacuously green test, worse than a red one.
- **Noted**: 2026-08-18
- **Update (2026-11-16)**: `TeamSelector` and `ScopedTeamSelector` now match `GlobalSearch`'s full combobox pattern, `aria-activedescendant` included (branch `fix/site-quick-wins-1116`); `UnknownOpponentLink` is the one left.

### Make the e2e search test fail when zero results render

- **ID**: IMP-085
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `frontend/e2e/search.spec.ts:40-51`
- **Why**: `typing in search shows results dropdown` polls a disjunction that `searchingVisible` satisfies on the first iteration, while the component still shows its `InlineLoader`. The test passes when the dropdown renders zero rows — whether the query returned nothing, the DB columns went missing, or RLS blocked the read. It is the only check that rows arrive from a real database at all, and as written it verifies nothing. Fix: assert the loader is hidden first, then poll only the terminal arms (`resultCount > 0 || noResultsVisible || networkErrorVisible`).
- **Noted**: 2026-08-18

### Consolidate the six-plus independent team-metadata line implementations

- **ID**: IMP-086
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `frontend/lib/utils.ts` (`composeTeamMeta`), `MergeTeamsDialog.tsx:265-266`, `RankingsTable.tsx:264`, `UnknownOpponentLink.tsx`, `app/api/infographic/movers/route.tsx:73`, `app/api/infographic/spotlight/route.tsx:78`, `TeamHeader.tsx:354`, `RankingsStickyFilters.tsx:45`
- **Why**: An adversarial pass counted 66 occurrences of the U+2022 glyph across frontend `.ts`/`.tsx` (excluding node_modules/.next). The same "club • state • age • gender" concept is independently reimplemented in at least six places with differing field order, raw-vs-display values, and separator handling. This is the real finding underneath a narrower proposal rejected 2026-08-18: exporting a `TEAM_META_SEPARATOR` constant threaded through 2 of 66 sites was rejected because it would leave the stated failure mode intact while falsely implying centralization. The genuine fix is converging these call sites on `composeTeamMeta`, normalizing each component's data shape at its own fetch boundary the way `hooks/useTeamSearch.ts` already does. A narrower sibling entry covers MergeTeamsDialog specifically.
- **Noted**: 2026-08-18
- **Update (2026-09-08)**: Re-anchored. Converged since noted: UnknownOpponentLink now goes through `TeamRowSubtitle`→`composeTeamMeta`. Still independent: `MergeTeamsDialog.tsx:265-266`, `RankingsTable.tsx:264`, `RankingsStickyFilters.tsx:45`, and both `app/api/infographic/{movers,spotlight}/route.tsx`. The `TeamHeader.tsx:354` citation is stale — that join is gone.
- **Update (2026-10-11)**: Re-anchored: the rankings-table join cited as `RankingsTable.tsx:264` is now `RankingsTable.tsx:443` (`parts.join(' • ')` in `description`), after the table rewrite on `fix/mobile-rankings-ux`.

### Emailed auth tokens are not bound to the recipient (session fixation)

- **ID**: IMP-088
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/app/auth/confirm/`, `frontend/app/auth/callback/route.ts`
- **Why**: Either path redeems whatever `token_hash` the URL carries with nothing tying it to the person holding the browser, so an attacker can link a victim a token for the attacker's own account and have the victim end up signed in as them. Pre-existing on the callback; the interstitial's Confirm button makes the phish look more legitimate. No clean fix — Supabase won't reveal the account behind a token without spending it — so this needs design work (e.g. refuse when a different user is already signed in).
- **Noted**: 2026-08-18

### Extract a shared redeemEmailToken module

- **ID**: IMP-089
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `frontend/app/auth/callback/route.ts`, `frontend/app/auth/confirm/actions.ts`
- **Why**: Both paths carry their own copy of the verifyOtp call, the error-to-/login shape, and the recovery-vs-next routing; they build the Supabase client differently too (one uses `createServerSupabase`, the other hand-rolls `createServerClient`). Two reviewers flagged it. Deferred to keep the scanner fix reviewable.
- **Noted**: 2026-08-18
- **Update (2026-09-08)**: Verified — PR #967 (2026-08-19) architecturally split the flows and extracted `frontend/lib/auth/emailTokens.ts`, so the entry's headline duplication is largely gone. What remains: the recovery-vs-next redirect logic is still reimplemented in both files (`callback/route.ts:96-104` vs `confirm/actions.ts:33-42`), and client construction still differs (hand-rolled `createServerClient` vs `createServerSupabase()`).

### PKCE ?code= links are still redeemed by a plain GET

- **ID**: IMP-090
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/app/auth/callback/route.ts` (the `if (code)` branch)
- **Why**: The interstitial protects `token_hash` links, but a link that arrives as `?code=` is exchanged on GET, so a scanner can spend it. Measured live: of 29 recovery flows in 60 days, 5 issued a PKCE code, plus 5 of 9 signup flows — so this shape is in real use. Repointing the Supabase dashboard email templates at `/auth/confirm?token_hash={{ .TokenHash }}` removes most of the exposure; closing it fully needs the same render-then-confirm treatment for `code`, without breaking OAuth sign-in (which legitimately arrives as `?code=` and should not need a button).
- **Noted**: 2026-08-18
- **Update (2026-09-08)**: **The in-code half of this entry cannot work as written — the dashboard half is the whole fix.** Verified against installed source: `@supabase/ssr` 0.9.0 hardcodes `detectSessionInUrl` and `flowType: "pkce"` in `createBrowserClient` (caller options are spread *before* those keys, so they cannot be overridden), and `@supabase/auth-js` 2.100.1 `_isPKCECallback` fires on `!!(params.code && verifier)` reading `url.searchParams` — query params are parsed, not just the hash. The root layout renders `Navigation` -> `useUser` -> `createClientSupabase()` on **every** route, so serving `/auth/confirm?code=` would spend the code on page load, before any button. A second obstacle: `frontend/middleware.ts:35` exempts `/auth/confirm` only when `token_hash` is present, and its own comment says routing a `code` there "is an infinite redirect loop"; any future attempt must widen that exemption first. **The threat model also needs correcting.** The auto-exchange requires the verifier from *that browser's* storage, so a mail scanner cannot redeem a `?code=` at all — what spends it is the recipient's own browser or prefetcher. That makes this a reliability bug (a reset link that silently fails) rather than the account-takeover risk the entry's wording implies, and it is why this was pulled out of the security batch. The entry's own first recommendation stands and is now the entire remedy: repoint the Supabase dashboard email templates at `/auth/confirm?token_hash={{ .TokenHash }}`, which routes every reset through the interstitial that already works. That is a hosted-dashboard setting, not a code change, so it cannot be done in a PR. The 5-of-29 measurement in this entry is the count of flows still on the `ConfirmationURL` shape; re-derive it from `auth.flow_state.auth_code_issued_at` after changing the template to confirm it reaches zero.

### Implement validatePagination and route the hand-rollers through it

- **ID**: IMP-094
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/lib/api/validatePagination.ts` (to create), `frontend/app/api/teams/search/route.ts:74`, `frontend/app/api/announcements/route.ts:17`, plus four other `/api` routes
- **Why**: CLAUDE.md described this as an existing shared helper in three places, but it is implemented nowhere, so six routes hand-roll limit/offset parsing. Two of them pass unvalidated input straight through and produce NaN. The correct logic already exists inline in `app/api/rankings/national/route.ts:21-37` and can be lifted. The stale doc rows were removed in PR #1005; the helper itself was left out as a code change.
- **Noted**: 2026-08-22

### Stop calculate-rankings from starting while data-hygiene is still merging teams

- **ID**: IMP-097
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `.github/workflows/calculate-rankings.yml:8`, `.github/workflows/data-hygiene-weekly.yml`
- **Why**: Hygiene starts Mon 11:00 UTC and has been running about 2.5 hours; rankings start 12:30, so rankings read team identities while hygiene is still merging them. Observed overlapping on 3 of the last 4 Mondays. A `workflow_run` trigger gated on hygiene completing removes the race without guessing at a longer delay.
- **Noted**: 2026-08-22

### Route the weekly blog commit through a PR now that main has a ruleset

- **ID**: IMP-098
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/marketing_pipeline.py:976`, `.github/workflows/marketing-pipeline.yml`
- **Why**: The script runs `git push origin main` with `GITHUB_TOKEN`; the `main` ruleset (2026-08-22: PR + 7 CI checks required, squash only) rejects that push, so the next publish fails at the push step. A PAT secret plus push-branch + `gh pr create` + `gh pr merge --auto --squash` fixes it and also closes the Vercel-webhook gap in `.claude/rules/vercel-ops.md`. Rulesets cannot list `GITHUB_TOKEN` as a bypass actor.
- **Noted**: 2026-08-22

### Add the missing power_score_true migration for rankings_full

- **ID**: IMP-101
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `supabase/migrations/`, `src/rankings/data_adapter.py:1006-1065`
- **Why**: The adapter upserts `power_score_true`/`power_score_final`, but no checked-in migration ever adds those columns (only `rank_in_cohort_final` got one); the live DB has them from a hand-applied change. A fresh `supabase db push` from migrations alone would make the ranking save fail. Add an idempotent `ALTER TABLE rankings_full ADD COLUMN IF NOT EXISTS` migration and repair the ledger.
- **Noted**: 2026-08-23
- **Update (2026-09-08)**: Verified — `power_score_true` has no `ADD COLUMN` or `CREATE TABLE` anywhere in `supabase/migrations/*.sql`, only a code comment at `20260404000000_add_rank_in_cohort_final.sql:2-3`. The entry overstates by one column: `power_score_final` **does** have provenance (`20250120130000_create_rankings_full.sql:71`). One missing column is still enough to fail a fresh `supabase db push`, because `v53e_to_rankings_full_format` (`src/rankings/data_adapter.py:1063-1064`) is the single adapter for both engines and upserts both unconditionally.
- **Update (2026-10-14)**: `teams.team_name_original` is a second production column no migration creates, and the reconcile triage and many scripts read it. Add it in the same migration and drop it from `OUTSIDE_MIGRATIONS` in `tests/unit/test_skill_check_offline.py`, whose still-missing test fails once a migration adds it.

### Make the reviewer agents' fallback diff survive a missing origin/main ref

- **ID**: IMP-102
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/agents/ranking-change-reviewer.md`, `.claude/agents/migration-reviewer.md`
- **Why**: Codex P2 on PR #1011 (merged as-is): `git diff --merge-base origin/main` errors with "ambiguous argument" on checkouts lacking the origin/main ref. Add "fetch first; fall back to local main" wording.
- **Noted**: 2026-08-23

### Strip or explain the retired-pack provenance stamps in brand/*.md

- **ID**: IMP-103
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `brand/learnings.md`, `brand/stack.md`, `brand/voice-profile.md`, `brand/positioning.md`
- **Why**: Their "updated_by: /brand-voice" / "Vibe Marketing Skills" stamps point at a pack with zero definitions left in the tree (menu doc deleted 2026-08-23; commands were already dead). Strip the four stamps or add a one-line retirement note.
- **Noted**: 2026-08-23

### Speed up ML residual + explainability persistence in the weekly ranking run

- **ID**: IMP-105
- **Status**: open
- **Type**: plan
- **Category**: performance
- **Where**: `src/rankings/calculator.py:1883` (`_persist_game_residuals`), `src/rankings/calculator.py:91` (`_persist_game_explainability`)
- **Why**: ~55 of 150 min of the weekly run is these row-batch writes (profile: `.turbo/reports/ranking-run-profile-2026-08-17.md`). Larger RPC payloads or a staging-table merge would cut the run by a third.
- **Noted**: 2026-08-24

### Give compute_all_cohorts a single no-persistence preset instead of four loose kwargs

- **ID**: IMP-108
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/rankings/calculator.py:2473-2477` (`compute_all_cohorts` flags; `RankingContext` at :49-51 already groups three)
- **Why**: Callers hand-assemble persist_game_residuals / persist_game_explainability / save_snapshot / calculate_rank_changes_enabled, and the three non-production callers disagreed three ways — which produced the backfill_prediction_feature_history explainability leak fixed 2026-08-24. A `read_only` flag or NO_PERSISTENCE kwargs constant would make a future fifth writer fail closed. Escalated from the dry-run-fix code review; deferred by scope discipline. Would also obsolete the two hand-enumerated flag lists (replay test in tests/unit/test_backfill_prediction_feature_history.py and the caller kwarg blocks), closing the round-3 P3 about a future persist_* flag slipping the replay path.
- **Noted**: 2026-08-24

### Add the prediction-feature snapshot writer to SKILL.md's stage 10

- **ID**: IMP-109
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `.claude/skills/rankings-algorithm/SKILL.md` stage 10 vs `src/rankings/calculator.py:3347-3358`
- **Why**: Stage 10 names `save_ranking_snapshot()` but omits its sibling `_save_prediction_feature_snapshot_safe()` → `prediction_feature_history`, and presents both as unconditional; both are gated by `save_snapshot` (skipped under --dry-run). Round-3 review P3, deferred as pre-existing text outside the dry-run branch.
- **Noted**: 2026-08-24

### Audit the `teams.birth_year` rows the dashboard's old stale-map write stamped

- **ID**: IMP-110
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `teams.birth_year` (database column); `scripts/enrich_instagram_handles.py`, which searches and scores on the stored year
- **Why**: The dashboard once wrote a stale age→birth-year map over `teams.birth_year`. The write itself was removed 2026-08-24, but the rows it stamped were never audited, and they need name- or provider-sourced correction rather than a blanket increment — a corrupted year actively misleads `enrich_instagram_handles.py`. Scope the affected population first; nobody has measured it.
- **Noted**: 2026-08-24
- **Update (2026-09-07)**: Retitled. The original entry was the calendar-year scrape-eligibility bug, marked URGENT, and **that half is done** — #1018 moved `scrape_games.py` and `drain_queue._excluded_birth_years` onto `team_utils.scrape_excluded_birth_years` (season-derived), and migration 20260824120000 moved the six RPCs to match. Verified live 2026-09-07. Only the `teams.birth_year` audit, always a follow-up rather than the headline, is still open, so the title and `Where` now name it. Left open rather than closed because that audit has not been done.

### Single-source modular11's age-to-birth-year derivation

- **ID**: IMP-111
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `src/models/modular11_matcher.py:184-196` (`_birth_year_from_age_group`)
- **Why**: A third live age→birth-year derivation with its own season arithmetic (`now.year + 1 if month >= 8`) that returns None outside ages 13-18 — diverges from `team_utils`/`AGE_GROUPS` and violates the ranking-changes single-source rule. Read `AGE_GROUPS[age]["birth_year"]` or a shared helper instead.
- **Noted**: 2026-08-24

### Move the Supabase MCP server to Supabase's hosted HTTP/OAuth endpoint

- **ID**: IMP-113
- **Status**: deferred
- **Type**: plan
- **Category**: dx
- **Where**: `.mcp.json`; the `SUPABASE_ACCESS_TOKEN` block in `.env.example`; CLAUDE.md § Environment Variables
- **Why**: Supabase's Claude Code docs prescribe `https://mcp.supabase.com/mcp` (`read_only=true`, `project_ref`) over the npx stdio package, removing the account-wide PAT — which `--read-only`/`--project-ref` do not constrain — and the local `npx -y` execution surface. Costs a browser login per machine/worktree, and headless/CI runs would still need a token, so stdio + PAT stays the default.
- **Noted**: 2026-08-24
- **Trigger**: Revisit only if the stdio+PAT setup breaks or Supabase deprecates it. The hosted HTTP/OAuth move was reviewed and explicitly declined on 2026-08-24 in favour of staying on stdio+PAT, citing the same per-machine-browser-login tradeoff this entry names. Open by decision, not neglect.

### Decide whether all movers surfaces adopt the homepage's stricter definition

- **ID**: IMP-115
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: `frontend/lib/movers.ts` (band+recency filters), `frontend/lib/cohort-seo.ts:56-80` (Rising/Falling), `get_biggest_movers` RPC → `/api/infographic/movers`
- **Why**: The homepage now filters movers to the top-500 band (both endpoints) plus played-in-window; cohort SEO pages and the social-graphic RPC still surface churn-driven 2,000-spot swings, so three surfaces answer "who moved most" differently. Product call: unify or document the difference.
- **Noted**: 2026-08-24

### Extract one shared rank-delta badge component

- **ID**: IMP-116
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `components/RecentMovers.tsx`, `components/RankingsTable.tsx:151-171` (`RankingsRow`), `components/CohortSEOContent.tsx:86-125`, `components/insights/InsightModal.tsx` (`DeltaIndicator`)
- **Why**: Four implementations of icon + abs(change) + green/red each pick their own sign semantics — the watchlist shipped inverted colors because of it (fixed 2026-08-24). Move `DeltaIndicator` out of InsightModal, add a filled-badge variant, and make it the single home for direction semantics.
- **Noted**: 2026-08-24
- **Update (2026-10-11)**: Re-anchored: the rank-change badge cited as `RankingsTable.tsx:549-570` now lives in `RankingsRow`, `components/RankingsTable.tsx:151-171`.

### Extract the React mount/unmount test harness into frontend/test/

- **ID**: IMP-118
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `frontend/test/`, `frontend/components/{GlobalSearch,ComparePanel,RecentMovers}.test.tsx`, `frontend/components/insights/DeltaIndicator.test.tsx`
- **Why**: Four files hand-roll the same createElement/createRoot/`act(unmount)`/remove lifecycle, so a React `act` semantics change needs four fixes — `ComparePanel.test.tsx` still imports `act` from the removed `react-dom/test-utils` path while the newer files import it from `react`. `frontend/test/` now exists (fixtures.ts, setup.ts, supabase-mock.ts) as a home for a `mountComponent()`/`cleanup()` pair.
- **Noted**: 2026-08-24
- **Update (2026-10-12)**: Four more hand-rolled harnesses: `frontend/hooks/useTeamSearch.test.tsx` and `frontend/components/{UnknownOpponentLink,MergeTeamsDialog,ScopedTeamSelector}.test.tsx`.
- **Update (2026-10-14)**: Eight more: `frontend/app/watchlist/__tests__/page.test.tsx`, `frontend/test/ranked-games-copy.test.tsx` and `frontend/components/{Breadcrumbs,FindYourTeamButton,Navigation,RankingsFilter,RankingsFilter.focus,SkipLink}.test.tsx`.

### Remove `has_modular11_alias` end-to-end

- **ID**: IMP-119
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `frontend/hooks/useTeamSearch.ts` (`fetchModular11TeamIds` :23-46, field at :139), `frontend/lib/api.ts:301-314,536`, `frontend/lib/matchPredictionService.ts:249-262`, `frontend/lib/types.ts:60`, `frontend/types/RankingRow.ts:14`, plus fixtures in four test files
- **Why**: After `teamDisplayName` (branch `show-team-name-in-rankings`) the flag's only reader is `utils.ts:192` inside `composeTeamDisplay`, reachable only when `team_name` is blank or `unknown_`-prefixed. Production count of teams meeting both conditions was 0 on 2026-08-27; only a newly scraped modular11 team makes it nonzero, and in that window it is actively harmful — it forces `return team.team_name`, rendering the literal `unknown_12345` instead of the club-composed label. Supersedes IMP-034. Not urgent: `useTeamSearch` has a module-level 10-minute cache, so its ~3 serial PostgREST round-trips cost once per session, not per search. Remove all three writers together — deleting only the `useTeamSearch` fetch leaves the field populated on some paths and not others.
- **Noted**: 2026-08-27
- **Update (2026-10-12)**: `useTeamSearch` no longer writes the flag, so `fetchModular11TeamIds` and the cost behind "Not urgent" are gone. That leaves the split the Why warns about (search rows never carry the flag; `frontend/lib/api.ts` and `frontend/lib/matchPredictionService.ts` still set it, and the rankings RPCs keep it on `RankingRow`), but in the harmless direction, since the flag only ever forced the raw `unknown_` name.
- **Update (2026-12-02)**: `rankingsName` in `frontend/lib/rankingsDisplayName.ts` now reads the flag too: a row with it counts as MLS NEXT beside the `MLS_NEXT_HD`/`MLS_NEXT_AD` league check and keeps `teamDisplayName`'s name on the rankings boards. Removing the flag must keep that league check, or drop this reader deliberately.

### No tests anywhere under components/infographics/

- **ID**: IMP-122
- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `frontend/components/infographics/` (10 modules: 5 canvas renderers + 5 preview components), `frontend/components/infographics/Top10Infographic.tsx:254-266`
- **Why**: Ten modules, zero tests. `smoke-infographics.yml` checks HTTP status on the OG routes daily, not rendered text, and is not a required `ci.yml` check. The five `*Preview.tsx` components need no canvas and are assertable today. Pairs with IMP-030, which covers the truncation helper the renderers should share.
- **Noted**: 2026-08-27
- **Update (2026-09-08)**: Re-anchored — `rankingMoversRenderer.test.ts` now exists but covers `generateMoverData`'s data logic only, not rendering. All five `*Preview.tsx` components (BiggestMovers, HeadToHead, LeagueDistribution, StateChampions, TeamSpotlight) still have zero test files, and `smoke-infographics.yml` checks HTTP status only.

### Fold ScopedTeamSelector into the shared search-row pattern

- **ID**: IMP-123
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `frontend/components/ScopedTeamSelector.tsx:120,207-212,222-223`, `frontend/components/TeamSelector.tsx`, `frontend/app/api/teams/search/route.ts:33`, `frontend/hooks/useTeamSearch.ts:90`, `frontend/CLAUDE.md` pitfall 10
- **Why**: `ScopedTeamSelector` is a near-clone of `TeamSelector` — same `highlightMatch`, same `selectedIndex` keyboard model, same markup — but hand-rolls its row label three different ways and has no `aria-label` at all, where its three siblings do. Pitfall 10 lists only the three `useTeamSearch` consumers, so this fourth surface is missed by exactly the grep the pitfall tells you to run; it fetches `/api/teams/search`, whose select list returns neither `league` nor `distinction`.
- **Noted**: 2026-08-27
- **Update (2026-10-12)**: Re-anchored: `/api/teams/search` calls the `search_teams` RPC, which returns `league`, `distinction` and `is_ranked`, so the `route.ts:33` select list and `useTeamSearch.ts:90` no longer exist; the row label is now `ScopedTeamSelector.tsx:123,214-219,230-231`. Pitfall 10 names this component and `MergeTeamsDialog`, which also fetches the route itself with its own row type and, unlike this one, has no guard against an older response landing last. `useTeamSearch` cannot replace either as it stands: it takes only `{ limit, excludeId }` and caches by query and limit, while both send `ageGroup`, `gender` and `stateCode`.
- **Update (2026-12-03)**: `useTeamSearch` also takes a `cohort` now, but it only reorders the rows it reads (that age and gender first) and filters nothing, so it is still no substitute for the server-side `ageGroup`/`gender`/`stateCode` filter these two send.

### Clamp the Top10 infographic preview so it matches the canvas export

- **ID**: IMP-124
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: `frontend/components/infographics/Top10Infographic.tsx:254-266`, compare `frontend/components/infographics/StateChampionsPreview.tsx:181-186`
- **Why**: The name div sets `lineHeight: 1.2` with no `whiteSpace: 'nowrap'` and no line clamp, while its sibling preview clamps at 2 lines and the canvas export truncates by measured width. Registered names are materially longer than the club labels they replaced (see IMP-030), so a long name wraps and grows the row in the preview while the exported PNG ellipsizes it — the operator approves one image and ships another. Split out of IMP-122 so it does not close with that entry's test work.
- **Noted**: 2026-08-27

### Hoist the team_scrape_log bulk writer into src/etl/bulk_ops.py

- **ID**: IMP-129
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `scripts/drain_queue.py:113-153` and `scripts/scrape_games.py:57-98` (byte-identical `_bulk_log_team_scrapes`), `scripts/process_missing_games.py` (`_flush_scrape_log`)
- **Why**: Three copies of the same writer — same 500-row batching, same row shape, same `update_last_scraped_at` flag, same swallowed-insert warning, same `bulk_update_last_scraped_at` handoff. `src/etl/bulk_ops.py` already hosts that RPC helper and all three files import from it. The third copy is a method rather than a module function and does not share the name, so a grep for the other two misses it. Generalising needs only `provider_id` per entry instead of per call, which `_flush_scrape_log` already does.
- **Noted**: 2026-08-27

### Give the scrape-eligibility predicate one definition via a security_invoker view

- **ID**: IMP-130
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `supabase/migrations/20260827100200_find_topup_teams.sql`, `supabase/migrations/20260827100300_scrape_eligibility_skips_inactive_teams.sql`, `tests/unit/test_scrape_activity_predicate.py`
- **Why**: The rule is currently pasted byte-identically into `find_stale_teams`, `find_discovery_teams` and `find_topup_teams`, held together by a drift test. Sharing it as a scalar SQL function genuinely will not work — `inline_function()` refuses a body with `hasSubLinks` and the rule carries an `EXISTS`. A view does: `is_simple_subquery()` does not reject sublinks, so the qual is pulled up into each caller's `WHERE` and the plan is unchanged. Needs an explicit `REVOKE SELECT ... FROM anon, authenticated`, since Supabase's default privileges would otherwise expose it over PostgREST. Would retire three copies, most of the drift test, and the requirement that the block stay schema-qualified to suit whichever caller runs under `search_path = ''`.
- **Noted**: 2026-08-27

### Merging a double-import duplicate leaves the fixture recorded twice against the survivor

- **ID**: IMP-137
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/rankings/data_adapter.py:291`, `scripts/cleanup_dupe_games_by_composite.py`
- **Why**: `execute_team_merge` never touches `games`, so when two rows held the same match because it was imported twice, both rows now resolve to the survivor and its schedule contains the match twice. Nothing downstream removes them: the adapter dedupes with `drop_duplicates(subset=["id"])` — the game row's own id — so both copies feed the engine, and `game_uid` embeds master team ids so they never collided on insert either. Measured 604 duplicated fixture tuples across a 200-merge sample of the 2026-08-27 batch; no ranking run has consumed them yet (last run 101 days ago). `cleanup_dupe_games_by_composite.py` cannot find them — it keys on the raw master ids, which still differ — and it deletes rows outright, against the game-immutability rule. Decide between merge-resolved dedupe in the adapter and marking the redundant copies `is_excluded`.
- **Noted**: 2026-08-27
- **Update (2026-08-31)**: Decided in favour of `is_excluded`, and the existing backlog is cleared. `scripts/exclude_merge_duplicate_games.py` groups every game in a merge cluster by merge-resolved `(home, away, date, home_score, away_score)`, keeps the copy naming the surviving row and excludes the rest. Applied 2,135 exclusions (50 verified, then 2,085); merge-created duplicates now measure 0, all 2,135 kept counterparts verified still live. The full 639-merge batch held 2,062 of them, not the 604 the 200-merge sample projected. What remains open is prevention: this is a manual repair that must be remembered after every merge batch, and it belongs in `execute_team_merge` or a post-merge workflow step, the way `20260822000000` closed the stranded-fixture hole at the source. Two findings for whoever takes that on — the discriminator is that the two rows carry *different* raw master ids, since a genuine same-day rematch recorded once carries identical ones; and the grouping key must keep home/away orientation or it collapses real reverse fixtures. Separately, 842 same-date same-score groups sharing identical raw ids remain untouched here: those are the pre-existing double-import class `cleanup_dupe_games_by_composite.py` targets, not merge damage.
- **Update (2026-08-31, second)**: `is_excluded` **cannot** fix that same-id class, and the attempt was reverted. `EnhancedETLPipeline`'s auto-exclude cascade (`src/etl/enhanced_pipeline.py:1899-1926`) keys on `(sorted raw master ids, scores)` for a `game_date`, which both copies of a same-id duplicate share exactly. Excluding one therefore makes the next import touching that fixture exclude its twin, and the match leaves the rankings entirely. Measured: 50 rows excluded 2026-08-31, 48 twins gone within minutes (`process-missing-games` runs every 15 min); all 100 restored, `games.is_excluded` back to 8,088. The merge-damage class is immune only because its two copies carry differing raw ids, so the excluded copy's cascade key never matches the survivor's — the same property that distinguishes the two classes. `scripts/exclude_merge_duplicate_games.py` now refuses the same-id class at every scope and prints `SAME_ID_NOTE` explaining why. Fixing it needs the source: a `game_uid` stable across recipe changes and across a team holding two provider ids, or an importer matching on merge-resolved fixture identity. Diagnosis of the 842: ~97% modular11, whose uid moved from integer team ids to UUIDs so an Apr 2026 re-scrape did not collide with its own Dec 2025 rows; the rest gotsport/tgs where one team held both a registration id and a real team id.
- **Update (2026-09-08)**: Verified — the repair half shipped (`scripts/exclude_merge_duplicate_games.py`, `2d84ab056`, PR #1068). The prevention half has not: a repo-wide search finds no caller at all — no merge script and no workflow invokes it — so it is still a manually-remembered step after every merge batch.
- **Update (2026-11-02)**: A neighbouring import-time source is closed: `EnhancedETLPipeline._check_duplicates_by_master_ids` now pairs stored and incoming games on merge-resolved team ids, so a game imported after a merge fills or matches the row saved under the merged-away id instead of adding another copy. Rows already doubled before a merge, and the same-id class above, are untouched: `exclude_merge_duplicate_games.py` is still the manual repair after a merge batch, so this entry stays open.

### Modular11 import files some U13 fixtures onto the U14 team row

- **ID**: IMP-138
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: Modular11 / MLS NEXT import path; `games` rows whose `source_url` is under `modular11.com`
- **Why**: `Los Angeles Football Club U14 HD` carries games such as `LAFC U14 HD 6-2 San Diego FC U13 HD` on the same date and with the same score as the real `LAFC U13 HD 6-2 San Diego FC U13 HD`. The same shape repeats against FC Golden State, SoCal Reds, Santa Barbara, LA Galaxy, Total Futbol Academy and Phoenix Rising. Both LAFC rows are genuine squads, so this is game mis-attribution rather than a team duplicate — it inflates the U14 row's record and makes shared-fixture duplicate detection fire on legitimately distinct team pairs across MLS NEXT clubs (Hoover-Vestavia HD/AD, Michigan Wolves U15/U16, Albion SC U15/U16). Surfaced while sizing duplicate candidates on 2026-08-27; Modular11 was excluded from that work by operator decision, so this was noted rather than pursued.
- **Noted**: 2026-08-27

### Unknown-name backfill has no record of a failed resolution attempt

- **ID**: IMP-139
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/backfill_unknown_team_names.py` (`fetch_placeholder_teams`), `.github/workflows/backfill-unknown-team-names.yml`
- **Why**: Candidates are selected only by the placeholder name pattern plus the new provider-ID bound, so nothing marks a team as already tried and 404'd, or tried and returned no usable name. Every rankings-space placeholder that fails to resolve is re-fetched by the every-15-minute cron at 12s/call indefinitely, on the shared per-IP GotSport WAF budget that workflow's own cron comment exists to protect, and the pool cannot drain below its unresolvable residue. The run summary already prints "Gone from GotSport (404, needs marking)" — the marking is the missing half. Wants a persisted attempt/outcome marker (a `teams` column or a small attempts table) that `fetch_placeholder_teams` excludes on. Surfaced by the code review of the max-provider-id change on 2026-08-28; out of scope for that PR.
- **Noted**: 2026-08-28

### Seven hand-copied GotSport resolvers, two of them still reading keys that do not exist

- **ID**: IMP-142
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/backfill_missing_state_codes.py:152-157`, `scripts/backfill_missing_club_names.py:103-108`, plus five more copies in `scripts/`
- **Why**: Seven scripts carry a byte-identical `GotSportResolver` against `team_ranking_data/team_details`, differing only in timeout default and output key prefixes. Four were corrected on `fix/opponent-cohort-inheritance`; these two still read `full_name`/`state`/`age`/`gender`, which that endpoint has never returned. Both run in `update-missing-club-and-state.yml` (Mon 10:00 UTC), currently failing — the state backfill's entire GotSport tier is inert because `_normalize_to_state_code` receives `""` on every call while the run reports success. `state_code` is load-bearing for location-scoped fuzzy matching. Fix both, then extract one dependency-free resolver into `src/utils` so the next copy cannot drift; `src/utils/team_association_map.py` and `src/utils/age_group.py` are the precedent for a module these three-package workflows can import. Note `src/scrapers/gotsport.py:1008` `_zenrows_get` already probes this endpoint with a retry policy and an outcome taxonomy, and `scripts/assign_team_states.py:395-414` uses it -- but it imports bs4, which the hygiene workflow does not install, so it can be the model rather than the import. `tests/unit/test_team_association_map.py` now derives the script list from the endpoint and names these two in `KNOWN_BROKEN`; fixing one turns that list red until it is removed.
- **Noted**: 2026-08-30
- **Update (2026-08-30)**: The impact claim in this entry was wrong, measured after writing it. Missing `state_code` is a TGS problem, not a GotSport one: of 2,345 teams without a state, 2,192 are TGS and only **6** have a GotSport alias at all, so correcting that resolver reaches six rows. `backfill_missing_club_names.py` is not broken either -- it reads `club_name`, which is a real key, and GotSport genuinely returns `"club_name": null` for its candidates (verified against four live records). Both steps report 0 because there is nothing to find. What remains is consistency, not impact: two copies still read keys the endpoint lacks, and a future caller will copy whichever it opens first. `src/utils/gotsport_team_details.py` now exists as the extraction target.

### The unknown-opponent due-diligence gate approves when it has no evidence

- **ID**: IMP-143
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/due_diligence_unknown_opponents.py:362-450`
- **Why**: Every component of `core_ok` is spelled `!= "mismatch"`, so a missing provider field scores `"unknown"` and passes. A GotSport outage therefore disables the gate wholesale rather than closing it, and `apply_unknown_opponent_matches.py` then upserts `team_alias_map` and updates `games` FKs under the service-role key on matches nothing compared. Games are immutable, so a bad backfill is not cleanly reversible. Should require positive cohort evidence to approve rather than absence of contradiction. Related: IMP-144 makes the no-evidence path more likely. Round-two review measured the other side of the same gate: `team_association` agrees with stored `state_code` on only 91.3% of probes, so activating `state_check` demotes roughly one correct link in twelve to manual review. The verdict logic is inline in `main()` between two Supabase round trips and cannot be tested; lifting it into a pure `_verdict(unknown, team, ...)` is the precondition for measuring either effect.
- **Noted**: 2026-08-30
- **Update (2026-09-08)**: Exposure is higher than this entry assumes. CLAUDE.md's claim that only `export_unknown_opponents.py` builds a resolver on the weekly run is wrong: `due_diligence_unknown_opponents.py:282` and `discover_teams_from_opponents.py:543` both construct `GotSportResolver()` unconditionally, with no flag. Verified 2026-09-08. So the vacuous-approval gate at `due_diligence_unknown_opponents.py:429-439` is reachable on live weekly runs, not theoretical.
- **Update (2026-11-09)**: Measured, and the gender component is fixed. In the 2026-11-03 weekly run's artifacts, the gate's own lookups answered 0 of 88 candidates while the export step had GotSport's answer for every one of them, so `club_check`, `age_check`, `state_check` and `tier_check` compare against nothing in production. `gender_check` no longer does: on `fix/stop-opposite-gender-record-links` it reads the export's gender through a new `unknown_provider_gender` match-report column, plus both teams' names, and holds a record nothing reads (`gender_check == "ok"` or `"coed"` is required). The other four checks still pass on absence.
- **Update (2026-11-10)**: Coed no longer passes: `gender_check == "ok"` is required, and a record the export files as Coed is held as `"coed"` whatever its other gender readings (owner: PitchRank does not rank coed teams). The gate's own lookups are now paced through `TeamDetailsPacer`, so they may start answering in CI; whether that gives the other four checks something to compare is unmeasured.

### No GotSport resolver throttles, retries, or identifies itself

- **ID**: IMP-144
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: all seven `GotSportResolver` copies in `scripts/`
- **Why**: Each uses a bare `session.get` with no `Retry` adapter, no inter-request delay and the default `python-requests` User-Agent, against an endpoint family the `scraper-patterns` skill documents as CloudFront-WAF-fronted with a multi-minute per-IP lockout. A 403 lockout, a 429, a timeout and a genuine 404 are indistinguishable at the `except Exception` boundary. Partly addressed on `fix/opponent-cohort-inheritance`: a 404 is now cached as the permanent answer it is, and transient failures are no longer cached, so a WAF block costs one retry per row rather than poisoning the id for the run (measured at ~1.6 resolve calls per team). Still absent everywhere: the prescribed `Retry(total=2, backoff_factor=1, status_forcelist=[429,500,502,503,504])`, an explicit User-Agent, and a `random.uniform` delay. Do not hand-roll an eighth policy -- `src/scrapers/gotsport.py` already has `get_waf_breaker()` and `_zenrows_get`; the open question is how to reach them from a workflow that installs only supabase, python-dotenv and requests.
- **Noted**: 2026-08-30
- **Update (2026-09-08)**: Corrected — the claim that no resolver retries is not uniform. `scripts/backfill_unknown_team_names.py` has had `get_waf_breaker()` plus a 2-attempt retry and 12s delay since 2026-08-18 (`eebe2b757`), predating this entry. The other copies (`auto_match_unknown_opponents.py`, `discover_teams_from_opponents.py`, `export_unknown_opponents.py`, `due_diligence_unknown_opponents.py`) still have none; two sleep 0.2s with no retry. No copy sets a custom User-Agent — that half of the entry holds everywhere.
- **Update (2026-11-10)**: auto_match, discover, export and due_diligence now send every lookup through `src/utils/gotsport_team_details.TeamDetailsPacer`: 3 s apart, one 300 s wait and retry on a CloudFront 403, then no more lookups for the rest of that script's run, so a lasting block ends that script's lookups instead of costing a retry per row. The pacer copies `WAFBreaker`'s wait-once-then-stop rule rather than reaching it (those workflows still cannot import `get_waf_breaker()` or `_zenrows_get`); the two share the block detector and cooldown default, which `src/scrapers/gotsport.py` now imports from this module, so they cannot disagree on what a block is. The module needs no package beyond requests. Still absent everywhere: a custom User-Agent and any retry on a 429, 5xx or timeout.

### The repo asserts two contradictory readings of GotSport's display_age_group

- **ID**: IMP-145
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/backfill_unknown_team_names.py:27-29` vs `scripts/discover_teams_from_opponents.py:_build_team_metadata`
- **Why**: The backfill states as a deliberate decision that `display_age_group` is the registered event cohort rather than the birth-year cohort, that the two disagree across the Aug 1 rollover, and that it therefore never writes `age_group`. Discovery now treats the same field as its highest-precedence cohort source, and due diligence compares it against stored rows. Live sampling on 2026-08-30 found them agreeing, but that is one point in the season — the claimed divergence is a rollover effect. One position is wrong; whichever loses, the other's comment should be corrected in the same change so the contradiction does not outlive it. Same hazard class as the TGS U-age labels in CLAUDE.md.
- **Noted**: 2026-08-30
- **Update (2026-10-12)**: The owner decided GotSport's cohort may decide an age in set cases, through the reconcile-gotsport triage only (rules recorded in CLAUDE.md's age section); every other reader keeps a provider cohort as a veto. The backfill-versus-discovery contradiction this entry is about stays open.

### Repair the 2,937 teams stored outside the boarded cohorts

- **ID**: IMP-147
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `teams.age_group` (database column), `scripts/repair_out_of_board_cohorts.py`
- **Why**: This is three populations, not one. **u8/u9 (2,871 rows) are accurate** -- GotSport reports real U8 and U9 teams and PitchRank does not board them; leave them. **u20 (1,597) needs season evidence**: a blanket fold into u19 would put aged-out 2006 squads on the U19 board, because a stored U-age does not say which season wrote it (sampled names include `Milan 2006` and `Delaware County FC 2006 1` alongside genuine `U19 MLS NEXT HD`). **The impossible cohorts (u0/u3-u7/u21) are the tractable part** and are handled by `scripts/repair_out_of_board_cohorts.py`.
- **Noted**: 2026-08-30
- **Update (2026-09-08)**: **Re-derive the counts before acting** — the figures in this entry do not foot (u8/u9 2,871 + u20 1,597 exceeds the title's 2,937). Verified 2026-09-08: `scripts/repair_out_of_board_cohorts.py:45` covers u0-u7/u21/u22 and deliberately excludes u8/u9 and u20, so u20 has no repair path. The creation path is still live, not historical debt — `src/utils/age_group.py:32-47` passes through any `u<N>` with no range check, and IMP-149 is still open.

### Carry provenance on a derived cohort so an opponent's can never be persisted

- **ID**: IMP-148
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/auto_match_unknown_opponents.py::build_unknown_profile`, `scripts/discover_teams_from_opponents.py::_build_team_metadata`
- **Why**: The derivation ladder ends in `top_known_team_age_group`, the cohort of the team this one played, and the CSV column that carries it downstream is indistinguishable from a cohort the team's own record supplied. `fix/opponent-cohort-inheritance` made the provider tier work so the fallback fires far less, but it is still reachable: a row with no provider data and an unparseable name is created in its opponent's cohort. The same applies to state, which is worse after that change — the export now writes the team's own mapped association into `unknown_state_used`, so discovery's comment calling it "the opponent's state" is stale and it discards authoritative data on a transient lookup failure. Tag each field with the tier that produced it, let candidate narrowing use an opponent-derived value, and refuse to persist one.
- **Noted**: 2026-08-30
- **Update (2026-09-08)**: Verified — the state-staleness half is fixed (`discover_teams_from_opponents.py` now describes `unknown_state_used` correctly; no `top_known_team_*` reference remains there). The core ask is untouched: `UnknownProfile` (`scripts/auto_match_unknown_opponents.py:156-161`) still carries plain untagged `age_group`/`gender`/`state_code`, and `build_unknown_profile` still falls back to `top_known_team_*` with no tier tag and nothing refusing to persist it.
- **Update (2026-11-08)**: Gender shows the same shape at scale. A census found 1,268 live teams whose name contradicted their stored gender, and GotSport's `display_gender` contradicted the column on 54 of 60 sampled and 23 of 24 created since 2026-10-01, well after `fix/opponent-cohort-inheritance`. Six boys teams from one U10 division were all stored as girls. The path is unproven: `_build_team_metadata` keeps the CSV's gender when its own lookup returns nothing, which fits but was not traced. The newest flagged row is from 2026-10-27, and none of the 2,092 rows created since 2026-11-01 is flagged, so it may have stopped.
- **Update (2026-11-09)**: For gender, the provenance half now exists for the link gate. `auto_match_unknown_opponents.py` writes the export's own GotSport gender to `unknown_provider_gender`, separate from `unknown_gender_used`, and `due_diligence_unknown_opponents.py` reads only the former (`fix/stop-opposite-gender-record-links`). Age and state are still untagged, and discovery still persists `unknown_gender_used`.

### GotSport labels aged-out teams U21, and the chain now creates them

- **ID**: IMP-149
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/utils/age_group.py`, consumed by `scripts/discover_teams_from_opponents.py`
- **Why**: `team_utils.calculate_age_group_from_birth_year` returns None for a computed age of 21 because 2006 has aged out, but the shared normalizer passes `u21` through, so discovery creates the team and the queue scrapes it forever. Live probing found 11 of 12 sampled 2006-cohort teams labelled `U21`, roughly 21 of 2,553 distinct unknown ids per weekly run. Refusing it outright is not the fix — a bare None hands the row to the opponent fallback — so this wants an explicit aged-out outcome that skips creation with a reason, alongside the IMP-147 cleanup of the 8 `u21` rows already stored.
- **Noted**: 2026-08-30
- **Update (2026-08-30)**: The impossible-cohort pass ran. 13 teams were re-resolved onto real boards (u3 -> u10/u12/u13/u14/u15) and u3 fell from 44 to 31. 58 candidates were deliberately left alone: their GotSport record reads exactly one cohort higher than stored, which is the Aug 1 rollover rather than a correction, so writing it would move them between two unboarded cohorts and churn again next August. 6 more have no cohort at the provider. Remaining here: the u20 population, which still wants its own evidence-based pass.

### A blank state_code is decided as a fill but can never be written

- **ID**: IMP-150
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` `_decision` / `apply_decision`, `apply_team_state` in `supabase/migrations/20260829120000_add_team_state_provenance.sql`
- **Why**: `_decision` normalizes `state_code` with `(... or "").strip() or None`, so a team stored blank rather than NULL records `pre_image: None` and is classified as a fill. `apply_team_state` then predicates on `state_code IS NOT DISTINCT FROM p_expected_state_code::character(2)`, which NULL cannot match against a blank-padded `'  '`, so the write returns false, the run reports the team as "moved", and the next run decides it identically — a team that can never be filled and is retried forever. Zero rows are affected today (3,080 NULL, 0 blank, measured 2026-08-31), but `scripts/import_teams_enhanced.py:73` still writes `""` on a CSV import and `scripts/match_state_from_club.py:180-189` pages for both spellings because they have existed. Fix by carrying the raw pre-image separately from the fill/correction classification, or by making the predicate accept both blanks. Found by Codex on #1066; pre-existing, not introduced by `--fills-only`. Related: #1065 closed the creation side of the same split in `GameHistoryMatcher._resolve_state_from_club`.
- **Noted**: 2026-08-31

### `--team <uuid>` on a deprecated team logs a false "no stored state" in the probe ledger

- **ID**: IMP-151
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` `build_snapshot` — the `only_team` branch and the `stored_states` map
- **Why**: `stored_states` is built from `fetch_live_teams`, which filters `is_deprecated = false`, but the `only_team` branch sets `candidates = [only_team]` with no membership check against it. `team_alias_map` carries no such filter, so a deprecated id still resolves a GotSport alias and is still probed. The resulting `team_state_probe_log` row records `stored_state_code` NULL and so `agreed` NULL, which reads as "we asked and it had no state" rather than "it was not in the snapshot" — and the contradiction audit that consumes this ledger cannot tell those apart. Measured 2026-08-31: exactly 2 deprecated teams carry a GotSport alias and both have a `state_code`, so the blast radius is small today, but a row is permanent once written. Fix: check membership in `stored_states` in the `only_team` branch and warn-and-skip rather than probing, which also saves a wasted paid ZenRows call. Raised by two independent reviewers on the probe-ledger branch and kept out of that change to keep it scoped to the ledger.
- **Noted**: 2026-08-31

### anon and authenticated hold TRUNCATE and MAINTAIN on 26 public tables

- **ID**: IMP-153
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: 26 `public` tables, listed in the 2026-12-14 update; `user_profiles` lockdown migration `20260610120000`
- **Why**: Verified live 2026-08-31: `user_profiles` reads `anon=rdDxtm/postgres`. The 2026-06-10 lockdown revoked INSERT and UPDATE and left DELETE (`d`) and TRUNCATE (`D`). DELETE is constrained by RLS policies; TRUNCATE is not governed by RLS at all. Not reachable today — anon reaches Postgres only through PostgREST, which exposes no TRUNCATE verb — so this is defence-in-depth rather than a live hole, and the table's current policies should be read before acting. `user_profiles` holds the Stripe subscription state `reconcile-stripe-daily.yml` reconciles, so loss would be user-visible. Typed investigate because the right fix depends on which roles legitimately delete rows today. Surfaced incidentally by a security review on the probe-ledger branch; unrelated to that change.
- **Noted**: 2026-08-31
- **Update (2026-12-14)**: Wider than `user_profiles`. Read live via `pg_class.relacl`: 26 public tables grant both `anon` and `authenticated` TRUNCATE (`D`): analytics_chat_logs, build_logs, current_rankings, game_corrections, game_explainability, games, homepage_stats, match_prediction_shadow_log, model_training_runs, newsletter_subscribers, outreach_targets, prediction_feature_history, providers, quarantine_games, quarantine_teams, report_card_leads, scrape_watermarks, team_alias_map, team_match_review_queue, team_scrape_log, teams, user_corrections, user_profiles, validation_errors, watchlist_items, watchlists. Still unreachable for the same reason (no TRUNCATE verb in PostgREST, no raw-SQL login). MAINTAIN (`m`, PG17) is granted alongside it, also outside RLS and also unreachable over PostgREST, so include it. Surfaced by the security review of the build_logs workflow index, which changed no grants.

### The `--team --execute` write path has both its guards and no test of either

- **ID**: IMP-155
- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `scripts/assign_team_states.py` — `report_team`
- **Why**: `report_team` is the terminal writer of the documented one-off route `--team <uuid> --execute`, and two mutations survive the whole suite: removing the `decision["action"] != "apply"` refusal, and neutering `if not execute: return`. The first would write a decision the tiers deliberately queued — a DC relabel under R8, a value the operator reverted under R17, a curated club, a Tier C/E correction — unattended, exiting 0. The second makes the documented dry run write. CLAUDE.md § Code Quality requires a dry-run guard on every mutating path; this one has the guard and nothing pinning it. Pre-existing and untouched by the contradiction-audit branch, whose diff hunks jump 1307 → 1435. It matters more now because that branch's first review round fixed a P1 filed against exactly this route, and its three new named-team tests all stop at `build_snapshot` and assert the *decision* where the defect was the *write*. Mutation-verified in an isolated worktree 2026-09-01; the operator chose to backlog it rather than widen that PR.
- **Noted**: 2026-09-01

### `--limit` validates itself where the argv test harness cannot reach it

- **ID**: IMP-157
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/assign_team_states.py` — the `--limit` check inside `apply_snapshot`, against the argv guard block in `main()`
- **Why**: The contradiction-audit branch added four numeric-flag guards to `main()`'s argv block, deliberately ahead of the credential check so they are testable: CI sets no keys, so anything after that check exits 1 for every argv and a test asserting the exit code alone could never fail. `--limit`'s near-identically-worded check ("it would apply all but the last") stayed buried in `apply_snapshot` and gets none of that, so `--execute --snapshot missing.json --limit -1` dies on the missing file rather than on the negative limit. Two same-shaped validations in two places for no stated reason; moving `--limit`'s up makes all three uniform and reachable by the harness that branch already built.
- **Noted**: 2026-09-01

### `--workers` is unbounded while its three sibling numeric flags are guarded

- **ID**: IMP-158
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/assign_team_states.py` — the `--workers` argument in `main()`
- **Why**: `--workers 0` raises a bare `ValueError` out of `ThreadPoolExecutor` rather than the named refusal every other numeric flag on this tool now gives; `--limit`, `--probe-limit` and `--reprobe-after-days` all reject out-of-range values by name. Cosmetic rather than dangerous — it fails closed, before any paid call — but it is the one remaining flag that fails as a stack trace. Surfaced by an api-usage review on the contradiction-audit branch and kept out of it as pre-existing.
- **Noted**: 2026-09-01

### An interrupted probe run still loses the calls that were in flight

- **ID**: IMP-159
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` — `probe_associations`
- **Why**: The contradiction-audit PR put the probe-log flush in a `try/finally`, which closed the large loss — before it, a Ctrl-C discarded everything buffered since the last drain. What remains is the calls already in flight across the pool when the interrupt lands. Measured on the shipped code with a stubbed 2 ms round trip: n=1200 workers=10 → 72 paid against 60 ledgered (12 lost); n=200 workers=10 → 79 paid against 60 ledgered (19 lost). The loss is bounded by `--workers` rather than by queue depth, because `Executor.map`'s result generator cancels pending futures as the exception unwinds, before the pool's `__exit__` — which is also why an interrupt does not keep spending through the remaining ~1,100 candidates. The lost teams stay due and are re-bought next run. Closing it means bounded submission — a window of futures, drained and resubmitted — rather than `Executor.map`, which is real machinery for a bounded cost, so it was typed plan and kept out. Two round-3 reviewers appeared to contradict each other here; both reproduce, one at n=5/workers=1 where a single worker races ahead, the other at production shape. The production shape governs.
- **Noted**: 2026-09-01

### Tier B tells both halves of a two-and-two club to swap states, forever

- **ID**: IMP-161
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` — `club_derived_state`, the exclude-the-team-being-decided count
- **Why**: A club stored as exactly two teams in state X and two in Y makes every one of its teams a correction: excluding the team being decided leaves its own side below the two-team floor and the other side as the only meaningful state. Seen in one free-tier dry run on 2026-09-02: RSL-AZ Yuma (2 CA + 2 TX, and really Arizona) proposed as two CA→TX and two TX→CA, Amigos FC (2 MO + 2 CA + 1 KS) the same shape. Applying the swap recreates the 2/2 split, so the club oscillates every sweep and never settles; with Tier A on, only the teams the provider answers escape it. The fix is a test for the shape — abstain when excluding the team would drop its own side below the floor while the rest of the club is not a clear majority — plus a fixture at 2/2 and 3/2 (3/2 already behaves: excluding a minority team leaves 3 v 1 and fires correctly).
- **Noted**: 2026-09-02

### A state correction leaves the full-name `teams.state` column contradicting the code it just wrote

- **ID**: IMP-162
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `apply_team_state` (`supabase/migrations/20260829120000_add_team_state_provenance.sql`) and `decide` in `scripts/assign_team_states.py` at the `stored value was reported` test
- **Why**: The RPC writes `state_code` and provenance and leaves `state` as it was, so after a Tier A correction the row reads e.g. `state_code = TX, state = 'Alabama', state_source = tier_a`. Measured 2026-09-02: 158 live teams carry a full-name column that contradicts their code (17 TX/"Washington" under Valencia CF with no provenance, 16 HI/"Washington" on Hawaii Rush set by the operator, 11 AZ/"California" on Legends FC AZ, and ~100 tier_a rows whose old name survived). The `decide` reported test reads a non-empty `state` as "a provider reported this" and queues instead of applying, so a stale name from a backfill now protects a code the provider has already overruled. Decide whether a correction should clear the name, rewrite it to match, or whether the reported test should require the name to agree with the code before it counts.
- **Noted**: 2026-09-02

### A cached probe answer is not bound to the alias it was bought through

- **ID**: IMP-166
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` `fetch_recent_probes`, `bought_answers`, `probe_list`, `anchor_candidates`
- **Why**: The ledger reader keys a cached answer by team, so an answer bought via an alias later quarantined (`review_status = pending`) would be reused for up to `REPROBE_AFTER_DAYS` while the approved sibling alias is suppressed, and anchor mode prefers such a cached mapping. Measured 2026-09-02: 0 probe rows in the window for the 30 affected masters, so latent. Fix: the reader returns `provider_team_id` and a cached answer is reused only when it matches the alias the approved-only reader would pick now. Touches paths the `C:/pitchrank-state-converge` worktree also edits. Raised by the Codex peer reviewer.
- **Noted**: 2026-09-02

### Collapse the five copies of get_gotsport_provider_id into enqueue_helpers

- **ID**: IMP-167
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `scripts/enqueue_active_teams.py`, `enqueue_yesterday_games.py`, `enqueue_discovery_teams.py`, `enqueue_safety_net.py`, `enqueue_viewed_teams.py`, `audit_polluted_gotsport_aliases.py`, `maintain_gotsport_direct_id_aliases.py`, `enqueue_helpers.py`
- **Why**: `GOTSPORT_PROVIDER_CODE` plus `get_gotsport_provider_id` is byte-identical in all seven, and `enqueue_helpers.py` now exists expressly to hold what the enqueue scripts share. A `providers` change — a second GotSport row, a code rename, a `.single()` → `.maybe_single()` fix — has to land five times, and missing one leaves a job selecting against a stale id, which reads as "enqueues nothing" rather than an error. Pure move plus an import swap; the existing suite covers all five. Left out of the viewed-teams PR because it edits four daily jobs that change did not otherwise touch. Raised by the consistency reviewer; user chose to defer, 2026-09-03.
- **Noted**: 2026-09-03
- **Update (2026-09-07)**: Now seven copies, not five — `audit_polluted_gotsport_aliases.py` and `maintain_gotsport_direct_id_aliases.py` carry it too, so the count in the original text was corrected. The two new ones are not enqueue jobs, which is why a grep over `enqueue_*.py` missed them.
- **Update (2026-11-23)**: Eight copies now: `scripts/enqueue_opponent_frontier.py` adds one (`git grep -l "def get_gotsport_provider_id" -- scripts/`).

### Recover an orphaned ZenRows batch job instead of reporting nothing to recover

- **ID**: IMP-170
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/batch_drain_queue.py` — `run_batch`'s `exc.job is None` branch; `.turbo/specs/zenrows-batch-bulk-scrape.md` Risks
- **Why**: When the initial `POST /jobs` times out, `BudgetExpired.job` is `None` and the run prints "Submission failed before a job existed" and exits — but the job may well have been accepted and is billing. The spec states as fact that "the verified contract exposes no endpoint that lists jobs or looks one up by idempotency key", and the vendor OpenAPI (`ZenRows/zenrows-python-sdk`, `docs/openapi.yaml`, read 2026-09-03) contradicts it twice: `Idempotency-Key` on `POST /jobs` is documented as "Re-submitting with the same key returns the original response (or 409 on body mismatch)", and `GET /jobs` (`operationId: listJobs`) exists. So replaying the same keyed create inside the cleanup allowance recovers the handle, and if the create never landed the replay simply creates the job — correct either way. **Correct the spec's premise in the same change**, since the later slices read it and it also justifies the manual-dashboard-only recovery path. Parked to keep the fetching-layer PR to defect fixes.
- **Noted**: 2026-09-03
- **Update (2026-09-08)**: Verified — the spec half is done: `.turbo/specs/zenrows-batch-bulk-scrape.md` no longer carries the false no-lookup claim and R13 documents `Idempotency-Key` correctly. The code fix is not: `scripts/batch_drain_queue.py:1223-1225`'s `job is None` branch still prints failure and returns 1 with no replay.

### Lift a chunking helper into src/utils/ instead of a seventh local copy

- **ID**: IMP-171
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/batch_drain_queue.py:_chunked`, `scripts/prepare_prospective_match_predictions.py:226`, `scripts/settle_prospective_match_predictions.py:69`, `scripts/import_teams_enhanced.py:240`, `src/etl/enhanced_pipeline.py:2720`, `scripts/enqueue_user_interest_teams.py:80`, `scripts/find_regid_duplicate_merges.py:79`
- **Why**: There is no shared chunk helper in `src/utils/`, so every caller re-rolls one under three different names, and 14 further files inline `for i in range(0, len(x), 100)` for the same `.in_()` batching (counted 2026-09-03 over `src/` and `scripts/`). `itertools.batched` would settle it but is 3.12+ and this repo targets 3.11, so a helper is genuinely needed rather than merely tidy. The cost of the status quo is that a fix to the batching rule — an empty-input guard, a size assertion against the documented 100-id cap — needs the same edit in seven places with nothing linking them. Deferred from the ZenRows fetching-layer PR as out of scope: creating the util means rewiring unrelated scripts, each needing its own verification.
- **Noted**: 2026-09-03
- **Update (2026-09-08)**: Re-counted 2026-09-08 — six of the seven named sites still duplicate it (`batch_drain_queue.py:810`, `prepare_prospective_match_predictions.py:226`, `settle_prospective_match_predictions.py:69`, `import_teams_enhanced.py:240`, `src/etl/enhanced_pipeline.py:2720`, `find_regid_duplicate_merges.py:79`). `enqueue_user_interest_teams.py` has moved off. There is now an eighth copy under a fourth name at `scripts/enqueue_helpers.py:42`.

### Give the event-roster CLI the same seeding intake as the app

- **ID**: IMP-174
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/scrape_event_roster.py` (the `roster.json` path in `main`), `src/tournaments/event_roster_intake.py`, `src/tournaments/seeding_run_store.py`
- **Why**: The CLI still writes `reports/seeding/gotsport_<id>/roster.json` and nothing reads it — a grep over `*.py`, `*.md` and `*.yml` on 2026-09-05 finds only the writer. The Streamlit path now converts a walk into a seeding run instead, so a scrape started from the terminal produces an artifact the app cannot open while a scrape started from the app produces one the terminal cannot. The option not taken when wiring the UI: have the CLI call `to_seeding_rows` and the `SeedingRun` writer, so both entry points land in the same place. Deliberately left out to keep the UI change to one path.
- **Noted**: 2026-09-05

### Fold the WAF-clearing fetch mode into the one GotSport event scraper

- **ID**: IMP-177
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `src/scrapers/gotsport.py:1466`, `src/tournaments/gotsport_event_roster.py` `EVENT_BASE`
- **Why**: Both define the same `EVENT_BASE`, both walk `.../schedules?group=`, and they share no code. The newer one exists because the older meets an AWS WAF challenge on `/org_event/*` that only a JS-rendered proxied fetch clears. That is a fetch-layer difference, not a parsing one, so a single walker taking its fetcher as a parameter would leave one implementation to fix when GotSport's markup next moves. These two have already drifted once: IMP-173 records the charset fix that landed in the roster module's fetch and not in the other.
- **Noted**: 2026-09-05

### Carry a club name through the scraped seeding rows

- **ID**: IMP-178
- **Status**: open
- **Type**: direct
- **Category**: ux
- **Where**: `src/tournaments/event_roster_intake.py` `to_seeding_rows`, `tournament_intake.py` `_render_seeding_override`
- **Why**: `EventRosterTeam` carries no club name, so every scraped row has `club_raw=""`: the results table's "Club" column is blank and the manual-override heading renders as a leading separator followed by the team name. This is legibility only — nothing in the seeding path matches on a club name, since `search_gotsport_teams` and `make_exact_name_lookup` both read the team name and cohort alone — but it is what an operator reads while deciding the rows the scrape could not link. The team page the walk already fetches for the rankings link is where a club name would come from, at no extra request.
- **Noted**: 2026-09-05

### Consider saving a scraped seeding run without a button press

- **ID**: IMP-179
- **Status**: deferred
- **Type**: plan
- **Category**: ux
- **Where**: `tournament_intake.py` `_run_event_roster_scrape`, `_autosave_seeding_run`
- **Why**: A scraped run is deliberately not saved for the operator: the run name is widget-backed and only applies on the following script run, and an automatic save let a cheap two-division probe replace a completed full walk on disk, let a second event overwrite the first under the first's name, and interacted with the resume selector so a saved run reloaded over a fresh scrape. Requiring a name and a press removes all four. The walk itself is not at risk — `_write_event_roster_recovery` drops the rows and resolutions to `reports/seeding/gotsport_<id>/last_walk.json` before any session-state write — so the remaining cost is that recovering from that file is a manual step.
- **Noted**: 2026-09-05
- **Trigger**: The manual step proves annoying in practice. The safe shape is a save that refuses to replace a more complete run of the same event, mirroring the guard `_write_roster` already applies to the CLI's roster file.
- **Update (2026-09-09)**: Recovering that file is no longer manual in the sense written above — `_render_recovered_walk` offers it back with one press whenever the disk holds more teams than the tab does. The entry stands: this is about *saving* a named run without a press, which is still deliberate, and the reload parks a run rather than naming one.
- **Update (2026-09-24)**: `save_run` refuses a different source (another event, or a paste against an event) and a partial walk over a complete walk of the same event (`RunSourceChanged`). A roster refused that way detaches from the open run, resets the resume selector in the browser, and waits for a new name. A walk into a named run of the same event saves before matching. Still deferred: an unnamed scrape waits for a name and a press.

### Give the GotSport event walk one home for its tuned concurrency

- **ID**: IMP-181
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `tournament_intake.py` `_SEEDING_EVENT_WORKERS`, `scripts/scrape_event_roster.py`'s `--concurrency` default
- **Why**: Both callers of `scrape_event_roster` pick 8 workers, independently. The scraper itself defaults `max_workers=1` deliberately — serial is the safe default for a caller that has not thought about it — so the 8 is a caller policy rather than a restatement of a module default, and there is nowhere it currently belongs: `gotsport_event_roster.py`'s module constants are all structural (URLs, regexes, headings), and `config/settings.py` carries no per-provider tuning of this kind. If GotSport tightens its WAF and the safe concurrency drops, both numbers have to move together with nothing linking them. Deciding the home is the work; the move itself is two lines.
- **Noted**: 2026-09-05

### Honour an injected Supabase client without also requiring the env vars

- **ID**: IMP-182
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/tournaments/event_roster_intake.py` `resolve_master_ids`
- **Why**: The function takes `client_factory` so a caller can hand in a live client, and the Streamlit app does exactly that. But it still returns `({}, ["No Supabase credentials..."])` when `SUPABASE_URL` is absent, or when neither `SUPABASE_SERVICE_ROLE_KEY` nor `SUPABASE_KEY` is set, before `client_factory` is consulted — so an injected client is only honoured when env vars the caller does not own happen to be set. In the app this is masked because `config/settings.py` loads them at import, but a caller supplying its own client and no env would silently get name matching instead of the direct-id resolution the walk paid for. The guard exists for the CLI, which builds its client from those values; splitting the two paths would let the injected client stand on its own.
- **Noted**: 2026-09-05

### Give an ambiguous exact-name match candidates the operator can tell apart

- **ID**: IMP-183
- **Status**: open
- **Type**: direct
- **Category**: ux
- **Where**: `src/tournaments/roster_resolver.py` `make_exact_name_lookup`, and the `len(local) > 1` branches in `resolve_row` and `event_roster_intake._relink_known_id`
- **Why**: When a team name matches two live teams in one cohort, both branches build `candidates` as `{"team_id_master": id}` only, so `_seeding_candidate_label`'s `team_name or team_id_master` fallback renders the review card as a list of bare UUIDs — the operator cannot choose between them without looking each one up by hand. `make_exact_name_lookup` already selects `team_id_master,team_name` and discards the name on the way out, so the fix is in the shared lookup's return shape rather than in either caller; both would then match the richer shape `resolve_row` produces from a GotSport search hit. Left out of the event-intake change because the two callers are consistent with each other today and changing `ExactNameLookup`'s contract touches the pasted path as well.
- **Noted**: 2026-09-05

### Populate `tgs_events` and implement Tier D, the only path the stateless TGS teams have

- **ID**: IMP-184
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/scrape_tgs_event.py` (`get_event_details`, and the "matched later via club name script" comment), `scripts/assign_team_states.py:563-567`, `tgs_events` (created by `supabase/migrations/20260829120000_add_team_state_provenance.sql`)
- **Why**: The table shipped and nothing has ever written to it -- 0 rows, no backfill script, and the scraper was never wired to upsert it -- so `assign_team_states.py` hardcodes `tier_d_ready = False` and prints "Tier D is not implemented; it fires for nothing". That leaves **2,192 live stateless TGS teams (~96% of every remaining blank `state_code`)** with no assignment path, all of them ranked and therefore absent from every state board, and the count grows each Monday via `tgs-event-scrape-import.yml`. Club evidence cannot rescue them: 1,434 sit under clubs with <75% single-state dominance and 443 under clubs with no stated sibling at all. The fix is cheaper than it looks -- `get_event_details` already calls `get-event-details-by-eventID` on every event and keeps only the name, and that payload was verified live to carry `eventTypeID`, `stateCode`, `city`, `zip` and `country`, so the ongoing upsert costs **zero extra API calls**; backfill is 558 one-off calls, since all 168,976 TGS games carry a recoverable event id in `source_url`. Note the event's own `stateCode` is where the tournament was held -- a travel signal -- so it stays a gate and cross-check, with the participant-modal state as the value, per the tier design. While in there, fix `:587`, which still says state "will be matched later via club name script"; that script is Step 4 of `update-missing-club-and-state.yml` and is `if: false`.
- **Noted**: 2026-08-31

### Provider matchers stamp a constant `state_code` with no provenance

- **ID**: IMP-185
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/affinity_wa_matcher.py:390`, `src/models/playmetrics_matcher.py` `_create_new_playmetrics_team`
- **Update (2026-09-15)**: The PlayMetrics league path now takes the state from each CSV row (written by `scrape_playmetrics_league.py` from the league's governing body) rather than the `"WI"` constructor constant, so a second state (NC, governing body 1207) files its teams correctly. It writes `state_code` only, no longer the full-name `state` column, so `assign_team_states` can still correct it. Still a per-league constant with no `state_source`, and affinity_wa is untouched.
- **Why**: Two tracked creation paths write a fixed state rather than deciding one: affinity_wa hardcodes `"WA"` (729 teams, 100% WA) and playmetrics' league path takes `default_state_code` (702 teams, 92% WI). A third population, 25 NJ teams stamped by a Squadi matcher, is **historical only**: no Squadi writer exists in any tracked file (`.turbo/plans/squadi-scraper.md` is the design note, not an implementation), and the unmerged branch that carried `SquadiGameMatcher` was deleted 2026-09-07 — so those rows need a data fix, not a code fix, and nothing recreates them. None sets `state_source`, so the corrector cannot distinguish a provider-reported state from a constant. Worse, the constant feeds Tier B's documented blind spot -- a club whose teams are uniformly stamped agrees with itself and is never corrected, which is why only **1 of 729** affinity_wa teams was touched by the full 2026-08-30 sweep. A visiting out-of-state club would be mislabelled permanently and invisibly. There is already a correct pattern to mirror in the same file family: PlayMetrics' tournament path passes `default_state_code=None` and falls back to `_resolve_state_from_club(club_name)`. No contamination is measurable in affinity_wa's names today (0 of 729 clubs read as out-of-state), so this is a latent-risk and provenance fix rather than a live-damage one.

### Ingest Fall League Washington from the sctour JSON API

- **ID**: IMP-190
- **Status**: deferred
- **Type**: plan
- **Category**: feature
- **Where**: new `scripts/scrape_sctour_league.py`; `src/models/affinity_wa_matcher.py` for reuse; `.github/workflows/wa-scraper.yml` if it joins the weekly run
- **Why**: A WA league PitchRank does not ingest, on Affinity's newer Blazor platform rather than the classic `.asp` pages `scrape_affinity_wa_tournament.py` speaks, so it needs its own scraper. The data is easy once reached: same-origin REST at `https://sctour.sportsaffinity.com/api/schedules?organizationId=<org>&tournamentId=<tourn>` returns JSON with team ids, club ids, goals, forfeit flags, play dates and venue `stateCode`; `/api/standings` carries `ageGroupName` + `flightKey`, which is the only way to age-group a game since `flightName` is empty on the schedules payload. **Blocked on a season id**: the known pair (org `7379E8F5-2B0D-4729-BDF9-967A08999A37`, tourn `fd4c6e27-142e-448e-8fb3-e83a5bcc15de`) is "2025 Fall League Washington", Sep 6 - Nov 23 2025, 570 played games — already historical. No endpoint enumerates a league's tournaments (`/api/tournaments`, `/api/organization` both 404), so the current-season id has to come from the organizers. Verified live 2026-08-31.
- **Noted**: 2026-08-31
- **Trigger**: An organizer supplies a current-season tournament id. `/api/tournaments` and `/api/organization` both 404 as of 2026-09-08, so there is nothing to point an ingester at. Confirmed 2026-09-08 to be a genuinely new source — the existing Affinity WA scrapers hit `wys.sportsaffinity.com` classic bracket pages, not the sctour JSON API.

### Settle whether subscription items are read as a list or as `data[0]`

- **ID**: IMP-187
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `frontend/lib/admin/subscription-metrics.ts` (`getInterval`, `bucketActivePaid`), `frontend/lib/admin/month-projection.ts` (`countAnnualRenewals`)
- **Why**: One feature now reads the same Stripe object two ways. `computeMrr` iterates `sub.items.data` in full, and `countAnnualRenewals` was changed to match after review; `getInterval` and `bucketActivePaid` still read `items.data[0]` only. Stripe designates no canonical item, and `current_period_end` is documented per item, so a multi-item subscription can renew its items on different dates. Verified unreachable today: 0 of 188 subscriptions carry more than one item, `items.has_more` is false throughout, and no code path in the product creates a second item (both checkout calls pass a single `line_items` entry, and the billing portal swaps a price rather than adding items). So this is consistency, not a live bug — but the divergence is the kind that silently decides a number once an add-on or a second plan ever ships. Pick one convention and apply it to all four.
- **Noted**: 2026-09-04

### Price projected churn at the revenue actually at risk

- **ID**: IMP-188
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/lib/admin/month-projection.ts` (`buildMonthProjection`, `netMrr`)
- **Why**: `lostMrr` multiplies churned subscribers by `arpu`, which is the blended monthly-equivalent of the historical paid-*acquisition* cohort. The population actually at risk in a month is different: currently 100% monthly at $6.99, where the acquisition mix is about 18% annual at $5.83 monthly-equivalent. Measured on live data the code reports $50.09 against $51.68 for the at-risk mix, a $1.58 gap on a $50 line. Left alone because that is an order of magnitude below the sampling error on the churn rate feeding it — the same report shows that rate swinging five points on lookback choice alone, worth roughly $10. Worth revisiting only alongside a better churn estimate, and note that neither formulation handles annual correctly: a lapsed annual renewal removes $69.99 of cash, not $5.83.
- **Noted**: 2026-09-04
- **Update (2026-11-11)**: The gained-and-lost table was removed from the subscriptions dashboard, and `lostMrr` with it. The same pricing now reaches the page only through `netMrr` (`netSubs * arpu`, the Net MRR Change card), where churned subscribers are still priced at the acquisition-cohort `arpu`.

### Treat a pending cancellation as a certainty rather than an average-rate risk

- **ID**: IMP-189
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/lib/admin/month-projection.ts` (`countAnnualRenewals`, `buildMonthProjection`), `frontend/lib/admin/subscription-metrics.ts` (`bucketActivePaid`)
- **Why**: A subscription carrying `cancel_at_period_end: true` will definitely lapse at its period end, but both the annual-renewal count and the active monthly base fold it into a population that is then multiplied by an average churn rate, understating the loss. `buildTrialPipeline` already reads the flag for trials and even reports the count separately, so the asymmetry is within one file. Zero effect until April 2027 at the earliest: exactly one active subscription carries the flag, it is annual, and its period ends 2027-06-12 — at which point it would be charged at roughly 0.16 instead of 1.0, understating that month by about $4.90 of the $5.83 at stake. The flag is already fetched on every subscription, so this needs no new data.
- **Noted**: 2026-09-04
- **Update (2026-09-16)**: The "exactly one" count read `cancel_at_period_end` alone. Counting `cancel_at` as well (as `isCancellationScheduled` in `frontend/lib/stripe/server.ts` does), 14 active subscriptions had a scheduled cancellation on 2026-09-16, 13 of them monthly. So the effect is not deferred to April 2027: every monthly subscription whose cancellation falls before month end is a certain loss the projection still weights at the average churn rate.

### Skip operator-decided teams in the contradiction audit's paid probe list

- **ID**: IMP-192
- **Status**: deferred
- **Type**: direct
- **Category**: performance
- **Where**: `scripts/assign_team_states.py` — `contradiction_candidates`, the `state_source != TIER_A_SOURCE` clause
- **Why**: The selection excludes teams the provider already answered but not teams a person decided — 31 set by hand (`state_source = 'operator'`) and 98 approved from the review queue. Since the authority test added in `state-corrections-converge` can only ever queue a correction over an operator decision, each of those buys a GotSport call whose answer is unappliable. **Deferred deliberately on 2026-09-02**: the stored-`DC` clause keeps such teams in the population on the grounds that a review row carrying the provider's answer is worth the call, and the same argument applies here. Revisit only if paid probe volume becomes a concern. Whichever way it goes, the selection tests should assert the choice — they currently enumerate exclusions one literal at a time rather than deriving them from what `decide` can act on, so neither the present behaviour nor its opposite is pinned. Raised by the coverage reviewer.
- **Noted**: 2026-09-02
- **Trigger**: paid GotSport probe volume becomes a cost concern, or the audit's candidate count stops falling
- **Update (2026-09-08)**: Half of the premise is now stale — `vouched_for()` (PR #1082, `fe455f92`) covers `OPERATOR_SOURCE`, so the 31 hand-set teams are already excluded from `contradiction_candidates` (`scripts/assign_team_states.py:687-692`). The 98 review-queue approvals still are not: their `state_source` is stamped `tier_x`, so `vouched_for("tier_c")` is False and they stay in the paid-probe population. `contradiction_candidates` never got the `approved_states` check that IMP-165 added to `decide()`.

### A reverted approval still grants operator authority if the value later returns

- **ID**: IMP-194
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` — `fetch_approved_states`
- **Why**: The reader collects every historical `approve` row as a `(team, new_state_code)` pair and never asks whether that approval was later undone. Keying on the written value covers the ordinary case -- once a team's state moves on, the pair stops matching -- but not the return trip: approve to ID, revert, then some other writer puts the team back in ID, and the stale pair matches again and hands an operator-level authority of 1.0 to a value the operator's own revert had rejected. `decide()` then refuses every correction away from it, permanently and silently, which is the exact failure the authority test was added to prevent, inverted. Not reachable through the sweep alone, since `fetch_revert_blocks` already refuses to re-apply a reverted value; it needs a provider import or a by-hand write to restore the state. Zero pairs are affected today (98 approvals, no reverted-then-restored team). The fix is to fold the ledger in event order per team -- the last of approve/revert wins -- rather than accumulating approvals as a flat set, which is why it was kept out of the PR that added the reader. Raised by Codex on #1102.
- **Noted**: 2026-09-07

### The Sunday enqueue jobs cannot tell that the activity refresh failed ahead of them

- **ID**: IMP-195
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `.github/workflows/refresh-team-scrape-activity.yml`, `.github/workflows/enqueue-discovery.yml`, `.github/workflows/enqueue-safety-net.yml`
- **Why**: `refresh_team_scrape_activity` recomputes the four `teams` columns the scrape-eligibility functions read, and the Sunday crons are ordered around it deliberately -- refresh 12:19, discovery 14:41, safety net 16:56 -- so both selectors read fresh values. Nothing enforces that ordering as a dependency. When the refresh died at page 0 on 2026-08-30 and 2026-09-06 it wrote nothing, and both downstream jobs still ran and still succeeded, selecting on values up to a week stale. Verified from run times: the whole Sunday chain is delayed 2-4 hours by GitHub's scheduler but its *relative* order held both weeks, so the ordering assumption is sound and only the failure case is unhandled. Impact is a week of mis-targeted enqueues -- teams that became active look idle and are passed over, retired ones look live and are queued -- self-correcting the following Sunday, and bounded by the fixed `--limit` on every selector, so the volume never changes. #1097 closed the refresh's own failure mode by retrying a stalled page three times, which makes this rarer but not impossible. Options: have the refresh write a freshness marker the enqueue jobs assert on, or make them `workflow_run` consumers of it rather than independent crons. Worth deciding only if a scheduled refresh fails again now that the retry is in.
- **Noted**: 2026-09-07
- **Update (2026-11-30)**: The refresh now runs daily (`19 12 * * *`) and writes six columns, adding `own_scraped_at` and `sighted_at`. The drainers' top-up reads `last_played_at`, `own_scraped_at` and `sighted_at` on every run, so a failed refresh now also leaves the top-up reading stale values. The effect is small: a team the top-up can take is past its 14-day `last_scraped_at` gate, and nearly every write that moves those columns also stamps that gate (a merge or a later score fill does not), so the team has usually had two weeks of refreshes. Branch `feat/smarter-scrape-selection`.

### v53e sets four `total_*` columns that the rankings_full adapter then drops

- **ID**: IMP-196
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: `src/etl/v53e.py` (the `teams["total_games_played"] = teams["gp"]` block and its three siblings), against `v53e_to_rankings_full_format`'s `expected_columns` list in `src/rankings/data_adapter.py`
- **Why**: v53e copies the CAPPED engine `gp`/`wins`/`losses`/`draws` onto `total_games_played`/`total_wins`/`total_losses`/`total_draws`, which reads as a writer of the four uncapped columns. It is not one: `v53e_to_rankings_full_format` builds its payload from an explicit `expected_columns` allowlist, and `total_` appears nowhere in `src/rankings/data_adapter.py`, so all four are dropped before the upsert. Verified 2026-09-07. So this is a dead assignment rather than a correctness risk -- but it is dead code that looks exactly like a third writer competing with `backfill_total_game_stats_page`, which is how it was first reported. Delete the four lines, or comment them with the reason they cannot reach the database.
- **Noted**: 2026-09-07

### Two definitions of the CSV formula guard, and the shared one is the weaker

- **ID**: IMP-197
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `csv_safe` in `src/tournaments/reports/render_csv.py` (imported by `tournament_intake.py`) and `csv_safe` in `scripts/reconcile_teams_with_gotsport.py`
- **Why**: Both prefix a leading `=` `+` `-` `@` or whitespace with `'`, over the same frozen prefix set. The reconcile copy also escapes a value that ALREADY starts with `'`, without which the encoding is not injective -- `=x` and `'=x` both encode to `'=x`, so an undo restores the wrong one. The shared copy lacks that, so the module named as the common home is the weaker of the two. Verified 2026-09-08. Fold the reconcile behaviour into the shared function and import it there too. Noted after PR #1111 promoted the shared one to public and its description claimed "one definition" -- there were two, which is why the claim is corrected here rather than left in the PR body.
- **Noted**: 2026-09-08

### Two regexes detect pipefail-substitution, and the newer one is the weaker

- **ID**: IMP-198
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `_PIPEFAIL` in `tests/unit/test_workflow_pipefail_substitutions.py` and `PIPEFAIL_ENABLE` in `.claude/skills/review-workflows/scripts/audit_workflows.py`
- **Why**: Both decide whether a workflow step has enabled `pipefail`, over the same files, for the same defect. The skill's has been correct from the start; the test's first draft matched only the literal `set -o pipefail` and silently skipped three workflows using `set -euo pipefail` / `set -uo pipefail` until a reviewer caught it. Verified 2026-09-08 by reading both. Nothing links them, so the next spelling has to be added twice. Importing across the boundary is not the repo's habit -- no test imports from `.claude/skills/` -- so the realistic fix is a cross-reference in each, naming the other as the sibling to update. Noted while closing IMP-133.
- **Noted**: 2026-09-08
- **Update (2026-09-08)**: Corrected — the multi-spelling bug this entry names is already fixed on both sides: the test's `_PIPEFAIL` (`tests/unit/test_workflow_pipefail_substitutions.py:42`) and the skill's `PIPEFAIL_ENABLE` (`.claude/skills/review-workflows/scripts/audit_workflows.py:479`) both match `set -euo`/`set -uo` now. The one behavioural difference left is the skill's end-of-line anchor, which rejects `set -o pipefail; echo x` where the test accepts it — narrower, not weaker. The real remaining ask is that neither file cross-references the other, so a fourth spelling still has to be added twice with nothing to prompt it.

### The missing-game completion toast has never fired

- **ID**: IMP-199
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/hooks/useScrapeRequestNotifications.ts` `useScrapeRequestNotifications` (the `postgres_changes` subscription), consumed by `frontend/components/MissingGamesForm.tsx`
- **Why**: The hook subscribes to `scrape_requests` over Supabase Realtime with no polling fallback, but `postgres_changes` delivers nothing for a table outside the `supabase_realtime` publication, whatever its RLS says. Verified 2026-09-08 against production: `pg_publication_tables` for that publication returns exactly one public table, `announcements`. No migration adds `scrape_requests` — no migration mentions `supabase_realtime` at all except the two `DROP TABLE` calls in `20260608000000` — so membership was never set, and a user who clicks "find my missing game" has never seen a completion notification; they must reload to see the result. Fix candidates: add the table to the publication (`relreplident` is `d`, so an RLS-gated subscription may also need `REPLICA IDENTITY FULL`), or replace the subscription with polling against a service-role route, which would also free the anon SELECT grant that `.turbo/plans/batch-1-outsider-reachable-security.md` deliberately preserves for it.
- **Noted**: 2026-09-08

### Five migration-guard tests carry divergent copies of the same SQL helpers

- **ID**: IMP-200
- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `_executable` and `_flat` in `tests/unit/test_scrape_requests_rls_migration.py`, `test_team_page_views_migration.py`, `test_team_state_provenance_migration.py`, `test_backfill_total_game_stats_migration.py` and `test_scrape_activity_predicate.py`; `_executable_updates` in `test_age_rollover_migration_map.py` solves the same problem a sixth way
- **Why**: `_executable` (strip SQL comments before asserting, so a commented-out clause cannot satisfy a guard) exists in five files with a near-verbatim docstring, and `_flat` exists in four with **three** different contracts under one name — one strips comments and trims, one does neither, one trims only. Only the newest copy strips `/* */` block comments, which was added after a block-commented REVOKE was shown to satisfy an assertion the server would never execute. Every one of these files exists because CI applies no SQL, so a helper that silently stops comment-stripping turns its whole module green for the wrong reason. Copying between them is the expected path — the newest was seeded from `test_team_page_views_migration.py` — and copying the wrong direction is silent. Lift them into a shared `tests/unit/_migration_sql.py` (or conftest) carrying the strongest contract, and re-verify each module's guards still redden under their own mutations afterwards. Deliberately deferred from the scrape_requests lockdown: touching four unrelated guards inside a security fix makes both harder to review.
- **Noted**: 2026-09-08
- **Update (2026-10-14)**: `tests/unit/test_skill_check_offline.py` adds what none of the five copies has: `_schema` folds `ALTER TABLE` add/drop/rename and `DROP TABLE` into each table's final columns, and `_parameters` resolves a function's newest definition by name, honouring a later `DROP FUNCTION`, with one synthetic-migration test exercising each branch. Its `_sql` repeats the scrape_requests `_executable` regexes and it has no `_flat`, so seed the shared module from both.

### getTeamTrajectory hand-rolls the merge resolution its siblings share

- **ID**: IMP-203
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `getTeamTrajectory` in `frontend/lib/api.ts`; `resolveMergedTeamIds` in `frontend/lib/team-merge.ts`
- **Why**: The trajectory queries `team_merge_map` inline while `app/api/insights/[teamId]/route.ts` calls the shared helper. `lib/api.ts` already imports that helper for `getRankHistory` and still carries inline `from('team_merge_map')` queries elsewhere, so a cascade-merge fix would reach the route and miss the chart.
- **Noted**: 2026-09-09

### The played-scores predicate is repeated at 11 query sites

- **ID**: IMP-204
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `.not('home_score', 'is', null)` pairs across 7 files — `lib/api.ts` (`getTeam`, `getTeamTrajectory`, both `getCommonOpponents` queries), `lib/matchPredictionService.ts`, and the `insights`, `watchlist`, `reports/team-card`, `teams/[teamId]/clutch` and `mission-control/model-snapshot` routes
- **Why**: Counted 11 occurrences across those 7 files on 2026-09-09. If "played" ever gains a status column or forfeit semantics, every site needs the same edit and nothing enumerates them. A `withPlayedScores(query)` helper in `lib/api/` is the obvious extraction; typing a generic PostgREST builder passthrough is the awkward part.
- **Noted**: 2026-09-09

### The Backtest scrape surface still strands its in-progress flag

- **ID**: IMP-206
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `_run_scrape` and `_render_intake_section` in `tournament_intake.py`
- **Why**: `_run_scrape` sets `st.session_state._scrape_in_progress = True` inside its lock and clears it in a `finally`, and `_render_intake_section` reads it raw into four widget `disabled=` params. Verified 2026-09-09 by reading both: Streamlit 1.50.0 defaults `runner.fastReruns` to True, so touching a widget mid-walk stops the running script, and a STOP request is sticky (`script_requests.py`) — that `finally` cannot be relied on, and a flag nobody cleared disables that tab's URL box and Scrape button for the rest of the session. The Seeding surface was fixed on 2026-09-09: it records its lock key in `_seeding_scrape_lock_key` and `_scrape_still_running()` clears the flag once that lock probes free. `_run_scrape` already computes the same `key`, so the same treatment is a few lines. Measured the same day: `msvcrt.locking` refuses a second handle inside one process and `fcntl.flock` binds to the open file description, so the probe conflicts on both platforms.
- **Noted**: 2026-09-09

### Two hand-written EventRoster payload dicts, already drifted apart

- **ID**: IMP-207
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `_write_event_roster_recovery` in `tournament_intake.py`; the `payload` dict in `scripts/scrape_event_roster.py`
- **Why**: Both serialize the same frozen dataclass by hand, and read on 2026-09-09 they disagree. `EventRoster.is_complete` is a property over five counters, so a payload keeping only `divisions_found`/`divisions_walked` rebuilds a walk that lost divisions as a whole one — which is why the intake side now persists `divisions_stable` too. The CLI side does not, and spells its timestamp `scraped_at` where the intake writes `walked_at`; only the CLI runs `printable_text` over the names and warnings it writes. A shared `roster_payload(roster)` beside the dataclass, or in `event_roster_intake` which both already import, makes the next counter a one-line change instead of a two-file one that has been forgotten once.
- **Noted**: 2026-09-09

### A one-division walk outranks a real partial walk of the same event

- **ID**: IMP-208
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `_write_event_roster_recovery` and `_recovery_holds_a_complete_walk` in `tournament_intake.py`; `EventRoster.is_complete` in `src/tournaments/gotsport_event_roster.py`
- **Why**: The overwrite guard asks only whether the file already holds a *complete* walk, and `is_complete` is satisfied by any walk that read every division it found — including a one-division event. So a small complete roster replaces a large partial one, which is backwards: the partial walk of 57 divisions is the expensive artifact. This is not theoretical. On 2026-09-09 a process sharing this checkout wrote a synthetic 1-division roster over `reports/seeding/gotsport_52975/last_walk.json`, and 9 of the real walk's 11 team entries were unrecoverable; the surviving file carries a `_restored_note` recording it. Comparing team counts, or refusing to replace a walk of a different `divisions_found`, would both have held. Related: the same file is the one `_recovered_walk` now reads back, so a wrong winner here is offered to the operator as the walk they paid for.
- **Noted**: 2026-09-09

### Games where a team plays itself reach the ranking engine

- **ID**: IMP-214
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/rankings/data_adapter.py` `drop_duplicates(subset=["id"])` (no self-play filter); origin likely `src/etl/enhanced_pipeline.py` team-id backfill / provider matchers
- **Why**: 1,028 game rows across 552 live teams carry `home_team_master_id = away_team_master_id`, verified by direct SQL 2026-09-12 (894 GotSport, 124 TGS, 5 PlayMetrics, 3 Modular11, 2 Affinity WA; dates 2024-03-29 to 2027-03-13). Nothing filters them before Glicko, so a team is rated against itself. They also mark rows that are two squads fused into one record — `XF 2016 RCL 1` (`ab31993f`) holds 42 games against 17-20 for each sibling squad and plays every flight opponent twice. Root cause unknown: could be a matcher resolving two provider ids to one master, or a provider feed listing both sides identically.
- **Noted**: 2026-09-12

### A dry run reports `Teams created: 0` no matter how many teams it would create

- **ID**: IMP-212
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: the `teams_created` metric fold in `EnhancedETLPipeline.import_games` (`src/etl/enhanced_pipeline.py`), against the `"created": True` flag the provider matchers return from `_match_team`
- **Why**: Verified 2026-09-11 on `affinity_or`: the matcher returns `{"created": True, ...}` and the teams table is genuinely untouched, but the dry-run summary prints `Teams matched: 226 / Teams created: 0` while a direct pass over the same 57 distinct names creates 41 of them. So the one number an operator would read to size an autocreate before letting it write is always zero, for every provider. CLAUDE.md already warns that a new provider's dry run has to be verified against the database rather than its summary; this is the specific reason why.
- **Noted**: 2026-09-11

### A same-day rematch is deduped away for every provider but `playmetrics_tournament`

- **ID**: IMP-213
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `_make_composite_key` and the `schedule_id` branch of `_validate_and_dedup` in `src/etl/enhanced_pipeline.py`
- **Why**: The composite key mirrors the DB constraint — provider, both team ids, date, and the two scores — and only `playmetrics_tournament` folds `schedule_id` in. Two meetings of the same pair on one date therefore collapse to one row for every other provider, and while both are unplayed their scores are equal too, so the scores in the key do not separate them either. No live instance: 437 games across four OYSA cohorts on 2026-09-12 had zero same-date repeat pairings, because a round-robin league does not schedule them. It becomes real the moment a tournament-shaped event is imported under a league provider — which is exactly why the `playmetrics_tournament` carve-out exists. Raised by Codex on PR #1133 against `affinity_or`; left alone there because the fix belongs in the shared dedup path, not in one provider.
- **Noted**: 2026-09-12
- **Update (2026-10-14)**: `athletes2events` and `tourneycentral` now fold `schedule_id` in too, through `REMATCH_PROVIDERS`, so they keep a same-day rematch whose scores differ. The composite constraint and the orientation-blind master-id check in `_check_duplicates_by_master_ids` still drop a final that repeats its pool game's score.
- **Update (2026-10-31)**: GotSport team-scraped repeat days are now kept when their scores differ. A live 2026-10-11 pool game was lost this way, and a 60-team sample found 7 such second meetings in 690 games. `GotSportScraper.scrape_team_games` sets `schedule_id` to GotSport's own match id only on the matches `_repeat_day_match_ids` finds sharing a date and team pair across the team's full list, and `SCHEDULE_ID_SUFFIX_PROVIDERS` lets the key and uid branches use it without joining `REMATCH_PROVIDERS`, so GotSport keeps its fixture fills and score corrections and every other GotSport game keeps its uid. Same-score repeats with the same home side still keep one row (composite key, `idx_games_unique`). A same-score repeat with home and away swapped is kept as two rows when both reach the same `import_games` call (one chunk of an import) and stays one row when one was already stored; the two are separate GotSport records that may be one game entered twice. Kept rematches now also appear in the Thursday `report_double_stored_games.py` report, as "different" or "reversed" pairs (or "identical" for a swapped-side same-score repeat), so a rise in its counts is expected; the kind alone does not separate a kept rematch from a double store, so check each GotSport pair against GotSport, as the report says, before excluding either row. One known path still stores a game twice: a team scraped mid-tournament-day, before its second meeting is posted, stores the first meeting under the plain uid; if GotSport later edits that meeting's score, the suffixed re-scrape matches no stored key and is not corrected, so it lands beside the stale row. Owner accepted it on 2026-10-31 with no code; rows stored before this change are in the same position.
- **Update (2026-11-05)**: SincSports tournament-schedule imports now keep a repeat day when the scores differ. `mark_repeat_day_games` in `scripts/scrape_sincsports_tournament_schedule.py` sets `schedule_id` from the site's game number only on a date a pair has two differently numbered games, and SincSports joined `SCHEDULE_ID_SUFFIX_PROVIDERS` without joining `REMATCH_PROVIDERS`, so it keeps its fixture fills and every other SincSports game keeps its uid. Same-score repeats behave as for GotSport: the same home side keeps one row, and swapped sides keep two rows when both reach one `import_games` call. The same double-store path applies: when the site edits the score of a first meeting stored under the plain uid, a re-import of that event matches no stored key and lands beside the stale row. Owner accepted it on 2026-11-05 with no code. No workflow runs this importer, and the 76 stored rows on repeat pairs across every saved capture all matched a played meeting that day. The Thursday double-stored report defaults to GotSport, so it would not surface a SincSports case.
- **Update (2026-11-09)**: `htgsports` joined `REMATCH_PROVIDERS`, so the HTG Sports driver's games keep a same-day rematch whose scores differ, through the game `Id` as `schedule_id`. The same-score limit applies: importing the 2026 Heartland Invitational (event 14130) lost one game this way, KCL Academy Red B15/16 v RFA 2015/2016 on 2026-11-08, 0-1 at 12:00 PM and again 0-1 at 5:30 PM, with the same home side both times.

### SincSports live tournament scrape imports a partial event

- **ID**: IMP-216
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `main` in `scripts/scrape_sincsports_tournament_schedule.py`; `SincSportsScheduleScraper.fetch_tournament` in `src/scrapers/sincsports_schedule.py`
- **Why**: `fetch_tournament` records a failed division on `self.errors` and continues, and the `--tid` branch of `main` prints the error count, writes the JSONL and runs `--auto-import` with exit 0, so a 403 on one division's later page drops that division's games silently. The `--from-bundle` branch refuses an incomplete capture with exit 1. Return 1 when `scraper.errors` is non-empty, at least under `--auto-import`.
- **Noted**: 2026-09-14

### Two SincSports tournament games may have been imported from a forfeit and a cancellation

- **ID**: IMP-217
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `parse_sched2` in the local helper `data/exports/sincsports_session_scripts_20260914/bundle_to_jsonl_s1.py`; capture `data/raw/sincsports_schedules_aug_all_states_20260913.json` (both local only)
- **Why**: That helper read only `.sched2-mark`/`.sched2-typechip` text and never the `.sched2-gstat-off` label, so a game marked Forfeit and one marked Cancelled that both carry a recorded score were emitted as Played (counted from the capture 2026-09-14; one is HFCLAB U13M02, 0-3). Whether both reached `games` is unverified. Games are immutable, so find the rows (provider `sincsports`, competition `"<event> - <div>"`, date, team pair) and quarantine them.
- **Noted**: 2026-09-14

### A GotSport import dry run still writes aliases and review-queue rows

- **ID**: IMP-221
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `EnhancedETLPipeline._ensure_initialized` in `src/etl/enhanced_pipeline.py` (the fallback `GameHistoryMatcher(...)` construction, `:304`); `GameHistoryMatcher.__init__` in `src/models/game_matcher.py`
- **Why**: Read on `origin/main` 2026-09-14. The provider-specific branches of that `if/elif` pass `dry_run=self.dry_run`. The final `else`, which GotSport and every other standard-matcher provider reach, does not, and `GameHistoryMatcher.__init__` defaults `dry_run=False`. `_create_alias` and `_create_review_queue_entry` therefore write during `import_games_enhanced.py --dry-run`, breaking CLAUDE.md's rule that the pipeline pass `dry_run` to every matcher it builds. `tests/unit/test_provider_matcher_dry_run.py` covers only the autocreating matchers.
- **Noted**: 2026-09-14

### TGS teams and aliases keyed on placeholder provider ids

- **ID**: IMP-222
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `team_alias_map` and `teams` rows for provider `tgs`; `TGSGameMatcher._match_by_provider_id` in `src/models/tgs_matcher.py`
- **Why**: In live data on 2026-09-14, two TGS teams are keyed on placeholder ids, each with an approved `direct_id` alias. "Winner Game 4" is a bracket placeholder with id `"None"`, 2 games and a `rankings_full` row. The other has an empty name and id `""`, with 0 games. The GotSport twin of this shape pulled 4,846 unrelated games onto one team, and its cleanup (`scripts/exclude_none_opponent_games.py`) is GotSport-only. Import lookups cannot reach these rows: `match_game_history` and `GameHistoryMatcher._match_team` blank a placeholder id first, and the alias preload skips one. Still open: rejecting the two aliases, the ranked `"None"` row, and how the rows were created. `TGSGameMatcher._match_team` still passes whatever id it receives to `_create_new_tgs_team`.
- **Noted**: 2026-09-14
- **Update (2026-11-11)**: No path makes such a row any more: the game import (`TGSGameMatcher._match_team`) creates no team at all, and `extract_and_import_tgs_teams.py`, the only path that does, skips a blank id (`ScrapedTeam.skip_reason`). Before this change that same script ran as the weekly pre-create step with no blank-id check at all, so it is the likely source of the `""` row. The two existing rows and their aliases remain.

### Future-dated games already carry scores

- **ID**: IMP-223
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `games` rows with `game_date` after the import date; GotSport path `GotSportScraper._parse_api_match` in `src/scrapers/gotsport.py`; loader `fetch_games_for_rankings` in `src/rankings/data_adapter.py`
- **Why**: On 2026-09-14, 211 games dated after that day already had both scores set. 80 are in the GotSport `"None"` sink that `scripts/exclude_none_opponent_games.py` excludes, and many of those read 1-0 or 0-1 weeks ahead of play. The other 131 are not part of it. `fetch_games_for_rankings` skips future dates, so the other 131 count as real results once their date passes. Unknown whether GotSport publishes pre-set or forfeit results or the import assigns scores to scheduled matches.
- **Noted**: 2026-09-14
- **Update (2026-11-09)**: The 3-0 part is answered. GotSport enters 3-0 and 0-3 results ahead of the game's own date: one row was first saved already 3-0 on 2026-09-30 for a 2026-10-24 game, and GotSport still lists it 3-0 at a booked field. The owner ruled forfeits do not count ("disregard forfeits they shouldn't count"), and `scripts/exclude_unplayed_forfeit_games.py` hides GotSport 3-0s whose current score was saved more than a day before their date. Other scores saved before their date (460 GotSport rows in the year to 2026-11-09) are not covered and stay open here.

### Give the Modular11 scrape workflows a fixed start date instead of days-back

- **ID**: IMP-224
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `Modular11ScheduleSpider.__init__` (`scrapers/modular11_scraper/modular11_scraper/spiders/modular11_schedule.py`) and `Modular11EventsSpider.__init__` (`modular11_events.py`), both deriving `start_date = now - days_back`; the `days_back` input of `modular11-weekly-scrape.yml` and `modular11-events-weekly-scrape.yml`
- **Why**: The operator decision (2026-09-14) is to import only Modular11 games dated 2026-09-01 or later. Today that must be re-expressed as a days count on every run, and the default of 365 re-scrapes last season. Since the 2026-09-14 alias roll, a pre-rollover game labelled U16 resolves to last season's U15 squad and passes the matcher's age check, so it is misfiled silently rather than rejected. Modular11 code is operator-gated; this entry needs the owner to open it.
- **Noted**: 2026-09-14

### Modular11 team creation reuses a team by stored provider ID without checking its age

- **ID**: IMP-225
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `Modular11GameMatcher._create_new_modular11_team` in `src/models/modular11_matcher.py` (the `teams` select on `provider_id` + aliased `provider_team_id` that returns `existing.data["team_id_master"]`, and the same lookup in its duplicate-key fallback)
- **Why**: `_match_by_provider_id` rejects an alias whose team is in another age group (`_validate_team_age_group`), but team creation then looks up `teams.provider_team_id = "{club}_U{age}_{div}"` and returns whatever it finds with no age check. Read 2026-09-14: a stale ID therefore attaches a new squad's games to an older squad, which is why every rollover must roll `teams.provider_team_id` as well as the aliases. Operator-gated like all Modular11 code.
- **Noted**: 2026-09-14

### Commit a reusable rollover script for Modular11 team names and provider IDs

- **ID**: IMP-226
- **Status**: open
- **Type**: plan
- **Category**: dx
- **Where**: new script under `scripts/`; reads `teams_age_rollover_backup_<year>` and writes `teams.team_name`, `teams.provider_team_id`, `team_alias_map.provider_team_id`
- **Why**: The Aug 1 relabel migration moves only `teams.age_group`, so Modular11 U-ages in names and `{club}_U{age}_{div}` IDs fall a year behind every season. The 2026-09-14 fix was a one-off scratch script, not kept; rollback data is in gitignored `data/backups/modular11_*_2026-09-14.*`. Rules that held:
  - Roll IDs for every rolled team whose ID age equals its prior label, including deprecated rows (they still hold the unique index) and Modular11 aliases on GotSport/TGS teams. Rolling only renamed teams held back 249.
  - Rename only names whose single U-age equals the prior label and that carry no birth year or season.
  - Park the u19 board at U18, write the oldest board first, guard each write on its old value, and dry run by default.
- **Noted**: 2026-09-14

### SincSports teams carry their team-ID state prefix as an unmarked state, and Tier B overrides it from a shared club name

- **ID**: IMP-227
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `SincSportsGameMatcher._create_new_sincsports_team` (`state_code` param) in `src/models/sincsports_matcher.py`; `club_derived_state` and `outranked` in `scripts/assign_team_states.py`
- **Why**: Measured 2026-09-14: 19,596 of the 19,616 SincSports teams created 09-13/14 have `state_code` equal to the first two letters of their SincSports ID (`VAM11811` = VA), with no `state` name and no `state_source`, so the sweep treats it as a guess. That day's free sweep proposed about 30 Tier B corrections on those teams. By hand, about half were right (Gwinnett Soccer Academy NC→GA) and about half rested on a club name belonging to a different club (a Gunston SC team, which is in VA, filed under KEYSTONE FC PA; Winchester, Woodbury, Pasadena, Hub City). Settle whether the prefix is the registering state or the event's host state, then either stamp it as a provider source or stop writing it.
- **Noted**: 2026-09-14

### GotSport's unset AL default passes the guard for teams with no club-mates

- **ID**: IMP-228
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `unset_default_disputed` and its callers in `decide` and the confirm builder, `scripts/assign_team_states.py`
- **Why**: The guard drops an `AL` answer only when the team's name, club or a place word in its name disagrees. A team in `--probe-unclubbed` has no club-mates and often no place word, so AL goes through. 2026-09-14 rehearsal (ledger answers, no calls): "MAFC 2017 Royal" TX→AL auto-apply (all 4 opponents TX), and an "Arlington Soccer Association" team confirmed as AL (all 3 opponents VA). Both were withheld by hand. Needs a rule for AL with no local reading that doesn't also block real Alabama teams.
- **Noted**: 2026-09-14

### Base matcher review-queue and alias writes fail without the caller knowing

- **ID**: IMP-230
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/game_matcher.py` `GameHistoryMatcher._create_review_queue_entry` and `_create_alias`
- **Why**: `_create_review_queue_entry` inserts `confidence_score` unclamped, so a birth-year-demoted match scoring 0.90 or more violates the `team_match_review_queue` CHECK (0.75 <= score < 0.90); the `except` logs one error and the row is gone. The first Soccer Events Group execute on 2026-09-14 lost two rows this way until that matcher clamped to `src/tournaments/alias_writer.REVIEW_QUEUE_CLAMP`; every other provider still sends the raw score. Its dry run also logs "Created review queue entry" having written nothing, and `_create_alias` swallows its own write failure while the caller reports the team linked. Clamp and surface failures in the base class once rather than per provider.
- **Noted**: 2026-09-14
- **Update (2026-10-15)**: The clamp half is done on branch `fix/band-variant-reader`: the base `_create_review_queue_entry` caps `confidence_score` at `REVIEW_QUEUE_CLAMP`, and the Athletes2Events and Soccer Events Group overrides no longer clamp on their own. Still open: a dry run still logs "Created review queue entry" without writing, a score below 0.75 is still refused and dropped, and `_create_alias` still swallows its own write failure.

### Oregon and WA matchers reject same-squad names and pick equal-score candidates arbitrarily

- **ID**: IMP-231
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/game_matcher.py` `extract_team_variant`; `src/models/affinity_or_matcher.py` and `src/models/affinity_wa_matcher.py` `_fuzzy_match_team`; `tests/unit/test_provider_matcher_dry_run.py` create-helper parametrization
- **Why**: Building the Soccer Events Group matcher on 2026-09-14 showed `extract_team_variant` reading tier and band tokens such as "ECNL-RL" or the "/13" of "G2012/13" as a coach name, so two spellings of one squad fail the variant gate and a duplicate team is created; SEG replaced the gate with `extract_distinctions` colours, directions and squad number plus tier tokens. Both matchers also take the first of several equal-score candidates in iteration order, where SEG now sends a tie to review. Separately, the dry-run test's create-helper list covers sincsports, affinity_wa and soccereventsgroup but not `_create_new_affinity_or_team`.
- **Noted**: 2026-09-14
- **Update (2026-10-15)**: The band half is fixed on branch `fix/band-variant-reader`: every `extract_team_variant` copy reads a band as one age token through `team_name_utils.age_token_span`. Still open: a hyphenated tier after the age ("Club G2012 ECNL-RL") is read as a coach by the `game_matcher` and `team_name_utils` copies, the equal-score tie-break, and the dry-run create-helper list.

### Event scrapers each carry their own copy of the game-import CSV contract

- **ID**: IMP-232
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `REQUIRED_COLUMNS` in `scripts/scrape_affinity_or_tournament.py`, `scrape_affinity_wa_tournament.py`, `scrape_playmetrics_league.py`, `scrape_tgs_event.py`, `import_soccereventsgroup_event.py`; `_compute_result` in three of them; `bulk_existing_aliases` in `scripts/discover_sincsports_teams.py` and `discover_sincsports_via_tournament.py`, `existing_aliases` in `import_soccereventsgroup_event.py`
- **Why**: What `scripts/import_games_enhanced.py` reads is restated in five scripts, so a column added or renamed there drifts per scraper and fails only at import time for whichever copy was missed. The alias pre-check has three near-identical copies. One shared module for the column list, result computation and the alias lookup removes the drift.
- **Noted**: 2026-09-14
- **Update (2026-10-08)**: The roster-pass safety checks now have three copies: `existing_aliases`, `register_teams`, `unsaved_links`, `pending_reviews`, `unsaved_reviews`, `shared_links`, `off_board_links`, `teams_by_id`, `make_session` and `_get` exist in `scripts/import_soccereventsgroup_event.py`, `scripts/import_athletes2events_event.py` and `scripts/import_yssl.py`, differing only in the row's id attribute, the provider code and one message label, except that the Soccer Events Group `register_teams` also queues `review_reason` rows for review and passes no club arguments. An extraction takes the id attribute and provider code as parameters, plus a hook for that pre-queue step. Separately, `YSSLGameMatcher._create_new_athletes2events_team` copies the parent's insert to change only the stored name; a `_stored_team_name` hook on `Athletes2EventsGameMatcher` would let it override two lines instead.
- **Update (2026-10-14)**: Now four copies of the roster-pass checks: `scripts/import_tourneycentral_event.py` copies `existing_aliases`, `register_teams`, `unsaved_links`, `pending_reviews`, `unsaved_reviews`, `shared_links`, `off_board_links`, `teams_by_id`, `make_session`, `_compute_result` and `write_csv` from the Athletes2Events driver with the id attribute renamed. A review measured them identical in behaviour, so nothing has drifted yet. `TourneyCentralGameMatcher._create_new_athletes2events_team` is a third copy of the parent's insert, again only to keep the full stored name. The `_stored_team_name` hook above would remove both subclass copies.
- **Update (2026-11-12)**: A seventh alias lookup, `alias_rows` in `scripts/extract_and_import_tgs_teams.py`, returns each TGS id's alias row rather than its target, because the TGS match step reads its own writes back to check the target, method and status. A shared lookup returning the row would serve all seven.

### The backlog sweep silently drops a repeated field label

- **ID**: IMP-233
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `parse_entry` in `scripts/sweep_improvements.py`
- **Why**: Fields are stored with `entry.fields.setdefault(label, value)`, so when an entry carries two lines with the same label (two `Update (YYYY-MM-DD)` notes written the same day) only the first is kept, the second never reaches `extras`, and the next sweep that rewrites the file deletes it. Keep repeated labels, or fail loudly; `tests/unit/test_improvements_backlog.py` could also reject a duplicate label.
- **Noted**: 2026-09-15

### pr_wait reports "Codex did not review" when Codex's review was clean

- **ID**: IMP-234
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `codex_findings` in `scripts/pr_wait.py`
- **Why**: It reads only the PR's review objects and inline comments. A clean Codex review arrives as a "Codex Review Summary ... Completed" issue comment plus a +1 reaction, with no review object, so the script prints "Codex did not review this PR" and waits out `CODEX_WINDOW_MINUTES` anyway. Seen on #1151 (2026-09-15): summary comment completed two minutes after open, +1 reaction, script reported no review. Findings still arrive as review objects, so this misreports and delays rather than merging past findings.
- **Noted**: 2026-09-15
- **Update (2026-09-23)**: Recurred on #1208 and was relayed to the user as "Codex did not review this PR" while the review had completed 5m42s after open with a 👍 and no findings. Two things this narrows for whoever fixes it: `CODEX_LOGIN` is *not* the cause (it carries the `[bot]` suffix REST returns and matches correctly), and the summary comment is created within ~10s of the PR opening but only reaches `Completed` minutes later, so presence of the comment is not the signal -- parse its status cell. The workaround note has now failed to prevent this twice, which is the argument for fixing the script rather than documenting it again.
- **Update (2026-10-14)**: Recurred on #1294 (2026-10-13), as before.
- **Update (2026-12-14)**: `codex_findings` also counts every non-empty Codex review body (the "Codex Review ... Reviewed commit" header) as a finding beside the inline comments (`found = [r["body"]...]`), so #1544 printed "Codex left 3 finding(s)" for two inline P2 findings. Count the inline comments separately from review bodies.
- **Update (2026-10-31)**: Recurred on #1381: the owner was told Codex skipped it while its summary comment was there, and the report had to be corrected.
- **Update (2026-11-09)**: Recurred on #1409, whose summary comment carried `has_any_findings: false` for the head commit while the script printed "Codex did not review this PR".

### A game import exits 0 when its inserts fail

- **ID**: IMP-235
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `main` exit handling in `scripts/import_games_enhanced.py`; `EnhancedETLPipeline._bulk_insert_games` and its caller `import_games` in `src/etl/enhanced_pipeline.py`
- **Why**: Read 2026-09-15: no insert failure reaches `main`'s exit code. `_bulk_insert_games` catches each one, records whole-chunk failures only on the shared `self.metrics.errors` (never the batch metrics `import_games` returns) and returns the inserted count, which is what `games_accepted` holds; `import_games` catches its own exceptions after initialization, so `main`'s all-batches-failed `sys.exit(1)` cannot fire for one. `failed_games_count` counts games whose teams did not resolve. That is how the RLS `42501` run behind IMP-215 exited 0, and the weekly TGS and PlayMetrics import steps gate on this exit code. Count inserts that failed for a non-duplicate reason and exit non-zero when any did; attempted-versus-inserted is the wrong test, because the per-row fallback skips duplicate-key rows on purpose.
- **Noted**: 2026-09-15

### The backlog sweep detaches indented bullet lines from the field they belong to

- **ID**: IMP-236
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `parse_entry` and `Entry.render` in `scripts/sweep_improvements.py`
- **Why**: Read 2026-09-15: `parse_entry` puts every line that does not match `FIELD_RE` into `Entry.extras`, and `render` writes all fields first and extras last. A real sweep on an entry whose Why ends in an indented bullet list (IMP-226, "Rules that held:") put its Noted line between the Why and the bullets, so the rules rendered as sub-points of the date; `tests/unit/test_improvements_backlog.py` stayed green and the entry was fixed by hand. Attach continuation lines to the preceding field and render them under it, with a test on a multi-line Why. Until then, re-check such entries after every sweep.
- **Noted**: 2026-09-15

### Find out why recent games are stored with one side unmatched

- **Type**: investigate
- **Category**: reliability
- **Where**: `src/etl/enhanced_pipeline.py` partial-match branch (`match_status == "partial"` appended to `game_records`); `src/models/game_matcher.py` `GameHistoryMatcher._validate_team_age_group`
- **Why**: Measured read-only 2026-09-15: games created since 2026-08-15, not excluded, with exactly one master id NULL — gotsport 2,572, sincsports 49. The cause is not established. GotSport opponents missing from the database are one known source. A second showed up on that day's Soccer Events Group import: an approved alias whose team's stored `age_group` no longer matched the game's, which the age check refuses, leaving that side blank. Count how many NULL sides have an approved alias for their provider id to size the second cause before changing any importer.
- **Noted**: 2026-09-15

### Pass each CSV row's `state_code` through the base matcher for every provider

- **ID**: IMP-237
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/game_matcher.py` `GameHistoryMatcher.match_game_history` (calls `_match_team` without `state_code`); `src/models/playmetrics_matcher.py` `_row_state_code` stash
- **Why**: `scripts/import_games_enhanced.py` loads `state_code` on every game and base `_match_team` already accepts and forwards it, but only the PlayMetrics matcher consumes it, via a per-call stash the next provider would have to copy. Affinity WA/OR, SEG and TGS scrapers already write the column. `.turbo/specs/team-state-assignment.md` records this as deferred. `tgs_matcher` deliberately leaves state NULL, so the base needs an opt-in per matcher rather than a blanket pass.
- **Noted**: 2026-09-15
- **Refs**: review of branch `fix/playmetrics-nc-governing-body`

### Stop `affinity_or_matcher` writing the full-name `state` column from a derived value

- **ID**: IMP-238
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/models/affinity_or_matcher.py` `_create_new_affinity_or_team` (`"state": new_state` in the insert payload); `scripts/assign_team_states.py` "stored value was reported" gate
- **Why**: Verified 2026-09-15: `assign_team_states` treats a filled `state` as provider-reported and queues instead of correcting. The value is derived (club unanimity or the league's own "Oregon"), so a visiting club is mislabelled with no auto-correction. `tgs_matcher`, `affinity_wa_matcher` and `playmetrics_matcher` write `state_code` only. `soccereventsgroup_matcher` also writes `state`, from a per-team registration payload; decide that one rather than assume.
- **Noted**: 2026-09-15
- **Refs**: review of branch `fix/playmetrics-nc-governing-body`

### Share one supabase-py builder double across the matcher unit tests

- **ID**: IMP-239
- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `tests/unit/test_playmetrics_matcher_row_state.py` `_Db`; `tests/unit/test_provider_matcher_dry_run.py` `_db_with_no_existing_team`; `tests/unit/test_soccereventsgroup_matcher.py`; `tests/unit/test_affinity_or_matcher.py`; `tests/unit/test_sincsports_matcher_extensions.py`
- **Why**: Five files hand-roll the `table().select().eq()…execute()` chain. Verified 2026-09-15: the dry-run test's double records at `insert()` rather than `execute()` and returns `data=None` from `.single().execute()`, which postgrest never does (it raises `APIError` PGRST116), while parametrizing over every autocreating matcher. Only the PlayMetrics double honours both CLAUDE.md double rules; Affinity OR's yields rows at `execute()` but still logs its filter at `eq()`. A `tests/conftest.py` double that raises on `.single()` with zero rows and records at `execute()` lets the rest adopt it.
- **Noted**: 2026-09-15
- **Refs**: review of branch `fix/playmetrics-nc-governing-body`
- **Update (2026-10-14)**: `scripts/skill_check_offline.py`, shared by the club and reconcile skill self-checks, is a candidate base: its `Database` records at `execute()`, refuses undeclared columns and wrong function arguments, and inside `guarded()` refuses every process start and off-machine connection through an interpreter audit hook as well as at library level. It does not model `.single()`, which this entry needs. `scripts/check_age_skill_assumptions.py` has not moved onto it: it keeps `_offline` (unlike the shared `offline`, it refuses no child process or network and redirects no exports folder), `CREDENTIALS`, `Result`, `render` and `main` (shared: `CREDENTIALS`, `Result`, `render`, `run_checks`), and `_module`, whose twin in `scripts/check_reconcile_skill_assumptions.py` should move into the shared module first.
- **Update (2026-11-09)**: Two more on `fix/stop-opposite-gender-record-links`. `tests/unit/test_due_diligence_gender_gate.py` `_DB` (shared by `test_auto_match_provider_gender.py`) applies filters, returns only selected columns and refuses unmodelled methods, but has no `.single()`. `tests/unit/test_game_matcher_gender_guard.py` `_DB` does raise on a `.single()` that finds other than one row and records at `execute()`, so it is another candidate base. Both new doubles' `ilike` strips `%` and compares for equality: right for a bare pattern such as `_fuzzy_match_team`'s `.ilike("club_name", club_name)`, wrong for `%…%`. `test_game_matcher_blank_provider_id.py`'s copy has the opposite trap, matching a substring for every pattern. No current test sends the new doubles a `%` pattern that reaches a row (`_match_by_alias` reads an empty `team_alias_map`).

### Merge the duplicate teams a cohort correction cannot move

- **ID**: IMP-241
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: teams data, not code; the candidates are derivable from `teams` alone (below), and `merging-duplicate-teams` owns the decision
- **Why**: 512 teams as of the 2026-09-16 re-check are held from an otherwise-confirmed age-group correction because a team with the same name and gender already sits in the target cohort. Moving one onto the other would put two identical teams on one board; leaving it holds a known-wrong cohort. Most likely one copy of a duplicate pair was mislabelled, which kept the pair apart and out of reach of the fuzzy duplicate merge (disabled: `FUZZY_AUTO_MERGE_ENABLED: 'false'` in `data-hygiene-weekly.yml`).
- **First**: matching name and gender is a candidate signal, not proof of one squad, so each pair needs the positive evidence `merging-duplicate-teams` requires -- both names resolving to the same birth-year set, plus schedules that either never share a season or share at least two opponents (`.claude/skills/merging-duplicate-teams/references/evidence-rules.md`, "What a merge requires"). Validate first; merge direction is the last question, not the only one. Pairs failing that bar are the more interesting half: a real cohort error the correction is still blocked on.
- **Reproduce the candidates** without the gitignored re-check output -- live teams sharing a name and gender across more than one cohort, 3,040 such groups covering 12,336 teams on 2026-09-16, a superset of the 512:
  ```sql
  SELECT lower(btrim(team_name)) AS name, gender, COUNT(*) AS teams
  FROM teams WHERE is_deprecated = false AND btrim(team_name) <> ''
  GROUP BY 1, 2 HAVING COUNT(DISTINCT age_group) > 1;
  ```
- **Noted**: 2026-09-16

### Match Stripe's MRR rules in computeMrr: discounts, interval_count, metered items

- **ID**: IMP-243
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/lib/admin/subscription-metrics.ts` (`computeMrr`, `listAll`)
- **Why**: The dashboard MRR is meant to equal Stripe's Billing MRR. Stripe subtracts forever discounts, excludes metered prices, and normalizes every interval (with `interval_count`) to monthly; `computeMrr` does none of this and divides only `year`, so day/week read as monthly. None of it is reachable on 2026-09-16: zero discounts on any active or past_due subscription or item, and every item licensed with `interval_count` 1 on month or year. But checkout sets `allow_promotion_codes: true`, so a coupon can go live with no deploy. Repeating and one-time discounts follow a Billing "Configure" setting the API cannot read, and discounts come back as IDs unless expanded on the list call.
- **Noted**: 2026-09-16

### Make the canceling email routing survive out-of-order Stripe webhooks

- **ID**: IMP-246
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/app/api/stripe/webhook/route.ts` (`handleCheckoutCompleted` enrollment dedupe, `handleInvoicePaid` paid routing, `handleSubscriptionUpdated` reactivation branch)
- **Why**: The stored `cancel_at_period_end` flag is how the webhook detects a canceling or reactivation transition, and two orderings still misroute. A checkout event retried after fulfillment that finds a newly scheduled cancellation stores the flag and sets lifecycle `canceling`, but enrollment is skipped because `priorStatus` equals the status, so Cancellation Save never starts and the later update sees no change. And `handleInvoicePaid` routes a trialing or past_due subscriber to `paid` without clearing a stored flag, so if it lands before the update that removed the cancellation, the update routes `paid` again and starts a second Paid Drip journey. Both need delayed, out-of-order delivery; the owner chose to ship without them (PR #1162 review).
- **Noted**: 2026-09-16
- **Update (2026-11-30)**: `handleInvoicePaid` now routes any subscriber Beehiiv does not read as `paid` or `canceling`, so the second ordering can still re-route `paid`; Paid Drip allows one enrollment per subscriber, so the repeat does not start a second journey.

### Fix blog FAQ schema/body drift and add a question→answer parity test

- **ID**: IMP-070
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/lib/blog-faqs.ts` (`BLOG_FAQS`), `frontend/lib/blog-faqs.test.ts` (`PARITY_SLUGS`), post bodies in `frontend/content/blog/*.mdx`
- **Why**: FAQs are dual-source: the visible copy lives in each post body and the JSON-LD copy in `BLOG_FAQS`. Google requires FAQPage answers to be visible on the page, so drift risks rich-result eligibility. The parity test guards only the three slugs hard-coded in `NEW_SLUGS`. With the test's own normalization applied, 22 of the 34 registered slugs that have an MDX post fail question→answer parity. Three questions are registered by several posts ("Should my child be on the highest-ranked team possible?" on 6), so a duplicate allowance must name its owning slugs. Derive the guarded slugs from `STATE_PILLAR_SLUGS` plus the registry keys, so a pillar that never registers FAQs cannot go unguarded, and skip keys with no MDX post. Name known-broken posts in a set that fails once a member is fixed.
- **Noted**: 2026-07-27
- **Update (2026-09-17)**: Re-opened from the 2026-09-08 age-out after the Tennessee/Oregon guide review re-measured the drift.
- **Update (2026-12-04)**: `youth-soccer-levels-explained` now passes parity, because its three drifted FAQ entries were brought into line. It is guarded through `PARITY_SLUGS` rather than `NEW_SLUGS`. `NEW_SLUGS` also feeds the question-ownership and paraphrase tests, and this post would fail those because it owns the questions they protect. Measured the same day, 21 of the 39 registered slugs that have an MDX post still fail parity, so the registry-wide derivation above is still open. Refs: branch `seo/levels-post-answer-first`.

### Correct three shared template claims in the older state guides

- **ID**: IMP-247
- **Status**: open
- **Type**: plan
- **Category**: docs
- **Where**: `frontend/content/blog/*-youth-soccer-rankings-guide.mdx` (the 23 guides other than Tennessee and Oregon): "How … Rankings Actually Work" and "State Cup and Rankings" sections
- **Why**: Three template lines carry claims the Tennessee/Oregon review found wrong or unverified, each under several spellings, so grep every variant. A claim that ranking systems count tournament games only appears in all 23 ("count tournament games only" or "only count tournament games"); 19 attribute it to GotSoccer, and Arizona, Colorado, Michigan and Pennsylvania say "most ranking systems". GotSport awards placement points for leagues too. "GPA and test scores filter players" appears in all 23; NCAA Division I dropped the standardized-test requirement for students enrolling from 2023-08-01. "Higher-ranked teams generally earn better draws" appears in 20 as "better draws" or "better tournament draws". Check it against each state's own State Cup rules rather than removing it: Oregon uses a blind draw and Tennessee qualifies from State League (both verified against the associations' State Cup pages), while Idaho and Oklahoma reportedly seed by prior results (unverified: check their State Cup rules).
- **Noted**: 2026-09-17
- **Update (2026-12-04)**: The test-score claim is fixed. The 23 guides and the Utah guide now read "NCAA Division I and II eligibility is based on core-course GPA, not test scores, and each college also sets its own admission standards". The youth-soccer-levels-explained post made the same claim outside the guides and now uses the same wording. The tournament-games and "better draws" claims remain open. Refs: branch `seo/levels-post-answer-first`.

### Remove the Utah state from English club teams on the Utah rankings

- **ID**: IMP-248
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `teams.state_code` for GotSport teams whose raw `teams.state` is NULL, surfacing through `rankings_view` / `state_rankings_view` (state `UT`)
- **Why**: About 63 of Utah's 272 ranked teams are English academies with `state_code = 'UT'` and no raw state, among them Bromley FC, York City FC, Luton Town Community Trust and 7 Elite Academy (GB). They fill 57 of the 71 places on the Utah U19 boys board (measured 2026-09-17), and they block the Utah state guide. Find how UT was assigned before clearing it. The fix removes the wrong US state; it does not assign a foreign one, since non-US clubs get no state-assignment effort.
- **Noted**: 2026-09-17
- **Update (2026-09-17)**: How UT was assigned: `discover_teams_from_opponents.py` gave each newly discovered team the state of the team it had played until #1055 (2026-08-29), and the 2026-08-30 state sweep then propagated the label to clubmates through Tier B. The league is not Utah-only -- the same teams sit under MI (~320) and CA (~195) as well. Being addressed a layer up rather than by clearing the state: `team_ranking_exclusions` (PR #1168) drops these teams and their games from the rankings entirely, which takes them off every state board and the national ones. 817 reviewed teams were written to that table on 2026-09-17. Close this entry once the following Monday's run is verified; clearing `state_code` afterwards is optional and would leave them nationally ranked.

### Revise the blog line that says PitchRank is not for tournament directors

- **ID**: IMP-249
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `frontend/content/blog-posts.tsx` (the "built PitchRank for parents and coaches" paragraph, ~line 819)
- **Why**: It says PitchRank was built "not for tournament directors or league administrators", which contradicts the /matchbalance sales page aimed at exactly those directors. Kept out of the page build so the blog edit ships as its own change with its `modifiedDate` bumped.
- **Noted**: 2026-09-16

### Build the Streamlit MatchBalance quote on the public page's fixed tiers

- **ID**: IMP-250
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: `tournament_intake.py` Seeding tab and `src/tournaments/seeding_intake_ui.py` (`render_seeding_pack`); no quote code exists yet
- **Why**: /matchbalance publishes fixed tier prices (`EVENT_PRICING` and `COHORT_PRICING` in `frontend/app/matchbalance/page.tsx`) in place of the original build brief's $3 per team. A grep of `src/tournaments/` and `tournament_intake.py` on 2026-09-16 found no quote or pricing logic, so nothing is wrong today, but whoever builds the operator quote step must use these tiers or quotes will disagree with the page.
- **Noted**: 2026-09-16

### Share the MatchBalance inquiry rate limit across serverless instances

- **ID**: IMP-252
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/app/api/matchbalance-inquiry/route.ts` (`POST`, the ``checkRateLimit(`matchbalance:${ip}`, ...)`` call) and `frontend/lib/api/rateLimit.ts` (`checkRateLimit`)
- **Why**: The 5-per-hour limit lives in a per-instance in-memory `Map`, so each Vercel instance grants its own quota and a scripted caller spread across instances or IPs gets more; the route emails a confirmation to whatever address is submitted. One option is counting `matchbalance_leads` rows with the same `source_ip_masked` in the last hour before the insert. Deferred by the owner on 2026-09-17: the route already refuses non-JSON bodies (so another site cannot post from its visitors' browsers) and the confirmation carries nothing the submitter typed.
- **Noted**: 2026-09-17

### Extract the helpers the MatchBalance build copied instead of sharing

- **ID**: IMP-253
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: admin `formatDate`/`formatRelative`/`KpiCard` in `frontend/app/mission-control/leads/page.tsx` and `subscriptions/page.tsx`; `formatSupabaseError` in `frontend/lib/admin/matchbalance-leads.ts` and `subscription-metrics.ts`; `bad`/`maskIp`/`isStringWithLen` in `frontend/app/api/matchbalance-inquiry/route.ts` and `app/api/feedback/route.ts`; `escapeHtml` in `frontend/lib/email/matchbalance-inquiry.ts`, `lib/email/feedback.ts` and `app/api/stripe/webhook/route.ts`; the hero stripe band and FAQ `<details>` markup in `frontend/app/matchbalance/page.tsx` and `app/report-card/page.tsx`; `_executable` in six `tests/unit/test_*` migration guards and `_newest_statement` in two of them
- **Why**: Copies already disagree: the Stripe webhook's `escapeHtml` escapes only `&`, `<` and `>` (enough for its Telegram messages, not for an HTML attribute), and `test_team_page_views_migration.py`'s `_executable` strips only `--` comments, so a block-commented REVOKE passes that guard; only the `test_scrape_requests_rls_migration.py` and `test_matchbalance_leads_migration.py` copies also strip `/* */` comments (helper bodies read 2026-09-17). A fix to date rendering or escaping otherwise has to find every copy. Deferred by the owner on 2026-09-17 to keep the MatchBalance change scoped.
- **Update (2026-10-10)**: `_executable` now has nine copies in `tests/unit`. Six strip only `--` comments (`test_backfill_total_game_stats_migration.py`, `test_scrape_activity_predicate.py`, `test_team_cleanup_decisions_migration.py`, `test_team_page_views_migration.py`, `test_team_ranking_exclusions_migration.py`, `test_team_state_provenance_migration.py`); `test_matchbalance_leads_migration.py`, `test_scrape_requests_rls_migration.py` and `test_team_cleanup_runs_migration.py` also strip `/* */` (bodies read 2026-10-10).
- **Update (2026-11-11)**: `escapeHtml` in `frontend/lib/email/feedback.ts` is now exported and also used by `frontend/lib/email/report-card.ts` (branch `feat/report-card-redesign`). `frontend/app/api/scrape-missing-game/route.ts` holds a fourth, inline escape of `&`, `<` and `>` only, for a Telegram message like the webhook's.
- **Noted**: 2026-09-17

### Bound the email check and require JSON on the other public POST routes

- **ID**: IMP-254
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `frontend/lib/validation.ts` (`isValidEmail`, `EMAIL_REGEX`), called uncapped from `POST` in `frontend/app/api/feedback/route.ts`, `frontend/app/api/newsletter/route.ts` and `frontend/app/api/reports/team-card/route.ts`
- **Why**: `EMAIL_REGEX` backtracks quadratically on a long malformed value (node, 2026-09-17: 16 KB 48 ms, 32 KB 188 ms, 64 KB 731 ms), and these public routes run it with no length cap, so a large body ties up the function. They also read the body with `request.json()` / `parseJsonBody`, which parse a `text/plain` body, so another site can post to them from visitors' browsers with no CORS preflight. `/api/matchbalance-inquiry` already caps the email at 254 characters and returns 415 without `Content-Type: application/json`; capping inside `isValidEmail` would cover every caller.
- **Noted**: 2026-09-17
- **Update (2026-11-11)**: `/api/reports/team-card` now returns 415 without `Content-Type: application/json` and refuses an email over 254 characters before `isValidEmail` (branch `feat/report-card-redesign`), capped at the route to keep that change to one route; capping inside `isValidEmail` would still cover the other two. The feedback and newsletter routes still have neither guard.
- **Update (2026-11-27)**: `/api/newsletter` now has both, the same way: 415 without `Content-Type: application/json` and a 254-character cap before `isValidEmail` (branch `fix/beehiiv-sync-gaps`). Only `/api/feedback` is left.

### Match each side of an imported game at its own cohort, not the game's

- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/game_matcher.py` `GameHistoryMatcher.match_game_history` (home and away `_match_team` both take `game_data.get("age_group")`); `src/etl/enhanced_pipeline.py` `_transform_game_perspective`
- **Why**: Scrapers write an `age_group` per team on each perspective row, but one row per game reaches matching and both sides are matched or autocreated at that row's cohort. So one misread name also misfiles its correctly named opponent. On the Wisconsin SECL Fall 2026 PlayMetrics scrape, a reviewer's import-order replay put 16 misparsed names' spread at up to 36 of 261 teams (the name parse is fixed on `playmetrics-wi-secl-fall-2026`; the spread path is not). Provider-wide, not PlayMetrics-only.
- **Noted**: 2026-09-17

### Find Wisconsin PlayMetrics teams filed a cohort off by last season's name parse

- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/scrape_playmetrics_league.py` `derive_team_age_group` (as it stood before `playmetrics-wi-secl-fall-2026`); WI teams holding PlayMetrics aliases
- **Why**: The Fall 2025 (`1014-1514`) and Spring 2026 (`1014-1926`) Wisconsin leagues were imported while the parser missed a U-age with a gender letter fused on (`U11B`, `11uG`), falling back to the division's play-up age, and read `2013/2014` bands by the older year. Some WI teams may exist as wrong-cohort duplicates bound by approved aliases. Measure read-only first: WI PlayMetrics-alias teams whose name U-age disagrees with the stored cohort, and whether a same-name sibling sits at the name's cohort. Then use the `correcting-team-age-groups` and `merging-duplicate-teams` skills.
- **Noted**: 2026-09-17

### Share the operator-script and test-double scaffolding instead of copying it per file

- **ID**: IMP-255
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `get_client` (10 files under `scripts/`, e.g. `exclude_english_teams.py`, `exclude_none_opponent_games.py`, `apply_vetted_team_merges.py`); `_paged` (3, incl. the `order("id")` variant in `enqueue_helpers.py`); the `_Query`/`_DB` PostgREST double (8 files under `tests/unit/`); `_executable` and friends in the migration guards (7 files under `tests/unit/`)
- **Why**: Counts verified by grep on 2026-09-17, and the guard-helper spread is wider than it looks -- 7 files define `_executable` while only 3 define `_tree`, so the copies have already drifted. CLAUDE.md requires a test double to refuse what production refuses; that rule now has 8 homes, and a fix to how the double pages or rejects a call has to reach every one, with any copy left behind still passing for the wrong reason. The same holds for the guards' comment-stripping: correcting it in one leaves the others matching commented-out SQL. Pre-existing duplication that the English-team exclusion work extended by one copy of each rather than introduced.
- **Noted**: 2026-09-17
- **Update (2026-10-12)**: `tests/unit/test_server_side_team_search_migration.py` adds another `_executable` and newest-function-by-name helper.
- **Update (2026-11-02)**: The enqueue jobs' `FakeSupabase` double now has four near-copies (`test_enqueue_yesterday_games.py`, `test_enqueue_viewed_teams.py`, `test_enqueue_helpers.py`, `test_enqueue_user_interest_teams.py`), and they have drifted: in `test_enqueue_user_interest_teams.py`, `rpc_calls` records every attempt and a failure raises postgrest's `APIError`; in the yesterday-games and viewed-teams copies it records only successes and a failure raises `RuntimeError`.
- **Update (2026-11-12)**: `scripts/extract_and_import_tgs_teams.py` pages through `enqueue_helpers._paged`, but `TGSGameMatcher._cohort` (`src/models/tgs_matcher.py`) is another hand-rolled pager, ordered by `team_id_master` with a literal 1000. `src/etl/enhanced_pipeline.py` already imports from `scripts.enqueue_helpers`, so `_cohort` could page through `_paged` too.
- **Update (2026-11-23)**: `enqueue_helpers` now has a keyset pager too, `_keyset`, which `scripts/enqueue_opponent_frontier.py` uses; `fetch_unscored_games` in `enqueue_yesterday_games.py` is still a hand-rolled copy of it. `tests/unit/test_enqueue_opponent_frontier.py` adds a fifth enqueue `FakeSupabase`, the strictest so far (instant-aware `gt`/`gte`, multi-key `order`, a `max_rows` cap, reversed storage, a query log, and a refused second `range()`/`limit()`), and the natural base for a shared one. The script's `_instant` is a third copy of the PostgREST timestamp parse in `scraped_today` (`enqueue_yesterday_games.py`) and `scraped_within_cooldown` (`enqueue_viewed_teams.py`).

### Catch English-league teams that arrive after the exclusion list was built

- **ID**: IMP-256
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/exclude_english_teams.py` (`grow`, `build_snapshot`); `scripts/discover_teams_from_opponents.py` (`_build_team_metadata`, `create_team_and_alias`)
- **Why**: `team_ranking_exclusions` keeps a listed team out however many new fixtures it plays, but nothing stops a *new* English identity entering. Discovery creates a team from name, age and gender alone and queues it for scraping, and the weekly state job runs with `--no-tier-a`, so nothing asks the provider where a new registration is. A fresh English team playing other unlisted English teams accumulates games and becomes nationally ranked exactly as this population did. The exclusion script is manual, so nobody is told. Wanted: a recurring report of candidates the graph rule reaches but nobody has decided on, and an admission-time rule using the provider's association rather than the opponent's state. Raised by a design review of PR #1168 on 2026-09-17.
- **Noted**: 2026-09-17

### Give team_ranking_exclusions a correction path when later evidence contradicts a row

- **ID**: IMP-257
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/exclude_english_teams.py` (`apply_snapshot`); `team_ranking_exclusions`
- **Why**: `--execute` only inserts what is missing, so a row survives evidence that arrives after it was written: a later GotSport probe confirming the team as US, or a fresh snapshot that no longer reaches it, changes nothing, and the team stays unranked with nobody told. Merge expansion compounds it in the other direction -- an exclusion transfers to whatever team absorbs a listed one, so a wrong merge can suppress a US survivor's whole record without a new row being written. Wanted: a report of listed teams whose current evidence disagrees with the reason they were listed, covering both shapes, and a recorded basis for rows admitted by the game graph alone rather than by a provider answer. Deleting a row already restores the team at the next run, so this is about noticing, not about mechanism. Raised by a design review of PR #1168 on 2026-09-17.
- **Noted**: 2026-09-17

### Let the team-name normalizer read bands through extract_band_birth_year

- **ID**: IMP-258
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/normalize_team_names.py` `_resolve_band` / `_BAND_RE`; `src/utils/team_utils.py` `extract_band_birth_year`
- **Why**: The normalizer's band reader disagrees with the shared one. Verified 2026-09-18: `_resolve_band` reads a spaced three-year list by its first pair (`"CSC 2014 / 2015 / 2016 Boys"` -> `"CSC U12 / 2016 Boys"`), which the shared helper declines; reads nothing from a band touching a hyphen or word (`"FC Academy-2013/2014 Boys"`, `"Eternal 2012/2013Black"`, `"Club 2013/2014-Red"`), which the shared helper reads; and files the aged-out 2007/06 band as U19 through `calculate_age_group_from_birth_year`'s age-20 fold (`"Team 2007/2006"` -> `"Team U19"`), where the shared path assigns no cohort. The normalizer rewrites stored team names weekly, so converging changes stored names: take a dry-run rename diff before shipping.
- **Noted**: 2026-09-18
- **Update (2026-10-11)**: Still present: `_resolve_band` converts `max(first, second)` with `calculate_age_group_from_birth_year`. Re-found while planning the age-skill fixes (team-cleanup plan step 8); the apostrophe-band fix there (IMP-240) touches the same `_BAND_RE`, so the two belong in one PR with one rename diff.
- **Update (2026-10-11)**: Measured read-only against every team: 1,216 live teams (1,178 of them stored `u20`) carry a 2006/07 band that the normalizer would rewrite to `U19`, and they keep it only because `data-hygiene-weekly.yml` is disabled in GitHub (`disabled_manually` since 2026-08-23; the file still carries its Monday cron). Do not re-enable it before this is fixed. Reading apostrophe bands (IMP-240) adds 8 more (`"OKC Crew '06/'07"`). The apostrophe forms split from the shared reader the same ways the bare ones do: `"Club Under '14/'15 Girls"` -> `"Club Under U12 Girls"`, and `"Club '11 / '12 / '13"` -> `"Club U15 / '13"`. The owner chose (2026-10-11) to fix the 2006/07 reading in a separate PR.
- **Update (2026-10-12)**: The 2006/07 half is fixed for names: the normalizer now leaves an aged-out band as written and lets it fill the name's age slot (branch `fix/aged-out-band-stays-written`). Its label stays U19 by owner decision ("Names only"): a missing label would stop `fix_band_cohorts.single_band` refusing moves the name's own band contradicts. Whether the age fixer and the triage should read that band as aged out is still open. Still open here, and still reasons not to re-enable the tidy-up: the spaced three-year list, bands touching a hyphen or word, "Under" ranges, and a spaced U prefix (IMP-322).

### Club-name override entries that name a U-age go stale every Aug 1

- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `CLUB_CANONICAL_OVERRIDES` in `scripts/full_club_analysis.py`
- **Why**: 15 `exact` entries match a club name carrying a U-age that moves each season: eight "SOZO FC ... - GU14/BU12" rows in WA plus "Sporting Kansas City U16", "Michgan jaguars u17", "columbus crew u16", "Real Colorado u17", "Chicago Fire FC U16", "Real Salt Lake U16" and "la galaxy u16". Once the provider relabels the squad, the new label matches no entry and keeps its U-age as a club spelling, while the old entry matches nothing. Birth-year squad codes ("Sound FC B14A", "PacNW G12E") do not age the same way. Wanted: match the club part, or drop entries that have not matched a live club in a season.
- **Noted**: 2026-09-18

### Three copies of the club-suffix normalization

- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `normalize_for_grouping` in `scripts/full_club_analysis.py`; `normalize_club_for_comparison` in `src/utils/team_name_utils.py`; `normalize_club_name` in `scripts/match_state_from_club.py`
- **Why**: Each folds "Soccer Club"/"S.C."/"Football Club" suffixes its own way, so the weekly cleanup, team-name utilities and the retired state lookup can disagree about whether two spellings are one club. `_light_form` in `src/utils/club_normalizer.py` does the same folding to codes and could be the one implementation.
- **Noted**: 2026-09-18

### Team matchers score differently wherever rapidfuzz is installed

- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `HAVE_RAPIDFUZZ` branches in `GameHistoryMatcher._calculate_similarity` and `_calculate_match_score` (`src/models/game_matcher.py`), which the SincSports and TGS matchers inherit; their own `HAVE_RAPIDFUZZ` flags are set and never read
- **Why**: rapidfuzz is in neither `requirements.txt` nor `requirements.lock`, so CI and every workflow take the difflib path, while a local run with rapidfuzz installed scores fuzzy team matches with a different library. Thresholds measured locally are therefore measured against something production does not run. `src/utils/club_normalizer.py` and `src/models/squad_name_gates.py` are difflib-only for this reason.
- **Noted**: 2026-09-18

### Damaged club spellings from weekly cleanups before 2026-09-14 are not repaired

- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `caps_winner` and `merge_case_variants` in `scripts/full_club_analysis.py`; `parse_cleanup_log` in `scripts/repair_swapped_club_names.py`
- **Why**: The weekly cleanup's re-case, before it learned a vocabulary, lowered articles and inner capitals as well as abbreviations ("SoCal" -> "Socal", "McLean" -> "Mclean"). `repair_swapped_club_names.py` undoes only the runs whose logs it is given (the 2026-09-14 run), and `caps_winner` adopts a group's majority mixed-case spelling, so a majority damaged by an earlier run is copied onto the correct minority: the 2026-09-18 dry run moves CA "ALBION SC Los Angeles" to "Albion SC los Angeles". Finding them needs the older run logs (GitHub keeps about 90 days) or a pass comparing each spelling with the learned vocabulary.
- **Noted**: 2026-09-18

### The weekly club cleanup rewrites a tracked SQL file even on a dry run

- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `main` and `SQL_OUTPUT_PATH` in `scripts/full_club_analysis.py`
- **Why**: Every run, `--dry-run` included, overwrites the tracked `scripts/club_name_fixes_male_all_states.sql`, so a local preview leaves a modified tracked file that is easy to commit by accident; the file is regenerated each Monday anyway. Write it only under `--execute`, or to `logs/` beside the other outputs.
- **Noted**: 2026-09-18

### An unregistered club's club_id still merges clubs that are_same_club keeps apart

- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `normalize_to_club` (unmatched branch) and `group_by_club` in `src/utils/club_normalizer.py`
- **Why**: For a name that resolves to no registered club, `club_id` comes from the suffix-stripped `normalize_club_name`, so "Tyler FC" and "Tyler SA" (or "Charlotte SC" and "Charlotte Soccer Academy") share a `club_id` and `group_by_club` puts them in one group, while `are_same_club` keeps them apart. No live matcher is affected: `_calculate_match_score` in the base, SincSports and TGS matchers compares `club_id` only when both names are registered. `group_by_club` has no production caller, but the matching-tournament-rosters skill reference points agents at it.
- **Noted**: 2026-09-18

### Split the merging-duplicate-teams skill body into its references

- **Type**: plan
- **Category**: docs
- **Where**: `.claude/skills/merging-duplicate-teams/SKILL.md`, the "What the signals are actually worth" and containment delta-class sections
- **Why**: 660 lines against the 500-line authoring guideline, and by far the largest of the hygiene skills (the others are 398, 296 and 184). It already carries three `references/` files those two measured tables could move into, which would bring the body under the guideline without losing content. A review also reported the candidate-bucketing rule being stated in more than one place within the package; that duplication was asserted rather than measured here, so confirm it while splitting.
- **Noted**: 2026-09-20

### The PDA and TFA branch splits are one-time moves that nothing reproduces

- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/full_club_analysis.py:CLUB_CANONICAL_OVERRIDES` and `analyze_state`; the moves are logged in `data/exports/nj_pda_split_log.csv` and `ca_tfa_split_log.csv`
- **Why**: 326 teams were moved onto branch clubs their own team names identify -- 104 under Players Development Academy, 222 under Total Futbol Academy -- on the owner's decision of 2026-09-22. No override can reproduce it: `analyze_state` and `_matches_override` key on `club_name` alone and never read `team_name` (verified 2026-09-22), so a team re-imported under the parent stays there even when its name says TFA-SELA or PDA Hibernian. The parents will accumulate branch teams again, and unrelated branches sharing one `club_name` enter the same duplicate-matching pool. Raised by the Codex review on PR #1204; the split itself was accepted knowing this, so the fix is a recurring classifier -- in the weekly cleanup or at team creation -- not a revert.
- **Noted**: 2026-09-22

### Teach the shared state-name reader that "Washington County" is not Washington

- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/backfill_state_from_team_name.py:state_from_name` (beside `_PLACE_PREFIX` and `FALSE_FRIENDS`); the guard to move is `names_a_place` (with `PLACE_SUFFIXES` and `STATE_NAMED_TOWNS`) in `scripts/review_state_queue_by_name.py`
- **Why**: `state_from_name` reads "Washington County SC - U14" and "Washington City FC" as WA (verified 2026-09-22), so the weekly sweep's Tier C keeps proposing those moves and only the queue-review script knows to leave them. Moving the suffix check into the shared reader fixes every caller, but it changes what the scheduled sweep proposes, so measure the blast radius first. It was held out of the 2026-09-22 queue-review change because the owner asked to leave the weekly job's decisions alone.
- **Update (2026-12-03)**: only the `PLACE_SUFFIXES` half of `names_a_place` can move into `state_from_name`. The `STATE_NAMED_TOWNS` half reads the team's stored state and the queue row's proposal and tier, which a text-only reader does not have.
- **Noted**: 2026-09-22

### Doorway C pairs only on club equality, so a club spelled two ways stays invisible

- **ID**: IMP-259
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/find_cross_provider_duplicates.py` (`build_pairs`), `.claude/skills/merging-duplicate-teams/SKILL.md` Doorway C
- **Why**: The committed detector pairs two rows only when their `club_name` values are equal once punctuation and case are stripped, which is the rule the 692-pair batch of 2026-09-22 was measured on. A club that two providers spell differently -- `Westy SC` against `Westy Soccer Club` -- therefore never produces a pair at all, and the skill's own rebrand-bridge route past that (mining `team_merge_map` for clubs already joined by a vetted merge, rebrand bridges only, branch bridges reject at 8.5% head-to-head) is still a hand-built query. `are_same_club` is already called in this file for the competing-partner screen, where a false positive only costs a review; using it to *pair* is the opposite risk and needs its own calibration before it ships. What that calibration needs: a labelled set the way the existing table was built -- owner-made merges as positives, same-club same-cohort pairs that played each other as negatives -- scored at several similarity thresholds, and a head-to-head rate per threshold to compare against the 0.43% base rate. The two containment tiers the skill tabulates (club prefix at 4x cleaner than base, `rl` / Roman numeral / bare number / colour as rejects) are unimplemented for the same reason and belong in the same piece of work.
- **Noted**: 2026-09-22

### Two merge-resolution semantics coexist, and six scripts carry their own copy of one of them

- **ID**: IMP-260
- **Status**: open
- **Update (2026-10-09)**: `scripts/apply_vetted_team_merges.py` no longer carries its own copy;
  it imports `resolver` and the ordered `load_merge_map` from `find_cross_provider_duplicates.py`.
- **Type**: plan
- **Category**: refactor
- **Where**: chain-following copies in `scripts/apply_vetted_team_merges.py`, `decide_team_merges.py`, `enqueue_stranded_merge_fixtures.py`, `exclude_merge_duplicate_games.py`, `find_regid_duplicate_merges.py`, `find_cross_provider_duplicates.py`; single-hop in `src/utils/merge_resolver.py` (`MergeResolver.resolve`) and `scripts/enqueue_helpers.py` (`resolve_merges`)
- **Why**: Six scripts follow merge chains with `while tid in map and tid not in seen`; `MergeResolver` and `enqueue_helpers.resolve_merges` do a single `dict.get`, the latter documenting the assumption that `execute_team_merge` flattens chains so one hop suffices. Both answer identically today -- `team_merge_map` held 14,121 rows with 0 canonical ids that are themselves deprecated and 0 cycles when measured 2026-09-22 -- so this is latent, not a live defect, which is why it was left alone rather than fixed inside the Doorway C port. **Standardise on the chain-following semantics, not `MergeResolver`'s**: swapping the chain-follower for `MergeResolver` would make A->B->C read B and would break agreement with `apply_vetted_team_merges.py`, which consumes the detectors' output and follows chains itself. CLAUDE.md's "Use `MergeResolver` for any team ID lookup" points at the weaker of the two and wants updating in the same pass. `scripts/enqueue_helpers.py` is the landing pad -- it already holds `_paged`, `_chunks` and `resolve_merges` and is imported packaged by three scripts plus its own test -- and the same extraction covers the third copy of the ordered pager and the twelfth of `get_client`. Note `find_cross_provider_duplicates.page` is the strongest pager of the three (it advances by rows returned, so a server cap below the requested size cannot truncate it silently); extract that one rather than the older short-page variants. Surfaced by the consistency and peer reviews of the Doorway C port; out of scope there because it spans six unrelated scripts.
- **Noted**: 2026-09-22

### csv_safe is copy-pasted into five scripts

- **ID**: IMP-261
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `scripts/fix_band_cohorts.py:135,138`, `scripts/reconcile_teams_with_gotsport.py:116,156`, `scripts/repair_swapped_club_names.py:140,153`, `scripts/full_club_analysis.py:3030,3646`, imported from the first by `scripts/find_cross_provider_duplicates.py`
- **Why**: Four scripts declare an identical `_FORMULA_PREFIXES = frozenset({"=", "+", "-", "@", "\t", "\r", "\n"})` and a `csv_safe` beside it; three of the four share a byte-identical implementation line under differently-worded docstrings, and `full_club_analysis.py`'s body differs. This is a security control against spreadsheet formula injection in operator-facing CSVs, so the copies drifting apart is the failure that matters -- a prefix added to one set protects one export. The Doorway C detector imports from `fix_band_cohorts` rather than adding a fifth copy, which makes a 700-line data-fix script an unlikely dependency of a detector. Wants one home in `src/utils/`, with the four declaring copies switched to import it. Small and self-contained; kept out of the Doorway C port only because that change was already touching the CSV-escaping path itself.
- **Noted**: 2026-09-22

### .pytest_cache is not gitignored, so every test run leaves an untracked directory

- **ID**: IMP-262
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `.gitignore` (the `__pycache__/` entry at line 15 has no `.pytest_cache/` counterpart)
- **Why**: Verified 2026-09-22: `git check-ignore -v __pycache__` resolves to `.gitignore:15`, while `git check-ignore -v .pytest_cache` matches nothing. Any `python -m pytest` run therefore leaves `.pytest_cache/` in `git status --untracked-files=all`, in the main checkout and in every linked worktree. The cost is not the noise itself but that this checkout is shared: an untracked directory you did not create is the signal that another session is mid-work, and a per-run artifact that looks identical erodes it. Two review agents this session passed `-p no:cacheprovider` specifically to avoid creating it, which is a workaround each reader has to rediscover. One line in `.gitignore`.
- **Noted**: 2026-09-22

### pr_wait polls required checks on a conflicting PR, where none can ever start

- **ID**: IMP-264
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/pr_wait.py` (the poll loop; it reads `statusCheckRollup` but never `mergeable` / `mergeStateStatus`)
- **Why**: A PR whose branch conflicts with main gets no `ci.yml` run at all, so the seven required checks never appear. The script has no conflict check and waits out its full window reporting "waiting on Frontend Format, Frontend Lint, ..." for jobs GitHub is never going to schedule. Observed on #1208 (2026-09-23): nine minutes of polling before the Codex ceiling ended it, after which `gh pr view --json mergeable` returned `CONFLICTING` / `DIRTY` immediately. One `mergeable` read at the top of the loop turns a silent wait into a named conflict. Report the base rather than prescribing a command: `resolve_pr` already selects `baseRefName` (`:85`) and keys `required_contexts` off it (`:185`), and a stacked PR's base is another feature branch, so "merge origin/main" would be the wrong instruction and could pull in unrelated commits. Merging the base is the resolution rather than rebasing, since the guard blocks the force-push a rebase needs.
- **Noted**: 2026-09-23

### The commit guard reads the branch of the payload cwd, not the directory git will run in

- **ID**: IMP-265
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/hooks/git-guard.sh:87` (`target` is resolved at `:77-84`, then `branch=$(branch_of "$cwd")` at `:87`)
- **Why**: The hook computes `target` correctly at `:77-84`, honouring a `git -C <dir>` or an earlier `cd <dir>`, and its own comment says every check below "answers about the wrong repository otherwise". Line 87 then reads `branch_of "$cwd"` rather than `branch_of "$target"`; only the `git -C` form re-resolves, at `:88-90`. The consequence is a false rejection: `cd <feature-branch worktree> && git commit` is refused whenever the main checkout happens to sit on main, which is routine while worktrees are in use and was hit on 2026-09-23. **It is not a bypass** -- a separate check at `:103-111` resolves the `cd` target independently and denies when *that* checkout is on main, covered by `test_git_guard_blocks_commit_on_main`; an earlier draft of this entry claimed otherwise and was wrong. So the fix is narrow: read `$target` at `:87`, which also makes `:88-90` redundant. Hooks here go live for every session the moment the file is saved, so fixture-test the change before committing it.
- **Noted**: 2026-09-23

### Decide whether an older or different-gender matched team should still hold a seeding pack in draft

- **ID**: IMP-266
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: `src/tournaments/seeding_pack.py:_review_reason` (the gender-group and "older than this age group" branches)
- **Why**: Both branches return "Data review required", and any such status forces the pack into draft. The owner said on 2026-09-23 that the director's list decides a team's division whatever its own age: "It doesnt matter what age the team is. Example if they are u11 and they signed up for the u12 bracket then that is what we are using." Younger teams already pass; older and different-gender matches do not, so the two rules may disagree. Ask the owner before changing it.
- **Noted**: 2026-09-23

### Show a dash instead of "None" for unseeded rows in the Seeding tab's seed grid

- **ID**: IMP-267
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: `src/tournaments/seeding_intake_ui.py:_render_cohort_review` (the rows passed to `st.data_editor`, `"Seed": row.seed`)
- **Why**: Unseeded rows carry `seed=None`, which the grid renders as "None", while the neighbouring empty cells use "—". A 2026-09-23 smoke run also saw the "PitchRank match" column stay empty after "Load PitchRank team names" when the pasted names matched PitchRank's exactly; the cause is unverified and may be intended.
- **Noted**: 2026-09-23

### Keep a blocked walk's pages in the command-line event walk too

- **ID**: IMP-268
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/scrape_event_roster.py:main` (the `except WafChallengeError` branch)
- **Why**: A blocked walk exits with "Blocked: ..." and drops `exc.partial`, the roster it already paid for, while the Seeding and Backtest tabs now save it through `tournament_intake._keep_blocked_walk`. Saving it here means routing the partial through the CLI's own roster writes, and never replacing a saved file that already holds as many distinct provider team ids, the rule `_keep_blocked_walk` applies. The `_write_roster` docstring already describes a blocked walk writing, which becomes true only once this is done.
- **Noted**: 2026-09-23

### Keep the Backtest view's "published no teams" warning across its rerun

- **ID**: IMP-269
- **Status**: open
- **Type**: direct
- **Category**: ux
- **Where**: `tournament_intake.py` `_run_event_roster_scrape` (the `if not parked:` branch)
- **Why**: A Backtest walk that parks no teams calls `st.warning(message)` and then `st.rerun()`, so the rerun erases the warning and the operator sees an empty result with no reason given. The Seeding arm of the same `if` queues its copy through `_add_seeding_notice`, which survives the rerun. Backtest already has a carry-across-rerun pattern to reuse: `bt_history_notice_{event_key}` in `src/tournaments/backtest_intake_ui.py`, set before the rerun and popped when drawn.
- **Noted**: 2026-09-24

### The first pick in "Open a saved run" is dropped right after a save adds a run

- **ID**: IMP-270
- **Status**: open
- **Type**: investigate
- **Category**: ux
- **Where**: `tournament_intake.py` `_render_seeding_run_controls` (the `seeding_resume_choice` selectbox)
- **Why**: Streamlit 1.50's selectbox folds `options` into its element id (`key_as_main_identity={"options", ...}` in `streamlit/elements/widgets/selectbox.py`). "Save this run" writes a new run after the picker has already drawn, so the next rerun draws the picker with a longer list under a new id, and the browser's first choice, made against the old one, is discarded. A browser smoke run on 2026-09-24 reproduced it: saving "Cup B" and then choosing "Cup A" left the page on Cup B, and a second pick worked. Main draws the picker before the save controls too, so this likely predates the Seeding run-safety change; it has been reproduced only with that change applied. Candidate fixes: rerun after a save that adds a run, or draw the picker after the save controls.
- **Noted**: 2026-09-24

### Close the DNS-rebinding path into the local Streamlit apps

- **ID**: IMP-271
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `.streamlit/config.toml` `[server]`, shared by `dashboard.py` and `tournament_intake.py`
- **Why**: The loopback bind and origin check refuse a foreign page, but a page whose domain re-points to 127.0.0.1 mid-visit passes. Tornado's same-host origin check sees Origin and Host agree, and Streamlit has no Host allowlist. Against Streamlit 1.50, a request of that shape gets a 101 on the websocket (checked 2026-09-24). XSRF does not help, because the websocket checks the token only on the login-cookie path. The owner declined adding a password on 2026-09-24, which leaves a Host allowlist hooked into Tornado; that hook is fragile across Streamlit upgrades, so it would need a test against the installed version.
- **Noted**: 2026-09-24

### Decide whether the Codespaces launch should keep CORS and XSRF off

- **ID**: IMP-272
- **Status**: deferred
- **Type**: investigate
- **Category**: reliability
- **Where**: `.devcontainer/devcontainer.json` `postAttachCommand`
- **Why**: The command passes `--server.enableCORS false --server.enableXsrfProtection false`, and CLI flags beat `.streamlit/config.toml`, so inside a Codespace the dashboard runs without the origin check `.streamlit/config.toml` enables. It still binds 127.0.0.1, and Codespaces forwards ports privately by default. The flags are probably what lets the dashboard load behind the `*.app.github.dev` proxy, so removing them untested could break it. The owner does not use Codespaces (2026-09-24).
- **Noted**: 2026-09-24
- **Trigger**: Anyone opens PitchRank in a Codespace or devcontainer.

### Bundle the state-run helpers into the merging-duplicate-teams skill

- **ID**: IMP-273
- **Status**: open
- **Type**: plan
- **Category**: dx
- **Where**: `.claude/skills/merging-duplicate-teams/scripts/` (new), beside `build_review_page.py` and `collect_review_decisions.py`
- **Why**: Running Doorway D state by state on 2026-09-24 (OK, KY, NC, TX; 1,488 merges) relied on three helpers that exist only in a session scratchpad: a post-apply check over the apply logs (self-play, names stating both genders, names two or more birth years apart, same-day two-event dates), a classifier that splits those dates into already-on-one-row / recorded-twice / merge-created (on TX it cut 331 flagged dates to 3 merge-created, 1 real), and the reviewer brief with its input-to-output name check, which caught two swapped verdict lines in OK. Bundle them as skill scripts with unit tests through the Supabase double and point `references/state-runs.md` at them.
- **Noted**: 2026-09-24

### Move the GotSport scraper's division-gender reader onto the shared label reader

- **ID**: IMP-275
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/scrapers/gotsport.py` `_parse_division_gender`; `src/tournaments/cohort_labels.py` `read_label`
- **Why**: The seeding paste parser and event walker read labels through `read_label`, but the scraper feeding the scheduled imports keeps its own gender grammar, which ignores a gender letter on a birth year or band (`B2013`, `G2015/2016`). The owner kept it out of the seeding fix on 2026-09-24 because changing it moves how scraped divisions are gendered, and with that the rankings. Measure the before and after against real scraped divisions before switching.
- **Noted**: 2026-09-24

### Pin the walker's birth-year tests to a season instead of the wall clock

- **ID**: IMP-276
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `tests/unit/test_gotsport_event_roster.py` `test_completed_birth_year_uses_the_event_date_for_published_age`, `test_reads_a_birth_year_label_onto_its_board`, `test_a_boardable_birth_year_still_resolves`, `test_names_a_cohort_the_boards_exclude`
- **Why**: It asserts the current-identity cohort of a `B2014` team as `u13`, which is true only in the 2026-27 season. The age comes from `resolve_cohort`, which reads the live season, so the test goes red on 2027-08-01 with no code change. Pin the season with a `team_utils._soccer_season_year` monkeypatch, as the label tests beside it do. The same wall-clock dependence breaks `TestResolveCohort.test_reads_a_birth_year_label_onto_its_board` and `test_a_boardable_birth_year_still_resolves` (both `G2007 Gold`, which ages out of u19), and the `B2018 Silver` case in `TestNamesCohortOutside.test_names_a_cohort_the_boards_exclude` (which ages onto the u10 board).
- **Noted**: 2026-09-24

### Keep an interrupted Seeding build findable after the run is renamed mid-build

- **ID**: IMP-277
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/tournaments/seeding_run_store.py` `PackRecovery`; `tournament_intake.py` `_render_seeding_sheet`
- **Why**: The recovery file is keyed by the run name, so renaming the run while a build runs files the finished build under the old name, and the renamed page never offers it. It is not lost: a named run is autosaved when its roster is imported, so the old name appears under "Open a saved run" and reopening it offers the build. Keying the file by roster fingerprint, or listing recovery-only folders in the run picker, would close it. Raised by the Codex review on #1221; the owner chose to log it on 2026-09-24.
- **Noted**: 2026-09-24

### Stop fuzzy alias auto-links from fusing a second squad onto a team row

- **ID**: IMP-278
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/models/game_matcher.py` `GameHistoryMatcher._match_team` (writes `match_method="fuzzy_auto"` aliases)
- **Why**: The California Doorway D run on 2026-09-30 found team rows holding a second squad's provider id through a fuzzy auto-link, so one row plays different opponents on the same days (HB U13 White, alias 707685, linked 2026-09-29; Beach FC ECNL RL B2010/11 Black holding a Virginia-coded SincSports id, linked 2026-09-13). Each such row blocks merges and misattributes games, and the California fix lists were dominated by this shape. Reported by reviewers; which matcher wrote each alias is unverified.
- **Noted**: 2026-09-30
- **Update (2026-12-10)**: `scripts/audit_second_squad_links.py` counts 694 automatic second-id GotSport links since 2026-08-01. 8 carry a confidence below 1.0, which is what the importer's `_create_alias`, the event intake and the match step's own `--execute` write, and none of the 8 has the two ids on different opponents on one day. The other 686 carry 1.0, which the unknown-opponent job's write step and the dashboard's Approve & Link store. That job's match step now refuses such a link when another GotSport id on the team has a scored game this season; the replay says that would have stopped 314 of the 694 (branch `fix/unknown-opponent-second-squad-guard`). The importer's `_match_team`, this entry's Where, has no such check.

### Decide whether league-only Pre-ECNL and ECNL rows should pair in the squad-key scanner

- **ID**: IMP-279
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: `scripts/find_squad_key_duplicates.py` `pairing_key`, `COMPATIBLE_LEAGUES`
- **Why**: League-only names pair only on an identical league set, so a squad's Pre-ECNL row and its later ECNL row are never proposed on that path, although `leagues_conflict` treats Pre-ECNL moving up to ECNL as compatible when a squad word exists. Kept apart deliberately because league-only names carry the least evidence; measure a sample of such pairs before folding the two.
- **Noted**: 2026-09-30

### Compare against the detected gender in run_glicko2_cohort's cross-age mask

- **ID**: IMP-280
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `run_glicko2_cohort` (`cross_age_mask` built from `cohort_gender`)
- **Why**: Game rows carry lowercase gender, but the mask compares them with the capitalised `cohort_gender`, so every Pass-2 opponent counts as cross-age. Same-board opponents are therefore valued from the frozen Pass-1 map at RD 350; game selection and explainability compare against the lowercase value instead. This has been in place since 2026-04-02 (ad9d0e708 / fa427c43c). Fixing it on frozen Sept 30 inputs moved 26,920 of 60,831 active teams more than 100 places. In-sample agreement with results improved on U10–U12 and fell on U14–U19, so it needs an out-of-sample test and a decision on how it interacts with the post-SCF map first.
- **Noted**: 2026-10-02
- **Update (2026-10-03)**: Scored on September games after rating from an Aug 31 freeze, with the rules locked before scoring.
  - **Alone:** inconclusive at +0.02 points, with U10–U12 up and U17–U19 down.
  - **With the out-of-state dampening off:** it passed against dampening off alone, at +0.34 (95% +0.08 to +0.60).
  - That pair is the candidate locked for October confirmation (IMP-301).

### Stop a single-board calculate_rankings run from deleting every other board

- **ID**: IMP-282
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/calculate_rankings.py` `save_rankings_to_supabase` (stale-row cleanup) and the `--age-group`/`--gender` filter in `main`
- **Why**: A filtered run saves only that board's teams, and the stale-row cleanup then deletes every existing `rankings_full`/`current_rankings` row whose team is not in that set, which is every other board. The rankings-algorithm skill documents both flags as ordinary options. The existing-ids scan also pages without `.order()`, so it can skip or repeat rows.
- **Noted**: 2026-10-02

### Replace the publication-cap threshold cliffs with graded limits

- **ID**: IMP-283
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/rankings/calculator.py` `_publication_cap_rank`
- **Why**: Cap depth comes from hard cut-offs on opponent counts and average opponent strength.
  - A U10 team whose average opponent strength moved from 0.504 to 0.500 crossed the 0.50 line. Its cap went from #400 to #2,000, costing 444 places and 14 points.
  - The under-10 anchor fix alone flipped 125 teams' caps on frozen inputs.
  - Tiny upstream changes therefore produce large, arbitrary rank moves.
- **Noted**: 2026-10-02
- **Update (2026-10-02)**: The thresholds bind nearly every ranked team. Only 338 of about 60,800 Active teams have no ceiling (`publication_cap_rank` null in `rankings_full`, queried 2026-10-01).
- **Update (2026-10-04)**: With the out-of-state dampening off, the connectivity columns (`scf`, `unique_opp_states`, `bridge_games`, `is_isolated`) are not produced. The effects run both ways:
  - this function's isolation and connectivity restrictions stop applying;
  - some relief paths are lost and one becomes easier;
  - the base evidence shrink and the authority score shift too.
  - **Next:** a ceiling-only candidate that restores those values to the ceiling decisions alone was locked on 2026-10-04 (IMP-304). Percentile-based thresholds and graded limits remain separate, undesigned candidates.

### Key the rankings results cache by pass as well as games

- **ID**: IMP-284
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/rankings/calculator.py` `compute_rankings_with_ml` (results-cache `hash_input`)
- **Why**: The cache key covers game ids, lookback, provider, merge version and engine, but not the pass or the anchors. Pass 2 therefore overwrites Pass 1's entry, and a later run without `--force-rebuild` can load a previous Pass 2 result as its Pass 1. Production passes `--force-rebuild`, which is why this has not bitten yet.
- **Noted**: 2026-10-02

### Bring diagnose_ranking.py up to the Glicko engine

- **ID**: IMP-285
- **Status**: open
- **Type**: plan
- **Category**: dx
- **Where**: `scripts/diagnose_ranking.py` (formula explanation and path-to-#1 simulation)
- **Why**: `.claude/rules/ranking-changes.md` requires this tool before any ranking fix, but it is out of date.
  - It still explains the retired v53e formula (OFF/DEF/SOS 20/20/60, anchors 0.40 → 1.00).
  - It printed ranks #105/#665 for teams published at #448/#858.
  - It reads future fixtures as 0–0 draws.
- **Noted**: 2026-10-02

### Stamp last_calculated with the run's as-of date, not the wall clock

- **ID**: IMP-286
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `compute_rankings_v2` (`last_calculated = pd.Timestamp.now("UTC")`) and `src/rankings/calculator.py` days-since-last derivation
- **Why**: The evidence gates measure freshness from `last_calculated`, so two runs on identical frozen inputs on different UTC days produce different gate and cap outputs. Across one midnight, 47,187 teams' `power_score_true` differed while every engine and ML column was bit-identical. The run already carries an as-of `today`, but this path ignores it.
- **Noted**: 2026-10-02

### Page the ranking games fetch by keyset instead of OFFSET

- **ID**: IMP-287
- **Status**: open
- **Type**: plan
- **Category**: performance
- **Where**: `src/rankings/data_adapter.py` `fetch_games_for_rankings` (`games_page_query`)
- **Why**: Each OFFSET page makes Postgres walk every row before it, under an 8-second statement timeout, and the 393-day window is now about 1M games. A read-only live check on 2026-10-02 hit a `57014` statement timeout at offset 750,000; the existing retry absorbed it. Keyset paging on `(game_date, id)` keeps every page equally cheap as the window grows.
- **Noted**: 2026-10-02

### Stop Layer13Config.__post_init__ from overriding constructor arguments

- **ID**: IMP-288
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/rankings/layer13_predictive_adjustment.py` `Layer13Config.__post_init__`
- **Why**: When `ML_CONFIG` loads, it overwrites `enabled`, `alpha`, `recency_decay_lambda`, `min_team_games_for_residual`, `residual_clip_goals` and `norm_mode` passed to the constructor.
  - Whether it loads depends on import order: `config/settings` imports `src.rankings` while half-loaded.
  - The calculator's `Layer13Config(norm_mode="zscore")` is silently percentile in production.
  - So is `test_low_sample_ml_rows_stay_neutral_after_normalization`'s config.
  - A related archived note covered only `enabled` (#1034–#1040).
- **Noted**: 2026-10-02

### Value opponents with unreadable ages neutrally, and align v53e's fallback

- **ID**: IMP-289
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `get_anchor` (unparseable-string branch); `src/etl/v53e.py` `age_anchor_map` lookups
- **Why**: Both engines still overvalue some opponents as U19.
  - `get_anchor` returns 1.0, the U19 anchor, for an unparseable age string. The post-merge remap in `fetch_games_for_rankings` can produce `opp_age ""`, though the frozen Sept 30 data had none.
  - v53e's `.get(…, 1.0)` / `.fillna(1.0)` lookups still treat U9 opponents as U19, unlike Glicko since the under-10 fix.
  - Low priority: zero current rows, and v53e is off by default.
- **Noted**: 2026-10-02

### Make the fetch tests' _FakeQuery.range accumulate like postgrest

- **ID**: IMP-290
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `tests/unit/test_rankings_data_adapter_fetch.py` `_FakeQuery.range`
- **Why**: postgrest's `range()` appends offset/limit to the builder it is called on, but this double returns a fresh clone. That is more permissive than production, and it hid the reused-builder bug fixed in #1243. The new pagination tests use the real client over `httpx.MockTransport`; the older tests still go through the permissive double.
- **Noted**: 2026-10-02

### Show branch or task names for dirty worktrees in the session-start line

- **ID**: IMP-291
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `.claude/hooks/session-start.sh` (the `unclean` list built from `${wt##*/}`)
- **Why**: Codex worktrees live at `…/worktrees/<task>/PitchRank`, so every one prints as "PitchRank" in the ATTENTION line. On 2026-10-01 that hid which worktrees held the Sept 30 offline ranking run until the user pointed to it.
- **Noted**: 2026-10-02

### Check the rankings-algorithm skill's claim that SOS uses anchors

- **ID**: IMP-292
- **Status**: open
- **Type**: investigate
- **Category**: docs
- **Where**: `.claude/skills/rankings-algorithm/SKILL.md` (Derived Components → SOS, "Cross-age scaling via anchors (Pass 2 only)") against `src/etl/glicko_engine.py` `compute_sos`
- **Why**: A 2026-10-01 read of the engine suggested SOS averages opponent mu without applying anchors, but this was not settled in that session. Verify before editing.
- **Noted**: 2026-10-02

### Check possible age mislabels on the U10 boards

- **ID**: IMP-293
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `teams.age_group` for "KHA Swan City U9 White" (on the U10 boys board) and the "2019B …" / "2018B …" teams (on the U10 girls board)
- **Why**: These names imply a younger cohort, or the other gender, than the board they rank on. The names were seen in 2026-10-01 game breakdowns and have not been checked against fixtures.
- **Noted**: 2026-10-02

### Check the state-rank fields the site reads

- **ID**: IMP-294
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `get_state_rankings` RPC (`rank_in_cohort_final` column), report-card state rank, PowerScore display scale
- **Why**: These were reported by a review sweep on 2026-10-01 and are only partly verified.
  - **Verified:** `get_state_rankings` returns a pre-adjustment national rank as `rank_in_cohort_final`. The main state tables read `rank_in_state_final` and show the correct state rank, so the mismatched field mostly feeds analytics.
  - **Unverified:** the report card's state rank being always blank, and some pages showing scores on 0–1 instead of 0–100.
- **Noted**: 2026-10-02
- **Update (2026-10-14)**: The 0–1 half is verified. Rankings boards and team pages show `formatPowerScore` (×100) and now describe the scale as 0–100, but six display spots print the raw value: `app/rankings/age/[ageGroup]/page.tsx` (`toFixed(1)`, live `/rankings/age/u17` shows 0.7), `app/embed/club/[clubId]/page.tsx`, `components/ReportCardPreview.tsx` (a hardcoded 0.847 sample), `lib/pdf/TeamReportCard.tsx`, `lib/email/report-card.ts` and `components/TeamSchema.tsx` (`ratingValue` 0–1 beside `bestRating` 100). About 63 customer-facing blog statements still say 0–1 with 0.95/0.80 bands: `content/blog-posts.tsx` (the PowerScore guide, the CA/TX "PowerScore Scale (0.0 to 1.0)" boxes, `youth-soccer-rankings-by-state`), six `lib/blog-faqs.ts` state answers (each repeats a sentence from its state's MDX guide word for word, so change both), the two `what-is-powerscore-youth-soccer` answers and the `how-pitchrank-rankings-work` "What is PowerScore?" answer, and 28 of 37 `content/blog/*.mdx` guides. The owner chose a separate PR for the sweep; convert the bands ×100 and regenerate llms.txt.
- **Update (2026-11-11)**: The state-rank half is verified and fixed: the report card's state rank was always blank because the route read `rank_in_state_final` from `rankings_view`, which has no such column (columns read 2026-11-11). The PDF and its delivery email now show PowerScore through `formatPowerScore`, and `components/ReportCardPreview.tsx` shows a fixed 0–100 sample (50.12), so three of the six raw-value spots are fixed (branch `feat/report-card-redesign`). The age-group board, club embed and `TeamSchema` still print 0–1, and the blog sweep is unchanged.
- **Update (2026-11-16)**: All six raw-value spots now call `formatPowerScore` (branch `fix/site-quick-wins-1116`); the club embed's cell never renders while its query is broken (IMP-401). Only the blog sweep remains.

### Point TestLayer13BlendFormula at the production blend

- **ID**: IMP-295
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `tests/unit/test_ml_layer13_sos_scaling.py` `TestLayer13BlendFormula`
- **Why**: The class tests its own local copy of the formula, which still divides by `MAX_ML = 1 + 0.5·alpha`. Production computes `powerscore_ml = powerscore_adj + alpha·ml_norm` with no division, so these tests pass whatever production does. The ML eligible-only fix (branch `fix/ml-norm-eligible-teams`) adds an end-to-end assertion on `powerscore_ml`, but this class still documents a formula the code no longer uses.
- **Noted**: 2026-10-02

### Correct the column list in apply_predictive_adjustment's return docstring

- **ID**: IMP-296
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `src/rankings/layer13_predictive_adjustment.py` `apply_predictive_adjustment`
- **Why**: The docstring says `game_residuals_df` has the columns `game_id, residual`, but both producers return `game_id, ml_overperformance`. `_extract_game_residuals` renames `residual`, and `_passthrough_ml` builds an empty frame with the same two columns. A caller following the docstring looks for a column that is never there.
- **Noted**: 2026-10-02

### Decide whether a one-sided DPLO tag marks a different squad in the Utah matcher

- **ID**: IMP-299
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/affinity_ut_matcher.py` `AffinityUTGameMatcher._squad_key_match`, `_NOT_INITIALS`; `src/models/squad_name_gates.py` `TIER_TOKENS`
- **Why**: `dplo` is in `find_squad_key_duplicates.LEAGUE_WORDS` (so the squad key drops it) but not in `TIER_TOKENS` (which holds `dpl`), and `leagues_conflict` needs both names to state a league, so a DPLO tag on one side only is invisible to every screen: `Avalanche U13B Black DW DPLO` links to a stored `Avalanche 14B Black DW`. If a club's DPLO squad is a separate team, add `dplo` to the tier set those gates read.
- **Noted**: 2026-10-02

### Check each team's published record against the real results in the run comparer

- **ID**: IMP-300
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `.claude/skills/measuring-ranking-changes/scripts/compare_runs.py` `run_checks`
- **Why**: The comparer never checks a team's published win-draw-loss against the real results of the games it was rated on.
  - It compares scores, ranks, status, `MIN_GAMES_PROVISIONAL` crossings and games played, and has no handling of wins, draws, losses or the run's games-used file.
  - A scratch check on 2026-10-02 recounted each team's record from the freeze's raw scores of the games the run used, joined on game id and team id, and compared it with the run's teams file. On the Oct 1 freeze it found 210 mismatched teams on main's board and 0 on the goal-clipping fix's, with no used row unmatched. The skill's own report showed neither.
- **Noted**: 2026-10-02

### Test the cross-state uniqueness gate of the club standardizer's no-state pass

- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `scripts/full_club_analysis.py` (`analyze_no_state_teams`, the `len(canonicals) == 1` check that builds `safe_overrides`)
- **Why**: The pass promotes a state-scoped override to a national rewrite for every team whose `state_code` is NULL or empty, and `execute_fixes` then issues `UPDATE teams SET club_name` filtered only on the old club plus `state_code.is.null,state_code.eq.` -- no state predicate. Two things hold it back, and only one is now tested. The `STATE_ONLY_PATTERNS` exclusion is covered by `test_every_uysa_override_is_kept_out_of_the_no_state_pass` and `test_the_no_state_pass_leaves_a_generic_utah_name_alone`. The cross-state uniqueness check -- which skips a pattern resolving to different canonicals in different states, as `peak fc` does (Peak SC in UT, Pikes Peak FC in CO) -- is covered by nothing: measured 2026-10-02 by widening it to `len(canonicals) >= 1`, which left the whole suite green apart from two failures that predate the change. So that gate can be loosened or reordered and teams are renamed into another state's clubs with nothing red.
- **Update (2026-10-02)**: narrowed from "neither gate is exercised" after the Utah PR added the two tests above. Raised as a P2 on #1250 as completed work; it is half done, and closing it would leave the uniqueness gate uncovered.
- **Noted**: 2026-09-30

### Reconcile the branch guard's "Five branches" with the four rows it holds

- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `tests/unit/test_club_overrides_keep_provider_branches.py` (module docstring, `COLLAPSED_BRANCHES`)
- **Why**: The docstring opens "Five branches were folded into their parents on 2026-09-22. None may come back," while importing the module and counting `COLLAPSED_BRANCHES` gives four rows (measured 2026-09-30). Pre-existing since the file was added in `2ac13b803` (#1204). A reader either hunts for an unguarded fifth branch or adds a fifth row that was never decided -- and this file is the canonical home of the branch-versus-parent policy, so it is read whenever a new case arrives. Either correct the count to four or restore the row that went missing; deciding which needs the #1204 working notes.
- **Noted**: 2026-09-30

### Record the division a league import derived an age group from

- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/affinity_or_matcher.py` (`_create_new_affinity_or_team`, the `team_data` insert), `scripts/import_games_enhanced.py` (`stream_games_csv` / `load_games_csv` column whitelists)
- **Why**: A league import takes a team's age group from the division it scraped, then writes the team with `league` NULL -- measured 2026-10-02, all 675 teams of the first `affinity_ut` run. The division is the one signal the age-group audit rates as deciding for a league import, so once it is discarded those teams can never be checked against it; the audit falls back to the team's own name, and 90 of those 675 names state no cohort at all. Carrying it through needs three layers, which is why this is a plan and not a direct fix: the scraper has to emit the division, both loader whitelists have to admit the column (anything they do not name is dropped silently and a dry run still reports success), and the shared Affinity creation path has to write it without changing what Affinity OR records. Affects the OR and WA imports equally.
- **Noted**: 2026-10-02

### Give a provider-stamped state_code its own provenance value

- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/affinity_ut_matcher.py`, `src/models/affinity_or_matcher.py`, `src/models/affinity_wa_matcher.py`, `src/models/playmetrics_matcher.py` (each one's new-team write), against the values `scripts/assign_team_states.py` writes
- **Why**: Four provider imports stamp a `state_code` on team creation and all leave `state_source` NULL -- confirmed 2026-10-02 against the 675 teams of the first `affinity_ut` run. CLAUDE.md already warns that an audit of "what writes state" has to count these, and a NULL source makes a provider-stamped guess indistinguishable from a value no tool chose. The blocker is vocabulary rather than plumbing: the only values in use are `tier_a`, `tier_b` and `tier_e`, which belong to the ranked-evidence tiers in `assign_team_states.py`, so a provider constant needs a new value agreed across all four writers and across whatever reads the column -- not one invented per matcher. Related to the existing constant-state-provenance entry.
- **Noted**: 2026-10-02
- **Update (2026-11-05)**: The writers are now six, not four: CLAUDE.md's list adds `yssl-scraper.yml` and `hi-scraper.yml`. Hawaii creates teams through the OR create helper and Utah's `_state_for_new_team`, so a fix in those two files covers it without a change to `src/models/affinity_hi_matcher.py`.
- **Update (2026-11-06)**: `ga-scraper.yml` is another. Georgia creates teams through the same OR create helper and Utah's `_state_for_new_team`.

### Run the locked October confirmation of dampening off plus the gender-mask fix

- **ID**: IMP-301
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/etl/glicko_config.py` `GlickoConfig.SCF_ENABLED`; `src/etl/glicko_engine.py` `run_glicko2_cohort` (`cross_age_mask`); `.claude/skills/measuring-ranking-changes/scripts/score_later_games.py`
- **Why**: The candidate is two changes: dampening off by default, and `cross_age_mask` comparing against `_cohort_gender_detected`.
  - On September games it ordered games better than today's engine by +2.47 percentage points of agreement. Dampening off alone gained +2.13, and the mask fix on top of it +0.34 (IMP-280), all on the same 21,009 games.
  - It moves about 34,500 of 60,600 Active teams more than 300 places, so the owner requires confirmation on an untouched period first.
  - **When October's results are in:** finish IMP-303 first. Then freeze as of 2026-09-30, freeze again later for the October games, run today's engine and the candidate, and score October with the rules locked on 2026-10-02 (the owner's "Later-games test plan" doc).
  - **Apply the dampened-team cut:** pass `--scf-cand` with the candidate's name, since it runs with dampening off. September's combined runs skipped the cut; computed afterwards, it was +2.00 on 2,024 games (95% +0.26 to +3.74), within the rule.
  - **Only if it passes:** go on to IMP-304.
  - Nobody examines October outcomes for design work before then.
- **Noted**: 2026-10-04

### Research alternatives to the result-first game selection

- **ID**: IMP-302
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `select_games_balanced`
- **Why**: The 10 non-recent picks favour wins and draws over losses (IMP-298), but dropping the result key made September ordering worse.
  - **Untested:** taking the newest games for those slots.
  - **No presumption:** selecting to match each team's record would select by results again, toward a different target, so there is no reason to expect it helps.
  - **Optional research:** judge any candidate on a period nobody has examined.
- **Noted**: 2026-10-04

### Harden the later-games scorer before the October confirmation

- **ID**: IMP-303
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/skills/measuring-ranking-changes/scripts/score_later_games.py` (`isolation_checks`, `heldout_games`, `dyadic`, `main`)
- **Why**: The scorer was committed with the logic that ran the September screen, and it reproduces that report exactly. Its review on 2026-10-04 found checks that record a problem without stopping a verdict. None changed a September result: every saved run matches all four freeze-manifest hashes (games, team metadata, merge map and fetch code) and records only the three allowed reads, every window started the day after the split, and every board with a zero standard error has a difference of exactly 0. The October run (IMP-301) should not depend on that.
  - **Refuse to score:** a `--start` on or before the split freeze's `today`; a candidate named `base`, a repeated name, or a `--cand` with no `=`; a run missing any column but `scf`; an `--scf-cand` that names no candidate or whose baseline has no `scf` (make it repeatable, defaulting to none); a window with no primary games.
  - **Withhold the verdicts** when the split check fails: write the report, set every screen to `void` and exit non-zero.
  - **Inputs and record:** compare the three input hashes `compare_runs.py` compares (games, team metadata, merge map); re-hash the games and merge-map files the scorer reads, as `compare_runs.py` does for the games file; treat a missing `frozen_client_calls` as a failure; record the dates, both freezes, `--scf-cand` and each run's provenance in the report.
  - **Statistics:** count an `UNKNOWN` state as unknown in the cut, and report a negative variance estimate as no inference rather than a zero standard error.
  - **Tests**, loading the script as `tests/unit/test_build_review_page.py` loads its modules. `dyadic` on a=[A,A,A,D,B], b=[B,B,C,E,C], d=[1,0,1,0,0] gives a difference of 40.0, SE 11.313708 and p 0.000407; `holm` on {0.03, 0.04} gives {0.06, 0.06}; `heldout_games` on literal rows with a tie and a merged id. Pull the verdict rules out of `main` so each veto (a credibly harmed board, a significant loss, the cut, a failed split check) gets its own test.
  - **Also:** argparse `description=__doc__` with per-flag help, and `allow_nan=False`, as `compare_runs.py` has; rename the `isolation` key to a split check and count games rather than rows in it; record the rule's three bounds with one sign (the report stores `cut_lower_bound` negative and the other two positive); note beside the credit and orientation code that it copies `compare_runs.py` on purpose, so a change there cannot move a locked measure.
  - Update the skill's "Score on later games" section in the same change: remove the warning, rename `isolation.passed` in the split-check bullet, and drop the `--scf-cand` default and the crash from the dampening-off bullet.
- **Noted**: 2026-10-04

### Give the publication ceilings their connectivity values when dampening is off

- **ID**: IMP-304
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `apply_scf_dampening` (produces the values, only when `SCF_ENABLED`); `src/rankings/calculator.py` `_publication_cap_rank`; `.claude/skills/measuring-ranking-changes/scripts/score_later_games.py` `main`
- **Why**: With dampening off, the connectivity values the ceilings read are not produced (IMP-283). The candidate locked on 2026-10-04 in the owner's "Later-games test plan" doc computes them on the run and passes them to the ceiling decisions only. Ratings, ML and every score before the ceilings stay as the October candidate's.
  - **Only if the October candidate passes (IMP-301):** score this against that candidate alone, on October games, under its own locked rule.
  - **The scorer cannot apply that rule yet.** Its cut takes the low-connectivity teams from today's engine's run on the same snapshot, but the script reads the baseline's `scf`, and this baseline has none, so the cut cannot run. Harm needs the cut to lose more than 1.0 point credibly, the rule's word for a 95% upper bound below −1.0, where the script tests the estimate. And a run is void unless every team's pre-ceiling score equals the October candidate's.
  - Reported without deciding anything: U10 boys and girls separately and combined, ceiling depths per board before and after, and the blast radius.
- **Noted**: 2026-10-04

### Share one opponent-name gender vote between the two gender tools

- **ID**: IMP-305
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` `majority_gender`; `scripts/fix_gender_from_registered_name.py` `main` (the per-opponent `Counter` and `n * 2 <= total` block)
- **Why**: Both read one vote per distinct opponent from its name and require a strict majority, written out twice. A change to the tie or majority rule in one leaves the two tools judging the same team differently. Skipped in the 2026-10-09 review to keep the skill PR off the tracked script.
- **Noted**: 2026-10-09

### Stop opponent discovery creating thousands of teams with no identity

- **ID**: IMP-307
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/discover_teams_from_opponents.py` `_build_team_metadata` (state defaults to `""`, age from `unknown_age_group_used`) and `create_team_and_alias`; `scripts/auto_match_unknown_opponents.py` `UnknownProfile` / `build_unknown_profile`
- **Why**: Verified by SQL 2026-10-09: on 2026-10-06 discovery created 2,507 GotSport teams — 1,375 `unknown_<id>` placeholders, 2,143 with no `state_code`, 1,507 with no `club_name` (675 teams on 2026-09-29). That is the largest weekly inflow of work for the club, state and age cleanups at once (source fix #1 in the cleanup orchestrator plan). When the GotSport lookup returns nothing, don't create the team, or create it without an inherited cohort or state, and count lookup failures so a run that resolves nothing is not green. Fold in IMP-148 (provenance on a derived cohort) and IMP-149 (aged-out U21 teams). Cause unverified: the volume fits GotSport refusing bare requests since 2026-10-01, but a review reported the run log showing 0 errors and 0 skips — confirm from the run before building.
- **Noted**: 2026-10-09

### Print the undo command after a run that wrote, naming its own log

- **ID**: IMP-310
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/reconcile_teams_with_gotsport.py` `main` (the `Undo with --revert` print) and `scripts/reassign_games_between_teams.py` `main`
- **Why**: Both print `Undo with --revert "<log>" --execute` only on a dry run, naming the dry-run log. Reconcile's `revert` raises on a dry-run log, so the printed command always fails; reassign's `revert` does not check and would replay rows that were never written. After an execute run, which is when an undo is needed, neither prints the command. Predates the exports-dir change.
- **Noted**: 2026-10-10

### One reader of the latest reconcile row per team, and one default log folder

- **ID**: IMP-311
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/fix_band_cohorts.py` `derive_candidates` and `latest_rows` (the triage and `scripts/audit_reused_provider_ids.py` import the latter), `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` (its reconcile-log glob), `scripts/weekly_age_recheck.py`; `EXPORTS_DIR` in `reassign_games_between_teams.py`, `reconcile_teams_with_gotsport.py`, `repair_swapped_club_names.py`
- **Why**: Four functions each re-implement "latest execute-mode reconcile row per team" (two now side by side in `fix_band_cohorts.py`), so a change to the log format has four places to land. The default folder also resolves two ways: three scripts use `Path("data/exports")` relative to the current directory, while `fix_band_cohorts.py`, `apply_team_fields.py` and `triage_reconcile.py` use the repo root, so a run started outside the repo root writes its log somewhere the next step does not look.
- **Noted**: 2026-10-10

### Derive the documented CI commands from ci.yml instead of a hand-written list

- **ID**: IMP-312
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `tests/unit/test_agent_doc_references.py` `test_documented_ci_commands_match_the_workflow`
- **Why**: It checks three hand-picked command fragments, so a pytest line added to CLAUDE.md's gate block or to `.github/workflows/ci.yml` (the team-cleanup run-store line in the Windows job, say) can drift from the other with no test failing. Derive the commands from ci.yml's `run:` steps, as CLAUDE.md's "derive the guarded list" rule asks.
- **Noted**: 2026-10-10

### Rename the association-code CANADIAN_PROVINCES so it is not mistaken for the state-code set

- **ID**: IMP-313
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: `src/utils/team_association_map.py` `CANADIAN_PROVINCES`; `src/utils/canadian_provinces.py` `CANADIAN_PROVINCES`
- **Why**: Two constants share one name but describe different fields. The `team_association_map` set holds GotSport association codes: it includes `CND`, has no NT, NU or YT, and its own comment says nothing consults it. The `canadian_provinces` set holds `teams.state_code` values (13 provinces and territories) and is what `assign_team_states.py` and the team-cleanup health report read. Renaming the first (say, `CANADIAN_ASSOCIATION_CODES`) stops anyone merging the two by name, or importing the wrong one and filing a territory as malformed.
- **Noted**: 2026-10-10

### Remove the unused @tanstack/react-virtual dependency

- **ID**: IMP-314
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/package.json` (`dependencies["@tanstack/react-virtual"]`), `frontend/package-lock.json`
- **Why**: `RankingsTable` stopped using `useVirtualizer` on `fix/mobile-rankings-ux` (rows now render as page content, top 100 plus "Show more"), and a grep of `frontend/` finds no other importer; only `package.json` and the lockfile still name it. It was left in place so that change carried no lockfile churn. Removing it drops a dead install and stops `package.json` implying the table still virtualizes.
- **Noted**: 2026-10-11

### Record the signed-in admin as the merger instead of a request field

- **ID**: IMP-318
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `frontend/app/api/team-merge/route.ts` (`POST`, `mergedBy` passed as `p_merged_by`), `frontend/components/MergeTeamsDialog.tsx` (request body)
- **Why**: Verified 2026-10-12: the POST reads `mergedBy` from the JSON body and writes it to the merge record, and the dialog fills it with `user.email`. `requireAdmin` runs first, so only an admin gets that far, but any admin can put any name on the audit trail. Take the email from the `requireAdmin` result and drop the body field.
- **Noted**: 2026-10-12

### Share one header across GameHistoryTable's loading, error and empty states

- **ID**: IMP-319
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/components/GameHistoryTable.tsx` (`GameHistoryTable`, the `isLoading`, `isError` and empty-games early returns)
- **Why**: Verified 2026-10-12: the three early returns each carry the same ~20-line `CardHeader` (title, description, `MissingGamesForm`, admin-gated `MergeTeamsDialogWrapper`), so the admin gate had to be added three times. The loaded-games header differs (display-font title, `LastUpdated`, no merge button), so decide whether it shares the component or stays separate.
- **Noted**: 2026-10-12

### Escape the age plan's provider text the way its reader expects

- **ID**: IMP-324
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` `write_plan`; `scripts/fix_band_cohorts.py` `read_our_csv`; `scripts/team_cleanup/propose_week.py` `age_proposals`
- **Why**: `write_plan` writes the plan with a plain `csv.DictWriter` and never applies `csv_safe` to `team_name`, `club_name` or `gotsport_team_name`, so a provider name starting with a formula character (=, +, -, @, or a tab or line break) is a live formula when the plan, or the weekly loop's ages `vetted.csv` (a verbatim copy), is opened in a spreadsheet. `read_our_csv` meanwhile runs `csv_unsafe` on those same fields, so a real name that opens with a quote followed by such a character or another quote loses the quote on read. No database write is affected: apply and revert set only `age_group`. Escape the three fields in `write_plan` with `fix_band_cohorts.csv_safe`, and unescape `team_name` in `propose_week.age_proposals` with `csv_unsafe` as `club_proposals` does, or the weekly age page shows the escaped name. Owner, 2026-10-11: handle it with the age-skill PRs (team-cleanup plan step 8a). Found by the security review of the cleanup loop's review pages.
- **Noted**: 2026-10-11

### Read the reconcile logs once for the age planner and the weekly re-check

- **ID**: IMP-325
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `scripts/weekly_age_recheck.py` `pending_population`; `scripts/fix_band_cohorts.py` `derive_candidates`; `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` `review` (the `gotsport` loop)
- **Why**: All three glob `reconcile_teams_with_gotsport_*.csv`, keep `run_mode == execute` rows and let the last row per team win; the first two print the same message for an unreadable log, the review skips it silently. A change to how the logs are read (a new run mode, a different policy for a half-written log) has to land three times, and the copies can then disagree on which teams are pending, candidates or reviewed. One helper in `fix_band_cohorts.py` (say `latest_execute_rows(exports_dir)`) would serve all three.
- **Noted**: 2026-10-11

### Let the name normalizer accept a birth year in either of its two age groups

- **ID**: IMP-328
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/normalize_team_names.py` `_column_contradicted`; `scripts/audit_name_age_disagreements.py` (the same `calculate_age_group_from_birth_year` reading)
- **Why**: Each name year becomes one group through `calculate_age_group_from_birth_year`, the older of the two it sits in, while `fix_band_cohorts.cohort_years` and `YEAR_FITS` in `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` accept both (2026-27: 2009 fits u17 and u19; 2014 fits u12 and u13). So for a team stored u17, "Club 2009 U16 Boys" reads as contradicted and keeps its stale U16, while "Club 2010 U16 Boys" is re-rendered as U17. The audit's `_token_cohort` reads a name year the same way, so its verdicts and opponent witnesses carry the same one-group error. Fix both together by testing the year against both groups.
- **Noted**: 2026-10-11

### Read a band that an apostrophe follows ("11/12'", "2014/15's")

- **ID**: IMP-320
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/utils/team_utils.py` `_BAND_RUN_RE`; `scripts/normalize_team_names.py` `_BAND_RE`
- **Why**: Both band readers refuse a band followed by an apostrophe, straight or curly. Over the saved exports (2026-10-11), 23 real bands end in a bare apostrophe ("Boys 11/12'") and 8 carry a possessive ("2014/15's", "G2009/10’s"), and all stay unread: the queue matcher falls through to a single year (`find_queue_matches` reads "G2009/10's" as G2009, u19, not the band's U17) and the name tidy-up leaves them as written. Reading curly quotes (IMP-240) moved "G2009/10’s" from read to unread, matching its straight-apostrophe twins. Wanted: pass an apostrophe that ends the name or precedes "s" and a word boundary, still refusing a following year ("'13"); measure the live renames first.
- **Noted**: 2026-10-11

### Stop the queue matcher's dry run stamping last_analyzed_at

- **ID**: IMP-321
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py` `analyze_queue` (the `last_analyzed_at` update loop) and `main`
- **Why**: `analyze_queue` stamps `last_analyzed_at` on every pending row it scored, and `main` calls it before choosing between `--execute` and the default dry run (`--dry-run` is never read). So a dry run writes, and since the default query skips rows stamped in the last 7 days, the rows it touched drop out of the next week of runs unless `--force`. `auto-merge-queue.yml` calls it without `--force`, so a dry dispatch hides those rows from its next execute run for 7 days. Confirmed 2026-10-11. Wanted: pass `dry_run` into `analyze_queue` and skip the stamp when dry.
- **Noted**: 2026-10-11

### Refuse a U-age range whose U prefix is separated from the years by a space

- **ID**: IMP-322
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/utils/team_utils.py` `_BAND_RUN_RE`; `scripts/normalize_team_names.py` `_BAND_RE`
- **Why**: Both band readers check only the character right before a run, so a space defeats the U-age guard: on main "Club GU 18/19 Red" reads as a 2018/19 band (U8) and "Club U 13/14" as U13. The apostrophe forms ("Club GU '18/'19 Red") read the same way as their bare twins (raised in review, 2026-10-12). Two saved names have a spaced U before a band ("BU 16/15", read U11). Wanted: refuse a run after a U prefix plus optional spaces or a hyphen, in both readers; measure the live renames and band changes first.
- **Noted**: 2026-10-12
- **Update (2026-12-11)**: `normalize_team_names._resolve_band_with_placeholders` now joins a spaced U-age (B or G prefix, U6-U19) before reading bands (branch `fix/gendered-spaced-u-age`). The rewrite, its `original_name` veto, `fix_band_cohorts.band_of`/`single_band` and the audit's `_has_band` therefore no longer read "Club GU 18/19 Red" or "Fairhope Select U 14/15 Boys White" as birth-year bands. Still open: `team_utils._BAND_RUN_RE` (`extract_band_birth_year("Club GU 18/19 Red")` is 2019); a range with a spaced separator, which the rewrite reads as one U-age plus a stray number ("U 13 - 14" on a u14 row becomes "U14 - 14", as "U13 - 14" does); the apostrophe forms ("Club GU '18/'19 Red"); and 18 live rows the old normalizer already rewrote from a spaced U-age to a birth year ("BU 12 Green" to "BU 2012 Green", visible in `team_name_original`). A rerun leaves those 18 as they are, and 16 of them are filed in their false year's age group (a "U 14" name filed u13), so check their age groups before any rename.
- **Update (2026-12-12)**: `src/utils/reused_provider_ids.py` works around `_BAND_RUN_RE` for its own reads by joining a spaced U-age to its number before reading a band (`_SPACED_U_AGE`); fixing `_BAND_RUN_RE` makes that workaround removable.

### Remove fuse.js with the next MatchBalance sample refresh

- **ID**: IMP-329
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `frontend/package.json` (`fuse.js`), `frontend/package-lock.json`, `scripts/matchbalance_sample_manifest.json`
- **Why**: Nothing under `frontend/` imports `fuse.js` (verified 2026-10-12). It stays listed only because `frontend/package-lock.json` is a fingerprinted MatchBalance renderer input, so changing it fails `test_matchbalance_sample_artifacts` until `python scripts/regenerate_matchbalance_samples.py` re-renders the samples. Drop the dependency in the same PR as the next refresh rather than paying for a refresh on its own.
- **Noted**: 2026-10-12

### Correct three team-search comments that contradict the code

- **ID**: IMP-331
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `supabase/migrations/20261012120000_server_side_team_search.sql` (`COMMENT ON FUNCTION search_teams`), `frontend/components/GlobalSearch.tsx` (`GlobalSearch`, the `selectedIndex` reset comment), `frontend/components/ScopedTeamSelector.tsx` (the U19 cohort-merge comment in the fetch effect)
- **Why**: The function comment says "ranked teams first", but the order is earliest match (exact) or most similar (similar, relaxed), with ranked teams only breaking ties; fix it with a new `COMMENT ON FUNCTION` in the next migration that touches `search_teams`, since the applied file must keep matching what ran. GlobalSearch's comment points at a `handleSearchChange` that does not exist, and ScopedTeamSelector's says u18 teams keep `age_group='u18'`, while CLAUDE.md records that no u18 teams exist.
- **Noted**: 2026-10-12

### Read the workflow flags in the merge check the way the age check reads them

- **ID**: IMP-332
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/check_merge_skill_assumptions.py` `check_workflow_flags`
- **Why**: For each of `FUZZY_AUTO_MERGE_ENABLED`, `AGE_DERIVATION_ENABLED` and `AGE_ROLLOVER_FREEZE`, it takes the first single-quoted `FLAG: '...'` line in `data-hygiene-weekly.yml`, so a job- or step-level `'true'` below the top-level `'false'` still reads as off. `scripts/check_age_skill_assumptions.py` `check_derivation_off` reads workflow, job and step env and fails on the same file, so the two skill checks disagree about `AGE_DERIVATION_ENABLED`. Nothing else checks `FUZZY_AUTO_MERGE_ENABLED`, where that gap would let Step 3 auto-merge while this check reports it off. Wanted: resolve each flag per step across workflow, job and step env by parsing the YAML, which also stops an unquoted `false` reading as missing. Dropping the derivation row instead settles the disagreement but leaves the other two flags read first-match.
- **Noted**: 2026-10-12

### Refuse a freeze gate whose comparison sits inside a bracketed `||`

- **ID**: IMP-333
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `tests/unit/test_age_rollover_freeze_coverage.py` `_has_top_level_or`, `test_gate_is_not_bypassable_by_an_or`
- **Why**: `_has_top_level_or` refuses only a `||` outside every bracket, so `(env.AGE_ROLLOVER_FREEZE == 'false' || github.event_name == 'workflow_dispatch') && ...` passes while a manual dispatch runs the writing step during a freeze (checked 2026-10-12: not refused, gate text present). `scripts/check_age_skill_assumptions.py` `_gated_on_the_flag` already requires the comparison to be one of the top-level `&&` terms with no top-level `||`. Wanted: the same rule for the freeze gate, ideally one shared parser.
- **Noted**: 2026-10-12
- **Update (2026-10-14)**: `scripts/skill_check_offline.py` now carries `_top_level` and `_unwrap`, verbatim twins of the age check's in `scripts/check_age_skill_assumptions.py`. Rewriting `_has_top_level_or` as `len(_top_level(expr, "||")) > 1` changes nothing and still passes the bracketed case; the fix is `_gated_on_the_flag`'s rule (the freeze comparison as a top-level `&&` term, no top-level `||`) over the imported helpers, with the age check importing them too.

### Share one paywall Upgrade block between the team-page insight cards

- **ID**: IMP-340
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `frontend/components/ClutchFactorCard.tsx` (`ClutchFactorCard`) and `frontend/components/TeamInsightsCard.tsx` (`TeamInsightsCard`): the locked-state overlay (lock icon, message, `Button asChild` around the `/upgrade?source=…&team=` Link that calls `trackPaywallUpgradeClicked`)
- **Why**: The two overlays are the same block, differing only in the message and the source key, so any change to the paywall button (markup, styling, tracking payload) has to be made twice; the 2026-10-12 `Button asChild` conversion had to edit both by hand. A component taking `feature`, `message` and `teamId` would hold one copy, and `frontend/components/paywall-upgrade-link.test.tsx` already covers both cards.
- **Noted**: 2026-10-12

### Match retired-name markers as words, not substrings ("zz" hits "Azzurri")

- **ID**: IMP-341
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/reconcile_teams_with_gotsport.py` (`RETIRED_NAME_MARKERS`, `is_retired_registration`)
- **Why**: The markers match as substrings, so "zz" also hits ordinary words. Over the 469 saved reconcile logs (measured 2026-10-13), 346 distinct stored team names contain "zz" inside a word ("Azzurri Storm 2014 Premier", "Grizzlies", "Blizzard", "Rizzlers"); when GotSport's name carries the same club word the sync blanks it and never takes the rename. It fails safe (no write), but those teams never receive GotSport's name. The same applies in principle to every marker: "archive" would refuse a name like "Archivers U13", though all 830 logged names containing it are archive markers (raised by the Codex review on #1296; the owner chose to fix the markers together). Match each marker as a whole token ("zz" also as a leading marker), and measure on the logs which names change.
- **Noted**: 2026-10-13

### Fold U-ages into age groups once, for every caller of the shared U-age reader

- **ID**: IMP-342
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/fix_band_cohorts.py` (`name_u_ages`, `name_contradiction`, `_group_steps`), `scripts/reconcile_teams_with_gotsport.py` (`read_age_group`), `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` (`name_ages`, `group_number`)
- **Why**: The three callers share one reader but each folds and bounds the ages itself: the sync folds U18 and U20 into u19 through `normalize_age_group` with no bound, the age fixer keeps 5..19 and folds only U18 (so a U20 is dropped), and the triage folds through `group_number` and keeps 7..19. It changes no logged decision today (measured 2026-10-13: one sync rename, where the current behaviour is the better call; no age-fixer hold), but hand-copied folds have drifted before (see `src/utils/age_group.py`). One helper returning folded group numbers would leave each caller only its own range.
- **Noted**: 2026-10-13

### Spell the year apostrophe once, so the matchers and merge guards read a curly one too

- **ID**: IMP-343
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/utils/team_name_utils.py` (`_APOS_2`, `_DUAL_4_2`, `_DUAL_2_2` and the `"'"` test in `birth_years`' lambda for it, `_LEADING_COHORT`, `AGE_PATTERN`, `birth_years`, `birth_years_conflict`), `scripts/_team_distinction.py` (`AGE_PATTERN`), `scripts/decide_team_merges.py` (`_BAND`), `scripts/import_athletes2events_event.py` (`_AGE_RESPELLINGS`); the curly-aware sets in `scripts/normalize_team_names.py`, `src/utils/team_utils.py` and `scripts/fix_band_cohorts.py`
- **Why**: Each module types its own set of marks that may precede a two-digit year, and they disagree: the band readers and the age fixer take straight and curly, `import_athletes2events` takes straight and right-curly, and `birth_years` takes straight only. So `birth_years_conflict("Club ’11 Blue", "Club ’12 Blue")` is False while the straight-quote pair is True (checked 2026-10-13), and that function is the year guard in the import matchers (`game_matcher`, `modular11_matcher`), the queue matcher, `repair_defective_aliases` and the fuzzy duplicate finder; `decide_team_merges`' `_BAND` likewise misses a curly band. One exported character class would keep them in step; measure how many `birth_years` readings change before switching it, across the conflict guard's callers and the reconcile triage's `stated_birth_years`.
- **Noted**: 2026-10-13
- **Update (2026-10-16)**: Branch `fix/band-variant-reader` adds `_DUAL_2_4` (mixed widths, "09/2008") to `birth_years`, also straight-apostrophe only: `birth_years("Club '11/2015")` is {2011, 2015} and the curly spelling {2015}. That branch also leaves `decide_team_merges`' `_BAND` behind on the en dash and mixed widths `birth_years` now reads, which is a merge-safety gap tracked as IMP-372.
- **Update (2026-10-17)**: `decide_team_merges`' band check now reads a band through the band grammar (`_BAND_RUN_RE`), which takes a curly apostrophe, so "Northeast Wolves FC ’12–’13" reads as a band there (IMP-372); its `cohort_of` still reads years through `birth_years`, straight-apostrophe only.

### Measure how many same-provider season re-registrations no doorway pairs, starting with Doorway D's club initials

- **ID**: IMP-345
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: duplicate detection, `.claude/skills/merging-duplicate-teams` Doorways A-D (`scripts/find_fuzzy_duplicate_teams.py` `score_team_pair`, `scripts/find_cross_provider_duplicates.py`, `scripts/find_squad_key_duplicates.py` `pairing_key` and `is_club_initials`)
- **Why**: TGS issued new team ids for 2026-27, so one squad now holds a last-season row and a this-season row, and no doorway paired the worked example: A refuses it on IMP-344, B needs overlapping fixtures and the two seasons do not overlap, and C requires two providers. D is the near miss. Its `pairing_key` reads `ECNL RL 2013` as `{'ecnl rl'}` through the league fallback, but keeps `{'nth'}` for `NTH NASA ECNL RL B2012/13`, because `is_club_initials` does not take `NTH` as club `NASA Tophat`'s initials; without that token the second name also reads `{'ecnl rl'}`, and `leagues_conflict` finds no conflict (origin/main, checked 2026-10-13). So measure how many candidates D already pairs, and how many more it would with the initials recognised, before building a separate detector. Worked example: TGS 113019 (`ECNL RL 2013`, last game 2026-06-23) and TGS 134187 (`NTH NASA ECNL RL B2012/13`, first game 2026-08-30), merged by hand 2026-10-13 (`1ba2ffdc` into `eacbf4d3`). Scale ceiling, not a duplicate count: 3,956 live TGS rows were created since 2026-08-01, and 1,793 of them share club, age group, gender and state with a TGS row whose last game was before Aug 1. For whatever D still misses, signals to test: same provider, same club and stored cohort, one row's games end before Aug 1 and the other's start after, and a high share of the same league opponents across the two seasons (here the same ECNL RL Southeast clubs) -- the reverse of Doorway C's overlap rule, because the two rows never play concurrently.
- **Noted**: 2026-10-13
- **Update (2026-10-14)**: Measured offline with Doorway D's own pairing and screens over every state (no scan run, nothing written): D already pairs 711 same-provider last-season/this-season pairs, 378 proposed and 256 held, on GotSport (262 proposed) as well as TGS (113). Stripping club-frequent tokens such as `nth` adds about 3 proposals and shifts about 490 unrelated pairings, so neither the initials fix nor a new detector is warranted. Of 30 sampled TGS new-season rows D does not pair, few were clear duplicates; most moved programme (Pre-ECNL to ECNL) or merged two birth years into one band, which is an owner decision rather than a rule. Those 378 wait on the duplicate-scan freeze; the list is kept outside the repo in the owner's merge-runs folder.
- **Update (2026-10-16)**: IMP-344 is fixed and archived, but Doorway A still refuses the worked example, for other reasons (checked on branch `fix/band-variant-reader`). The shared distinction gate reads `B2012/13` by its first-written year as u15 against `2013`'s u14, `NTH` reads as the direction north (IMP-365), and `score_team_pair` scores the pair 0.73, or 0.93 with `NTH` removed. The gate's leading-year reading is IMP-370.
- **Update (2026-11-11)**: New TGS ids now link by name when they are created, but only to a team carrying no TGS id yet (owner rule), so a squad re-registered under a new id while its old row still holds the old id still gets a new row, and that pair remains Doorway D's work. Replayed over the 1,138 TGS teams created since 2026-08-01 and later merged into GotSport teams, 139 would still be created for exactly that reason.
- **Update (2026-12-12)**: A second shape, a club short form rather than initials. `is_club_initials` matches first letters only, so for club `Pacific Northwest SC` it keeps `pacnw`: a squad named `PacNW <U-age> <squad>` keys to `{pacnw, <squad words>}` while the same club's last-season row `<birth year> <squad>` keys to `{<squad words>}`, and D never proposes the pair (origin/main `pairing_key`, checked 2026-12-12; one such pair was merged by hand). The 2026-10-14 measurement stripped club-frequent tokens; a short form built from the club's own words (`Pac` + `NW`) is a narrower reading, so measure it separately before ruling it out.

### Make pr_wait --no-merge report the checks still running

- **ID**: IMP-346
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/pr_wait.py` (`main`: the `if args.no_merge` return sits before the `if pending:` report)
- **Why**: Once the Codex window has closed, the wait loop breaks at once and `--no-merge` returns 0 without listing the checks still running, so a re-run after pushing a fix to an older PR reads as finished while CI is still going (#1294, 2026-10-13: eight checks pending, exit 0; read from `main` on 2026-10-14). Wanted: under `--no-merge`, print the pending checks and return non-zero while any are pending, as the merge path already does.
- **Noted**: 2026-10-14

### Stop the age fixer's undo replaying rows it never sent

- **ID**: IMP-347
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/fix_band_cohorts.py` `REVERTABLE`, `revert`, and `apply_plan`'s `finally`
- **Why**: Since the apply's `finally` marks only the in-flight row `unconfirmed`, a run stopped by an exception leaves every row it never reached as `planned_not_applied`, and those were never sent. `revert` still replays them (`REVERTABLE` includes `planned_not_applied`) with a compare-and-set on the new age, so it puts back any team another writer had set to that same age. Only a hard kill needs those rows replayed: rows written after the log's last 500-row checkpoint stay `planned_not_applied`. A distinct result for never-sent rows written by the `finally` (e.g. `not_sent`, left out of `REVERTABLE`) would separate the two. The owner kept the fixer's undo as it is on 2026-10-14 when narrowing the `finally`.
- **Noted**: 2026-10-14

### Let run_store own apply.json's record shapes and the apply lock

- **ID**: IMP-348
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/team_cleanup/run_store.py` `read_progress`, `hold_apply_file`; `scripts/team_cleanup/end_run.py` (the `_acquire_file_lock(... APPLY_LOCK_FILE ...)` block); `scripts/team_cleanup/apply_stage.py` `load_progress`, `run_batch`, `apply_queue`
- **Why**: `end_run.py` still takes `apply.lock` by hand with its own `FileLockError` message, beside the `hold_apply_file` helper that collect, the apply and a closed run's revert share. And apply_stage builds the batch, queue-step and card records that `run_store.read_progress` validates, with the tests' builders a third copy, so a field added on one side goes unvalidated on the other. Both were left out of the applier PR as refactors beyond its scope.
- **Noted**: 2026-10-14

### Serialize a closed run's revert with applies on other machines

- **ID**: IMP-349
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/team_cleanup/apply_stage.py` `revert_stage` (the closed-run branch through `run_store.hold_apply_file`) and `check_other_writers`
- **Why**: A revert of a done or abandoned run holds only that run's local file lock and no database lease (the owner's choice on 2026-10-14), and `check_other_writers` sees GitHub runs and this machine's Python processes only. So that revert on one machine and another run's apply on a second machine are not serialized and could change the same teams at once. The cleanup runs from one machine by design (the run store is a local folder), so this matters only if the loop ever spans machines; then guard closed-run reverts with a database-side cleanup lock (refusing while any run holds a live lease covers only one direction).
- **Noted**: 2026-10-14

### Roster-pass team creation reads every lookup failure as "no team has this id"

- **ID**: IMP-350
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `Athletes2EventsGameMatcher._create_new_athletes2events_team` in `src/models/athletes2events_matcher.py`, and its overrides in `src/models/yssl_matcher.py` and `src/models/tourneycentral_matcher.py`
- **Why**: The existing-team check runs `.single()` inside a bare `except Exception`, so a timeout, 5xx or auth error is treated like the zero-row PGRST116 it is meant to absorb. A dry run then previews a relink as a create, and `--execute` fails on `UNIQUE(provider_id, provider_team_id)` with a misleading error. `.maybe_single()` returns None only when the result has 0 rows and raises otherwise (read in the installed postgrest's `SyncMaybeSingleRequestBuilder.execute`, 2026-10-14); the matcher test doubles would need to model it.
- **Noted**: 2026-10-14

### A dry run logs review-queue writes that it never makes

- **ID**: IMP-351
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `GameHistoryMatcher._create_review_queue_entry` in `src/models/game_matcher.py`
- **Why**: The insert is gated on `self.dry_run`, but the `Created review queue entry for ...` info line after it is not, so every review-band team in a roster-pass dry run (Athletes2Events, YSSL, Tourney Central) reads as a write in the log. Log a dry-run form instead.
- **Noted**: 2026-10-14

### Make the prediction-model trainer skip excluded games, after measuring the effect

- **ID**: IMP-355
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `fetch_historical_games` in `scripts/backtest_predictor.py` (its REST query and its direct-Postgres SQL)
- **Why**: Neither path filters `is_excluded`, while `fetch_games_for_rankings` in `src/rankings/data_adapter.py` does and Mission Control's "Trainable scored games" tile now does too, so the tile and the trainer disagree. The same function feeds `scripts/train_point_in_time_match_model.py` and `scripts/cross_validate_predictor.py`, so a filter there moves all three. A review measured 9,570 excluded scored games with both master ids in the PIT window from 2025-06-23, about 0.8% (2026-10-14). Filtering changes what the model trains on, so compare a training run with and without it before changing it.
- **Noted**: 2026-10-14

### Surface the merge-suggestions route's games read errors instead of scoring zero games

- **ID**: IMP-356
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `GET` in `frontend/app/api/team-merge/suggestions/route.ts` (the home and away `games` reads)
- **Why**: Both reads destructure only `data`, so a failed read silently gives every team no games and drops the opponent-overlap and schedule signals from every pair. The same `.in()` lists can hold up to 200 team ids, close to the URL length limit; batching them would remove that risk too.
- **Noted**: 2026-10-14

### Read the state check's workflow gates through the shared step_is_off

- **ID**: IMP-357
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/check_state_skill_assumptions.py` `check_workflow_retired`; `scripts/skill_check_offline.py` `step_is_off`
- **Why**: `check_workflow_retired` reads only the first job's steps and counts a step as off only when its step-level `if:` parses as YAML `false` (`value is False`), so `'false'`, `${{ false }}` or a job-level `if: false` reads as on and fails the check while the step stays off. The club self-check reads the same `update-missing-club-and-state.yml` through `step_is_off` (job and step `if:`, every literal-false spelling); the state check should too. The age check's flag gate asks a different question and keeps `_gated_on_the_flag`.
- **Noted**: 2026-10-14

### MLS NEXT Kitman importer: follow-ups deferred from review

- **ID**: IMP-362
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `undo`, `_usable_target`, `_existing_team`, `_linked_team`, `_game_count`, `_read_csv` and `_new_client` in `scripts/link_mlsnext_kitman_teams.py` and `scripts/link_modular11_ea_teams.py`; `Modular11EaGameMatcher` and `MlsNextKitmanGameMatcher._match_team`; `OUT_OF_SCOPE_PROVIDERS` in `scripts/find_squad_key_duplicates.py`; `fetch_db_teams` in `scripts/match_modular11_ea_teams.py`
- **Why**: (1) The two linkers hold seven function bodies that an AST comparison finds identical, and the two alias-only matchers are the same `_match_team`; the safety-critical parts (undo, the importer's age/gender/deprecated acceptance test) now have to be fixed twice, and a shared module means editing the Modular11 EA files, which are out of scope by the owner's standing decision. (2) A game Kitman marks completed with scores but dates in the future is held only until its listed date and then imports under it; remembering such games needs persisted state (event ids seen early), a product decision. (3) Two Python guards that keep MLS NEXT out of matching test the provider code `modular11` alone, so teams created from Kitman rely on their HD/AD names to stay protected.
- **Noted**: 2026-10-15
- **Update (2026-11-09)**: Item (2) is settled. The owner chose to import a never-stored completed game with a future date on its listed date. A played event that is a stored game Kitman moved to a new date is now held instead of imported, by `moved_event_ids` in `scripts/build_mlsnext_kitman_games_csv.py` (IMP-395). Items (1) and (3) stay open.

### Guard the nine cleanup-skill facts no test or self-check pins

- **ID**: IMP-360
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `scripts/check_reconcile_skill_assumptions.py` `check_archive_split`, `check_step_one`, `check_triage`; `tests/unit/test_apply_vetted_club_names.py` `_run_main`; the applier-refusal parametrization in `tests/unit/test_team_cleanup_apply_stage.py`; `tests/unit/test_repair_swapped_club_names.py` `test_the_log_is_on_disk_before_the_first_write` and the two dies-mid tests
- **Why**: A coverage review (2026-10-15) changed each of these on a scratch copy and the full suite and every self-check stayed green: (1) `archive_split.py apply` prints its per-tool `--revert` without `--execute` (`check_archive_split` runs the apply and discards its output); (2) `reconcile_teams_with_gotsport.py --execute` refuses to run unless a service-role variable is set (`get_supabase(require_service_role=execute)`; `check_step_one`'s `--execute` runs go through `offline()`, which stubs `get_supabase`, and `run_with_anon_key` covers only `apply_team_fields`); (3) `apply_vetted_club_names.py` is a dry run by default and `--dry-run` wins (`_run_main` always passes `--execute`); (4) the triage still triages a gender difference on an owner-decided team (every fixture's genders match); (5) `reassign_games_between_teams.py` prints no undo after `--execute` (the self-check fills `printed` and never asserts it; IMP-310 would change this); (6) `apply_vetted_club_names.py` in `APPLIER_SCRIPTS`; (7) the triage's `--probe-gotsport` gate (`check_triage`'s fixture has no reused row); (8) the club replay's pre-write log marks every due row `updated` (the test asserts only that the file exists), which is what the loop and `--revert` read after a hard kill; (9) a Ctrl+C mid-replay still reaches `finally` and logs unreached rows `not_attempted` (both dies-mid tests raise `RuntimeError`). The first three are write or undo paths, where a stale skill sentence would lead an operator to write.
- **Noted**: 2026-10-15
- **Update (2026-12-15)**: Items (1) and (5) are moot: `archive_split.py apply` now refuses every plan before reading it and prints no undo, and the reconcile skill no longer runs `reassign_games_between_teams.py` or describes its undo, so `check_archive_split` asserts only the refusal. The other items stay open.

### Decide the future of the agent_skills/pitchrank-club-normalizer package

- **ID**: IMP-361
- **Status**: open
- **Type**: plan
- **Category**: docs
- **Where**: `agent_skills/pitchrank-club-normalizer/` (`run.py` `normalize_club`, `TIER_WORDS`; `run.sh`)
- **Why**: It is the standalone twin of the retired `pitchrank-alias-normalizer` skill (IMP-359): added in the same commit (`3f0744305`, 2026-01-30), with the same `club_id`/`confidence`/`action` CSV workflow and tag list. `run.sh` calls `agent_skills/pitchrank-club-normalizer/review_queue.py`, which does not exist, so the package cannot run end to end. `.turbo/plans/decommission-openclaw.md` kept it as "a real domain skill", and nothing else in the tree references it. Retire it, or bring it current against `normalizing-club-names`.
- **Noted**: 2026-10-15

### Keep a trusted club-name proposal when sources disagree, so the weekly page can still show it

- **ID**: IMP-363
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/repair_swapped_club_names.py` (`merge_proposals`, called from `build_snapshot`); `scripts/team_cleanup/pages.py` (`sort_out`)
- **Why**: When two sources propose different clubs for one team, `merge_proposals` keeps `proposals[0]` in source order (provider, then team_name, then abbreviation) and marks it `needs_review`. A `recased` or `unclear` team-name guess can therefore win the row over a trusted `word` or `bracket` abbreviation fix, which then exists only in the scan's printed CONFLICT line, and the weekly club page leaves the row off because its tier is a listed guess. Keep the trusted-tier proposal on a conflict (or carry both offers) so the row keeps its card. Reach on 2026-10-15: 0 CONFLICT lines in the national scan (2,018 rows). Raised in review of #1315.
- **Noted**: 2026-10-15
- **Update (2026-10-28)**: The weekly club review (`scripts/team_cleanup/review_clubs.py`) now reviews a team whose sources disagree as a change of its own, its evidence carrying both offers read back from the club scan's log (`conflicts`), so the row no longer drops off the page unseen. The reviewers can only apply, hold or reject the proposal the scan kept, so a trusted offer that lost still cannot be applied without this fix.

### Resolve two SincSports DCSC-named teams filed under the wrong club, and the DC-vs-MD question behind them

- **ID**: IMP-364
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `teams.club_name` for SincSports ids `CAM117BA` and `CAM12716` ("Dcsc Red Metros B11/B12", filed under Cal Legends and Bakersfield Select, stored CA)
- **Why**: Both have zero games, so no board is wrong today. The provider's club could not be read on 2026-10-15: `soccer.sincsports.com/team/default.aspx` answered 403 "Just a moment..." to a plain request and to `SincSportsScraper.session`. Read the club off each team page in a browser, then fix `club_name` via `normalizing-club-names`. "Metros" is the DC Soccer Club brand and the owner calls that club DC, but DC Soccer Club (114 teams) and Washington Capital United (27) are stored MD, which matches the provider's association; `assign_team_states.py` R8 only queues any change away from a stored `DC` and does not explain the MD rows, so which writer filed them MD is untraced. Whether DC clubs should show as DC is an owner decision. `CAM165FC` ("DCSC Apple Valley Vann 2016", under Apple Valley SC) was dropped from this item: a reviewer reports SincSports lists it under Apple Valley SC (unverified here), so it is likely correct as filed.
- **Noted**: 2026-10-15

### Stop reading a club's NTH or STH abbreviation as a compass direction

- **ID**: IMP-365
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/utils/team_name_utils.py` `DIRECTION_CANONICAL`, read by `extract_team_variant` and `extract_distinctions`
- **Why**: The map turns `nth` and `sth` into north and south, so NASA Tophat's prefix `NTH` reads as a direction: `extract_team_variant("NTH NASA ECNL RL B2012/13")` returns `'north'` and `extract_distinctions` gives it directions `{'north'}`, while `"ECNL RL 2013"` gives none (checked 2026-10-15). The base importer's distinction gate requires directions to match, so every NTH-prefixed row reads as a different squad from the club's unprefixed one. Measure how many live names carry `nth`/`sth` as a club token rather than a direction before changing the map.
- **Noted**: 2026-10-15

### Widen the two club readers the band fix left cutting inside a band

- **ID**: IMP-366
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/extract_missing_club_names.py` `extract_club_name`; `scripts/repair_swapped_club_names.py` `club_part` (read by `classify_team_name` and the team-cleanup collect/propose/apply stages)
- **Why**: Both still cut "Texas Premier SC 13/14B" inside its band (checked 2026-10-15): the weekly missing-club backfill (`update-missing-club-and-state.yml` Step 2) reads "Texas Premier SC 13/" and fills nothing, for 48 live club-less teams with a bare `NN/NN[BG]` band, 40 of them with a state; the swapped-club classifier proposes "Texas Premier SC 13". Widening `club_part` through `team_name_utils.age_token_span` changes it on 4,540 unique live names (prototype replay), so the team-cleanup proposals need their own review; the owner chose to keep that loop untouched on the band branch. `extract_club_name` is in `_NOT_YET_WIDENED` in `tests/unit/test_age_token_span.py`, which fails once it is widened; `club_part` uses `LEVEL_TOKEN`, a shape that guard does not detect.
- **Noted**: 2026-10-15

### Stop the queue matcher proposing another club's squad under a generic club word

- **ID**: IMP-369
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py` `find_best_match`, its re-derived-club lookup (`fuzzy_re_derived_club`)
- **Why**: With a band read whole, YSSL entries for Force Football Club (Illinois) read their club as "FORCE" rather than "FORCE 15/", and the re-derived lookup proposes other clubs' squads: "FORCE 15/16B ELITE" goes to De Anza Force "Force 16B Elite" at 0.914 (bucket high, labelled "Likely safe"), and two Premier entries go to San Diego Force FC at 0.727 (guarded replay of 677 pending queue rows, 2026-10-15). The entry's stored club is never compared with the candidate's. Nothing merges these today: `auto-merge-queue.yml` and `data-hygiene-weekly.yml` are disabled, and neither passes `--include-high`.
- **Noted**: 2026-10-15

### Make the shared distinction gate name a band by its younger year

- **ID**: IMP-370
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/_team_distinction.py` `extract_distinctions` and its copy in `src/utils/team_name_utils.py`, read by `should_skip_pair` in Doorway A (`find_fuzzy_duplicate_teams.py`), the queue matcher and the event-team matcher
- **Why**: The gate splits a band on "/" and takes the first-written year as the age token, so "NTH NASA ECNL RL B2012/13" reads ('u15',) against "ECNL RL 2013"'s ('u14',) and `should_skip_pair` refuses the pair, which is IMP-345's worked example (checked 2026-10-16). `team_utils.extract_band_birth_year` and `normalize_team_names._resolve_band` name a band by its younger year, as CLAUDE.md requires. A review of that branch reports that of 38,734 unique live names carrying a two-year band, the gate's token matches the band's cohort for 8,705 and names a different cohort for 18,345 (not re-run). Doorway A is frozen tooling, so a change is the owner's call.
- **Noted**: 2026-10-16

### Recover the same-squad queue matches the club handling still loses

- **ID**: IMP-371
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py` `find_best_match`: its club-aware variant comparison and its cohort fallback
- **Why**: The club-aware variant read added on `fix/band-variant-reader` works one way only: queue "B13/14" (club Futuro) against stored "Futuro - B13/14" under "Futuro" is still refused, because one name reads no label and the other reads "futuro" (checked 2026-10-16). Reading both names past the candidate's club would fix it but widens acceptance ("Rush 2014" against "Rush Union 2014"), so replay pending queue rows first. None of 677 targeted pending rows replayed on 2026-10-15 hit this case. That replay did show "Impact City FC Daybreak 14/15B Blue" losing a 0.957 cohort-fallback match: its club, now read cleanly, returns candidates scoring below 0.7, and any candidate at all skips the fallback (diagnosis not re-checked).
- **Noted**: 2026-10-16

### Gate the event-team matcher's same-club pairs on the squad label after a band

- **ID**: IMP-373
- **Status**: deferred
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/tournaments/event_team_matcher.py` `rank_db_candidates`
- **Why**: `rank_db_candidates` applies the distinction gate (`_should_skip_pair`) only to a pair whose clubs match exactly and that scores below 0.99, so two paths skip it: an exact-club pair at 0.99 or above, and a pair whose clubs `_same_club` accepts by similarity but not exactly, at any score; `_classify_by_score` can rate either high_confidence once it clears 0.96. `score_team_pair` compares a single variant word, so it can score two squads of one band at 1.0 ("Cincy SC B18-19 Elite" against "... Premier", a squad number against another, "Gold" against "Gold II"). The unknown-opponent auto-match refuses such pairs through `team_name_utils.squad_labels_differ` (IMP-368); the gate here is the event matcher's own call. Measure against saved event intakes before changing it.
- **Noted**: 2026-10-16
- **Update (2026-10-17)**: Measured before building. A guard calling `squad_labels_differ` in `rank_db_candidates` (provider-id matches exempt) changed no link across 1,123 saved event teams (event 42434's intake journal, the 51783 intake, the 55368 walk, the saved seeding runs): no team gained or lost an auto-link, a GotSport-id link or an exact-name match, and none of 42434's 89 auto-links moved. It changed 33 decisions that write nothing: 32 "none" rows whose top suggestion (the display-only `matcher_resolved_*` columns; seeding reads `resolved_*`) stopped naming another squad in 23 cases, and one review row ("2014B West" against "B2014 west 1", unclear) became none. Read-only, no approved event-id alias with games pairs different squads; the 12 that differ in name were approved by the queue auto-approver (IMP-369/371), not this matcher, and carry no games. The event intake that writes this matcher's aliases last ran 2026-05-04. Owner chose to shelve it.
- **Trigger**: The event intake (`scrape-specific-event.yml` or `tournament_intake.py` alias writes) is run again, or a wrong-squad link traced to `rank_db_candidates` turns up. Re-measure against the new intake before adding the guard.

### Correct a club name GotSport itself has wrong, so the club-mate state rule stops moving the team

- **ID**: IMP-374
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `teams.club_name` for the Hawaii team "Leahi Windward" (GotSport 764879); `scripts/assign_team_states.py` `club_derived_state` (tier B in `decide`)
- **Why**: GotSport's own record files this Hawaii team under "Legends FC (CA)", and our import copied it when the team appeared on 2026-08-11; the 2026-09-14 reconcile export shows both sides holding that club. The weekly team-cleanup loop's states stage then proposed HI → CA for it through tier B (run 2026-10-15-ca, queued because a tier A probe wrote the stored HI), and the owner said "Leahi Windward is a team from Hawaii" (2026-10-16). An older "Leahi Windward" (GotSport 640037) sits correctly under Leahi Soccer Club, HI, and is probably the same squad (merges are frozen). Three Michigan ECNL RL teams in MI also carry "Legends FC (CA)"; check whether that is the same mislabel. `reconcile_teams_with_gotsport.py` fills `club_name` only where ours is blank, so a hand correction would survive it; check whether any other club-name pass restores the provider's value. Tier B already abstains when a second state holds at least 2 of the club's teams and 5% of them (`MEANINGFUL_MIN_TEAMS`, `MEANINGFUL_MIN_PCT`); decide whether a smaller presence elsewhere, such as this HI team or the three MI teams, should also stop it.
- **Noted**: 2026-10-16

### Stop the states page hiding a move whose only contradiction is the GotSport answer that wrote the held state

- **ID**: IMP-375
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/team_cleanup/pages.py` `load_answered`, the "GotSport's record says" leave-off
- **Why**: The page leaves a state change off when a recent mapped GotSport answer names the held state. On run 2026-10-15-ca the owner confirmed five such moves were right: Ballistic United "BUSC 2011 MLS" NC → CA, Golden Eagles FC NM → CA, and three New England Surf teams CA → MA. A read-only check on 2026-10-17 found GotSport's saved answer equals the held, wrong state for all five, so the rule leaves every one off and the owner never sees it. For the three Surf teams the card's own reason says "tier_a wrote the stored value", so the answer agreeing with the held state is the held state's own source. For the other two the stored value was "reported" and its source is unchecked. Count how many left-off cards share that shape, and decide whether `load_answered` should ignore an answer that wrote the held state.
- **Noted**: 2026-10-17

### Make the unknown-opponent auto-match's broader candidate search actually widen

- **ID**: IMP-376
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/auto_match_unknown_opponents.py` `fetch_candidates`
- **Why**: The "fallback broader query" re-runs the club-filtered query. postgrest-py filter builders mutate in place: `club_q = query.ilike("club_name", ...)` returns the same object, so `query` carries the club filter too (checked 2026-10-17: `club_q is query` is True, and the base query's params end `club_name=ilike...`). `unknown-opponent-hygiene-weekly.yml` runs without `--strict-club`, so the job behaves as strict-club while appearing to have a fallback. Both reads also take `.limit(max_candidates)` with no `.order()`. A fix widens the job's candidate pool and so its auto-links; measure the change on the saved Tuesday aggregates first.
- **Noted**: 2026-10-17

### Read the squad label after a U-age in the unknown-opponent squad check

- **ID**: IMP-377
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/utils/team_name_utils.py` `squad_labels_differ` / `_squad_reading`
- **Why**: The squad check from IMP-368 (#1324) reads a label only after a birth year, so names carrying only a U-age are left to `score_team_pair`: `squad_labels_differ("Cincy SC U12 Elite", "Cincy SC U12 Premier", ...)` returns False where the B2014 spelling returns True (checked 2026-10-17). The scorer can rate such a pair 1.0, so the unknown-opponent job can still auto-link two squads of one U-age. Count such pairs in the saved Tuesday aggregates and the approved merges before extending it.
- **Noted**: 2026-10-17
- **Update (2026-12-10)**: A U-age anchor in `_squad_reading` (read the label after the first U-age when the name states no birth year) was probed in memory and not shipped. It made `… U8 Boys Navy I` / `… 2016 Boys Navy II` and `Cincy SC U12 Elite` / `… Premier` read as two squads with the 174 tests in `test_auto_match_squad_words.py` and `test_birth_years_guard.py` passing. It also refused same-squad pairs where one side adds a word after the age (a coach's name, Grey against Gray, an accented name, a spaced range such as `U18 / 19`), and still missed squads written before the age (`Navy I U12` against `Navy II U12`). A retry can reuse `age_token_span` and `_UAGE_RUN`, which already read whole U-age ranges. The owner kept this check out of the second-squad change that day. A name check could catch some links the second-squad guard cannot, those made before the team has a scored GotSport game this season: 39 of the guard's 45 missed clashing links since 2026-08-01 were made in August and September.

### Stop the age review counting tournament flights as league division reads

- **ID**: IMP-378
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` `review`
- **Why**: `review` counts every `games.division_name` this season as a deciding age vote, with no provider or competition filter, and the skill rates the division label "Decides". A review on 2026-10-20 measured (read-only, not re-checked here) about 1,880 stored division labels this season that are tournament flights, SincSports about 1,620 and PlayMetrics tournaments about 258, roughly 21% of the division labels that state an age. A single division read for the stored group also blocks the play-up path. A team that entered a tournament flight a year up therefore votes as if its league had said so. Measure how many reviewed teams a tournament flight changes before choosing between excluding tournament events and weighting them below league divisions.
- **Noted**: 2026-10-20

### Hide the Transfer Competition placeholder in the admin dashboard

- **ID**: IMP-379
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: `dashboard.py` `load_unknown_opponent_games`, and the two game tables that read `g.get('competition') or g.get('event_name')`
- **Why**: GotSport labels tournament matches `Transfer Competition`, and games are immutable, so the older rows keep it in `games.competition`. The public site now maps the placeholder to the event or division, but the dashboard still shows the raw label. Reuse `GotSportScraper.PLACEHOLDER_COMPETITION_NAME` rather than a second literal. Older GotSport team-history rows carry no event or division, so the fallback there is a dash; a backfill is not needed for this.
- **Noted**: 2026-10-20

### Mark hidden games in the `diagnose_ranking.py` Recent Games table

- **ID**: IMP-380
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `fetch_team_games` in `scripts/diagnose_ranking.py`
- **Why**: Read on `origin/main` 2026-10-22. The query selects no `is_excluded` and does not filter it, so the Recent Games table lists the superseded twin a score correction leaves behind, the same duplicate the admin games tab showed before #1355. Select the flag and mark or skip hidden rows, and keep them out of the schedule-quality figures.
- **Noted**: 2026-10-22

### Show a dash in the admin games tab Score cell for unscored games

- **ID**: IMP-381
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: the `'Score'` entry of `games_df` in the `with games_tab:` block of `dashboard.py`
- **Why**: Read on `origin/main` 2026-10-22. `g.get('home_score', '-')` only falls back when the key is absent, and supabase-py returns the key with `None`, so an unscored fixture reads `None - None` while its Result column now shows a dash. Treat `None` as unscored in the cell.
- **Noted**: 2026-10-22

### Act on the value an owner's note names on a declined cleanup card

- **ID**: IMP-382
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: `scripts/team_cleanup/decisions.py` `keep_separate_row` and the `note` column `CARD_COLS` reads; `scripts/team_cleanup/collect.py`
- **Why**: Read 2026-10-27: a declined card's note is stored with its decision, but nothing in `scripts/team_cleanup/` reads it back as a correction. Owner notes on declined state cards name the right value ("this should be CA"), so that value is lost and the owner is asked again.
- **Noted**: 2026-10-27

### Settle the age changes the weekly cleanup holds every week

- **ID**: IMP-383
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: the `held_name_contradicts` hold in `scripts/weekly_age_recheck.py` and `scripts/fix_band_cohorts.py`, as the cleanup's ages stage applies it
- **Why**: Session notes from 2026-10-26 report the same five age changes held every week (unverified this session). A hold with no way to settle it returns as the same cards every run.
- **Noted**: 2026-10-27

### Decide whether undoing the merges automatic lane also retires its Keep separate rows

- **ID**: IMP-384
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/team_cleanup/apply_stage.py` `revert_stage`; `team_cleanup_decisions`
- **Why**: Read 2026-10-27: the merges automatic lane records each upheld reviewer reject as Keep separate, and `revert_stage`'s body never names `team_cleanup_decisions`, so after an undo both duplicate scans still refuse those pairs. Whether an undo should bring them back is the owner's call.
- **Noted**: 2026-10-27

### Re-probe the duplicate reviewers' sandbox when the Claude Code CLI changes

- **ID**: IMP-385
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/team_cleanup/review_merges.py` `reviewer_command` and `reviewer_env`; `scripts/team_cleanup/advance.py` review step
- **Why**: The sandbox rests on CLI behaviour measured on 2.1.311 on 2026-10-27 (dontAsk refusals, `Edit(/...)` anchoring, `blockReadsOutsideWorkingDirectories`, `--strict-mcp-config`, the auto-memory variable), not a documented contract, and an auto-update could loosen it silently. A one-run probe (outside write and read, `cd` then write, the stream-json init event) run when the CLI version changes, refusing the review on failure, would catch that.
- **Noted**: 2026-10-27
- **Update (2026-10-28)**: The club-name review (`scripts/team_cleanup/review_clubs.py`) runs the same reviewers through `review_merges.review_main`, so a loosened sandbox would reach both reviews.

### Keep GotSport's confirmation of a team's held state past the 90-day reprobe window

- **ID**: IMP-386
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` `build_snapshot` (the `--reuse-answers` branch, `recent_answers`, `REPROBE_AFTER_DAYS`) and the R9 rule in `decide`
- **Why**: A review's live dry run of `--no-tier-a --reuse-answers` on 2026-10-28 found about 430 of that week's 779 state cards drop only because a GotSport answer from 2026-09-01..09-23 names the state the team already holds. Those answers leave the 90-day window between 2026-11-30 and 2026-12-22, and the weekly cleanup never buys answers, so the same cards return then. The owner chose to fix it before 2026-11-30.
- **Noted**: 2026-10-28

### Reuse a merged-away row's GotSport answer for the team it was merged into

- **ID**: IMP-387
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: `scripts/assign_team_states.py` `fetch_recent_probes` and `bought_answers` (keyed by raw `team_id_master`); `scripts/team_cleanup/sure.py` `provider_states`
- **Why**: Measured 2026-10-28: 293 live teams' only mapped GotSport answer in the 90-day window sits on a row since merged into them, so a sweep does not use it and those teams fall to owner cards. No live team has a newer merged-away answer naming a different state, so resolving through `team_merge_map` would change no team's answer today.
- **Noted**: 2026-10-28

### Cut the Team Insights and Clutch Factor card load further with one cohort-stats query and a shared user hook

- **Type**: plan
- **Category**: performance
- **Where**: `frontend/app/api/insights/[teamId]/route.ts` (`GET`, the two `fetchAllRows` cohort scans over `rankings_view`); `frontend/components/TeamInsightsCard.tsx` (`TeamInsightsCard`), `frontend/components/ClutchFactorCard.tsx` (`ClutchFactorCard`), `frontend/hooks/useUser.ts` (`useUser`)
- **Why**: Running the route's reads together (this branch) leaves the cohort scans as the longest step. `rankings_view` derives age and gender with a regex and `CASE`, so Postgres cannot use an index and scans `rankings_full` at about 165 ms per 1,000-row page, up to about 6 pages for the largest cohort (u12 Male, about 5,800 teams); an aggregate on `rankings_full` filtered by `age_group`, `gender` and `status` used `idx_rankings_full_age_gender` and took about 42 ms. One aggregate RPC returning cohort count, median, percentile and state rank would take about 1.2 s of database time to roughly 50-100 ms (estimated from those timings, not measured end to end) and needs a migration and the owner's approval. Separately, each card calls `useUser()` (a `getSession` plus a `user_profiles` fetch with up to 3 retries) and a plain `fetch` in `useEffect` with no caching, so the two cards repeat the same user lookup and neither is cached; one shared user hook plus React Query is frontend-only.
- **Noted**: 2026-10-29

### Fix the cohort paging order in the Team Insights route and refresh its stale comments

- **Type**: direct
- **Category**: reliability
- **Where**: `frontend/app/api/insights/[teamId]/route.ts` (`GET`: `fetchAllRows`, `cohortPageSize`, the two `rankings_view` cohort queries ordered by `power_score_final`)
- **Why**: Pages are ordered by `power_score_final`, which is not unique, so ties at a 1,000-row boundary can skip or repeat rows. The descending `.order(...)` sets no nulls option, and Postgres sorts nulls first on a descending order, so an Active team with a null score would be counted ahead of the team in the state-rank `findIndex` (whether any Active row has a null score was not checked). The comment saying PostgREST caps un-ranged selects at 1,000 rows is wrong for the hosted project (200,000; `CLAUDE.md` Common Pitfalls) and the "v53e" wording in the Active-teams comments is stale now that production runs Glicko-2. `cohortPageSize` is camelCase where sibling constants are UPPER_SNAKE. All of this predates the parallel-queries change, which moved the code unchanged.
- **Noted**: 2026-10-29

### Share the club-name cut and the age-reason wording across the roster-pass drivers

- **ID**: IMP-388
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/import_demosphere.py` (`_before_age`, `club_for`, `team_age`), `scripts/import_tourneycentral_event.py` (`club_for`), `scripts/import_athletes2events_event.py` (`split_club`, `NO_AGE_IN_NAME`, `ODD_YEAR_SPAN`)
- **Why**: `split_club` stops at a U-age token or a two-year band but not at a glued birth year or a Boys/Girls word, so each driver patches its output its own way. Measured 2026-10-30 on two names: `VISTA Blackwatch 2011G` gives the club `VISTA Blackwatch 2011G` in both the Tourney Central and Athletes2Events drivers and `VISTA Blackwatch` in Demosphere's; `GSC Boys 13/14 Premier` gives `GSC Boys` in Tourney Central, the whole name in Athletes2Events, and `GSC` in Demosphere. `age_from_name` also reports its outcome only as free text ("B12 read as U12", "birth year 2014 could be ..."), which the Demosphere driver tests with `startswith` and a regex-free prefix; rewording it there would silently turn that rule off.
- **Noted**: 2026-10-30
- **Trigger**: The next change to club extraction in any of the three drivers, or a duplicate team created under a club carrying an age fragment.
- **Update (2026-11-19)**: The trigger fired once and the cut was not shared, by owner choice ("Athletes2Events only"). The Athletes2Events roster pass now passes its own `_A2E_CLUB_STOP` to `split_club`, beside the unchanged `_CLUB_STOP` the other two drivers use: a bare band ends its club and a 19xx number stays in it. `GSC Boys 13/14 Premier` now gives `GSC Boys` in the Athletes2Events driver too; `VISTA Blackwatch 2011G` is unchanged in both. Branch `feat/a2e-somsports-matching`.

### Move the roster-pass helpers copied across the provider drivers into one module

- **ID**: IMP-389
- **Status**: open
- **Type**: plan
- **Category**: refactor
- **Where**: `register_teams`, `off_board_links`, `pending_reviews`, `shared_links` and `_for_spreadsheets` in `scripts/import_yssl.py`, `import_tourneycentral_event.py`, `import_athletes2events_event.py`, `import_soccereventsgroup_event.py` and `import_demosphere.py`
- **Why**: Each driver keeps its own copy because the row type differs (`a2e_team_id`, `tc_team_id`, `team_code`, `provider_team_id`) and the provider code and wording are module constants. The copies already drift: the Demosphere driver imports the Tourney Central spreadsheet guard and age-reason wording but keeps its own `shared_links` and `pending_reviews`, and the Athletes2Events `shared_links` names Athletes2Events in a reason shown for other providers. A shared module keyed on a `provider_team_id` attribute and a provider-code parameter would remove five copies of each.
- **Noted**: 2026-10-30
- **Trigger**: A fix to any of these functions that has to land in more than one driver.
- **Update (2026-11-09)**: The new HTG Sports driver (`scripts/import_htgsports_event.py`) imports the Tourney Central helper functions instead of copying them: `pending_reviews` and `build_csv_rows` gained a `provider_code` argument and `shared_links` and `register_teams` a `provider_name` argument, each defaulting to Tourney Central's value. HTG's `main` still repeats Tourney Central's registration sequence (preview, conflicts, writer, saved-link and saved-review checks, off-board check), a sixth copy of that sequence, and an omitted provider argument there silently takes Tourney Central's value; its tests pin each argument that changes behavior. The other four drivers still keep their own helper copies, and the shared functions still live in a driver rather than a module.
- **Update (2026-11-14)**: The Heartland driver (`scripts/import_heartland.py`) imports the same Tourney Central helpers as HTG, except `register_teams`, which it copies to turn a stateless team's non-match into `held` while an exception stays `error`; Tourney Central's version returns `error` for both. An optional non-match hook on Tourney Central's `register_teams` would let Heartland import it. It also repeats the registration sequence in `main`, a seventh copy.

### A club-name decline on some of a club's teams does not stop the same change on its other teams

- **ID**: IMP-390
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `load_declined` in `scripts/team_cleanup/pages.py` (keyed per team, field and proposed value) and the clubs automatic lane
- **Why**: A decline is recorded per team, so the weekly automatic lane still applies the identical club re-spelling to the club's teams the owner was not shown, and Monday's majority-spelling step in `update-missing-club-and-state.yml` flips them back, so the change recurs every week. Seen 2026-10-29: a re-spelling declined on 117 of a club's teams was applied to its other 50 on 10-20 and 10-28. Treat a decline of a club's old-to-new spelling as covering every team of that club, or hold the rest as cards.

### A lapsed states Don't apply never brings a queued state change back

- **ID**: IMP-391
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: the queue-card settling in `scripts/team_cleanup/apply_stage.py` and the sweep's reading of rejected rows in `scripts/assign_team_states.py`
- **Why**: A states reviewer's reject also rejects the change's `team_state_review_queue` row, and the sweep stops filing a change whose review row was rejected. The reviewer's Don't apply lapses at the eighth weekly run (`expire_decisions.py`), as the owner asked of reviewer refusals, but the rejected queue row keeps that queued change from ever being proposed again. Let the queue row's rejection lapse with the decision, or record the reviewer's rejection apart from the owner's.
- **Noted**: 2026-11-02

### Correct two queue-job docstrings that still say enqueue_scrape_request re-dates a row

- **Type**: plan
- **Category**: docs
- **Where**: `teams_with_pending_user_request` in `scripts/enqueue_helpers.py`; `enqueue_team` in `scripts/enqueue_active_teams.py`
- **Why**: Both docstrings say re-queuing a team rewrites its pending row's `game_date`. The current `enqueue_scrape_request_once` (`supabase/migrations/20261020020000_atomic_matchbalance_refresh.sql`) reuses an active row and only promotes its priority ("Never rewrite an adopted request's registration, date, or FIFO position"), raising 23505 on a conflicting date or registration. The helper's stated reason for protecting a user's pending priority-1 row no longer holds as written, and it reads only canonical ids, so it misses a row stored under a merged-away id. Fix both docstrings and decide whether the helper is still needed. Found by a consistency review on 2026-11-02.
- **Noted**: 2026-11-02
- **Update (2026-11-23)**: The active-teams text is the second and third paragraphs of `enqueue_team`'s docstring (`scripts/enqueue_active_teams.py:94-102`). A third docstring, `enqueue_team` in `scripts/enqueue_discovery_teams.py` (L76-82), reaches the right outcome (a waiting row keeps its date) for a stale reason: it credits `COALESCE` in an UPDATE branch the live RPC no longer has. Two comments carry the same stale claim: the schedule comment in `.github/workflows/enqueue-viewed-teams.yml` ("a date-specific producer that runs later overwrites its anchor") and the comment above the enqueue call in `frontend/app/api/watchlist/add/route.ts` (`game_date = COALESCE(p_game_date, game_date)`). Found while building the opponent-frontier enqueue; the overlapping entry "Correct teams_with_pending_user_request's reason for skipping a user's row" covers the helper half of this one.

### A dry-run game import still writes a build_logs row

- **ID**: IMP-393
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `EnhancedETLPipeline._log_build_metrics` in `src/etl/enhanced_pipeline.py`
- **Why**: It inserts or updates a `build_logs` row with no `dry_run` check, so `import_games_enhanced.py --dry-run` writes to the database while printing "Dry run completed - no changes were made". Pre-existing on main; a write-guarded smoke test caught the POST on both main and this branch. The row records `dry_run` in its own `parameters`, so logging dry runs may be deliberate: decide whether a dry run should leave a build log, and gate the write if not, since CLAUDE.md asks every writer to honour `dry_run`.
- **Noted**: 2026-11-02

### Count a "find missing game" click that only moved an existing request forward

- **Type**: plan
- **Category**: reliability
- **Where**: `collect_user_requested_teams` in `scripts/enqueue_user_interest_teams.py` (still reads `scrape_requests`; switch it to `missing_game_clicks`)
- **Why**: The weekly user-interest job finds clicks by `request_type = 'missing_game'` on `scrape_requests`. When a click lands on a team's existing waiting request, both the queue RPC's reuse path and the website's promote path only raise its priority and keep the existing row's `request_type`, so the click leaves no `missing_game` row (`collect_user_requested_teams`'s docstring already names this as a known gap). Record a click separately from the queue row it lands on.
- **Noted**: 2026-11-02
- **Update (2026-11-17)**: `/api/scrape-missing-game` now writes one `missing_game_clicks` row per click (branch `feat/missing-game-investigation`), and the 3-hourly missing-game investigation reads it. `collect_user_requested_teams` still reads `scrape_requests`; switching it to the new table finishes this entry, along with the source row in the user-activity-retention-hygiene skill. The table holds clicks only from when the hand-applied migration and the route change were both live.

### Install the pinned Supabase client in the scheduled queue workflows

- **Type**: direct
- **Category**: reliability
- **Where**: the `pip install supabase python-dotenv` steps in `.github/workflows/enqueue-active-teams.yml`, `enqueue-discovery.yml`, `enqueue-safety-net.yml`, `enqueue-viewed-teams.yml`, `enqueue-yesterday-games.yml` and `process-missing-games.yml`
- **Why**: Those six steps install the newest `supabase` (verified by grep 2026-11-02), while CI installs `requirements.lock` (`supabase==2.18.1`), so the queue jobs run a different client from the one their tests pass against — a newer postgrest major (2.33.0 resolved on 2026-11-02, reported by review). An exception class or response shape that changes between majors would pass CI and break only in the scheduled run. Install the lock file, or pin the same versions, in those steps.
- **Noted**: 2026-11-02

### Stop a change the cleanup page always drops from holding back a merge pair every week

- **Type**: plan
- **Category**: reliability
- **Where**: the `changing` set in `merge_proposals` in `scripts/team_cleanup/propose_week.py`; `select` in `scripts/team_cleanup/pages.py`
- **Why**: `changing` takes every team in the clubs, states and ages `proposals.json`, so a pair touching one is left off as "another stage proposes to change one of its teams this week" so as not to race that write. A change the page always drops (for example no game in the past year, or a club guess proposing no club) is proposed again every week and never applied, so its pair never reaches the page. A review agent measured it read-only on the 2026-11-04 run: 57 pairs held back by `changing`, 6 of them only by a team with no game in a year, 2 of those held only by the past-year filter. Build `changing` only from changes the page would show.
- **Noted**: 2026-11-03

### Raise the supabase floor so an old client cannot cut paged reads to 999 rows

- **Type**: direct
- **Category**: reliability
- **Where**: the `supabase>=2.0.0` line in `requirements.txt`; every `_paged`-style loop that stops on `len(rows) < PAGE`, e.g. `_paged` in `scripts/exclude_unscored_fixture_twins.py` and `load_merge_map` in `scripts/exclude_merge_duplicate_games.py`
- **Why**: The floor admits supabase 2.0.0–2.8.0, which resolve postgrest 0.10.8–0.15.0; per the api-usage reviewer's reading of those wheels (2026-11-04, unverified here), their `.range(start, end)` sends an exclusive end, so each loop returns after its first 999 rows with no error. `requirements.lock` pins `supabase==2.18.1`, so CI and a lock install are unaffected; only `pip install -r requirements.txt` over an old install is. Raise the floor to `supabase>=2.8.1`.
- **Noted**: 2026-11-04

### Stop a rescheduled GotSport game leaving its original-date fixture behind

- **Type**: plan
- **Category**: reliability
- **Where**: the GotSport team scrape and the import's duplicate and fixture-fill checks (`_check_duplicates` and the master-level dedup in `src/etl/enhanced_pipeline.py`)
- **Why**: A league schedule is saved before it is played. When a game moves, its result arrives on the new date under a new `game_uid` and is saved as a second row, and nothing removes the blank on the original date, so the team page lists a game that never happened. GotSport's team feed returns played games only (since 2026-10-01), so no later scrape can see the fixture disappear. `scripts/exclude_rescheduled_fixture_leftovers.py` is the one-off cleanup; the owner chose cleanup only on 2026-11-04, so prevention is deferred here.
- **Update (2026-11-09)**: The `past=true` feed also returns past-dated matches with no score (GotSport match 26961639), so "played games only" above is wrong. Finding a stored GotSport row by match id, whatever its date, would prevent this leftover and the re-dated copies in "Stop the GotSport importer storing administrative 3-0s as played games, and copying them when GotSport re-dates a match", so the two share one fix.
- **Noted**: 2026-11-04

### Share one rollback-log helper across the exclude cleanups

- **Type**: plan
- **Category**: reliability
- **Where**: the inline log-then-update `--execute` blocks in `scripts/exclude_rescheduled_fixture_leftovers.py`, `scripts/exclude_unscored_fixture_twins.py`, `scripts/exclude_none_opponent_games.py`, `scripts/exclude_english_teams.py` and `scripts/reconcile_tgs_scores.py`; `new_log` / `write_log` in `scripts/apply_vetted_team_merges.py`
- **Why**: Five scripts carry the same block (they share the "already exists and is the only rollback record" message), and each rewrites its only rollback record with plain `write_text` in `finally`, so a hard kill mid-write can truncate it. `write_log` already swaps a temp file in with `os.replace`, and `scripts/exclude_merge_duplicate_games.py` uses it. Raised by a consistency review on 2026-11-04.
- **Noted**: 2026-11-04
- **Update (2026-11-09)**: `scripts/exclude_unplayed_forfeit_games.py` uses `new_log`/`write_log` but defaults its log to `data/backups/` (ignored by `data/*`) rather than the cwd, where the other scripts write a root `*.json` that is not ignored in a public repo; the shared helper should settle one location. It also carries its own `revert`, because `exclude_merge_duplicate_games.revert` parses a logged `score` as two ints (so cannot replay an unscored row) and treats every id sent as changed, where this one logs the ids each update returned.
- **Update (2026-11-12)**: The location should be the main checkout, not the checkout that holds the script. `LOG_DIR` in `exclude_unplayed_forfeit_games.py` is `Path(__file__).resolve().parent.parent / "data" / "backups"`, so a run from a linked worktree writes its only rollback record inside that worktree; it survives worktree removal only because `scripts/clean_merged_worktrees.py` copies ignored files to the main checkout's `data/backups/worktree-rescue/` first. The cwd-relative scripts have the same exposure. The main checkout is git's first `git worktree list --porcelain` entry. Raised by the consistency reviewer on the worktree-cleanup PR.

### Skip layout rows in the WA scraper's discover_flights

- **Type**: direct
- **Category**: reliability
- **Where**: `discover_flights` in `scripts/scrape_affinity_wa_tournament.py`
- **Why**: The WA scraper has its own copy of the loop fixed in `scripts/scrape_affinity_or_tournament.py`: the first schedule link in a layout row belongs to the first division, and the loop marks that flight seen before reading the label, so the division's real row is skipped. On 2026-11-05 both live WA lists had 3 layout rows, but their first divisions are U8 and U9, which `wa-scraper.yml`'s ages 10-19 loop never scrapes, so nothing is lost today. A list opening at U10 or older would lose that division. The fix is the same `row.find("table")` skip, plus wrapping the rows of the WA test's page in a layout table as on the live page.
- **Noted**: 2026-11-05

### Stop queueing a review row for a team the Affinity matcher then creates

- **Type**: plan
- **Category**: reliability
- **Where**: `GameHistoryMatcher._match_team` no-match branch in `src/models/game_matcher.py`, and `AffinityORGameMatcher._match_team` in `src/models/affinity_or_matcher.py`
- **Why**: The base method queues a `no_match` review row, then the Affinity override creates the team and an approved alias anyway. On 2026-11-05 all 674 pending `affinity_ut` rows had an approved alias, so the queue holds work that is already settled. A first Hawaii import would add one row per created team the same way.
- **Noted**: 2026-11-05

### Widen the provider pass's age/gender check so it lists every squad-name club

- **Type**: direct
- **Category**: reliability
- **Where**: `_AGE_OR_GENDER` and `has_age_or_gender_text` in `scripts/full_club_analysis.py`, read by `apply_provider_rules` for its `age_gender` listing
- **Why**: The pattern matches U12/BU12, G2015 and Boys/Girls, so it misses 2015B, 13B, 13U/B11U, B13, two-digit bands (07/08), "8th Grade" and "12s". Measured read-only on 2026-11-04: it flagged 681 live SincSports clubs where a squad-label pattern flagged 861, so the Monday review list undercounts. Keep the `PROVIDER_RULE_CODES` scoping: its Boys/Girls words flag real clubs elsewhere ("Bowie Boys and Girls Club").
- **Noted**: 2026-11-05

### Update a stored SincSports score when the site changes it

- **Type**: plan
- **Category**: reliability
- **Where**: `SCORE_CORRECTION_PROVIDERS` in `src/etl/enhanced_pipeline.py`
- **Why**: SincSports is not in that set, so a score the site changes after import stays wrong. Measured 2026-11-05: 4 of the 1,270 September games stored on 09-13/14 differ from a fresh capture. TGS has shown unrelated results replacing correct ones, so check whether SincSports needs the same hold before adding it.
- **Noted**: 2026-11-05

### Let a SincSports bundle import past an unpublished page

- **Type**: direct
- **Category**: dx
- **Where**: `load_bundle` and the `problems` refusal in `main` in `scripts/scrape_sincsports_tournament_schedule.py`
- **Why**: One "schedule not available yet" division page or one removed team page refuses the whole event, though dropping those pages loses no games. Three of October 2026's events needed them dropped by hand. Telling those pages apart from a challenge or error page is the part to get right.
- **Noted**: 2026-11-05

### Let the merge-duplicate cleanup see every provider's per-match id

- **Type**: plan
- **Category**: reliability
- **Where**: `_has_distinct_match_ids` in `scripts/exclude_merge_duplicate_games.py`
- **Why**: It answers True only for `playmetrics_tournament:` uids, while every provider in `SCHEDULE_ID_SUFFIX_PROVIDERS` now writes a per-match suffix. So two same-score meetings stored under two team rows that are later merged read as one match, and one can be hidden. Read from the code on 2026-11-05. No GitHub workflow names the script, but `scripts/team_cleanup/apply_stage.py` runs it with `--execute` after every merge batch, so the weekly cleanup reaches it unattended. `decide_team_merges.py` refuses a pair that both played on one day, so only a hand-promoted merge can create this shape. A fix has to compare the suffixes: the rows this script collapses always carry two uids, so testing the provider prefix alone would stop the cleanup. The docstring's "Only that provider mints a per-match discriminator" is out of date the same way.
- **Noted**: 2026-11-05

### Strip the club from SincSports team names before the distinction gate

- **Type**: plan
- **Category**: reliability
- **Where**: the `extract_distinctions(team_name)` call in `src/models/sincsports_matcher.py`; `Athletes2EventsGameMatcher._without_club` is the model
- **Why**: The gate reads the raw name, so club words left inside it read as squad marks and a real match is refused (`LR Rangers` against `Little Rock Rangers`). In October 2026's pre-map dry run, 153 proposed new teams looked like existing ones and this gate blocked 99 of them, against 42 blocked by club spelling. Each refusal becomes a duplicate team. Athletes2Events already strips the club from both sides.
- **Noted**: 2026-11-05

### Make the discovery and safety-net selectors follow a GotSport alias

- **Type**: plan
- **Category**: reliability
- **Where**: `find_discovery_teams` and `find_stale_teams` (SQL functions), called by `scripts/enqueue_discovery_teams.py` and `scripts/enqueue_safety_net.py`
- **Why**: Both filter on `teams.provider_id`, so a live row from another provider holding an approved GotSport alias never reaches them, though the drainer can serve it. Measured 2026-11-06: 4,825 such teams outside SincSports, 3,821 of them TGS, 1,686 not scraped in 90+ days or ever. SincSports rows are left out by owner decision, since SincSports does not work the way GotSport does. Needs a migration and the owner's OK.
- **Noted**: 2026-11-06

### Add a one-field-off pass to the squad-key scan

- **Type**: plan
- **Category**: feature
- **Where**: `pairing_key` and the pairing loop in `scripts/find_squad_key_duplicates.py`
- **Why**: The scan pairs inside one stored age group, so one squad filed one age apart can never pair, and that is the main shape after an import. A hand-built pass from the import's new rows on the same key, allowing stored age one step apart and a near club spelling or a differing state, supplied 175 of 247 candidates and 25 of 64 applied merges on the 2026-11-06 SincSports import. It exists only as a one-off outside the repo. Its pairs need the same-day clash test, since a club can field one birth year at two ages.
- **Noted**: 2026-11-06

### Match each Utah team at its own age so its two-age games import

- **Type**: plan
- **Category**: feature
- **Where**: `_board_from_team_names` and `_same_board` in `scripts/scrape_affinity_or_tournament.py`; `AffinityUTGameMatcher` in `src/models/affinity_ut_matcher.py`
- **Why**: Utah still holds a game between teams on two boards: 12 games across 8 flights in its 2026-11-02 weekly run (run 41481607693, read from its log). Hawaii and Georgia match each team at its own age through `AffinityStateLeagueMatcher._match_team`, which the owner approved for those two states only. Utah's names are read by `age_from_name`, and it has no `_own_board`.
- **Noted**: 2026-11-06

### Check the other Affinity leagues for same-day rematches

- **Type**: investigate
- **Category**: reliability
- **Where**: `SCHEDULE_ID_SUFFIX_PROVIDERS` in `src/models/game_matcher.py`; the `game_key` in `_validate_and_dedup` in `src/etl/enhanced_pipeline.py`
- **Why**: A provider outside that set keys a game on date and two teams, so the second game of a doubleheader is dropped with no count reporting it. Georgia joined before its first import after two doubleheaders appeared in its 389 games on 2026-11-06. Hawaii had none in 993 games that day; Oregon, Utah and Washington are not measured. Joining changes the uid of every stored game, so count the rematches first. Joining is not enough for a doubleheader with one home team: `_make_composite_key` and `idx_games_unique` hold no `schedule_id`, so two blank fixtures, or two games with one scoreline, still collapse to one row. Georgia's two swap home and away, so they stay two.
- **Noted**: 2026-11-06

### Find why the Kitman weekly run starts hours after its cron

- **Type**: investigate
- **Category**: reliability
- **Where**: the `schedule` trigger in `.github/workflows/mlsnext-kitman-scraper.yml`
- **Why**: Its cron is 05:45 UTC Monday and its comment says it runs before `calculate-rankings.yml`, but `gh run list` shows the last three scheduled runs created at 11:15 (10-19), 11:32 (10-26) and 13:49 UTC (11-02). Rankings start at 12:30 UTC, so on 11-02 the run started after them, and Monday's rankings can miss that week's MLS NEXT games.
- **Noted**: 2026-11-08

### Make team search ignore accents

- **Type**: plan
- **Category**: feature
- **Where**: `search_teams` in `supabase/migrations/20261012120000_server_side_team_search.sql`, `parseTeamSearchQuery` in `frontend/lib/teamSearchQuery.ts`
- **Why**: Checked on the live `/api/teams/search` 2026-11-08: "Inter Academy Yañez" returns nothing, and "Inter Academy Yanez" misses the 13/14B team named "A. Yañez" and returns only its 12/13B sibling, whose registered name happens to read "YANEZ". A parent typing a coach's name either way can fail to find their team. The function lowercases but does not fold accents, in the query or in the stored names.
- **Noted**: 2026-11-08

### Turn the team gender census into a repeatable job and check names with no gender in them

- **Type**: plan
- **Category**: reliability
- **Where**: `any_gender` in `scripts/fix_gender_from_registered_name.py`, a new script alongside it
- **Why**: The 2026-11-08 cleanup corrected 1,232 teams with one-off scripts that compared each team's name with GotSport's `display_gender` and its opponents' names. It could not see a wrong label on a name with no gender in it, such as "FC Dallas Blue", since the census starts from the name. Reading GotSport for all of those is a large paced job, so it needs a resume cache and a limit. `any_gender` also reads "2009B Girls" as boys, because a letter beats the word once `spelled_gender` declines the mixed name.
- **Noted**: 2026-11-08

### Re-check a provider link when GotSport hands the record to a squad of the other gender

- **Type**: investigate
- **Category**: reliability
- **Where**: `decide` in `scripts/reconcile_teams_with_gotsport.py`, `_match_by_provider_id` in `src/models/game_matcher.py`
- **Why**: On 2026-11-09 three rows held a GotSport record that GotSport later reassigned to a squad of the other gender (La Masia SD, Saints, DSC G2011), so the new squad's games kept landing on the old squad's row. The gender guards added that day act only when a link is made, and an existing direct link carries no gender check for team-schedule games, which carry no gender. `decide` already sees the disagreement (`gender` is in `REPORTED_FIELDS`); it logs it and withholds the rename, but never flags the link.
- **Noted**: 2026-11-09

### Read a team's gender with one grammar instead of seven

- **Type**: plan
- **Category**: reliability
- **Where**: `name_gender` and `stored_gender` in `src/utils/team_gender.py`; `read_label` in `src/tournaments/cohort_labels.py`; `spelled_gender` and `any_gender` in `scripts/fix_gender_from_registered_name.py`; `spelled_gender` in `scripts/decide_team_merges.py`; `stated_gender` in `scripts/find_cross_provider_duplicates.py`; `gender_from_name` in `scripts/fix_team_gender_from_name.py`; value normalizers `_gender` in `src/utils/gotsport_team_details.py`, `_to_gender_full` in `scripts/auto_match_unknown_opponents.py`, `_normalize_gender` in `scripts/due_diligence_unknown_opponents.py`
- **Why**: Seven name readers and four value normalizers answer the same question with different rules, so the link guards, intake and the cleanup scripts can disagree on one name. Checked 2026-11-09: `read_label` reads `U12F Select`, `U14 Men` and `Women U19` as gendered, which `name_gender` (the link guards' reader) does not, and the reverse for `2009B Girls`, where the owner's word-beats-letter rule (2026-11-08) says girls. A review counted about 100 live names of the first kind (unverified here); a guard gets no reading from them. Folding needs the owner's call on Men/Women and M/F letters, and a replay of live names through both readers first. IMP-275 covers only the scraper's division reader.
- **Noted**: 2026-11-09

### Skip a B/G twin in the provider matchers' own candidate searches too

- **Type**: direct
- **Category**: reliability
- **Where**: the overriding `_fuzzy_match_team` loops in `src/models/tgs_matcher.py`, `sincsports_matcher.py`, `playmetrics_matcher.py`, `affinity_wa_matcher.py`, `affinity_or_matcher.py`, `athletes2events_matcher.py` (whose loop is `_fuzzy_match_once`) and `soccereventsgroup_matcher.py`; the skip to copy is in `GameHistoryMatcher._fuzzy_match_team` (`src/models/game_matcher.py`)
- **Why**: Checked 2026-11-09: none of the seven calls `super()._fuzzy_match_team` or reads a name's gender, so the twin skip added on `fix/stop-opposite-gender-record-links` covers the base search only. A review reproduced the cost: a boys-named twin stored under the record's gender, listed before the right girls row, wins TGS's search, the accept-point guard holds it, and TGS's create-on-unmatched fallback inserts a duplicate team instead of linking the right row. It needs a self-contradicting twin; the review estimated about 30 live rows (unverified). Owner chose to defer it, 2026-11-09.
- **Noted**: 2026-11-09
- **Update (2026-11-12)**: TGS's search now also skips a wrong birth year in its loop (`birth_years_conflict`), reads live rows only, and reads the whole age group in a fixed order (`TGSGameMatcher._cohort`) where it used to take an unordered `.limit(2000)`. Checked 2026-11-12: none of the other six loops calls `birth_years_conflict`, and SincSports still caps its age-group read at `.limit(2000)`, so carry all three into a shared candidate loop on `GameHistoryMatcher` rather than the twin skip alone. TGS creates in `scripts/extract_and_import_tgs_teams.py` now, never at import, but the cost above is unchanged: a held twin still leaves the id a new team.

### Store a TGS-created team under the gender its name states, not its division's

- **Type**: plan
- **Category**: reliability
- **Where**: `_create_new_tgs_team` in `src/models/tgs_matcher.py`, which sets `gender_normalized` from the game's `gender` argument (the division's)
- **Why**: Seen in a dry-run smoke test on `fix/stop-opposite-gender-record-links`, 2026-11-09: a record whose name carries a G on its birth year, imported from a boys division, is now held off the boys row it matched, and TGS then creates its own team for it, stored Male while its name says girls. That beats the old outcome (its games fused onto the boys row), but the new row lands on the boys board. The owner's rule (2026-11-08) is that a name stating a gender settles it; writing a gender from the name at creation is a value write, which that branch's guards deliberately avoid, so it needs the owner's call.
- **Noted**: 2026-11-09
- **Update (2026-11-11)**: This location is now the whole of TGS team creation. The weekly pre-create step used to insert teams itself and never reached `_create_new_tgs_team`; it now creates through `TGSGameMatcher.create_team`, which calls it. Gender is still the division's.

### Roster-pass matching skips an exact-name team when the club is abbreviated and the name has a nickname

- **Type**: plan
- **Category**: reliability
- **Where**: the club gate in `Athletes2EventsGameMatcher._fuzzy_match_once` (`src/models/athletes2events_matcher.py`), inherited by `TourneyCentralGameMatcher`, `DemosphereGameMatcher` and `HtgSportsGameMatcher`
- **Why**: `club_from_team_name` takes the words before the first age token, so the stored `SPORTING BV Real Madrid 16/17` reads club `SPORTING BV Real Madrid`; its `club_name` is `Sporting Blue Valley`; neither equals HTG's `SPORTING BV`, so the existing team is skipped and a duplicate is created. Measured 2026-11-09 on the two Heartland HTG events: 4 of 274 would-be new teams had an existing team of the same name (one with its words reordered, `North Surf ECNL RL B2013/14`, was left to be created), and two more a near-identical one (`SPORTING BV Academy 15`, `SPORTING BV Pre-NAL 15`). Accepting a stored name that starts with a 2+-word provider club linked only 6 more and sent 18 weak reviews pairing different Sporting BV nickname squads, so that variant is not the fix; five of these teams were linked by hand with `manual` aliases instead.
- **Noted**: 2026-11-09
- **Update (2026-12-01)**: Athletes2Events shows it too. Event 183's guarded dry run created `Fire FC Premier 09G` (u19 Female UT) and `Cal Magic N1 B2010/11 East (CA)` (u16 Male CA) although live rows carry exactly those names on the same board and state, filed under the longer clubs `Fire FC Utah` and `California Magic Soccer Club`.

### Pin that a roster-pass provider's pipeline branch never builds a team-creating matcher

- **Type**: direct
- **Category**: testing
- **Where**: `test_pipeline_builds_each_providers_own_matcher` in `tests/unit/test_provider_matcher_dry_run.py`; the roster-pass branches (`tourneycentral`, `demosphere`, `htgsports`, `yssl`, `athletes2events`, `soccereventsgroup`) of `EnhancedETLPipeline._ensure_initialized` in `src/etl/enhanced_pipeline.py`
- **Why**: The test checks only the class name, and no test reads `registration_mode` off a pipeline branch. A review mutation on 2026-11-09 added `registration_mode=True` to the `htgsports` branch, and the dry-run, birth-year and HTG suites stayed green. That would let a game import create teams that only the roster pass should create, for every roster-pass provider. Assert the branch passes no `registration_mode` for each provider in `REGISTRATION_MATCHERS`.
- **Noted**: 2026-11-09

### Un-hide a hidden game when its provider restores it with a real score

- **Type**: investigate
- **Category**: reliability
- **Where**: `apply_score_correction` in `src/etl/game_corrections.py` and the `apply_game_correction` function in `supabase/migrations/20240201000001_add_game_corrections.sql`
- **Why**: On 2026-11-09 the owner hid 9 `mlsnext_kitman` 0-0 games as suspected placeholders (undo log `C:\PitchRank\data\backups\hide_kitman_redated_zero_zero_2026-11-09.json`). If Kitman moves one back to its original date with a real score, the importer finds the stored row by uid and corrects its score, but `apply_game_correction` updates only the score, date and teams and never `is_excluded`, so the real result stays hidden and never counts. Read in the code; not run and not seen live.
- **Noted**: 2026-11-09

### Stop the GotSport importer storing administrative 3-0s as played games, and copying them when GotSport re-dates a match

- **Type**: plan
- **Category**: reliability
- **Where**: `GotSportScraper.scrape_team_games`, `_parse_api_match` and `_repeat_day_match_ids` in `src/scrapers/gotsport.py`; `GameHistoryMatcher.generate_game_uid` in `src/models/game_matcher.py`; the past-dated no-score skip in `EnhancedETLPipeline._validate_and_dedup` in `src/etl/enhanced_pipeline.py`
- **Why**: GotSport records a team's whole league schedule as 3-0s on a placeholder date, or a 3-0 weeks before kickoff, with no structured status field, and moves those matches between dates. Its free-text `description` sometimes gives the reason or a move (`Away team does not have enough players (ML)`, `9/20 rain out ER`; 85 of 2,366 matches in the 2026-11-09 sample), and `_parse_api_match` drops it, so it is a candidate signal the importer never sees. `scrape_team_games` keeps GotSport's match `id` only for same-day rematches, as a suffix after the date, and the uid is provider + date + team pair, so each move saves a new row and the old one stays (Supra United FC N1 B2012/13 Burciaga had 9 losses counted twice); a result GotSport later removes stays stored, because a past-dated unscored row is skipped at validation. `scripts/exclude_unplayed_forfeit_games.py` cleans the stored rows; nothing stops new ones. Finding the stored row by match id, whatever its date, is also the prevention the open entry "Stop a rescheduled GotSport game leaving its original-date fixture behind" defers, so the two share one fix. Two places in code say the `past=true` feed returns played games only, but past-dated unscored matches come back too (GotSport match 26961639): the comment above the request in `GotSportScraper.scrape_team_games` and the docstring of `scripts/exclude_rescheduled_fixture_leftovers.py`. Found 2026-11-09 on National 1 League event 54028.
- **Noted**: 2026-11-09
- **Update (2026-11-23)**: A re-dated real result is stored twice too, not only a 3-0 (reproduced offline by the peer review of `fix/gotsport-scrape-window`: same teams and 2-1 one day earlier gave a new insert candidate; not re-run here). Since that branch, the drainer, Clear Queue and manual scrapes all re-read from Aug 1, so a move anywhere in the season reaches the importer.

### Keep a team name's gender letter when the name cleanup rewrites its age token

- **Type**: plan
- **Category**: reliability
- **Where**: `normalize_team_name` in `scripts/normalize_team_names.py` (its docstring: "Gender words stripped EVERYWHERE (B/G in age tokens normalized, standalone words removed)")
- **Why**: Rewriting `17G`/`18B` to `2017`/`2018` deletes the only gender marker many names carry, so every name-based gender check (`src/utils/team_gender.name_gender`, the weekly gate) goes blind to the row. On 2026-11-10, 33 Texas rows stored the wrong gender while `team_name_original` still held the letter (`FC Dallas Garcia 17G` -> `FC Dallas Garcia 2017`, stored Male, all 15 opponents girls).
- **Noted**: 2026-11-10

### Ship a batch runner for fused-row splits with the splitting skill

- **Type**: plan
- **Category**: dx
- **Where**: `.claude/skills/splitting-fused-provider-ids/scripts/` (`split_provider_ids.py`, `list_id_games.py`, `move_game_sides.py` are per-id)
- **Why**: Splitting 84 rows on 2026-11-10 took about 370 script runs, driven by a throwaway plan-file runner: per row a guarded rename and age fix, an optional merge revert, then per moving record split -> list -> move, excluding the unscored fixtures the move skips, resumable with `--rows`/`--skip` after a mid-run kill. Committing it (with a dry run and a verifier that checks self-play, leftover records and moved sides from the database) would make the next state's cleanup repeatable.
- **Noted**: 2026-11-10

### Stop the PlayMetrics tournament matcher creating a copy of a team whose club PlayMetrics spells differently, and pin the tournament scraper's age rules with tests

- **Type**: plan
- **Category**: reliability
- **Where**: `PlayMetricsGameMatcher._fuzzy_match_team` (the Stage 1 `are_same_club` gate at `MATCHING_CONFIG["affinity_club_similarity_threshold"]`) and `_match_team`'s create-on-no-match in `src/models/playmetrics_matcher.py`; `derive_division_age_group` and the `min_age` fallback in `scrape_division` in `scripts/scrape_playmetrics_tournament.py`
- **Why**: On the unscoped `playmetrics_tournament` path the club gate is the load-bearing check, and `are_same_club(..., threshold=0.9)` returns False for `RASA - AFC Union` vs `AFC Union`, `Forward Madison FC Youth` vs `Forward Madison FC` and `Rush Wisconsin Southeast` vs `RUSH WI Southeast` (run 2026-11-10). So a team with an identical name is dropped before scoring and auto-created, and a candidate scoring 0.75-0.90 is queued for review and created anyway. The Harvest Classic import of 2026-11-10 created 103 teams, about half of them copies (15 exact-name, 34 near-name), merged by hand; 8 AFC Union copies came from an earlier PlayMetrics tournament import on 2026-10-05. No test imports `scrape_playmetrics_tournament` and no matcher test covers either copy path, so the scraper-patterns skill's description of both can go stale unnoticed.
- **Noted**: 2026-11-10
- **Update (2026-11-12)**: The matcher half is done; `.turbo/plans/playmetrics-tournament-copies.md` records it. `STORED_CLUB_NAMES` files the four PlayMetrics spellings under PitchRank's club names, and the tournament flow now holds a likely match (0.75-0.90, or one a birth-year, U19 or gender guard sent to review) instead of creating it; the weekly league import still creates, by the owner's choice. A candidate whose name states a birth year outside the other name's U-age band is refused, which stopped a coin-flip link of `AFC Union U10G Red` to the U9 row `AFC Union G 2018 Red`. These paths are pinned in `tests/unit/test_playmetrics_matcher_row_state.py` and `tests/unit/test_playmetrics_matcher_fuzzy.py`. Replaying the 46 tournament rows the Harvest Classic cleanup merged (from the imports of 2026-11-10 and 2026-10-05) against the live pools, scoring with `rapidfuzz` as the local import of 2026-11-10 did, linked 19 to the right team, held 19 and created 8, with none linked to a wrong team; `main` before this change created 45 of the 46. With `difflib`, which the import workflow uses, the branch linked 35, held 3 and created 8, against `main`'s 29 created. A same-day follow-up (one spelling for grey and gray, club initials without their code words) brought that replay to 6 created under both scorers, all PSG Academy Chicago rows the tier gate refuses. Still open: pinning the tournament scraper's age rules with tests.

### Link the unlinked games of an unknown opponent that already has an alias or team row

- **Type**: plan
- **Category**: reliability
- **Where**: `create_team_and_alias` and the `args.execute` branch of `main` in `scripts/discover_teams_from_opponents.py` (`backfill_games` runs only for `created`)
- **Why**: An `exists_alias` / `exists_team` row returns without linking the games that made it an unknown opponent, so they reappear in every export and never count in the rankings. Run 42919277448 (2026-11-10) reported 100 `exists_alias` rows. Linking needs the same gender/age caution the importer applies, since the existing alias may point at another squad. Owner approved a follow-up PR on 2026-11-10.
- **Noted**: 2026-11-10

### Keep excluded teams out of the scheduled scrape queue

- **Type**: plan
- **Category**: performance
- **Where**: `find_stale_teams` and `find_discovery_teams` (SQL functions) and `scripts/enqueue_active_teams.py`
- **Why**: None of them reads `team_ranking_exclusions`, so excluded teams (English clubs, coed teams) keep being queued from a fixed-N daily budget. Measured 2026-11-10: 601 excluded teams were scraped 1,622 times in the previous 30 days, about 54 scrapes a day that ranked teams did not get. Needs a migration; owner approved a follow-up PR on 2026-11-10.
- **Noted**: 2026-11-10

### Fix the Due Diligence Review filter that should hide already-rejected records

- **Type**: direct
- **Category**: reliability
- **Where**: the "already processed" filter in the `🛡️ Due Diligence Review` section of `dashboard.py`
- **Why**: It filters `team_match_review_queue` on `review_status`, but that table's column is `status` (checked 2026-11-10), so the query raises, the bare `except: pass` swallows it, and a record a reviewer rejected is shown again on every load.
- **Noted**: 2026-11-10

### Decide whether discovery should create a team GotSport has no record of

- **Type**: plan
- **Category**: reliability
- **Where**: `_build_team_metadata` and the create path of `main` in `scripts/discover_teams_from_opponents.py`
- **Why**: A 404 is cached as an answer, so discovery creates the team from the match report as-is. When the export's lookup also 404'd, auto_match hands over the placeholder `unknown_<pid>` and the opponent's age group and gender, which is the shape of the 2026-11-10 incident on a smaller population; the backfill job then reports these as "gone from GotSport" and never names them.
- **Noted**: 2026-11-10
- **Update (2026-11-20)**: auto_match's fallback name is now "Unknown team", which discovery stores in place of `unknown_<pid>` (branch `fix/placeholder-team-names`); the 404 path is unchanged.

### Upload the export's detail CSV the workflow names

- **Type**: direct
- **Category**: dx
- **Where**: the `Export unknown opponents` step's `detail_csv` output in `.github/workflows/unknown-opponent-hygiene-weekly.yml`
- **Why**: The step records `detail_csv=${PREFIX}_details.csv` while `export_unknown_opponents.py` writes `${prefix}_games.csv`, so the per-game detail file is never in the run's artifacts.
- **Noted**: 2026-11-10

### Decode Affinity WA pages as UTF-8

- **Type**: direct
- **Category**: reliability
- **Where**: `_fetch` in `scripts/scrape_affinity_wa_tournament.py`
- **Why**: It returns `r.text`, and Sports Affinity pages answer `Content-Type: text/html` with no charset, so `requests` decodes them as ISO-8859-1 and a non-ASCII team name would arrive garbled. The OR scraper's `_fetch` sets UTF-8 when no charset is declared (pinned by `TestPageDecoding` in `tests/unit/test_scrape_affinity_or.py`); WA keeps its own copy. 0 of the 879 `affinity_wa` teams have a non-ASCII name (queried 2026-11-11), so nothing is garbled yet.
- **Noted**: 2026-11-11

### Give unranked teams a report card, or at least record the attempt

- **Type**: plan
- **Category**: feature
- **Where**: `POST` in `frontend/app/api/reports/team-card/route.ts` (the `rank_in_cohort_final == null` early return); the picker is `ScopedTeamSelector` via `/api/teams/search`
- **Why**: The picker offers every team, but a team without a published rank gets "Not enough ranking data" and no `report_card_leads` row, so how often a parent hits it is unknown. About 27% of teams on the board age groups had a published rank on 2026-11-11. Either log the refused attempt, or send a basic card (record and last 5 games, "not enough games to rank yet").
- **Noted**: 2026-11-11

### Make get_team_state_rank match state_rankings_view

- **Type**: plan
- **Category**: reliability
- **Where**: `get_team_state_rank` (newest definition in `supabase/migrations/20260404000001_update_views_use_rank_final.sql`), read by `fetchStateRank` in `frontend/app/api/reports/team-card/route.ts` and by `api.getTeam`
- **Why**: It reads `rankings_full.state_code` and counts Active rows without joining `teams`, so deprecated teams still holding an Active rank count above the team (21 such rows when counted on 2026-11-11), and a team with no state is ranked among its cohort's other stateless teams, which the ranking run stores as `'UNKNOWN'`. `state_rankings_view` reads `teams.state_code` and excludes both. Both callers use it only when the view returns no row, and both hide the state rank when the team has no state.
- **Noted**: 2026-11-11

### Use one rank-percent and rank-movement wording across the site

- **Type**: direct
- **Category**: readability
- **Where**: `cohortStats.percentile` in `frontend/app/api/insights/[teamId]/route.ts` and `topPct` in `frontend/lib/insights/persona.ts`; the rank-change tooltip in `frontend/components/RankingsTable.tsx`; `topPercent` and `formatRankMovement` in `frontend/lib/reports/report-card.ts`
- **Why**: The insights path rounds teams-below to the nearest percent and subtracts from 100, so #20 of 5,578 reads "top 0%" while the report card's `topPercent` says "Top 1%". The rankings tooltip writes "Up 1 spots"; `formatRankMovement` already handles the singular.
- **Noted**: 2026-11-11

### Record the upgrade source separately from the team being upgraded for

- **Type**: plan
- **Category**: feature
- **Where**: `source` in `frontend/app/upgrade/page.tsx` (`searchParams.get('next') || searchParams.get('source')`); `reportCardUpgradeUrl` in `frontend/lib/reports/report-card.ts`
- **Why**: A report-card trial link carries `next=/teams/<id>` plus `utm_source=report-card`, and the page records `source` from `next` first, so the internal upgrade-source events cannot tell it from a paywall tap on that team. GA4's session source does separate them.
- **Noted**: 2026-11-11

### Build the subscriptions dashboard's status-list union once, keyed by id

- **Type**: direct
- **Category**: reliability
- **Where**: `getSubscriptionMetrics` in `frontend/lib/admin/subscription-metrics.ts` (`mrrSubs`, `billedSubs`, the `computeLeadToTrial` call)
- **Why**: The status lists are fetched in parallel, so a subscription whose status changes between two fetches (a failed renewal moving it from active to past_due) can come back in both. `mrrSubs` and `billedSubs` concatenate the lists without de-duplicating, so `computeMrr` / `computeMrrGrowth` count that price twice for one page view; a refresh clears it. The trials-by-month union (`everySub`) already keys by id. The Lead → Trial input also leaves out `unpaid` and has no availability flag, although `computeLeadToTrial`'s docstring says its four lists cover every bucket a trialer can reach. Building one id-keyed union and deriving all three from it gives the page a single definition.
- **Noted**: 2026-11-11

### Colour RankHistoryChart's axis ticks through the tick prop

- **Type**: direct
- **Category**: readability
- **Where**: `RankHistoryChart` in `frontend/components/RankHistoryChart.tsx` (the `XAxis` and `YAxis` props)
- **Why**: Both axes set `className="fill-muted-foreground"`, which never reaches the tick text in Recharts 3.8.1: the labels render outside the axis `<g>` and take their fill from the `tick` prop, so they draw in the default `#666`. Seen on `TrialsByMonthChart` this session, where tick text read `fill="#666"` until the colour moved to `tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}`, after which it computed to the muted token. Cosmetic: the two greys are close and the site has no dark theme.
- **Noted**: 2026-11-11

### Stop the U8 and U9 national age pages linking to boards that do not exist

- **Type**: direct
- **Category**: reliability
- **Where**: `VALID_AGE_GROUPS` (built from `AGE_GROUPS_ALL`) and the state board links in `AgeGroupPage` in `frontend/app/rankings/age/[ageGroup]/page.tsx`
- **Why**: The board route accepts only `AGE_GROUPS` (U10-U17 and U19), so every `/rankings/{state}/u8|u9/{gender}` link these pages render is a 404. On the local dev server 2026-11-11, `/rankings/age/u8` returned 200 with 52 distinct U8 board links, and `/rankings/national/u8/male` returned 404. PitchRank deliberately boards no U8/U9 teams, so either drop u8/u9 from the page's list (they then 404 like other non-boards) or stop rendering board links on them.
- **Noted**: 2026-11-11

### Drop the unsourced college-recruiting percentages from the older state guides

- **Type**: direct
- **Category**: docs
- **Where**: the Division I/II recruiting bullets in `frontend/content/blog/*-youth-soccer-rankings-guide.mdx` (under "Rankings by Division", or "The Honest Truth About … College Recruiting" in the Arizona, Colorado, Michigan and Pennsylvania guides) and the on-page FAQ answers that repeat them; the matching `BLOG_FAQS` answers in `frontend/lib/blog-faqs.ts`; the California and Texas posts in `frontend/content/blog-posts.tsx`
- **Why**: 28 state guides say Division I coaches notice teams in the "top 5% nationally", and all 28 also give "Top 15–20%" for Division II (22 written with an en dash, 6 with a hyphen); 16 of them repeat the claim in an on-page FAQ answer, with 6 "top 5%" mentions in `blog-faqs.ts` and 2 "top 5%" plus 2 "top 15-20%" in `blog-posts.tsx` (counted 2026-11-11). No source was found for either figure. The Wisconsin and Iowa guides (2026-11-11) say "A strong national rank helps a team get noticed, but coaches recruit individual players" instead; the owner chose to fix the older pages in a separate sweep. IMP-247 and IMP-294 sweep the same guides, so one change could close all three.
- **Noted**: 2026-11-11

### Make pr_wait.py stop and say so when the PR conflicts with main

- **Type**: direct
- **Category**: dx
- **Where**: `main` in `scripts/pr_wait.py` (the check-polling loop)
- **Why**: GitHub runs no `ci.yml` `pull_request` checks while a PR is `CONFLICTING`, but the script never reads `mergeable`, so on 2026-11-11 it spent the whole Codex window on PR #1429 printing "waiting on … Frontend Format, Frontend Lint …" for checks that could not start; the cause was a `.turbo/improvements.md` conflict with main. Reading `gh pr view --json mergeable,mergeStateStatus` at start and on each poll, and exiting with "conflicts with main, merge origin/main first", would surface it in seconds.
- **Noted**: 2026-11-11

### Reword the older state guides' opponent-state shares as "against out-of-state teams"

- **Type**: direct
- **Category**: docs
- **Where**: the out-of-state section and its FAQ answer in `frontend/content/blog/{kansas,oregon,south-carolina,tennessee,utah}-youth-soccer-rankings-guide.mdx`, and the matching `BLOG_FAQS` answers in `frontend/lib/blog-faqs.ts`
- **Why**: These five guides write "Across/Of the N games … X% were against", tying a share of each team's own games to the distinct-game count, and the Kansas guide also says "Wichita plays mostly at home" for what is opponent-state data, not venue (both confirmed by grep 2026-11-11). The seo skill's State Guide step 2 now prescribes "counting each team's own games" and "against out-of-state teams". Unverified: whether those older figures were computed per team's own games, so re-derive before rewording.
- **Noted**: 2026-11-11

### Warn when a Bash command patches files through a `python - <<` heredoc

- **Type**: plan
- **Category**: dx
- **Where**: `.claude/hooks/git-guard.sh` (the PreToolUse Bash hook wired in `.claude/settings.json`), or a new Bash advisory beside `replace_all_check.py`
- **Why**: Patching files through a heredoc'd Python script is a standing don't, and it keeps recurring. On 2026-11-12 a 118-line `python - <<'PYEOF'` script whose prose held apostrophes failed before running with "unexpected EOF while looking for matching `''`", so nothing was written, and later patches in the same session used the same form. A warning at the call would catch what a written rule has not. It should advise (write the script to a file and run it by path, or use the edit tools) rather than block.
- **Noted**: 2026-11-12

### Check whether re-running a red TGS chain link's failed jobs dispatches the next link twice

- **Type**: investigate
- **Category**: reliability
- **Where**: `.github/workflows/tgs-event-scrape-import.yml`: the `finalize` job's `gh workflow run tgs-event-scrape-import.yml` dispatch step, and the `import` job's `needs: [prepare, match-teams]`
- **Why**: Verified from the workflow on origin/main (2026-11-12): a link whose `match-teams` job fails still imports and dispatches its successor, then ends red; `import` needs `match-teams`, and `finalize` needs `import`. Per GitHub's re-run documentation as a reviewer read it (unverified here), "Re-run failed jobs" also re-runs the jobs that depend on the failed ones, so `finalize` would run again with the original `chain_next=true` input and start a second copy of the rest of the chain. Until this is settled, recover a red link by dispatching its range by hand without `chain_next`.
- **Noted**: 2026-11-12

### TGS chain hand-offs cancel a manual run queued behind the running link

- **Type**: plan
- **Category**: reliability
- **Where**: the workflow-level `concurrency:` block and the finalize step "Dispatch next chain link" in `.github/workflows/tgs-event-scrape-import.yml`
- **Why**: GitHub keeps one pending run per concurrency group and cancels it when another run queues, so each chain hand-off (`gh workflow run` for the next link) silently cancels a manual TGS run waiting behind the running link, while the block's comment describes a queue that protects manual backfills. On 2026-11-02 manual run 41499950685 (4306-4319) was created at 18:22:27 while link 4301-4600 ran 18:15:38-18:28:33, and survived only because that link was then the last; now that it dispatches 4601-4900, the same run would be cancelled. GitHub's workflow syntax reference documents the fix (checked 2026-11-11): `queue: max` lets up to 100 runs wait in the group, and is refused only alongside `cancel-in-progress: true`, which this workflow does not set.
- **Noted**: 2026-11-11

### Give the CI jobs a time limit

- **Type**: direct
- **Category**: reliability
- **Where**: every job in `.github/workflows/ci.yml`, longest-running first: `python-test-linux` and `matchbalance-windows-export-test`
- **Why**: No job in `ci.yml` sets `timeout-minutes`, and pytest-timeout is not installed (checked 2026-11-11), so a test that hangs, such as a subprocess with no timeout or an unbounded loop, holds the merge gate until GitHub's 360-minute job default. Found while reviewing `tests/unit/test_tgs_workflow_chain.py`, whose first draft walked the chain with no bound.
- **Noted**: 2026-11-11

### Skip AthleteOne test and QA events in the TGS scrape

- **Type**: plan
- **Category**: reliability
- **Where**: `scrape_event` in `scripts/scrape_tgs_event.py`, and the TGS teams those events created
- **Why**: Nothing filters test events, so they import as real games. Read 2026-11-11: 46 live TGS teams carry test names (two sets ending `TEST 1` to `TEST 7`), 12 of them in `rankings_full`, with 21 live games from events including 4258 "Athlete One Test" and 4423 "QA ECNL 2026-27 League"; almost all of those games are test team against test team. Skip an event whose name marks it as a test or QA event, then exclude the existing rows.
- **Noted**: 2026-11-11

### Keep coed TGS teams out of the boards

- **Type**: plan
- **Category**: reliability
- **Where**: `extract_gender` in `scripts/scrape_tgs_event.py`
- **Why**: The owner ranks no coed teams, and nothing on the TGS path reads "Coed": a coed division's teams are filed under the division's gender. Read 2026-11-11: 5 live TGS teams carry coed names (`2015-19 Coed Montgomery Arsenal` and its siblings, `I Love Cheese - Coed`), all stored Male and none ranked yet.
- **Noted**: 2026-11-11

### Make an empty TGS scrape fail instead of reading as a quiet week

- **Type**: plan
- **Category**: reliability
- **Where**: `get_event_nav`, `get_event_details`, `get_flight_division` and `get_games_for_flight` in `scripts/scrape_tgs_event.py`; the "Find scraped CSV file" step in `.github/workflows/tgs-event-scrape-import.yml`
- **Why**: Each fetcher swallows its exceptions and non-200 answers, `write_output` writes a header-only CSV, and the workflow skips the import on 0 games, so an AthleteOne outage or block runs green across the whole chain. Count failed requests and fail the run when a link that normally finds games finds none.
- **Noted**: 2026-11-11

### Correct four stale TGS workflow comments without changing the code they describe

- **Type**: direct
- **Category**: docs
- **Where**: in `.github/workflows/tgs-event-scrape-import.yml`, the "Drop import marker" step comment, the finalize job's `permissions:` comment, the `schedule:` comment's MDT line, and the `SHARD_THRESHOLD` comment with its echo above the scrape job's `timeout-minutes`
- **Why**: The marker comment says its gate matches Import Games exactly, but the marker steps lack the `AGE_ROLLOVER_FREEZE` condition. The final-link alarm reads that marker through `any_imported`, so adding the freeze gate to match the comment would silence the alarm during a rollover freeze: fix the comment, not the gate. The permissions comment says `contents: read` is declared so the actions scope "doesn't widen the rest of the token", but naming any scope sets every unnamed one to `none` (GitHub's workflow syntax reference, checked 2026-11-11), so `contents: read` is what keeps checkout working. The MDT line puts the run at 5:30 AM UTC, but the cron is fixed at `30 6 * * 1`, so under daylight time it starts 12:30 AM Monday MDT. The `SHARD_THRESHOLD` comment calls the scheduled run single-shard at about 100 events, but the 3400-3550 seed is 151 events, at the 150 threshold, so every scheduled link is sharded.
- **Noted**: 2026-11-11

### Clear the stale TGS review-queue rows

- **Type**: direct
- **Category**: reliability
- **Where**: `team_match_review_queue` rows with `provider_id = 'tgs'` and `status = 'pending'`
- **Why**: Read 2026-11-11: 29 TGS rows are pending, and all 19 queued since 2026-09-28 name a TGS id that already has an approved alias, because the old `TGSGameMatcher._match_team` queued an uncertain match and created a team anyway. It no longer writes review rows, so these are the last; reject them with the reason recorded.
- **Noted**: 2026-11-11

### Tighten the TGS club check where a name match reads the whole age group

- **Type**: investigate
- **Category**: reliability
- **Where**: `TGSGameMatcher._fuzzy_match_team` and `_calculate_match_score` in `src/models/tgs_matcher.py`
- **Why**: Measured 2026-11-11, `_calculate_match_score` gives `Cascadia Premier SC B16/17` 0.951 against `Cascade Premier Soccer Club - B16/17`, above the 0.91 link bar, for another club. A replay of the match step over the 1,138 TGS teams later merged into GotSport teams gave 505 links to the merged team, 627 creates and 6 links elsewhere, about 3 of them wrong: `Houston Dutch Lions FC - 2017 Elite` to the club's `U9 Elite`, `Capital FC G12 Black N1` to `G2011/12 Black` where the merge chose `G2012/13`, and `2014B Black` to `U12 Boys Black`. Check the club gate first where the club query finds nothing and the whole age group is searched. The opposite case misses links: once the club query returns any row the age group is never read, so a club pool with no row above the bar, or whose best is already claimed, ends the search, and TGS's `No Club Selection` placeholder is queried as if it were a club, pooling every placeholder team of the age group.
- **Noted**: 2026-11-11

### Stop provider matchers turning a failed search read into a new team

- **Type**: plan
- **Category**: reliability
- **Where**: `_fuzzy_match_team` in `src/models/sincsports_matcher.py`, `playmetrics_matcher.py`, `affinity_wa_matcher.py` and `affinity_or_matcher.py` (inherited by the UT, HI and GA matchers), and the `_match_team` create branch each one feeds
- **Why**: Each search wraps its reads in `except Exception: ... return None`, and its `_match_team` creates a team whenever the base match comes back unmatched (checked 2026-11-12), so one transient read error (a timed-out club or cohort read) leaves a permanent duplicate carrying the provider id, which only the weekly merges can fold. TGS's match step fixed the same shape on 2026-11-12: its search raises, the caller records that one team as an error and writes nothing, and the base gender guard's `unreadable_row_is_conflict` switch lets a subclass raise instead of holding.
- **Noted**: 2026-11-12

### Keep the Illinois FC Stars rule out of the no-state pass

- **Type**: direct
- **Category**: reliability
- **Where**: the IL `("exact", "FC Stars")` entry of `CLUB_CANONICAL_OVERRIDES`, `STATE_ONLY_PATTERNS` and `analyze_no_state_teams` in `scripts/full_club_analysis.py`
- **Why**: `("exact", "fc stars")` is not in `STATE_ONLY_PATTERNS`, and no other state has an exact "FC Stars" pattern, so `analyze_no_state_teams` treats the IL entry as safe everywhere: called on a stateless "FC Stars" team it returns a `CANONICAL_NO_STATE` fix to "FC Stars (IL)" (checked 2026-11-12). The comments beside the NH and NY entries say such teams are mostly New Hampshire or Massachusetts sides. Latent: none of the 354 live "FC Stars" teams lacked a state on 2026-11-12. Fix by adding the pattern to `STATE_ONLY_PATTERNS`, or by moving the entry into `SPELLING_GROUP_OVERRIDES`.
- **Noted**: 2026-11-12

### Treat Grey and Gray as one colour in the other matchers' squad gates

- **Type**: plan
- **Category**: reliability
- **Where**: the `extract_distinctions(...)["colors"]` comparisons in `GameHistoryMatcher` (`src/models/game_matcher.py`), `SincSportsGameMatcher` (`src/models/sincsports_matcher.py`), `TGSGameMatcher` (`src/models/tgs_matcher.py`), `squad_marks` in `src/models/tournament_name_gates.py` (Soccer Events Group, Athletes2Events, and Tourney Central through it) and the fuzzy-merge gate `should_skip_pair` in `scripts/_team_distinction.py`, which reads its own `TEAM_COLORS`; `COLOR_SPELLINGS` in `src/models/playmetrics_matcher.py` is the PlayMetrics-only fold, and `SPELLING` in `scripts/find_squad_key_duplicates.py` folds the other way (`grey` to `gray`)
- **Why**: Those gates still read Grey and Gray as different squads, so a provider row spelled one way is refused against a stored team spelled the other and creates a copy, and the fuzzy-merge refusal keeps such a pair apart. Live names use both: 876 teams carry the word Gray and 1,186 Grey (counted 2026-11-12). Fold in each gate's comparison, not inside `src/utils/team_name_utils.extract_distinctions`, whose output `resolve_distinction` stores as `teams.distinction`. It changes which teams those providers link to, so replay their past copies first.
- **Noted**: 2026-11-12

### Let U-age-named opponents that agree on distance fire the age review's far-from-name hold

- **Type**: plan
- **Category**: reliability
- **Where**: the opponent-witness loop in `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py` that fills `band_c` and `year_ws` through `Reader.band` and `Reader.single_year`, and the `decisive` helper and `far` test there that set `held_opponents_far_from_name`
- **Why**: The review proposed moving `CVSC 15/16B Gray` (TGS, stored u15) to u11 at group 2, reading its name as a 2015/16 band. Its club writes U-age spans (`CVSC 17/19B` is its U17-19 team), and all 3 of its September games were against U14/U15 boys. The hold did not fire. Run through the script's own `Reader` on 2026-11-13, only `FC United Iowa ECNL RL B2012/13` read as a band, u14 in one game, under the two-game bar. `BSA U15 Boys Elite` read as neither a band nor a year, and `Pearl City SC - U14/15B` read as birth year 2015. Counting the U-ages alone would not fire it either: the three split between u14 and u15, and `decisive` wants one group with two games and a 3:1 margin, so the `far` test must also accept witnesses that agree on distance (two or more, all at least two groups from the proposal). The owner left the team on U15, recorded in `owner_decisions.json`.
- **Noted**: 2026-11-13

### Find teams whose own name reads as a band that their club means as a U-age span

- **Type**: investigate
- **Category**: reliability
- **Where**: the `if kind:` filter in `review()` in `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py`, which keeps only teams whose own name disagrees with their stored group, and `Reader.band` reading a team's own name
- **Why**: Cedar Valley SC's GotSport rows `CVSC 15/16B Blue` and `CVSC 15/16G Blue` sit on u11, and every game they have played is against U14-U16 teams (checked 2026-11-13); the club writes U-age spans (`CVSC 17/19B` is its U17-19 team). The review never lists them, because `Reader.band` reads `15/16` as a 2015/16 band, which agrees with u11. CLAUDE.md files a two-year band in a team's own name by that band whatever the schedule says, so count how many clubs write spans this way and get the owner's ruling before moving any.
- **Noted**: 2026-11-13

### Make the age review and the age fixer honour the cleanup page's don't-apply decisions

- **Type**: plan
- **Category**: reliability
- **Where**: `review()` in `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py`, and `load_owner_decisions` and `apply_plan` in `scripts/fix_band_cohorts.py`
- **Why**: Neither file reads `team_cleanup_decisions` (checked 2026-11-13). The cleanup page recorded `dont_apply` for moving `CVSC 15/16B Gray` to u11 (decided 2026-10-29 UTC, source `owner:audit-2026-10-28`), yet a hand-run review on 2026-11-13 proposed the same move again. The fixer's apply-time hold reads only `owner_decisions.json`, so a hand-run apply would have written it; the team was added to that file by hand instead.
- **Noted**: 2026-11-13

### Test that the age review leaves out teams the owner decided

- **Type**: plan
- **Category**: testing
- **Where**: the `owner_left` skip in `review()` (`out_owner_decision`) in `.claude/skills/correcting-team-age-groups/scripts/review_age_labels.py`; `check_applier`, `check_recheck` and `check_triage` in `scripts/check_age_skill_assumptions.py` test the applier's hold and the re-check's and triage's skips
- **Why**: No test calls `review()` (grep, 2026-11-13). A reviewer's mutation run that deleted the skip left 473 tests and the self-check green (reported by review, not repeated). A test has to stand in for the Supabase client `review()` builds and keep `credential_roots` and `load_dotenv` from loading real credentials. The fixer's apply-time hold still stops the write.
- **Noted**: 2026-11-13

### Record reconcile declines in a dated section of the owner's age decisions

- **Type**: direct
- **Category**: docs
- **Where**: Step 5 of `.claude/skills/reconcile-gotsport/SKILL.md`, which adds each declined relabel to `kept_as_stored.teams` in `owner_decisions.json`
- **Why**: `load_owner_decisions` gives each team its section's single `decided` text, which the applier's hold reason and `archive_split.py`'s skip line print, so a decline appended to `kept_as_stored` reports "2026-09-18/19, reviewed one by one" (checked 2026-11-13). Step 5 should open a new dated section instead, with its floor in `DECISION_FLOORS`, as the correcting-team-age-groups skill's Owner decisions section says.
- **Noted**: 2026-11-13
- **Update (2026-12-15)**: `archive_split.py`'s skip line is gone with its apply, which now refuses every plan; the applier's hold reason still prints the section's `decided` text.

### Find why Iowa "CVSC" teams from TGS are filed in Oregon under Chehalem Valley Soccer Club

- **Type**: investigate
- **Category**: reliability
- **Where**: Tier B (the club's own state) in `scripts/assign_team_states.py`, and the `("OR", "exact", "CVSC", "Chehalem Valley Soccer Club")` entry of `CLUB_CANONICAL_OVERRIDES` in `scripts/full_club_analysis.py`
- **Why**: `CVSC 15/16B Gray`, `CVSC - CVSC 11B Gray`, `CVSC - CVSC 11G Gray` and `CVSC - CVSC 11/12G` (TGS, created 2026-09-28 and 2026-10-26) carry state OR with state_source `tier_b` and club Chehalem Valley Soccer Club, yet every game they have played (2026 Midwest Classic, Halloween Havoc 2026) was against Iowa or Nebraska teams, and Cedar Valley SC (Iowa) has GotSport rows with the same names (checked 2026-11-13). Clubs in IA, MD, OR and CA all use the acronym CVSC, so a Tier B answer for a bare `CVSC` club and the OR-scoped override can each misfile another state's team. The four teams' state and club are the owner's call.
- **Noted**: 2026-11-13

### Tell the ranking archive when a save recovers by a later or altered resend

- **Type**: plan
- **Category**: reliability
- **Where**: `InputArchive.recovered` in `src/rankings/input_archive.py`; the end-of-run `failed_batches` passes in `_persist_game_explainability` and `_persist_game_residuals` (`src/rankings/calculator.py`) and in `_save_batch_with_retry` for `current_rankings` (`scripts/calculate_rankings.py`); the column-strip fallback in `save_prediction_feature_snapshot` (`src/rankings/prediction_feature_history.py`)
- **Why**: The archive retires a failure only when the same task's next request is the identical one, or when `save_rankings_to_supabase` confirms every `rankings_full` row landed. A batch that fails every attempt and lands in an end-of-run pass, or a prediction-history batch resent with its optional columns stripped, is neither, so the run fails with `Ranking completed, but its input archive failed: query_execution:…` after saving everything. Rare: no batch exhausted its attempts and no end-of-run pass ran in the 5 completed ranking runs of 2026-11-07..13, and the live `prediction_feature_history` had all ten columns its fallback strips. The explainability and residual helpers run concurrently per cohort task, so a table-wide `recovered()` from one cohort would retire another cohort's real failure: scope the call to the reporting task, and call it only when every batch saved (a strip `continue` on the last prediction-history attempt leaves a batch unsaved without raising).
- **Noted**: 2026-11-13

### `is_same_club` treats KC Atletico and KC Athletics as one club

- **ID**: IMP-396
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `is_same_club` in `src/models/squad_name_gates.py`, the club gate of `Athletes2EventsGameMatcher._fuzzy_match_once` that every roster-pass matcher inherits
- **Why**: `is_same_club("KC Atletico SC", "KC Athletics", 0.9)`, `("KC Atletico", "KC Athletics", 0.9)` and `("KC Atletico SC", "Kansas City Athletics", 0.9)` all return True (checked 2026-11-14), and the Heartland dry run fuzzy-linked "KC Atletico SC 13" to "KC Athletics Como 13G" at 0.939. A near-spelling of another club passes the gate, so squads can link across clubs for every provider that uses it. Measure how many stored club pairs it merges at 0.9 that differ by a distinctive word before tightening.
- **Noted**: 2026-11-14
- **Update (2026-11-15)**: Heartland and HTG Sports now refuse such a candidate when each name carries a squad word the other lacks (`SquadWordRules._names_another_squad` in `src/models/squad_word_rules.py`, which keeps the near-spelled club's own words), but the gate itself still admits it, and the other roster-pass matchers are unchanged. A team whose name carries no squad word, such as "KC Atletico SC 13" above, still links.

### Roster-pass importers write the games CSV with raw scraped names

- **ID**: IMP-397
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `build_csv_rows` and the `*_games.csv` `write_csv` call in `scripts/import_tourneycentral_event.py`, and the drivers that reuse or copy it (`import_htgsports_event.py`, `import_heartland.py`, `import_demosphere.py`, `import_yssl.py`, `import_athletes2events_event.py`)
- **Why**: The team report, held and cross-age CSVs go through `_for_spreadsheets`, but the games CSV keeps names as scraped, and the weekly workflows upload it as an artifact a person may open in a spreadsheet, where a registrar-typed name starting with = + - @ is evaluated (reported by review 2026-11-14, path not exploited). Decide whether `import_games_enhanced.py` needs the raw names; if not, sanitize the file, else keep it out of the artifact or label it machine-only.
- **Noted**: 2026-11-14

### The dashboard's review-queue Approve always fails

- **ID**: IMP-398
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `approve_team_match` (`supabase/migrations/20240201000003_add_match_review_queue.sql`), called by the Team Match Review Queue's Approve button in `dashboard.py`
- **Why**: The RPC inserts `team_alias_map.match_method = 'manual_review'`, which the `valid_match_type` check (auto, manual, import, direct_id, fuzzy_auto, fuzzy_review) refuses, so every approval raises and writes nothing; seen 2026-11-15 on two Heartland rows, linked instead by writing the alias as `manual`. Redefine the function with the same signature (no overload) to write `manual`, or have the dashboard write the alias and review status itself; its `ON CONFLICT DO NOTHING` also keeps an existing alias silently.
- **Noted**: 2026-11-15

### The tournament squad gate reads a "(NE)" state tag as the direction northeast

- **ID**: IMP-399
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `squad_marks` / `squads_conflict` in `src/models/tournament_name_gates.py` (Soccer Events Group, Athletes2Events, Tourney Central, HTG Sports and Heartland matchers); `_words` in `src/models/squad_word_rules.py`
- **Why**: `squad_marks("Lincoln City FC N1 B2012/13 (NE)")` returns `directions={"northeast"}` (checked 2026-11-16), so `squads_conflict` refuses that stored row for "LCFC U14 Boys National N1" and a guarded dry run of HTG event 14130 would create a duplicate. 69 live team names end in a direction-shaped parenthesised tag, 51 in KS/MO/NE/IA/OK/AR. Strip a trailing parenthesised two-letter state code before reading squad marks, and before the squad-word reader, where `ne` against the team's `National` refuses the same row by itself.
- **Noted**: 2026-11-16
- **Update (2026-11-16)**: the squad-word reader now drops a trailing bracketed US state code (`_without_state_tag` in `src/models/squad_word_rules.py`); the shared squad gate still reads `(NE)` as northeast.
- **Update (2026-12-01)**: the helper moved to `without_state_tag` in `src/models/tournament_name_gates.py`, and Athletes2Events' `_squad_marks` drops a closing state tag before the shared gate, so Athletes2Events, Tourney Central, HTG Sports, Heartland, Demosphere and YSSL no longer read `(NE)` as northeast. Soccer Events Group's `squad_marks` still does, and also reads the `10` of a `2009/10` band as squad 10 (`FC Lake County 09/10 Select` -> 10), which Athletes2Events now masks (`_BIRTH_YEAR_BAND`). Owner chose to leave Soccer Events Group for its own change with a replay of its events.

### Let the drivers tell the squad-word rules where a club spelling came from

- **ID**: IMP-400
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `_club_spellings` in `src/models/squad_word_rules.py`; `club_for_team` in `scripts/import_heartland.py`; `club_for` in `scripts/import_tourneycentral_event.py`
- **Why**: `_club_spellings` guesses each spelling's origin by comparing the filed club with the written club and the team's name, though `club_for_team` already returns its source ("club table" or "cut from name") and `club_for` knows whether the club cell was blank or opened the name. The guess has one known gap: `club_for("", "KC Athletics Borussia U11B", ...)` returns the guess for both clubs (checked 2026-11-16), equal spellings are struck whole, so "Borussia" is struck and only the club gate keeps that team off a sibling squad. Passing the source in would strike only a table or cell club whole.
- **Noted**: 2026-11-16

### Repair or remove the club embed widget, which shows no teams for any club

- **ID**: IMP-401
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: the Supabase query in `ClubEmbedPage` in `frontend/app/embed/club/[clubId]/page.tsx`
- **Why**: It selects `team_name`, `power_score_final`, the rank columns and filters on `club_name` from `current_rankings`, which has none of those columns (`information_schema.columns` read 2026-11-16), so every request fails and the widget reads "No ranked teams found" for every club (seen on three clubs, 2026-11-06 and 2026-11-16). `rankings_view` carries all but `rank_in_state_final` (only `state_rankings_view` has it, and it times out), so a repair drops or re-sources the state rank. The widget also shows the site header and footer: the root layout always renders `Navigation` and `Footer`, although `EmbedLayout` says it has neither. Decide repair or removal first: nothing here shows whether any club site embeds it.
- **Noted**: 2026-11-16

### Headline state and national hubs with their ranked team count across all ages

- **ID**: IMP-402
- **Status**: open
- **Type**: plan
- **Category**: feature
- **Where**: the `boysTeamCount` / `girlsTeamCount` headline in `StateOverviewPage` (`frontend/app/rankings/[region]/page.tsx`), which calls `api.getRankingsCount(regionParam, 'u12', …)`; `api.getActiveRankingsCount` in `frontend/lib/api.ts`
- **Why**: The hub headline counts U12 only ("(U12 division)"), and `get_*_rankings_count` also counts 'Not Enough Ranked Games' teams. Owner, 2026-11-16: show ranked teams only, to match the home page (Arizona ranks 841 boys across all ages). `api.getActiveRankingsCount` already counts ranked teams: one all-ages call per gender nationally, one call per age for a state. Eighteen per-age national counts at once timed out under the anon role and blanked the hub's previews (smoke test 2026-11-16).
- **Noted**: 2026-11-16

### Relabel duplicate check misses a copy named like GotSport's current name

- **ID**: IMP-404
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: the collision index in `build_plan` (`scripts/fix_band_cohorts.py`), in `main` (`scripts/weekly_age_recheck.py`) and in `mark_collisions` (`.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py`); when fixed, drop the leftover-copy paragraph in the reconcile-gotsport skill's "Reviewing the weekly re-check"
- **Why**: All three key the "identical team already in the new age group" check on our stored `team_name` only. A team GotSport files in another age keeps its old name (the reconcile withholds that rename), so a copy from another provider already in the target cohort under GotSport's current name passes the check and the relabel leaves a duplicate pair. Also index the row's `gotsport_team_name` when present. Found 2026-11-17: a VA girls u11->u10 relabel missed its NCSL copy named exactly like GotSport's record, merged by hand.
- **Noted**: 2026-11-17

### WA Affinity scraper cannot read ladder divisions, knockout rows or shootouts

- **ID**: IMP-405
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `discover_flights` and `scrape_flight_games` in `scripts/scrape_affinity_wa_tournament.py`; the module docstring of `scripts/scrape_affinity_or_tournament.py` ("Two things differ from the WA sibling")
- **Why**: The WA copy matches only `schedule_results2.asp` links, skips rows under ten cells and takes digits-only scores. Those three gaps lost the OR Founders Cup 15 of 17 divisions and 60 played knockout games (11 of them shootouts) until the shared engine was fixed on 2026-11-17. WA's two current leagues show none of these shapes, so nothing is lost yet, but a WA cup would lose games in a green run. Move WA onto the shared engine as GA, HI and UT are, or port the three readings, and correct the OR docstring's comparison.
- **Noted**: 2026-11-17

### Correct teams_with_pending_user_request's reason for skipping a user's row

- **Type**: direct
- **Category**: docs
- **Where**: `teams_with_pending_user_request` in `scripts/enqueue_helpers.py`
- **Why**: Its docstring says `enqueue_scrape_request`'s UPDATE branch rewrites `game_date`, but the newest definition (`20261020020000_atomic_matchbalance_refresh.sql`) never rewrites an adopted request's registration, date or FIFO position, so the stated reason is stale and the skip may no longer be needed for that reason.
- **Noted**: 2026-11-17
- **Update (2026-11-23)**: Overlaps "Correct two queue-job docstrings that still say enqueue_scrape_request re-dates a row", which also lists the active-teams and discovery docstrings; fix them together. The opponent-frontier enqueue does not call this helper, because a priority-2 call can only lower a compatible row's priority number and never rewrites its date.

### Refuse a merge whose listed merge_id was already merged away, instead of retiring its survivor

- **ID**: IMP-406
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `resolve_through_merge_map` and `refusal` in `scripts/apply_vetted_team_merges.py`; `changed_since_vetted` in `scripts/team_cleanup/vetted.py`; when fixed, update the "Read `team_merge_map` for the row to be merged" paragraph in the merging-duplicate-teams skill's Step 6
- **Why**: A listed `merge_id` that is already deprecated is redirected to its survivor, and the pair goes through when the survivor carries the age, gender, state and club recorded for the old row. The dry run only prints "redirected through an existing merge". So a same-club survivor, a different live team, gets retired. On 2026-11-17 the owner named two already-merged rows: "2013 PRE MLS" (in FC Bay Area Surf U14 HD) would have folded all of U14 HD into U13 HD, and "Sacramento Republic FC U13 (2014's)" (in Sacramento United U13 HD) was only stopped by the club check. A keep-side redirect is benign; refuse a merge-side one unless the list itself chains it.
- **Noted**: 2026-11-17

### Redact the ZenRows key in the outreach scraper

- **ID**: IMP-407
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `zenrows_url` and `make_zenrows_request` in `scrapers/outreach_scraper/outreach_scraper/zenrows.py`; the sender scan `_zenrows_senders` in `tests/unit/test_zenrows_key_stays_out_of_scrape_errors.py`
- **Why**: It puts the key in the `api.zenrows.com/v1/` query string and never imports `src/scrapers/_zenrows.py`, so its request errors and Scrapy's own URL log lines can carry the key; the urllib3 filter does not cover Scrapy's loggers. The operator script `scripts/build_outreach_list.py` runs it and no workflow does, so it was left out of the redaction branch, and the sender scan reads only `src/` and `scripts/`. Strip the key from what it logs and raises, and widen the scan to `scrapers/`.
- **Noted**: 2026-11-17

### Let the shared import-pipeline test harness run real schema validation

- **Type**: direct
- **Category**: testing
- **Where**: `_import_pipeline` in `tests/unit/test_enhanced_pipeline_fixture_score_fill.py`
- **Why**: Its `real_validation=True` path calls `_validate_and_dedup(games, run_validation=False)`, while production validates, so an end-to-end import test built on it (the Kitman builder-to-matcher test in `tests/unit/test_mlsnext_kitman_matcher.py`) cannot see a loader that drops a required column such as `home_away`: production would quarantine those games and the test still passes. `test_rows_use_only_columns_both_loaders_admit` covers the Kitman columns today, so the gap is in the harness.
- **Noted**: 2026-11-18

### Make the Kitman link and match-report test doubles refuse unknown columns

- **Type**: direct
- **Category**: testing
- **Where**: `_Query.execute` in `tests/unit/test_link_mlsnext_kitman_teams.py` and in `tests/unit/test_match_mlsnext_kitman_run.py`
- **Why**: Both project selected columns with `r.get(c)`, so a misspelled column reads as None where PostgREST refuses it (42703), against CLAUDE.md's rule that a double refuses what production refuses. `_TeamsTable` in `tests/unit/test_mlsnext_kitman_matcher.py` already refuses unknown columns and can serve as the model.
- **Noted**: 2026-11-18

### Judge the YSSL weekly run's season by the latest term the club pages list

- **Type**: direct
- **Category**: reliability
- **Where**: the `StaleSeasonError` raise in `collect_league` and its handler in `main`, `scripts/import_yssl.py`
- **Why**: Any one club page naming another season stops the whole weekly run. The script then exits 0 ("Nothing registered or imported until it rolls over"), and in season only the workflow's zero-games check turns the run red. A club with no teams in a new term keeps showing its last one (2026-11-18: Goros FC on "Fall 2026 Teams" beside 119 clubs on Spring 2027, the same season, so harmless then); a page still on "Spring 2026 Teams" after Aug 1 names last season. The 10-12, 10-19 and 11-09 `yssl-scraper.yml` runs stopped on "yssl.org lists the 2025 season's teams" (logs checked; 10-26 and 11-02 also failed, unchecked), and no YSSL game was stored after 2026-10-11. That a straggler page caused those stops is inferred: the pages have since changed. Leave out a page of another season and judge by the latest term listed, as the `--archive` branch of `collect_league` does.
- **Noted**: 2026-11-18

### Promote the bulk fused-row tooling into the splitting-fused-provider-ids skill

- **Type**: plan
- **Category**: dx
- **Where**: `.claude/skills/splitting-fused-provider-ids/scripts/` (new), from the local `data/exports/fused_rows_2026-11-18/` scripts `fused_scan.py`, `fused_plan.py`, `fused_apply.py`, `fused_verify.py`
- **Why**: The 2026-11-18 repair needed a detector, GotSport lookups, a grouping step (new row / existing row / undo a merge / hold), a resumable driver and a database verifier, all written ad hoc with hardcoded dates and paths in a gitignored folder. The skill also has no tool for hiding a moving id's unscored fixtures, which it requires; the driver's version refuses a fixture whose same-pair twin the exclusion trigger would also hide. Generalise and test them so the next scan (101 one-day rows, 558 same-event rows, TGS) does not rebuild them.
- **Noted**: 2026-11-18

### Accept a Jul 31 cutoff in the Soccer Events Group importer, as Athletes2Events does

- **Type**: direct
- **Category**: reliability
- **Where**: `division_birth_year` in `scripts/import_soccereventsgroup_event.py` (its `(cutoff.month, cutoff.day) != (8, 1)` gate)
- **Why**: Athletes2Events' `division_birth_year` reads a Jul 31 "Born on or after" cutoff as the Aug 1 season start (owner, 2026-11-18: "I think the July 31 is the same as August 1 it means new season"); SEG's gate refuses any `oldestEligibleBirthdate` that is not Aug 1. The value comes from SEG's API, and all 7 in `tests/fixtures/soccereventsgroup/program.json` are `-08-01`. A `-07-31` would show only as teams skipped with "division names no single U10-U19 cohort", which does not name the cutoff. SEG also checks the label with `calculate_age_group_from_birth_year`, whose age-20 fold passes a U19 division cut at 2006-08-01 (the aged-out 2007/06 band) that `calculate_age_group_from_band` refuses.
- **Noted**: 2026-11-19

### Stamp Clear Queue's completed_at in UTC

- **Type**: direct
- **Category**: reliability
- **Where**: `_finalize_queue_items` in `scripts/drain_queue.py` (`now_iso = datetime.now().isoformat()`, written as `completed_at` on completed and failed rows)
- **Why**: The claim side stamps `processed_at` in UTC (`claim_queue_items` sets `NOW()`, the fallback uses `datetime.now(timezone.utc)`), but finalize writes a naive local time that Postgres reads as UTC. Correct on the Actions runners; a run on an Arizona machine stores `completed_at` 7 hours early, so it precedes `processed_at` and anything windowing on the pair, such as the missing-game email's new-games count, reads nothing. Checked 2026-11-19: 0 of 350,635 completed requests in 60 days are inverted, so no stored row is affected yet. Fix: `datetime.now(timezone.utc)`.
- **Noted**: 2026-11-19

### Stop the Athletes2Events club split from ending in "Pre" when a name says Pre-ECNL

- **Type**: plan
- **Category**: reliability
- **Where**: `_A2E_CLUB_STOP` and `split_club` in `scripts/import_athletes2events_event.py`; `_without_club` and `_create_new_athletes2events_team` in `src/models/athletes2events_matcher.py`
- **Why**: `ECNL\d*` stops inside "Pre-ECNL", so the club reads `SDSC Surf Pre`, `Empire Surf Pre` or `Sporting California USA South Bay Pre` (checked 2026-11-19). For a long club guess `is_same_club` still passes with "Pre" attached, and stripping the club takes the Pre tier off the provider's name, so a Pre-ECNL team can match an ECNL squad (shown by a review agent on a synthetic `... South Bay ECNL G2014` row; no such real row in the saved event 137/198 inputs). A created team is also filed under club `X Pre` with a name reading `ECNL ...`. A trial stop `Pre[-\s/]?(?=ECNL|GA|MLS)` measured by that agent changed 15 of 860 saved splits and lost the `SDSC Pre-ECNL BU12 II, Mouhamed` link while recovering none, and does not cover `Pre NPL`; a fix must keep that link.
- **Noted**: 2026-11-19

### Read a squad number glued to a non-tier label (NL2) before the one-sided squad-number rule treats it as squad 1

- **Type**: plan
- **Category**: reliability
- **Where**: `squad_numbers` and `squad_number_fits` in `src/models/tournament_name_gates.py`, read in `_fuzzy_match_once`'s candidate loop; `_presplit` in `src/models/athletes2events_matcher.py`
- **Why**: `squad_numbers` skips a digit glued to a label (`EA2`, `NL1`, `RCL2` are pinned as non-numbers) and `NL` is not a tier word, so the one-sided rule reads `NL2` as unnumbered: on the matcher's test double `Legends G2010/11 NL2` auto-links a stored `... NL 1` (fuzzy_auto 1.0) over `... NL 2` (reproduced 2026-11-19; origin/main sends it to review). Over the 860 saved event 130/137/198 names, glued label digits appear only as `EA2` (9), `MLS2` (1) and `NL1` (1): `EA2`/`MLS2` cannot reach it because a spaced stored form reads the EA/MLS tier the glued form lacks, and `NL1` reads correctly as squad 1. Not taken: treating a glued side as unknown (a reviewer's experiment showed it lets `EA2 Blue` auto-link `EA2 Blue 2`), and reading every glued digit as a number (changes the EA2 teams' current links; whether `EA2` names a squad or a division is unverified). A fix needs its own case table and the owner's reading of `EA2`/`NL2`.
- **Noted**: 2026-11-19
- **Update (2026-12-01)**: `EA2` now reads as its own league tier `ea2` on both sides (`_presplit` joins `EA 2`/`EA-2` into `EA2` and folds a glued `EA1` to `EA`; `_TIER_EXTRA` in `src/models/athletes2events_matcher.py`), settled as a league from 190 stored GotSport names carrying EA2 beside 640 plain EA, so EA2 is out of this entry; `NL2` and `MLS2` remain.

### Find why a Compare capture test fails in the full suite but passes alone

- **Type**: investigate
- **Category**: testing
- **Where**: `tests/unit/test_score_study.py` `test_capture_drives_real_composition_and_only_executes_writes_with_authorization[True]`
- **Why**: On 2026-11-19 its `dry_run=True` case failed in a full CI-form suite run but passed when run alone, both on a branch that touches no Compare code and on origin/main (re-run alone 2026-11-19: both cases pass). An order-dependent failure points at state another test leaves behind; until found, a red run here is noise that can hide a real one.
- **Noted**: 2026-11-19

### Stamp new team aliases in UTC, not the importing machine's local time

- **Type**: direct
- **Category**: reliability
- **Where**: `GameHistoryMatcher._create_alias` (`src/models/game_matcher.py`), the `"created_at": datetime.now().isoformat()` key
- **Why**: A naive local timestamp is stored as if it were UTC. On 2026-11-19 a PlayMetrics tournament import run locally in Arizona wrote aliases reading 14:42, beside hand-inserted rows from the same session that the database stamped 21:34 UTC. A "rows written during this run" window, such as the post-import copy check in the scraper-patterns skill, then misses a local run's aliases by the machine's UTC offset; Actions runs in UTC and is unaffected. Use `datetime.now(timezone.utc)` or let the column default apply.
- **Noted**: 2026-11-19

### Fail a site write to a service-only table that skips the service client

- **Type**: plan
- **Category**: testing
- **Where**: `tests/unit/test_browser_write_grants_migration.py` beside `SERVICE_WRITTEN_TABLES`; frontend `.from('<table>')` chains that call `.insert/.update/.upsert/.delete`
- **Why**: The browser roles hold no write on the tables in `SERVICE_WRITTEN_TABLES` (verified live 2026-11-20: a public-key write gets 401/42501), so a route that writes one through `createServerSupabase()` or `requireAdmin`'s session client fails at runtime while every test stays green. The read side has `test_every_site_read_stays_inside_the_grant_or_runs_on_the_service_key`; a write-side twin with an allow-list of service-client writers would catch it before deploy. Raised by the 2026-11-20 coverage review and skipped there as an unasked guard, since the failure is loud.
- **Noted**: 2026-11-20

### Stop Actions run logs and artifacts publishing GotSport team ids

- **Type**: plan
- **Category**: reliability
- **Where**: the log output and artifact uploads of the scraping and unknown-opponent workflows; the call sites are listed in `.turbo/private/actions-provider-id-exposure.md` in the main checkout
- **Why**: This repo is public, and its run logs and artifacts carry GotSport team ids beside our team ids, which the database hides from the public key. The owner chose one repo-wide fix over trimming single workflows.
- **Noted**: 2026-11-20
- **Update (2026-12-03)**: Kitman ids leak the same way. `mlsnext-kitman-scraper.yml`'s "Upload MLS NEXT output" step (`if: always()`) uploads all of `data/mlsnext_kitman/` on every run, and that folder includes `match_report.csv` (`provider_team_id` and `key` beside `candidate_ids`) and `handback.csv` (`provider_team_id` beside `pitchrank_team_id`). Checked against a guarded dry run's output files that day. Include this workflow in the repo-wide fix.
- **Update (2026-12-10)**: The unknown-opponent job's export, match and discovery scripts each print a per-team preview with GotSport ids in `main()`; found by the second-squad guard's peer review and added to the call sites.

### Name National 1 and EA in the cohort boards' "Which leagues are tracked" answer

- **Type**: direct
- **Category**: docs
- **Where**: the "Which leagues are tracked for ..." answer in `buildCohortFAQ` (`frontend/lib/cohort-seo.ts`)
- **Why**: Every cohort ranking board answers with "EDP, ECNL, MLS Next, NPL, US Youth Soccer state leagues, showcases, and friendlies". NPL became the National 1 League for 2026-27, which the state guides already say, and EA is not named although PitchRank imports EA every week (the state guides list it from 2026-11-20). The answer is a sample, not a complete list, so this is wording, not a missing league.
- **Noted**: 2026-11-20

### Stop describing the ranking engine as v53e in public blog posts

- **Type**: plan
- **Category**: docs
- **Where**: the "The v53e Algorithm Explained (Simply)" heading in `frontend/content/blog/arizona-youth-soccer-rankings-guide.mdx`, the "13-layer algorithm (v53e + ML)" FAQ answer in `frontend/content/blog/florida-youth-soccer-rankings-guide.mdx`, and the `what-is-powerscore-youth-soccer` post in `frontend/content/blog-posts.tsx`
- **Why**: Production runs the joint-snapshot profile through `--engine glicko`; v53e is the legacy engine (`--engine v53e` only, per CLAUDE.md). These posts tell readers the site ranks with a pipeline it no longer uses. Found by a docs review of the EA state-guide change on 2026-11-20; other posts were not swept. Rewrite from the `rankings-algorithm` skill, keeping methodology claims consistent site-wide (seo skill Hard Rule 4).
- **Noted**: 2026-11-20

### File Connecticut's Albion SC Fairfield teams under their club, not "Regal Sporting Group"

- **Type**: investigate
- **Category**: reliability
- **Where**: `teams.club_name` for the Connecticut GotSport rows named "Albion SC Fairfield ..." (5 rows, 3 of them also holding an EA alias); the `normalizing-club-names` skill's hand-vetted path (`scripts/apply_vetted_club_names.py`)
- **Why**: Seen 2026-11-20: each of these teams is named Albion SC Fairfield but stored with club "Regal Sporting Group", while the two EA-created rows carry "ALBION SC Fairfield", so one club splits across two club names and the duplicate scan cannot pair them. "Regal Sporting Group" looks like the GotSport registration entity; confirm with the owner before moving, since the weekly backfill may write it back from GotSport.
- **Noted**: 2026-11-20

### Import the North Puget Sound League's Winter season (Demosphere site 74274)

- **ID**: IMP-408
- **Status**: deferred
- **Type**: investigate
- **Category**: feature
- **Where**: `scripts/import_demosphere.py` season handling: `_SEASON_LABEL` / `season_start_year`, `current_season_label` / `season_candidates`, and `collect_league`'s single `season_key`
- **Why**: The league runs a Winter 2026-2027 season, mostly older girls, under its own season key (`116592460`; a GU16 Division 2 team page reads "(Winter 2026-2027)", checked 2026-11-22), which the driver cannot read: the season label pattern accepts only `Fall<year>`/`Spring<year>`, the fallback rotates Fall and Spring only, and the walk follows the one season key the seed club's schedule page carries most. The owner decided on 2026-11-22 to ship Fall first and add Winter once it has scores.
- **Noted**: 2026-11-22
- **Trigger**: A Winter 2026-2027 division page shows played scores in `td.sch-main-sc`. None were played on 2026-11-22.

### Decode a page with no declared charset the same way in every HTML driver

- **Type**: plan
- **Category**: reliability
- **Where**: `_undeclared_encoding` in `scripts/import_demosphere.py`; `_encoding` in `scripts/import_tourneycentral_event.py` (Heartland reads pages through its `_fetch`); the `_get` that sets `response.encoding = "utf-8"` in `scripts/import_yssl.py`, `scripts/import_athletes2events_event.py` and `scripts/import_soccereventsgroup_event.py`
- **Why**: Three rules coexist. Demosphere reads UTF-8 when the bytes are UTF-8, else windows-1252. Tourney Central reads the header charset, then a `<meta charset>`, else UTF-8. The other three force UTF-8. A page that declares no charset and carries a windows-1252 byte (the North Puget Sound League's pages put a `\xa0` inside team names, seen 2026-11-23) decodes to U+FFFD in the force-UTF-8 drivers and in Tourney Central's fallback, and the garbled name is stored on any team the run creates. Left out of the NPSL change as out of scope; no garbled name has been seen from the other drivers yet. One shared helper would keep a fix from landing in one driver only.
- **Noted**: 2026-11-23

### Show which spot-check holds the cleanup page's clean-weeks count down

- **Type**: plan
- **Category**: feature
- **Where**: `cleanWeeks` in `frontend/lib/mission-control/cleanup.ts`; the verdict buttons' `onClick` and the "Clean weeks in a row" line in `frontend/components/mission-control/cleanup/SpotCheckReview.tsx`
- **Why**: On 2026-11-22 the page read "1 of 4" after three judged weeks: one Nov 11 sample had lost its verdict, because clicking the verdict already selected sets it back to null, and `cleanWeeks` ends the count at any older week with an unjudged sample. The page names neither, so finding the cause took a database query. Name the week and sample that stop the count, and consider making a re-click not clear the verdict silently.
- **Noted**: 2026-11-22

### Read every GotSport registration a "find missing game" click could be about

- **Type**: plan
- **Category**: reliability
- **Where**: the `teams.provider_team_id` lookup in `frontend/app/api/scrape-missing-game/route.ts`; `scrape_team_id` and `get_gotsport_alias` in `scripts/process_missing_games.py`; `provider_findings` in `scripts/investigate_missing_game_requests.py` (flags multiple GotSport registrations only at `FUSED_REGISTRATION_THRESHOLD`, 3)
- **Why**: Seen 2026-11-23 on a clicked team holding two approved GotSport aliases: the click's scrape read only the row's own id and found nothing new, while the team's latest game sits under the other id (the team is in the owner's private notes, kept out of this public file). The drainer reads `team_alias_map` only when the row's provider has no scraper or its id is excluded, so a game under the second registration is never fetched, and the email does not say so. Decide between scraping every approved GotSport alias and flagging two registrations in the report; check first whether the second id is another squad (the `splitting-fused-provider-ids` skill), since scraping a fused row's other id pulls in that squad's games.
- **Noted**: 2026-11-23

### Keep a hidden game hidden when it is re-sent under merged or team-page ids

- **Type**: investigate
- **Category**: reliability
- **Where**: `src/etl/enhanced_pipeline.py` (`_check_duplicates_by_master_ids`, the composite-key check), the `trg_propagate_game_exclusion` trigger
- **Why**: Reported by the peer review of `fix/gotsport-scrape-window` (2026-11-23), unverified here: a game excluded under an event registration id and a later-merged team id can be inserted again when the team page re-sends it under the team-page provider ids and the survivor's master id, because the composite key uses provider ids and the master-level check and exclusion propagation compare the excluded row's original ids.
- **Noted**: 2026-11-23

### Write a corrected GotSport score's result letter from the stored sides

- **Type**: direct
- **Category**: reliability
- **Where**: `src/etl/game_corrections.py` (`apply_score_correction`), the `apply_game_correction` RPC
- **Why**: Reported by the peer review of `fix/gotsport-scrape-window` (2026-11-23), unverified here: a score correction passes the scraping team's `result`, so the same corrected game is stored as W from the home team's page and L from the away team's page. Derive the letter from the corrected scores on the stored home/away sides so scrape order cannot decide it.
- **Noted**: 2026-11-23

### Compare UTC match dates before GotSport's early-exit break

- **Type**: direct
- **Category**: reliability
- **Where**: `src/scrapers/gotsport.py` (`GotSportScraper.scrape_team_games`, the newest-first parse loop)
- **Why**: The loop sorts matches by the raw `match_date` string and breaks at the first one whose UTC date is before `since_date`, so a match with a local offset that sorts ahead but falls on the previous UTC day ends the scan early. The peer review of `fix/gotsport-scrape-window` (2026-11-23) showed `2026-08-01T01:00:00+03:00` beside `2026-08-01T00:30:00Z` with an Aug 1 cutoff returning zero games. Sort on `_utc_match_date`, or skip the out-of-window match and continue.
- **Noted**: 2026-11-23

### Say "could not be loaded" on the trial cards and Trial Pipeline when Stripe's trialing fetch fails

- **Type**: direct
- **Category**: reliability
- **Where**: `getSubscriptionMetrics` (the `trialing` `safeList` call, the `trials:` block and the `computeLeadToTrial` call) in `frontend/lib/admin/subscription-metrics.ts`; the Active Trials and Trials Ending ≤7d cards, the Trial Pipeline section and the Lead → Trial card in `frontend/app/mission-control/subscriptions/page.tsx`
- **Why**: `safeList` returns `ok: false` with an empty list when the trialing fetch fails, but `trials` carries no `available` flag, so the two trial cards and the "N Monthly · N Annual" line beside the Trial Pipeline heading read 0 and the table is replaced by "No active trials.", while the red banner and the Trials by Month section (whose `available` already reads `trialing.ok`) say the data could not be loaded. Carry `trialing.ok` as `trials.available` and render "could not be loaded" on the two trial cards and in the Trial Pipeline section. The Lead → Trial card also counts `trialing.items` and has no flag, so a failed fetch makes it silently low; decide whether it takes the same treatment.
- **Noted**: 2026-11-23

### Label every request type on the dashboard's queue view, the opponent-frontier ones included

- **Type**: direct
- **Category**: dx
- **Where**: `REQUEST_TYPE_LABELS` in `dashboard.py` (the scrape-queue section)
- **Why**: Every reader of the map uses `REQUEST_TYPE_LABELS.get(t, t)`, so the new `opponent_frontier` and `opponent_frontier_rescrape` rows show their raw strings in the counts table, the type filter and the row lists. The map labels only `missing_game`, `yesterday_game`, `discovery`, `safety_net` and `new_team`; `active_team`, `viewed_team`, `retention_hygiene`, `watchlist_add` and `missing_games` are unlabelled too. `missing_games` has two writers, `enqueue_stranded_merge_fixtures.py` at priority 2 and MatchBalance seeding (`SEEDING_REQUEST_TYPE` in `src/tournaments/seeding_enqueue.py`) at priority 1, so a label must not name either. Collect the types from every `enqueue_scrape_request` caller: the scripts' `REQUEST_TYPE` constants, that seeding constant, and the literals the frontend routes pass (`missing_game`, `new_team`, `watchlist_add`). Check the priority labels beside the map too: priority 2 now holds five producers.
- **Noted**: 2026-11-23

### Correct retire_stranded_scrape_requests.py's claim that a processing row does not block a new request

- **Type**: direct
- **Category**: docs
- **Where**: the module docstring of `scripts/retire_stranded_scrape_requests.py`
- **Why**: It says `idx_scrape_requests_pending_team` is unique only on `pending`, so a stranded `processing` row "does not stop a fresh 'pending' one being created". `idx_scrape_requests_active_team` (`20261020020000_atomic_matchbalance_refresh.sql`) is unique across `pending` and `processing`, so a stranded row does block the team's next request, and `enqueue_scrape_request` raises 55000 for one older than 24h. The conclusion (retire them) still holds; the stated reason is backwards. Found while building the opponent-frontier enqueue.
- **Noted**: 2026-11-23

### Keep the sibling enqueue jobs' dry-run previews and httpx request lines out of public Actions logs

- **Type**: direct
- **Category**: reliability
- **Where**: the dry-run `WOULD ENQUEUE` loop in `main()` of `scripts/enqueue_viewed_teams.py`, `enqueue_yesterday_games.py`, `enqueue_active_teams.py`, `enqueue_discovery_teams.py` and `enqueue_safety_net.py`, and their logging setup
- **Why**: A dispatched dry run of any of them prints each target's `team_id_master` and name into a public log. For four of the five those are public on team pages anyway; for viewed-teams the list is the teams signed-in subscribers opened, which CLAUDE.md's public-output rule names. None quiets the `httpx` logger (grep finds no `httpx` in any of the five), so each PostgREST URL is logged at INFO with its `in.(...)` team ids, which for viewed-teams carry the same list. `enqueue_opponent_frontier.py` prints counts only when `GITHUB_ACTIONS` is `"true"` and sets `httpx` to WARNING; mirror that. The entry "Stop Actions run logs and artifacts publishing GotSport team ids" covers the scraping and unknown-opponent workflows, not these.
- **Noted**: 2026-11-23

### Point scrape-games.yml's header at CLAUDE.md's producer table instead of listing producers

- **Type**: direct
- **Category**: docs
- **Where**: the header comment of `.github/workflows/scrape-games.yml`
- **Why**: It names three producers (yesterday-games, discovery, safety-net) "drained by process_missing_games at 200 teams every 15 minutes". Six scheduled enqueue workflows feed the queue now, and `process-missing-games.yml` drains 40 a run. Nothing checks the list, so it drifts with every new producer; a pointer to the producer table under "Scraping is queue-driven" in CLAUDE.md does not.
- **Noted**: 2026-11-23

### Find the other inline club overrides whose spelling another state's club also uses

- **Type**: investigate
- **Category**: reliability
- **Where**: the inline entries of `CLUB_CANONICAL_OVERRIDES`, `STATE_ONLY_PATTERNS` and `analyze_no_state_teams` in `scripts/full_club_analysis.py`
- **Why**: The no-state pass applies an inline state-scoped entry to every stateless team holding its spelling. The ID entry "Sting Soccer Club" -> "Sting Soccer Club Idaho" renamed 82 Dallas Sting TGS teams, which TGS creates with no state, and the state fill then filed them in Idaho (fixed 2026-11-24 by moving it into `SPELLING_GROUP_OVERRIDES`). "Keep the Illinois FC Stars rule out of the no-state pass" is the same shape. List every inline pattern whose spelling also appears on teams stored in another state, and move each into `SPELLING_GROUP_OVERRIDES`.
- **Noted**: 2026-11-24

### Check tier and schedule before the TGS team import links a new TGS id to an existing team

- **Type**: plan
- **Category**: reliability
- **Where**: `match_or_create` in `scripts/extract_and_import_tgs_teams.py` (links through `TGSGameMatcher.link_candidate` and writes approved `fuzzy_auto` aliases)
- **Why**: A 2026-11-23 scan found 1,123 team rows holding two squads' ids (same-day games at different events against different opponents), 135 of them a TGS id on another provider's row still misfiling games this season, most linked by name in the December 2025 TGS bulk import. The import still links by name with no tier check (ECNL vs ECNL RL vs Pre-ECNL) and no comparison of the candidate's schedule with the TGS id's games, so new fused rows can appear. Related: "Tighten the TGS club check where a name match reads the whole age group", "Stop fuzzy alias auto-links from fusing a second squad onto a team row".

### Make pr_wait keep waiting for required checks after the Codex window closes

- **ID**: IMP-409
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `main()` in `scripts/pr_wait.py` (the wait loop that breaks on `codex_settled`, and the `if pending:` "Still running" return)
- **Why**: The loop stops as soon as the Codex window settles. With a required check still pending, the merge path prints "Still running: ... Re-run once they finish." and exits 1 without merging, so an owner's "merge it when it's green" needs a hand re-run (#1488, 2026-11-24: Python Tests (Linux) outlasted the window). The loop's comment says the wait would "strand a still-running gate here instead of handing it to --auto", but `gh pr merge --auto` is not used (module docstring, and the comment above the merge call), so the comment's reason does not apply. Wanted: keep polling until no required check is pending, within the existing `--timeout`, then merge or report.
- **Noted**: 2026-11-24

### Check row level security on the newsletter and server-only tables with the ordered replay

- **Type**: direct
- **Category**: testing
- **Where**: `test_no_browser_role_can_read_newsletter_subscribers` in `tests/unit/test_browser_write_grants_migration.py` and `test_the_server_only_tables_are_closed_to_the_browser_roles` in `tests/unit/test_public_column_grants_migration.py`; the replay is `_replay` in the first file
- **Why**: Both settle row level security by an ENABLE appearing anywhere and a DISABLE nowhere. So a rebuild of `newsletter_subscribers` that skips the ENABLE stays green, and there row level security is the only read guard; for `team_link_audit`, `team_merge_audit` and `scheduled_games` a rebuild that re-issues the REVOKE but not the ENABLE stays green too. `_replay` resets on a rebuild and already reads all four as on against the current tree (checked 2026-11-24). Move it, with `_table_statements` and `RLS_SWITCH`, beside `privilege_events` and `_live_policies` and point both tests at it.
- **Noted**: 2026-11-24

### Track a GRANT TO PUBLIC apart from the browser roles' own grants in the read replay

- **Type**: direct
- **Category**: testing
- **Where**: `browser_readable_columns` in `tests/unit/test_public_column_grants_migration.py`
- **Why**: It folds a `GRANT ... TO PUBLIC` into the `anon` and `authenticated` entries (through `_grantees`), so a later `REVOKE ... FROM anon, authenticated` reads as closing access Postgres still gives both roles through PUBLIC. `browser_writes` in `tests/unit/test_browser_write_grants_migration.py` already keeps PUBLIC in its own bucket and unions it at the end; mirror that. No migration grants a table or view to PUBLIC today (checked 2026-11-24), so nothing is mis-read yet.
- **Noted**: 2026-11-24

### Read a scrape_requests policy with no FOR clause as one that admits reads

- **Type**: direct
- **Category**: testing
- **Where**: `test_no_live_policy_lets_a_browser_role_read` in `tests/unit/test_scrape_requests_rls_migration.py`
- **Why**: It flags a browser read policy only when the body says `FOR ALL` or `FOR SELECT`, but a policy with no FOR clause applies to ALL. `CREATE POLICY ... ON scrape_requests USING (true) WITH CHECK (false)` therefore reopens reads with the whole suite green, because `_permits_write` reads it as closed (checked 2026-11-24); it also misses that DELETE uses USING alone, so that policy lets browser roles delete rows too. `_command` in `tests/unit/test_browser_write_grants_migration.py` reads no FOR as ALL: move it into `test_scrape_requests_rls_migration.py`, which both other files already import from (moving it into `test_public_column_grants_migration.py` would make the two modules import each other), and use it in both checks.
- **Noted**: 2026-11-24

### Stop the webhook re-linking a profile to a later standard checkout on its old customer

- **ID**: IMP-410
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `handleCheckoutCompleted` in `frontend/app/api/stripe/webhook/route.ts` (the email branch after the customer-id lookup misses)
- **Why**: A signed-in standard checkout opened on a profile's old Stripe customer can complete after the profile was relinked to a new customer (for example by a guest purchase). The customer-id lookup then misses, the email branch runs, and the profile is re-pointed to the later full-price subscription at info level only. The earlier subscription is left unlinked and billing. A 2026-11-24 throwaway prototype (case W10) observed this. The Black Friday plan scopes duplicate detection to sale sessions and leaves this to its daily sweep. Extending detection to standard checkouts needs its own design: on paper it reddened about 15 existing webhook tests and changed the never-billed-link behaviour pinned at `route.test.ts` "still links an ended subscription to an account that has never been billed".
- **Noted**: 2026-11-24

### Keep UTM parameters when middleware redirects a premium page to /upgrade

- **ID**: IMP-411
- **Status**: open
- **Type**: direct
- **Category**: feature
- **Where**: the `isPremiumRoute` arm of the `isProtectedRoute && !user` branch in `frontend/middleware.ts` (builds `upgradeUrl` with only `next`)
- **Why**: Signed-out visitors on `/teams`, `/compare` and `/watchlist` are redirected to `/upgrade?next=<path>` with every other query parameter dropped. So a UTM-tagged link to a premium page loses its attribution before the client can capture it. Saved GEO responses show AI answers citing `/watchlist?utm_source=openai`. Carrying the allowed attribution keys (`campaign` and `utm_*`) through the redirect would keep them. Campaign links that target `/upgrade` directly, as the Black Friday sale's do, are unaffected.
- **Noted**: 2026-11-24

### Route the inline premium and admin plan checks through hasPremiumPlan and hasAdminPlan

- **ID**: IMP-412
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: the premium-route branch in `frontend/middleware.ts` and `requirePremium` in `frontend/lib/api/requirePremium.ts` (both `profile.plan !== 'premium' && profile.plan !== 'admin'`); `hasPremiumPlan` in `frontend/lib/plan.ts`. The admin check repeats the same way, inline in `middleware.ts`, `lib/supabase/admin.ts` and `app/(internal)/analytics/layout.tsx`, beside `hasAdminPlan` in the same file
- **Why**: Both write the "does this plan carry premium?" rule inline. `lib/plan.ts`'s directive-free `hasPremiumPlan` is shared by the sale checkout, the webhook and `hasPremiumAccess`. The sale audience is decided by that helper, and it relies on middleware sending every non-premium visitor to `/upgrade`. A plan value added in one place but not the other would split the paywall from the sale. Owner chose to note it for later (2026-11-25).
- **Noted**: 2026-11-25

### Redo a signed-out link's follow-up steps when the first delivery fails after the profile write

- **ID**: IMP-413
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `handleCheckoutCompleted` in `frontend/app/api/stripe/webhook/route.ts`: the email-link branch and the new-account branch (each `writeProfileById`, then `stripe.customers.update` metadata; the new-account branch then the set-password email and the `checkout_session_id` sign-in marker, including its re-read after a twin delivery linked the row), and the existing-profile branch their retry takes (`updateUserProfile`, `priorStatus`)
- **Why**: The signed-out path writes the profile link first and does the rest afterwards. If a later step fails (the Stripe metadata call, or the new-account branch's re-read after a twin delivery linked the row), Stripe retries, but the retry finds the profile by customer and takes the existing-profile branch, which redoes none of it. It also reads the just-stored status as `priorStatus`, so the Beehiiv lifecycle enrollment is skipped as a re-delivery. On the new-account branch the lost steps include the set-password email and the sign-in marker, so the buyer cannot sign in until `scripts/check_stuck_signups.py` sends a link at 24 hours. Predates the Black Friday change. A fix needs a record of which follow-up steps finished. Related: IMP-246. Owner chose to log it for later (2026-11-25).
- **Noted**: 2026-11-25

### Decide a signed-out buyer's billing history from Stripe, not from a stored customer id

- **ID**: IMP-414
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `hasBillingHistory` in `handleCheckoutCompleted`, `frontend/app/api/stripe/webhook/route.ts`; the signed-in customer write in `POST`, `frontend/app/api/stripe/checkout/route.ts`
- **Why**: The webhook counts any stored `stripe_customer_id` as billing history, but the checkout route stores one as soon as a signed-in user opens checkout, before any payment. So someone who opens a signed-in checkout, abandons it, then takes a signed-out trial under the same email has that trial cancelled as a second trial and is sent the "log in and re-subscribe" email. The checkout route itself would have offered the trial, since it decides from Stripe's subscription history. They recover by logging in. Predates the Black Friday change. Owner chose to log it for later (2026-11-25).
- **Noted**: 2026-11-25

### Split or trim admin alerts that would pass Telegram's message length limit

- **ID**: IMP-415
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `notifyAdmin` in `frontend/lib/notifications/admin.ts`; its longest caller, `alertUnlinkedPaidCheckout` in `frontend/app/api/stripe/webhook/route.ts`
- **Why**: `notifyAdmin` posts the whole message to Telegram's `sendMessage` and, on a refusal, only logs it. Telegram caps message text at 4,096 characters (its Bot API docs, reported by review; not observed here), so an oversized alert never reaches the owner. The duplicate-purchase alert lists up to 100 subscriptions per live status (read in the code). Splitting long messages, or trimming with a "+N more" line, would keep every alert deliverable. Needs roughly 25+ live subscriptions on the customers involved today.
- **Noted**: 2026-11-25

### Make the upgrade page's "before the sale" tests depend on their clock

- **ID**: IMP-416
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `answerPromotion` and the `renderDuring('upcoming', ...)` cases in `frontend/app/upgrade/page.test.tsx`
- **Why**: These cases set a "before the sale" clock, but `answerPromotion` stubs `/api/promotion` to return the given state whatever the time (read in the test), so the clock never decides the outcome. A coverage review's mutation run moved all four clocks to mid-sale and the suite stayed green (reported by review). Have the stub answer from the real `getPromotionStatus(Date.now())` for these rows, or rename them "on an upcoming answer". Matters for the next sale, which reuses this page through a new promotion entry.

### Pull the read-only query call, the `gh api` reader and the owner-email helpers into `src/utils`

- **Type**: plan
- **Category**: refactor
- **Where**: `read_only_query`, `github`, `plural` and `ARIZONA` in `scripts/check_scheduled_jobs.py`; `registered_inventory` in `src/predictions/archive_inputs.py`; the read-only call in `scripts/benchmark_compare_form.py`; `github` in `scripts/catch_up_compare_forecasts.py`; `plural`, `ARIZONA` and `render_html`'s email shell in `scripts/investigate_missing_game_requests.py`; `ARIZONA` in `scripts/team_cleanup/apply_stage.py`; `send_email` in `src/utils/resend_email.py`
- **Why**: Each is now copied in two or three scripts, and the copies already differ (checked 2026-11-25). The read-only call raises `SourceUnreadable`, `RuntimeError` or `ValueError` with 60, 60 or 40 s timeouts. Only the scheduled-jobs `github` stops after one outage and catches `OSError`/`ValueError`. So a fix to the endpoint, the API version header or the retry reaches one copy. Importing an existing copy was impractical because of its heavy imports. Fold in hiding Resend's response body inside `send_email` on Actions, which today only the scheduled-jobs check does, with a log filter.
- **Noted**: 2026-11-25

### Make two lines of the scheduled-jobs email say what they mean

- **Type**: direct
- **Category**: readability
- **Where**: `evaluate_workflow` (the `due is None` branch) and `subject` in `scripts/check_scheduled_jobs.py`
- **Why**: A workflow reads "awaiting its first scheduled run" until its first due time plus grace has passed (`latest_due` returns None), even when that run already fired and did its work. And `subject` counts every `kind == "problem"` finding, which includes the "Check incomplete" lines (`incomplete_finding` keeps the default kind), so a day with one unreadable source reads "1 problem" while the log's count line says "problems 0, incomplete 1". Both checked in the code 2026-11-25.
- **Noted**: 2026-11-25

### Let a signed-in parent's report-card request save its lead row

- **Type**: direct
- **Category**: reliability
- **Where**: the `report_card_leads` insert policy in `supabase/migrations/20260329000000_create_report_card_leads.sql`; the lead insert in `POST` of `frontend/app/api/reports/team-card/route.ts`
- **Why**: The table's only policy is "Allow anonymous inserts" for `anon` (read from live `pg_policies` 2026-11-25), and the route inserts with the cookie-bound `createServerSupabase` client. So a signed-in parent's row is refused and only logged as "Failed to save report card lead"; they still get the report and the Beehiiv sync. Lead counts therefore miss signed-in requesters.
- **Noted**: 2026-11-25

### Hand the match-prediction shadow log to after()

- **Type**: direct
- **Category**: reliability
- **Where**: the `void maybeLogMatchPredictionShadow(...)` call in `POST` of `frontend/app/api/match-prediction/route.ts`
- **Why**: It starts before the response and may still be pending when the route returns, the pattern that kept report-card leads from reaching Beehiiv: Vercel freezes the function once it responds, so shadow-log rows can stall or die. It only writes when `ENABLE_MATCH_PREDICTION_SHADOW_LOGGING === 'true'`; whether that is set in production was not checked. Wrap it in `after()` from `next/server`, as the report-card and newsletter routes do.
- **Noted**: 2026-11-25

### Share one getInvoiceSubscriptionId between the webhook and the cash forecast

- **Type**: direct
- **Category**: refactor
- **Where**: `getInvoiceSubscriptionId` in `frontend/app/api/stripe/webhook/route.ts` and in `frontend/lib/admin/month-projection.ts`; `frontend/lib/stripe/server.ts`, beside `extractPeriodEnd`, as the home
- **Why**: Two private copies share a name but fall back differently: the webhook's to the pre-basil top-level `invoice.subscription`, the forecast's to line items. For an invoice whose subscription shows only on a line item, the webhook's `invoice.paid` returns early as for a one-time payment, while its `invoice.payment_failed` skips the ended-subscription check and carries on into Dunning. One exported helper covering parent, then line items, then the legacy field would serve both. `extractPeriodEnd`'s comment there names the wrong API versions (dahlia/clover; the move was 2025-03-31.basil), so fix it in the same pass.
- **Noted**: 2026-11-25

### Find out whether the first card-decline email is being skipped

- **Type**: investigate
- **Category**: reliability
- **Where**: `handleSubscriptionUpdated` and the `prior.status === 'past_due'` re-delivery check in `handleInvoicePaymentFailed`, `frontend/app/api/stripe/webhook/route.ts`
- **Why**: `handleSubscriptionUpdated` stores the retrieved status, so a failed renewal writes `past_due`, and the failed-invoice handler treats a stored `past_due` as a re-delivery and returns before enrolling Dunning. If Stripe's `customer.subscription.updated` is handled before the first `invoice.payment_failed`, the first "update your card" email never goes out. A failed-card subscription checked 2026-11-25 had no Dunning journey until it ended. Count failed-card subscriptions with no Dunning journey at their first failure (keep the count out of this file), then pick a fix; telling a first delivery from a re-delivery likely needs a record of which invoice already enrolled.
- **Noted**: 2026-11-27
- **Update (2026-11-30)**: `invoice.paid` had the same stored-status gap (a trial's `customer.subscription.updated` arrives about an hour before the charge) and now decides from the Beehiiv lifecycle through `setLifecycle`'s `unlessAlready`. The same read is a candidate here, with a limit: a lifecycle already `past_due` shows that an earlier event wrote it, not which invoice that was or that Dunning enrolled.
- **Update (2026-12-08)**: `handleInvoicePaymentFailed` now stands down when the live subscription has a cancellation scheduled, and `handleSubscriptionUpdated` owns that subscriber: it voids the failed renewal and routes `canceling`. The same root cause opens a new path. A customer can withdraw the cancellation before the subscription update for that renewal is handled. The update then stores `past_due` and routes nothing, and later failure deliveries exit at the `prior.status === 'past_due'` check, so that bill gets no Dunning. Separately, a past-due canceller who withdraws while Stripe still reports the subscription `past_due` (an older bill unsettled after the void) stays `canceling` in Beehiiv, because the reactivation branch requires `active`. A fix would route `past_due` from the update handler on a withdrawal while past due. It must also set `last_failed_invoice_url` from the open latest invoice: only the failure handler writes that field and nothing clears it, so it can carry a stale link. The owner chose to note this rather than fix it in the void-on-cancel change.

### Share one JSON content-type check across the public routes

- **Type**: direct
- **Category**: refactor
- **Where**: the `content-type` 415 check in `POST` of `frontend/app/api/newsletter/route.ts`, `frontend/app/api/reports/team-card/route.ts`, `frontend/app/api/matchbalance-inquiry/route.ts` and `frontend/app/api/stripe/checkout-login/route.ts`
- **Why**: All four copy the same `startsWith('application/json')` test, so a fix reaches one copy. A shared predicate in `frontend/lib/api/` could also compare the media type before `;` exactly, which would stop accepting `application/jsonp` (harmless today, since a browser must preflight that type).
- **Noted**: 2026-11-27

### Top up a partly filled drainer batch, not only an empty one

- **Type**: direct
- **Category**: performance
- **Where**: `process_all` and `process_topup_teams` in `scripts/process_missing_games.py`
- **Why**: `process_all` calls `process_topup_teams` only when `get_pending_requests` returns no rows, so a run that finds 1-39 queued teams scrapes just those and leaves the rest of its 40 slots unused. On 2026-11-26/27, 4 of 48 hours averaged about 11 queued teams and 51 scrapes, against about 85 scrapes in hours with no queue. Top-ups found about 0.6 new games per scrape in the week of 2026-11-24. Fill the shortfall with `_fetch_topup_teams`, excluding the queued team ids, as `drain_queue` already does for Clear Queue.
- **Noted**: 2026-11-30

### Count only our own scrapes in the viewed-team and yesterday-game cooldowns

- **Type**: direct
- **Category**: reliability
- **Where**: `scraped_within_cooldown` and `DEFAULT_COOLDOWN_HOURS` in `scripts/enqueue_viewed_teams.py`; `scraped_today` in `scripts/enqueue_yesterday_games.py`
- **Why**: Both read `teams.last_scraped_at`, which the importer also stamps when an opponent's page is scraped, so a team can be skipped for a scrape we never made. `find_recently_active_teams` already counts only our own GotSport success/partial `team_scrape_log` rows, merge-resolved, through its `recent_own` CTE (`20261201120100`); mirror it.
- **Noted**: 2026-11-30

### Read every grant form PostgreSQL accepts in the shared function-grant replay

- **Type**: direct
- **Category**: testing
- **Where**: `_function_grantees` in `tests/unit/test_public_column_grants_migration.py` (and `_signature` in `tests/unit/test_scrape_requests_rls_migration.py`), used by `test_the_owner_run_writers_are_closed_to_the_browser_roles` in `tests/unit/test_browser_write_grants_migration.py`
- **Why**: It matches a function only when its name is followed by an argument list, and `_signature` compares type spellings literally (`int, bool` is not `integer, boolean`), so a later GRANT with no argument list or with alias types, a grant ON ROUTINE, or a DROP with no argument list followed by a plain CREATE leaves the guard green. A 2026-11-30 security review wrote eight such later migrations and saw each pass while local PostgreSQL 17 let a browser role execute (reported by review); the no-argument-list form already appears in existing migrations. The three scrape RPCs have their own "no later migration names them" guard; every other owner-run function relies on this helper alone.
- **Noted**: 2026-11-30

### Require a sighting to be more than a day newer than our scrape in the opponent-frontier rescrape list

- **Type**: direct
- **Category**: reliability
- **Where**: `select_targets` in `scripts/enqueue_opponent_frontier.py` (the `t > newest` count of later sightings)
- **Why**: `drain_queue.py` logs a Clear Queue batch's scrapes before importing it, so a game between two teams scraped in one batch is saved after both log rows, up to hours later, and counts as a new sighting of the team whose page did not supply it. `find_topup_teams` requires a sighting more than a day newer than our own scrape for this reason (migration `20261201120100`); the rescrape list compares with no margin.
- **Noted**: 2026-11-30

### Decide how long to keep ranking input archives in Storage

- **Type**: plan
- **Category**: reliability
- **Where**: `publish_archive` in `src/rankings/archive_storage.py`, run by the "Preserve verified prediction inputs privately" step of `.github/workflows/calculate-rankings.yml`; Storage bucket `prediction-input-archives`
- **Why**: Nothing removes old archives, and a weekly ranking run adds a lot of new objects. Objects are content-addressed, but most games, teams and explainability pages change every week. Measured in `storage.objects`: the 2026-11-24 run created about 19,700 new objects (about 935 MB) before the job's time limit stopped it. Measure one complete run once the parallel upload finishes one, then choose a retention rule or archive fewer tables.
- **Noted**: 2026-11-30

### Stop enrolling a lifecycle automation when the lifecycle write failed

- **Type**: direct
- **Category**: reliability
- **Where**: `syncLifecycle` (its unguarded callers `handleSubscriptionUpdated`, `handleInvoicePaymentFailed` and `handleChargeRefunded`) and the inline `setLifecycle`-then-`enrollInLifecycleAutomation` pairs in `handleCheckoutCompleted` (all but the direct-to-paid branch) and `handleSubscriptionDeleted`, `frontend/app/api/stripe/webhook/route.ts`
- **Why**: Without `unlessAlready`, a `setLifecycle` that returns false (a Beehiiv error, or no subscriber) is still followed by an enrollment. The automations gate their emails on the lifecycle, and Paid Drip and Cancellation Save allow one enrollment each (checked live 2026-11-30), so that journey sends nothing and uses up the subscriber's only entry. The guarded paths (`invoice.paid`, and checkout's direct-to-paid branch) already skip enrollment when nothing was written. The fix is to enroll only when `setLifecycle` returns true; these callers need no `unlessAlready` set.
- **Noted**: 2026-11-30

### Find out whether signed-in trial buyers miss Trial Onboarding when the $0 invoice lands first

- **Type**: investigate
- **Category**: reliability
- **Where**: the enrollment rule (`priorStatus !== subscription.status`) in `handleCheckoutCompleted` and the profile write in `handleInvoicePaid`, `frontend/app/api/stripe/webhook/route.ts`
- **Why**: `handleInvoicePaid` can store the subscription status before checkout fulfillment runs. For a signed-in trial buyer whose $0 trial-opening `invoice.paid` is handled first, checkout reads `trialing`, equal to the new status, treats the purchase as a re-delivery and skips Trial Onboarding. The direct-to-paid branch keys on the Beehiiv lifecycle instead and is not affected; the trialing and canceling branches still key on stored status (a canceling checkout after an `invoice.paid` that found no Beehiiv subscriber also skips Cancellation Save). Inferred from the code, not measured: count trial buyers with no Trial Onboarding journey (keep the count out of this file) before choosing a fix. Related: IMP-246, IMP-413.
- **Noted**: 2026-11-30

### Read bands written with any dash or a space in age_from_name

- **Type**: direct
- **Category**: reliability
- **Where**: `age_from_name` and its `_BAND` / `_BARE_YEAR` patterns in `scripts/import_athletes2events_event.py`
- **Why**: `_BAND` takes a band only when its years are joined by an ASCII `-` or `/`, so `2013–12B` (en dash), `2013 12B` and `2013B/12B` come back as the single birth year 2013, in every importer that reads names through it (checked 2026-11-30 by calling it). `src/utils/team_utils.extract_band_birth_year` already folds every dash through `src/tournaments/cohort_labels.ascii_dashes`. No live Heartland name had either form on 2026-11-30, and Heartland's `file_on_stored_board` refuses a re-file when a name carries a second number, so this is a guard for later imports.
- **Noted**: 2026-11-30

### Decide whether the other importers should accept a link on the other board a birth year fits

- **Type**: plan
- **Category**: reliability
- **Where**: `off_board_links` in `scripts/import_tourneycentral_event.py` (imported by `import_htgsports_event.py`), `import_athletes2events_event.py`, `import_demosphere.py`, `import_yssl.py` and `import_soccereventsgroup_event.py`; model: `file_on_stored_board` in `scripts/import_heartland.py`
- **Why**: A single birth year fits two boards, and an operator band recheck can move a linked team to the other one; a driver whose own reading of the name gives the first board then refuses the link in `off_board_links` and the scheduled run goes red, which is what happened to Heartland on 2026-11-23. The owner approved accepting such a link for Heartland only (2026-11-30). Extending it is the owner's call. The repeated `("already_linked", "linked_existing", "relinked")` tuple would then belong in the shared helper module IMP-389 proposes.
- **Noted**: 2026-11-30

### Read the age of Athletes2Events names the roster pass leaves out as a single ambiguous birth year

- **Type**: investigate
- **Category**: reliability
- **Where**: `age_from_name` and the roster age reading in `build_roster` (`scripts/import_athletes2events_event.py`)
- **Why**: Event 183's guarded dry run (2026-12-01) left out 38 teams, every one "birth year N could be N or N+1"; 21 of them carry `U18/19`, a 2007/08 or 2008/09 band, or play in a U19 division, so most look readable as u19. `FRAM SC, GA09/10, Pineda` read no age from its name (the league is glued to the band) and fell back to its division, correct there only because the division matched.
- **Noted**: 2026-12-01

### Stop reading a band's trailing gender letter as an Athletes2Events squad letter

- **Type**: plan
- **Category**: reliability
- **Where**: `_LETTER_ON_YEAR` and `_squad_marks` in `src/models/athletes2events_matcher.py`
- **Why**: `_squad_marks("Placer United 2009/10B ECNL RL")` returns squad code `squad-b` (checked 2026-12-01): `_LETTER_ON_YEAR` splits the boys letter off `2009/10B` as if it were squad B, so against a stored row carrying another squad code (an `RCL1`) the code sets differ and a duplicate is created. Surf Cup writes `2009/10B` often; a real squad letter (`B15C`) must keep reading.
- **Noted**: 2026-12-01

### End a guessed club at a glued EA league in the default club stop

- **Type**: direct
- **Category**: reliability
- **Where**: `_CLUB_STOP` and `split_club` in `scripts/import_athletes2events_event.py`, used by the Tourney Central, HTG Sports, Heartland and Demosphere drivers
- **Why**: `split_club("CC Surf EA2 BU16", <non-Athletes2Events host>)` returns club `CC Surf EA2` (checked 2026-12-01), so a team with a blank club cell is filed under that club with its name cut to `BU16`. `_A2E_CLUB_STOP` already stops at `EA\d?` (`CC Surf`), as both stops do at `ECNL\d*`; whether the other drivers should share it is the owner's call (Athletes2Events-only rules, 2026-11-19).
- **Noted**: 2026-12-01

### Move the bot-merge unwind scripts into the merging-duplicate-teams skill

- **ID**: IMP-420
- **Status**: open
- **Type**: plan
- **Category**: dx
- **Where**: `unwind_merge.py`, `run_batch.py`, `absorb.py`, `move_window.py`, `reused_id_split.py`, `correct.py`, `sweep_check.py` and `verify_round2.py` under the gitignored `data/backups/bot_merge_unwind_20261130/`; target `.claude/skills/merging-duplicate-teams/scripts/`
- **Why**: The skill has scripts for reverting a logged batch or every merge by an actor, but describes undoing one merge together with its alias and game-side repairs only as manual steps (the Reverting section of `references/pipeline-gotchas.md`). On 2026-11-30 and 12-01 these scripts undid or corrected ~230 bot merges one `team_merge_map` row at a time. Each run reverted the merge, moved the restored row's alias home, moved the post-merge sides, hid copies and unscored fixtures, and logged an undo. Kept only in a gitignored folder, they are lost on another machine. Port them with dry-run defaults, no hardcoded uuids or paths, and tests against a supabase-py double. Leave out the confidence rules in that folder's `analyze_candidates.py`: Step 5 review showed they were too loose.
- **Noted**: 2026-12-01
- **Update (2026-12-14)**: A second candidate source for the single-merge revert: `revert_one_merge.py` in the gitignored `data/exports/fused_rows_2026-12-09/`, written for one merge on 2026-12-09. It guards on the `team_merge_map` row and both teams, predicts the alias moves, writes its log before the revert and reads the result back. `apply_vetted_team_merges.py --revert` needs a batch log, and `revert_fuzzy_auto_merges.py` reverts every merge by one actor since a time, so neither undoes one merge on its own.

### Make the revert_team_merge test double move aliases the way the RPC does

- **ID**: IMP-421
- **Status**: open
- **Type**: plan
- **Category**: testing
- **Where**: `_Rpc._revert` in `tests/unit/test_apply_vetted_team_merges.py`; `point_back` in `scripts/apply_vetted_team_merges.py`
- **Why**: The real `revert_team_merge` moves every alias on the survivor whose `provider_team_id` appears on a game side filed under the restored row, which can carry the survivor's own id or a third squad's onto the restored row. The double only deletes the map row and clears `is_deprecated`, and `point_back` repoints only the logged rows still on the survivor, so no `--revert` test can see an alias the RPC misplaced. Give the double the production rule and add a test with a restored-row game carrying the survivor's own id. The rule itself is covered by `check_revert_rpc_alias_rule` in `scripts/check_merge_skill_assumptions.py`, which fails when the function body changes.
- **Noted**: 2026-12-01

### Share one typing and submit helper across the frontend page tests

- **ID**: IMP-422
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: every `*.test.tsx` under `frontend/` that sets a controlled field through the native `value` setter (`Object.getOwnPropertyDescriptor(…, 'value')`) or dispatches `new Event('submit', ...)` on a form; target `frontend/test/`, with `fill` in `frontend/components/MatchBalanceInquiryForm.test.tsx` (input and textarea) as the model
- **Why**: On 2026-12-02 a grep found the value-setter copy in 12 test files and the submit dispatch in 5. A React or happy-dom change to how controlled inputs see value writes would need the same fix in each. Grep for both patterns again when starting. Raised by review of the member-paywall fix; owner chose to note it for later.
- **Noted**: 2026-12-02

### Stamp opponent-discovery teams and aliases, and Clear Queue scrape times, in UTC, not the machine's local time

- **ID**: IMP-423
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `create_team_and_alias` in `scripts/discover_teams_from_opponents.py` (`created_at` on its `teams` insert and its `team_alias_map` upsert); `_bulk_log_team_scrapes` in `scripts/drain_queue.py` (`now_iso`, written to `team_scrape_log.scraped_at` and `teams.last_scraped_at`)
- **Why**: A naive local timestamp is stored as if it were UTC. The scheduled runs (`unknown-opponent-hygiene-weekly.yml`, `clear-queue.yml`, both `ubuntu-latest`) write UTC and are unaffected, but a local run in Arizona (UTC-7) stores these times 7 hours early. The admin dashboard reads stored times as UTC and shows them in Arizona time (`format_az` in `dashboard.py`), so such rows display 7 hours early (a team's "Created At" and "Last Scraped", an alias's "Created") and Team Discovery's "Created within" window drops them 7 hours early. Same defect as "Stamp new team aliases in UTC, not the importing machine's local time" and "Stamp Clear Queue's completed_at in UTC", which names `_finalize_queue_items` only. Older rows cannot be corrected reliably, since nothing records which machine wrote them. Use `datetime.now(timezone.utc)`.
- **Noted**: 2026-12-02

### Cap or page Team Discovery Review's per-team cards

- **ID**: IMP-424
- **Status**: open
- **Type**: direct
- **Category**: performance
- **Where**: the `for idx, row in enumerate(disc_rows):` loop in the Team Discovery Review section of `dashboard.py`, which draws one `st.expander` card per alias that `load_discovered_teams` returns
- **Why**: The page draws every card on every rerun, uncapped. On 2026-12-02 the default "Last 7 days" window held 1,811 `direct_id` aliases and "Last 30 days" 8,009 (SQL count). A view-only smoke test on production reported 34-95 s per Sort-by rerun at 7 days, and the 30-day view never finished rendering; Streamlit kept rendering a closed tab and logged about 2.2M closed-socket errors. The overview table above already lists every row, so cap the cards (the scrape-status list stops at 100) or page them.
- **Noted**: 2026-12-02

### Count a trial whose cancellation is dated after its trial end as still converting

- **ID**: IMP-427
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `buildCashForecast` (trial charges) and `computeTrialProjection` (`landingOpen`) in `frontend/lib/admin/month-projection.ts`, both of which treat any `isCancellationScheduled` trial as converting $0
- **Why**: Stripe still invoices at `trial_end` when `cancel_at` falls after it, since the first paid period runs until `cancel_at` (prorated under flexible billing). Only a custom cancel date set by hand in the Stripe Dashboard or API produces this: the portal sets `cancel_at` to the trial end, and no repo code writes `cancel_at`. Live Stripe on 2026-12-03 showed no trial in this state, so review of the open-trial-rate change skipped it. To fix, compare the effective cancellation date with `trial_end` through one shared predicate used in both places.
- **Noted**: 2026-12-03

### Re-base the job check's rankings deadline if ranking runs keep starting later

- **ID**: IMP-428
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `RANKINGS_DEADLINE` in `scripts/check_scheduled_jobs.py` (30 hours after the Monday 12:30 UTC slot), and the Tuesday `0 19 * * 2` all-clear cron in `.github/workflows/scheduled-jobs-check.yml` that sits after it
- **Why**: Scheduled `calculate-rankings.yml` runs started later and later after their slot over the 15 Mondays to 2026-11-30: about 5-9 hours in Sep-Oct, 9-10 in early Nov, 11.6 on 11-23 and 14.3 on 11-30 (`gh run list --event schedule`, read 2026-12-03). With a 2.5-3.7 hour run that still fits 30 hours, but daily crons started 20-21 hours late on 2026-12-01..02; if the Monday run starts that late, the Tuesday all-clear reports a complete publication as stale. The other jobs' grace became 36 hours on `fix/job-check-noise`; this deadline was left at 30. Moving it also moves the Tuesday cron, which is the owner's call.
- **Noted**: 2026-12-03

### Count the unscored-games window from the job check's printed date

- **ID**: IMP-429
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `UNSCORED_GAMES_QUERY` (its `ARIZONA_TODAY` anchor) and `unscored_findings` in `scripts/check_scheduled_jobs.py`
- **Why**: The SQL takes today's Arizona date from the database's `now()` when the query runs, while the line's "checked" date is `az_date(now)` from the start of the script. A run that straddles 07:00 UTC (Arizona midnight) counts games 8 to 28 days before one date and prints the other, which can change the verdict for a provider at the 20-game or majority threshold. Build the query from the report's own Arizona date. Rare: the daily cron is 06:41 UTC and a run takes minutes.
- **Noted**: 2026-12-03

### Let a renamed step stop holding an old failure on the job check

- **ID**: IMP-430
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `clears` in `evaluate_workflow` and `steps_ended` in `scripts/check_scheduled_jobs.py`
- **Why**: In a workflow with several crons (today Compare Live Monitoring and the job check itself), a failed run is cleared only when a later counted run succeeded every step name that failed. A fix that renames the failed step, edits an unnamed `run:` step's first line or bumps an action's version (GitHub names unnamed steps `Run <first line>` / `Run <action>@<ref>`) leaves the old name in no later run, so the failure stays on every email until it leaves the 15-day history. Treating an absent name as cleared would instead let a daily capture clear a renamed Monday-review failure, so the rule needs a decision.
- **Noted**: 2026-12-03

### Let the vetted club-name applier fill a blank club

- **ID**: IMP-433
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/apply_vetted_club_names.py` `load_vetted` (`REQUIRED_FIELDS`), the guarded write in `main` (`.eq("club_name", entry["from_club"])`), and the `--revert` branch of `main`
- **Why**: `load_vetted` raises when an entry's `from_club` is empty or null, so one blank-club team stops the whole file, and the write guard cannot match NULL anyway. The `--revert` branch skips `load_vetted`, so a log row with an empty `from_club` would be written back as an empty string, not NULL. On 2026-12-04 one of 40 owner-typed club fixes had a blank club and needed a hand-guarded SQL update and a hand-written log, the workaround the `normalizing-club-names` skill now documents. Accept a null `from_club`, guard that write with `.is_("club_name", "null")`, and have `--revert` write NULL back under a guard on the written value.
- **Noted**: 2026-12-04

### Key the MLS NEXT Kitman club tables by Kitman club id, not club name

- **ID**: IMP-434
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `club_state_or_blank` and `plays_up` in `src/models/mlsnext_kitman_keys.py`, reading `config/mlsnext_kitman_club_states.json` and `config/mlsnext_kitman_play_up_clubs.json`
- **Why**: Both look a club up by its exact Kitman name, and Kitman renames clubs: on 2026-12-04 "Columbus Crew" became "Columbus Crew SC", which held the club's new U15 HD squad for a missing state. A rename of a play-up club (San Jose Earthquakes is the only one) would turn `plays_up` false, so `team_ages_for_squad` stops accepting its one-board-younger teams and its games stop matching, with no hold to show it. `squads.csv` already carries `club_id`.
- **Noted**: 2026-12-04

### Cache the importer's team age check for the run

- **ID**: IMP-435
- **Status**: open
- **Type**: direct
- **Category**: performance
- **Where**: `GameHistoryMatcher._validate_team_age_group` in `src/models/game_matcher.py`, reached from `_match_by_provider_id` (and so from `MlsNextKitmanGameMatcher._match_team`)
- **Why**: It runs one `teams` `age_group, gender` query per call with no cache. The 2026-12-04 MLS NEXT import (21,498 rows) made 21,537 of them at about 0.1 s each, and its import step took 54.5 of the job's 60 minutes (8 the week before), so the job timeout went to 120 as a stopgap. The check only reads, so a per-run dict keyed by `team_id_master` would make it one query per team.
- **Noted**: 2026-12-04

### Keep the home page's Recent Movers through a failed refresh instead of caching an empty box

- **ID**: IMP-436
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: the movers `try`/`catch` around `api.getRankings` in `Home` in `frontend/app/page.tsx`
- **Why**: `movers7d`/`movers30d` stay empty when `api.getRankings` throws, the page is ISR (`revalidate = 3600`) and `RecentMovers` only renders the lists it is handed, so a refresh whose lookup times out caches "No significant rank changes in the past 7 days" for an hour. `/` is prerendered at build, where the movers RPC can time out and there is no earlier page to keep, so the fix is to log, then rethrow unless `NEXT_PHASE` is `phase-production-build` (the board page's rule). The stats catch can stay, since `HomeStats` falls back to fixed numbers. Not seen recently: Vercel's runtime-error log, which records this catch's `console.error` line, showed nothing for `/` in the 7 days to 2026-12-04.
- **Noted**: 2026-12-04

### Animate the board row's tap shrink, which Tailwind v4 snaps

- **ID**: IMP-437
- **Status**: open
- **Type**: direct
- **Category**: readability
- **Where**: the row `Link` className in `RankingsRow` in `frontend/components/RankingsTable.tsx` (`active:scale-[0.997]` with `transition-[background-color,box-shadow,opacity,transform]`)
- **Why**: Tailwind v4's `scale-*` utilities set the CSS `scale` property, not `transform` (checked in the installed tailwindcss 4.2.2 dist, 2026-12-04), so the arbitrary transition list never animates the press shrink and it snaps. Name `scale` in the list instead of `transform`.

### Correct the stated purpose of the FAQ markup now that Google dropped FAQ rich results

- **ID**: IMP-440
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `frontend/components/BlogFAQSchema.tsx` (`BlogFAQSchema` doc comment); `frontend/lib/blog-faqs.ts` (header comment above `BLOG_FAQS`, "rich snippet eligibility"); IMP-070's **Why**
- **Why**: The doc comment says the FAQPage markup "Helps Google display FAQ rich results in search". Google's Search Central updates page says the feature "will no longer appear in Google Search starting May 7, 2026" (May 8, 2026) and "is no longer shown in Google Search results" (June 15, 2026). The markup is still valid schema.org, and Google's AI-features guide says its AI search needs no special markup, so state the component's purpose without either claim rather than removing it. IMP-070's rich-result-eligibility rationale needs the same correction.
- **Noted**: 2026-12-04

### Let the hub team-count lookup report a failure instead of 0

- **ID**: IMP-441
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `getRankingsCount` in `frontend/lib/api.ts`; its callers `AgeGroupPage` (`frontend/app/rankings/age/[ageGroup]/page.tsx`) and `StateOverviewPage` (`frontend/app/rankings/[region]/page.tsx`)
- **Why**: It returns 0 on every failure path (state RPC, national RPC, `rankings_view` fallback), while its sibling `getActiveRankingsCount` returns null so callers can tell a failed lookup from a real zero. Both callers hide a zero with their own `> 0` guard, so a new caller that forgets it prints "0 Boys teams" whenever the lookup times out (the national count failed 451 of 864 calls on 2026-12-04, in bursts during page rebuilds). Return `number | null` and hide on `null`. IMP-402 would move `StateOverviewPage` to `getActiveRankingsCount`, leaving `AgeGroupPage` as the only caller. Owner chose to note it rather than widen the fast-boards count PR (2026-12-04).
- **Noted**: 2026-12-04

### Follow a merge before the unknown-opponent cleanup writes a link

- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/apply_unknown_opponent_matches.py`, and the alias writes in `scripts/auto_match_unknown_opponents.py` and `scripts/discover_teams_from_opponents.py`
- **Why**: The cleanup runs daily, so it also runs while the team-cleanup autopilot applies merges (Wednesday to Sunday). Between due diligence reading a match and the apply step writing it (about 1-20 minutes in run 46908591918), a merge can retire the target team. The link then stays on the retired id, and later imports through it put games there, because none of these writers reads `team_merge_map`. Rankings resolve merges, so the effect is small. Resolve the target through `team_merge_map` before writing.
- **Noted**: 2026-12-04
- **Update (2026-12-10)**: Still open after the second-squad guard: its check resolves the candidate through `team_merge_map` before reading games (`src/utils/second_squad_guard.py`), but writes nothing, and `scripts/apply_unknown_opponent_matches.py` still writes the approved list's target as given, without reading the team.

### Stop an older import moving a team's last_scraped_at backward

- **Type**: direct
- **Category**: reliability
- **Where**: `bulk_update_last_scraped_at` (`supabase/migrations/20260422000000_add_bulk_update_last_scraped_at.sql`) and `_update_team_scrape_dates` (`src/etl/enhanced_pipeline.py`)
- **Why**: The RPC assigns the batch's newest `scraped_at`, which comes straight from the CSV rows, and never takes the `GREATEST` with the stored value, so re-importing an earlier scrape moves a team's `last_scraped_at` backward. The team then looks stale and is re-selected sooner by every selector that gates on it; the top-up's own-scrape arm deliberately does not read it. Use `GREATEST(t.last_scraped_at, u.last_scraped_at)`.
- **Noted**: 2026-12-04

### Count the drainer's dispatched runs in the job-check email's "fired" line

- **Type**: direct
- **Category**: reliability
- **Where**: `frequent_counts` and `read_and_evaluate` in `scripts/check_scheduled_jobs.py` (the frequent-workflow line, e.g. "Process Missing Games: fired 15 of 672 scheduled times in the last 7 days (15 succeeded)")
- **Why**: The line reads only `schedule` runs, while `process-missing-games.yml` runs about every 30 minutes on an outside `workflow_dispatch` whose actor is the owner's account. From 2026-11-28 to 12-04, 15 runs on main were scheduled and 341 were dispatched (gh API counts, 2026-12-04). The weekly all-clear therefore shows a healthy drainer at 2% of its schedule, and a failed dispatched drain never reaches the failure line. Decide which dispatches count (the owner's account also starts manual dry runs) before widening the read.
- **Noted**: 2026-12-04

### Keep a failed selection read in the opponent-frontier job from printing response bodies into public Actions logs

- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/enqueue_opponent_frontier.py` `main` (its call to `select_targets`)
- **Why**: No exception boundary wraps the selection reads, and several of them select GotSport ids (`games` home/away provider ids, `teams`/`team_alias_map` `provider_team_id`, the active-row read). postgrest-py (pinned through the locked supabase 2.18.1) turns any response it cannot validate into `APIError(generate_default_error_message(r))`, whose `details` is `str(r.content)`, the raw body. An uncaught traceback would then print that body into the public log. Catch read failures in `main`, log a fixed operation name and the error category, and exit 1 without rendering the exception. Raised by the Codex review of the daily re-scrape change; the owner chose to note it. Related: "Keep the sibling enqueue jobs' dry-run previews and httpx request lines out of public Actions logs".
- **Noted**: 2026-12-07

### Share the active-queue-row reader between the enqueue jobs and stop it re-reading aliases

- **Type**: direct
- **Category**: refactor
- **Where**: `scripts/enqueue_yesterday_games.py` `load_active_requests` (with `ACTIVE_REQUEST_COLUMNS`, `ACTIVE_STATUSES`); caller `scripts/enqueue_opponent_frontier.py` `select_targets`
- **Why**: Two producers now use it, but it lives in one producer's script while shared readers live in `scripts/enqueue_helpers.py`. It also calls `expand_to_aliases` itself, one `team_merge_map` read per 100 ids, so the opponent-frontier re-scrape check repeats the alias expansion `select_targets` already did for every candidate (its `group` map). Move it to the helpers and let it accept an expanded map. Left out of the daily re-scrape change to keep that change off the yesterday-games script.
- **Noted**: 2026-12-07

### Retry a refused SincSports schedule fetch the way team pages retry

- **Type**: direct
- **Category**: reliability
- **Where**: `src/scrapers/sincsports_schedule.py` `SincSportsScheduleScraper.fetch_division_codes` and `_fetch_division_page`
- **Why**: Both `raise_for_status` on the first response. On 2026-12-09 a live `scrape_sincsports_tournament_schedule.py --tid RUMBLEOTR --via-proxy` run stopped on its first request, a 403 from SincSports through ZenRows. The same day SincSports refused about 1 in 4 team-page loads at random through ZenRows, which `SincSportsEventsScraper.fetch_team_page` now retries (`_RETRIED_STATUSES`). Only the live `--tid` schedule path is affected; `--from-bundle` makes no requests.
- **Noted**: 2026-12-09

### Use the shared DEFAULT_ALERT_EMAIL in the three alert scripts that hard-code it

- **ID**: IMP-442
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `ALERT_EMAIL` in `scripts/check_stuck_signups.py`, `scripts/investigate_missing_game_requests.py` and `scripts/reconcile_stripe_subscriptions.py`; shared constant `DEFAULT_ALERT_EMAIL` in `src/utils/resend_email.py`
- **Why**: Each sets its default with the literal `"pitchrankio@gmail.com"`, while `DEFAULT_ALERT_EMAIL` in `src/utils/resend_email.py` is what `scripts/check_scheduled_jobs.py` and `scripts/reddit_pulse/finish.py` read. A change of alert address would miss three of five senders. Import the shared constant in all three. Owner chose to note it rather than widen the Reddit Pulse PR (2026-12-09).
- **Noted**: 2026-12-09

### Decide what replaces the SincSports team games page, now SincVIP-only

- **Type**: investigate
- **Category**: reliability
- **Where**: `src/scrapers/sincsports.py` `SincSportsScraper.scrape_team_games` / `_parse_games_from_html` (`games.aspx?teamid=`), called by `scripts/discover_u12_teams.py`; `scripts/import_sincsports_teams.py` loads the same page for `SincSportsScraper._extract_team_info` (the team header) only
- **Why**: On 2026-12-10 a browser load of `https://soccer.sincsports.com/team/games.aspx?teamid=GAF170010A` showed no `#eventTbl` and the text "Become a SincVIP for full access to rankings, team results", so `_parse_games_from_html` returns no games ("No event table found"). The tournament schedule imports do not use this page. The gated page still shows the team header, so the import script's header read is unaffected. Decide whether `discover_u12_teams.py` is retired, moved to tournament schedule pages, or made to fail loudly when it reads zero games.
- **Noted**: 2026-12-10

### Re-check a provider id's link when the provider hands the id to another squad

- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/tgs_matcher.py` `_match_by_provider_id` (skips the age check on an id match); `src/models/game_matcher.py` `_match_by_provider_id` / `_validate_team_age_group`; the approved rows of `team_alias_map`
- **Why**: An approved alias is trusted for as long as it exists, so when a provider reuses an id for a different squad this season's games file onto last season's team. Measured 2026-12-09: 916 of 10,045 TGS ids seen this season point at a record one age band away from the name TGS now gives the id, and a GotSport id handed to a younger squad kept an older squad's games on a U10 board. TGS's override accepts an id match without an age check, the base check compares only the age group and gender a game row carries, and nothing compares the name the provider now gives the id with the linked record. Hold such a game side for review rather than filing it, TGS first. Related: "Re-check a provider link when GotSport hands the record to a squad of the other gender" (the same function, for a squad of the other gender) and IMP-225 (Modular11 reuses a team by provider id without an age check).
- **Noted**: 2026-12-10

### Decide whether the unknown-opponent write step repeats the second-squad check

- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/apply_unknown_opponent_matches.py` `main`; the Approve & Link button of the Due Diligence Review tab in `dashboard.py`
- **Why**: The match step refuses a GotSport link to a team playing this season under another GotSport id, and the write step applies whatever approved list it is given, so a list built or edited by hand links without that check, and approving a held row on the dashboard links it without re-checking, days after the match step checked it (or never, for a run from before the guard). The owner kept the check in the match step alone on 2026-12-10; a copy in the write step needs its own rule for an id already linked to the team. Count the links both paths make past the match step before adding one.
- **Noted**: 2026-12-10

### Make the unknown-opponent job's other steps fail when their script crashes

- **Type**: direct
- **Category**: reliability
- **Where**: `.github/workflows/unknown-opponent-hygiene-weekly.yml`, the "Export unknown opponents", "Due diligence gate", "Execute approved matches" and "Discover new teams from no_match opponents" steps
- **Why**: Each pipes its script into `tee` with no `pipefail`, so the step's status is `tee`'s and a script that crashes leaves it green; the due-diligence and discovery steps then parse counts that default to zero. The job's last step turns the run red for the match step alone, by reading the counts that script prints last. Give each of the four the same treatment, or set `pipefail` in them.
- **Noted**: 2026-12-10

### Re-enable the claude-code-review PR check now that its token was rotated

- **ID**: IMP-443
- **Status**: open
- **Type**: direct
- **Category**: dx
- **Where**: the commented-out `pull_request` trigger in `.github/workflows/claude-code-review.yml` (job `claude-review`)
- **Why**: IMP-104 switched the trigger off because every run was rejected on its first model call, and left rotating `CLAUDE_CODE_OAUTH_TOKEN` as the remaining non-repo work. The owner rotated it on 2026-12-10 (`claude setup-token`, GitHub secret updated that day) for `reddit-pulse-weekly.yml`. Dispatch the review once on a PR to confirm it now passes, and ask the owner whether a non-required Claude review on every PR is wanted before uncommenting the trigger.
- **Noted**: 2026-12-10

### Check the MLS NEXT Kitman club-state table against each club's league opponents

- **ID**: IMP-444
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `club_state_or_blank` in `src/models/mlsnext_kitman_keys.py` (reads `config/mlsnext_kitman_club_states.json`), and the weekly `mlsnext-kitman-scraper.yml` run whose `games.csv` gives each squad's opponents
- **Why**: The table is filled once (`prepare_mlsnext_kitman_club_states.py` never revisits an entry) and nothing re-checks it. "Skyline Soccer Association" sat at PA while every opponent of its U13/U14 AD squads was a Colorado or New Mexico club, so the two teams the importer created landed on the Pennsylvania board until the owner caught it on 2026-12-10. A report-only list of clubs whose table state matches none of their opponents' clubs would surface this before a team is created. Separate from IMP-434, which is about renames.
- **Noted**: 2026-12-10

### Give each game-import process its own build_logs row

- **ID**: IMP-445
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `BUILD_ID` in `config/settings.py` and `EnhancedETLPipeline._log_build_metrics` in `src/etl/enhanced_pipeline.py`
- **Why**: `BUILD_ID` is the process start time to the second, and `_log_build_metrics` looks its row up and updates it by `build_id` and `stage`. Two imports that start in the same second (a Help Clear Queue import and a Process Missing Games import, say) therefore share one row, and the later write replaces the other's counts and its `github_workflow`/`github_run_id` tags, so the dashboard's per-run tables (`_load_queue_run_imports` in `dashboard.py`) lose that run. Rare. A microsecond or uuid suffix would make the row unique; `scripts/diagnose_puri_cup_buckets.py` prints `build_id`, so check it still reads. Raised by peer review on 2026-12-11; the collision is from the code, not observed in data.
- **Noted**: 2026-12-11

### Replace the deprecated use_container_width across dashboard.py

- **ID**: IMP-446
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: every `use_container_width=True` argument in `dashboard.py` (about 50 calls, mostly `st.dataframe`), and the `streamlit>=1.29.0` floor in `requirements.txt`
- **Why**: The locked Streamlit 1.50.0 logs a deprecation warning on every render and names 2025-12-31 for removal; once a release drops it, each call raises `TypeError`, which the sections' `try`/`except` blocks turn into error boxes. The replacement `width='stretch'` needs the floor raised in the same change, since 1.29's `width` takes only an integer. Raised by the API-usage review on 2026-12-11.
- **Noted**: 2026-12-11

### Read a spaced gendered U-age ("GU 12") in the gender screen and the tournament label reader

- **ID**: IMP-447
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `stated_gender` in `scripts/find_cross_provider_duplicates.py` (built on `AFFIX_B`/`AFFIX_G` in `scripts/fix_gender_from_registered_name.py`); `_affix` in `src/utils/team_gender.py`; `_SPACED_U` in `src/tournaments/cohort_labels.py`
- **Why**: `_UAGE_TOKEN` and the normalizer read "GU 12" as a U-age since branch `fix/gendered-spaced-u-age`, but these readers do not (checked 2026-12-11): `stated_gender("EDGE GU 12 Gold")` is None, so the squad-key scan's gender screen cannot refuse "GU 12" against "BU 12" when both rows carry the same stored gender, and `_SPACED_U` (`\b(?:under|u)\s+`) has no B/G prefix, so `read_label` finds no cohort in "GU 12". No live row reaches the gender gap today: the one spaced GU/BU name whose stored gender disagrees is "BU 2007 Pink-PR", a four-digit year. `fix_gender_from_registered_name.py` writes genders, so take a dry-run diff before widening its affix. The broader gender-reader consolidation is the "Read a team's gender with one grammar instead of seven" entry.
- **Noted**: 2026-12-11

### Find why the Affinity WA import made a new row for a squad the club already had

- **ID**: IMP-448
- **Status**: open
- **Type**: investigate
- **Category**: reliability
- **Where**: `_match_team` and `_fuzzy_match_team` in `src/models/affinity_wa_matcher.py`
- **Why**: On 2026-09-14 a WA club's 2026-27 RCL registrations became new team rows instead of matching the club's existing squad rows, which already held those squads' Affinity WA aliases from 2025-26, so each squad's new season sat on a row apart from its history. Six such pairs in one club were merged by hand on 2026-12-11. Find the step that refused the match, and measure how many WA teams the September import split, before fixing it. A transient read error is one candidate ("Stop provider matchers turning a failed search read into a new team").
- **Noted**: 2026-12-11

### Drop the unused get_scrape_eligibility_counts database function

- **ID**: IMP-449
- **Status**: open
- **Type**: direct
- **Category**: refactor
- **Where**: `public.get_scrape_eligibility_counts` (newest definition in `supabase/migrations/20261121000400_scrape_eligibility_reads_placeholder_team_name.sql`) and `PLACEHOLDER_FUNCTIONS` in `tests/unit/test_scrape_activity_predicate.py`
- **Why**: The dashboard's Team Scraping Status section was its only caller, and that section is gone, so nothing in Python, TypeScript or a workflow calls it. The guard test still lists it in `PLACEHOLDER_FUNCTIONS`, so any change to the placeholder-name clause has to redefine it too, as `20261121000400` did, and its `COMMENT ON FUNCTION` from `20260423000000` still says it serves dashboard KPIs. Fix: a hand-applied `DROP FUNCTION IF EXISTS public.get_scrape_eligibility_counts(uuid)` migration with a ledger repair, and taking it off `PLACEHOLDER_FUNCTIONS`; `_newest_definition` picks the latest file holding a body, so it would still find the old CREATE after a drop. Wait until the owner's local dashboard checkout no longer calls it, or that section shows an error. Related: IMP-130.
- **Noted**: 2026-12-11

### Undo the hand-fix name and age logs in time order in the reused-id measurement

- **ID**: IMP-450
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/audit_reused_provider_ids.py` `overlay_from`
- **Why**: Moves are undone sorted by time, but names and ages are undone in `reversed()` list order, which is folder then file order, and the folder list is alphabetical (the 2026-12-10 owner-review folder sorts before the 2026-12-09 ones). A team renamed or relabelled in two logs would end at the later log's prior value, not the earliest one the docstring promises. Measured 2026-12-12: 16 name rows and 5 age rows, no team in more than one, so no current result changes. Sort both by `_file_time` of their source file, with a test of a team changed twice.
- **Noted**: 2026-12-12

### Correct `read_our_csv`'s claim that reconcile logs are not escaped

- **ID**: IMP-451
- **Status**: open
- **Type**: direct
- **Category**: docs
- **Where**: `scripts/fix_band_cohorts.py` `read_our_csv`
- **Why**: Its docstring says the reconcile logs "were never escaped, so unescaping them would strip a leading quote that belongs", but `reconcile_teams_with_gotsport.py` writes its `stored_` and `gotsport_` fields through `csv_safe` (since #1083), and `latest_rows` in the same file unescapes them. A reader trusting the docstring could stop unescaping reconcile logs and read a formula-escaped name with its leading quote.
- **Noted**: 2026-12-12

### Read older games for a reused-id case held only because its merge path cannot be traced

- **ID**: IMP-452
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/audit_reused_provider_ids.py` `Evaluator.propose`
- **Why**: The older-games read runs only when a case is already settled. A case whose id's games sit on a row merged before the read window, with no pre-merge game inside it, is held as "the id's path to the team cannot be traced", and the older read that could trace it never runs (raised in PR review). Measured on the 2026-12-11 live run: no case the run read was held for that reason. Widen the condition to a case whose only hold is the untraced path, with a test, before the weekly stage relies on it.
- **Noted**: 2026-12-13

### Route the out-of-board cohort repair through the age applier's holds

- **ID**: IMP-453
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/repair_out_of_board_cohorts.py` `main` (the `teams.update({"age_group": ...})` over its `planned` rows)
- **Why**: It writes `age_group` from a GotSport re-resolution directly, not through `scripts/fix_band_cohorts.py` `apply_plan`, so the reused-id hold the age-lane-holds plan adds there (`held_reused_id`) does not cover it: a handed-over GotSport id could relabel a team this way. It is operator-run (no workflow) and limited to impossible cohorts by default, which bounds the reach. Write its moves as a plan with `evidence_source` and `gotsport_registration` for the applier, or call the shared hold before writing.
- **Noted**: 2026-12-14

### Retry the reconcile triage's reads when the gateway drops a connection

- **ID**: IMP-454
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` `fetch_games` and `fetch_in`, called per flagged team from `assess` in `main`
- **Why**: A triage over every reconcile log (469 logs, 42,181 flagged teams, 2026-12-15) died with `httpx.RemoteProtocolError` (`ConnectionTerminated`, `last_stream_id:19999`) when the gateway closed the HTTP/2 connection after 20,000 requests. The triage writes its CSV and plans only after the loop, so the whole run was lost. `scripts/audit_reused_provider_ids.py` already retries these errors (`TRANSIENT`, `retrying`); give the triage's reads the same retry.
- **Noted**: 2026-12-15

### Strip league and club abbreviations before the reused-id rule compares squad words

- **ID**: IMP-455
- **Status**: open
- **Type**: plan
- **Category**: reliability
- **Where**: `src/utils/reused_provider_ids.py` `squad_words`, `_NOISE` and `different_squad`; `src/utils/team_name_utils.py` `LEAGUE_PATTERNS`, read through `league_words`
- **Why**: In the read-only age-lane rehearsal of 2026-12-15, the age applier's new reused-id hold kept back 36 rows across the four lanes, and about 3 look like one squad read as two because a word survives the squad-word test: league names (`EDP` against `Kickers White`; `TCSL State` against the club initials `SAVSC`, St. Anthony Village Soccer Club) and region names (`Southeast` against `South Shore`). `LEAGUE_PATTERNS` covers only ECNL RL, Pre-ECNL, ECNL, MLS NEXT, NPL, DPL and GA, `_NOISE` holds none of these words, and `squad_words` strips a club's spelled-out words but not its initials. The hold only withholds a write, so the cost today is a few missed relabels; the weekly reused-id stage would turn the same readings into false cards. Add the words and strip initials, each with a test, measured against the hand-fixed cases first.
- **Noted**: 2026-12-15

### Drop the reconcile self-check's game-move doubles that no checked tool calls

- **ID**: IMP-456
- **Status**: open
- **Type**: direct
- **Category**: testing
- **Where**: `scripts/check_reconcile_skill_assumptions.py` `FUNCTIONS` (`unlink_game_team`, `link_game_team`), their rpc handlers in `world()`, and `_move_side`
- **Why**: Their only caller was `reassign_games_between_teams.py`, which only `archive_split.py apply` ran, and that route now refuses every plan; no script under `.claude/skills/reconcile-gotsport/scripts/` calls either RPC (grep, 2026-12-15). The check's comment says it lists the arguments of each function the tools call, so the doubles now describe a tool that no longer runs. The assertion count is pinned in `tests/unit/test_check_reconcile_skill_assumptions.py`; confirm the pin after removing them.
- **Noted**: 2026-12-15

### Read the logged club with the logged name when a provider read fails

- **ID**: IMP-457
- **Status**: open
- **Type**: direct
- **Category**: reliability
- **Where**: `src/utils/reused_provider_ids.py` `names_other_squad`, beside `case_name`
- **Why**: `case_name` falls back to the logged name when the statement's read failed (`read_ok` false or no name), but `names_other_squad` takes the club from `case.statement.club` whenever any statement exists, so after a failed read the logged name is compared with the failed statement's club instead of the logged one (`pre_read_club`). The age applier's hold never sets a statement and is unaffected; the read-only audit, which records statements from GotSport reads, is. Choose the club by the same test `case_name` uses, with a test of a failed read.
- **Noted**: 2026-12-15
