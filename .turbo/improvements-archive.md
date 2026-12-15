# Improvements — archive

Closed entries moved out of `.turbo/improvements.md` so the live backlog stays the
list of open work. IDs are stable and never reused, so a reference to `IMP-042`
resolves here or there but never to two different items.

Nothing in this file is open. See `.turbo/improvements.md` for the schema.

### calculate_rankings.py --dry-run still persists game residuals + explainability

- **ID**: IMP-057
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/calculate_rankings.py` (compute_all_cohorts call sites ~745-770), `src/rankings/calculator.py:50`
- **Why**: `--dry-run` gates the rankings save (lines 987-997) but never passes `persist_game_residuals=False`, so a `--dry-run --ml` run still writes `batch_update_ml_overperformance` + explainability to prod games during Pass 2. Fix: pass `persist_game_residuals=not args.dry_run` at all compute_all_cohorts call sites.
- **Noted**: 2026-06-11
- **Refs**: fix/dry-run-skip-residual-history-writes (2026-08-24) — persist flags + save_snapshot wired at both call sites; tests/unit/test_dry_run_skips_persistence.py

### Fix main-red test: _DummySupabase mock missing .table after #884

- **ID**: IMP-060
- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `tests/unit/test_ranking_history_relocation.py` (test_compute_all_cohorts_invokes_calculate_rank_changes_after_final_rank)
- **Why**: Red on main at 8044d8477 — #884's metadata fetch path now calls `client.table(...)` which the `_DummySupabase` mock lacks (`AttributeError`). Every PR inherits the failure. Fix: add a `table()` stub returning the dummy query chain (test_glicko_sos_role.py's `_DummySupabaseQuery` has the pattern).
- **Noted**: 2026-06-12
- **Refs**: #886 (merged) — the entry said 'awaiting merge'; it landed
- **Update**: Fix authored in PR #886 (2026-06-12), awaiting merge

### Roll config/settings.py _BIRTH_YEARS forward for the 2026-27 season

- **ID**: IMP-072
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `config/settings.py:88-102` (`_BIRTH_YEARS` feeding `AGE_GROUPS`), consumer `dashboard.py:4407`, stale copy `dashboard.py:641,658`, stale comment `config/settings.py:90`
- **Why**: `_BIRTH_YEARS` hardcodes the 2025-season map (`10: 2016 … 17: 2009, 19: 2007`) and never rolls, while `_soccer_season_year()` advances on its own every Aug 1. `dashboard.py:4407` writes `'birth_year': AGE_GROUPS.get(new_age_group, {}).get('birth_year')` on every admin team edit, so once the Aug 2026 rollover relabels `teams.age_group`, setting a team to u11 writes `birth_year` 2015 when a 2026-27 u11 is born 2016 — and `scripts/fix_team_age_groups.py` then reads that wrong year and rolls the team's `age_group` back down a cohort. Goes live the moment the migration is applied. Deferred out of the rollover PR (plan item 6) because the constant has 12+ consumers whose blast radius was never surveyed; start with that audit. Surfaced by review-consistency during /polish-code on the age rollover.
- **Noted**: 2026-07-31
- **Refs**: fix/derive-birth-years-from-season (2026-08-24) — derived from team_utils.CURRENT_YEAR; consumer audit done

### Two GotSport tier-persistence tests are failing on main

- **ID**: IMP-093
- **Status**: done
- **Type**: investigate
- **Category**: testing
- **Where**: `tests/integration/test_gotsport_tier_persistence.py` (`test_golden_path_persists_tier_fields_to_jsonl`, `test_u7_micro_cohort_dropped_loose_age_kept`), raised from `src/scrapers/gotsport_tier_parser.py:764`
- **Why**: Both fail with `TierSubfetchError: event 42433 group 365847 subfetch failed (malformed_html) ... zero ?team= anchors; residue='Red'`.
- **Noted**: 2026-08-19
- **Refs**: #978 — misdiagnosed as main-red; the tests only fail where ZENROWS_API_KEY is set, fixed by pinning use_zenrows = False in the fixture

### Make calculate_rankings --dry-run actually skip every write

- **ID**: IMP-100
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/calculate_rankings.py:741-768`, `src/rankings/calculator.py:2306-2335,2476,3347`
- **Why**: `--dry-run` prints "no database writes" but calls `compute_all_cohorts` without passing it, so game residuals (`_persist_game_residuals`) and the `ranking_history` snapshot (`save_snapshot=True` default) are persisted before the CLI's guards. Pass `persist_residuals=False, save_snapshot=False` when `args.dry_run`.
- **Noted**: 2026-08-23
- **Refs**: fix/dry-run-skip-residual-history-writes (2026-08-24) — same fix as the narrower residuals entry above it

### Set the ANTHROPIC_API_KEY secret so automated PR review runs again

- **ID**: IMP-078
- **Status**: dropped
- **Type**: direct
- **Category**: dx
- **Where**: repo secrets, consumed by `.github/workflows/claude-code-review.yml`
- **Why**: The `claude-review` check logs `ANTHROPIC_API_KEY:` empty and fails on every PR.
- **Noted**: 2026-08-11
- **Refs**: Duplicate of IMP-104, and the premise is wrong either way — the workflow reads `CLAUDE_CODE_OAUTH_TOKEN` (`claude-code-review.yml:38`), never `ANTHROPIC_API_KEY`; `git log -S ANTHROPIC_API_KEY` on that file returns nothing. Setting the named secret would have changed nothing. Tracked as IMP-104.

### Fix or disable the always-failing claude-review workflow

- **ID**: IMP-104
- **Status**: done
- **Type**: direct
- **Category**: dx
- **Where**: `.github/workflows/claude-code-review.yml` + repo Actions secrets
- **Why**: The check fails on every PR and is not required, so a permanent red X sits beside the seven that are — which trains reviewers to ignore red. Still live as of 2026-08-25 (#1025, #1026). The remedy is **not** the `ANTHROPIC_API_KEY` secret this entry and IMP-078 both named: the workflow reads `CLAUDE_CODE_OAUTH_TOKEN` at line 38, that secret is present, and the run fails on its first turn with $0 spend — an auth rejection, not a missing secret. Diagnose the token, or disable the workflow.
- **Noted**: 2026-08-23 (premise corrected 2026-08-25; absorbed IMP-078)
- **Refs**: #1039 (`chore/disable-claude-review-trigger`)
- **Update (2026-08-26)**: the `pull_request` trigger is commented out, so the red X is gone.
  Traced one more level first: Claude Code initializes and reports `claude-sonnet-5`, then the
  run ends after one turn in 1.9s with `total_cost_usd` 0 and an empty `modelUsage` — the first
  model call is rejected, confirming a live-but-rejected `CLAUDE_CODE_OAUTH_TOKEN` rather than a
  missing secret. Rotating that secret is the remaining work and it is not a repo change;
  re-enabling afterwards is a two-line edit. `claude.yml` was left alone — it only fires on
  `@claude` mentions and contributed no red check.

### Work through items 2–8 of the 2026-08-24 agent-readiness review

- **ID**: IMP-117
- **Status**: done
- **Type**: plan
- **Category**: dx
- **Where**: https://claude.ai/code/artifact/9e4525fa-4bb1-4844-9ea4-873e36de5d6f (98 cited findings); CLAUDE.md, .claude/, .github/workflows, docs/
- **Why**: The review's ranked plan lives only in the artifact. Shipped: item 1 agent-reachable credentials (#1019), item 2 documented commands = CI commands plus the wrong code patterns (#1023), item 3 part 1 the doc-reference parity test (#1024), item 3 part 2 the seven remaining contradictions given one owner each (#1025), item 3 part 3 the prose de-duplication — seven duplicated bodies each given one owner, measured rather than estimated (the "31 bodies" figure was a duplicated-*line* count) (#1026). **Item 3 is done.** Item 4 is done too: this file's own lifecycle — the ID/Status schema, `scripts/sweep_improvements.py`, the `sweep-improvements` skill, `.turbo/improvements-archive.md` and `tests/unit/test_improvements_backlog.py`. Still open: item 6 a richer session-start hook; item 7 the git-guard gaps; item 8 retiring contradicting docs, the always-red claude-review workflow (tracked separately as IMP-104), and the stale worktree/branches.
- **Noted**: 2026-08-24 (updated 2026-08-25, after item 4)
- **Refs**: #1034, #1035, #1036, #1037, #1038, #1039, #1040
- **Update (2026-08-26)**: item 8 is done, and with it all eight. `PROJECT_FLOW.md` says
- **Update (2026-08-25)**: item 7 is done too. `git-guard.sh` now reads a shell wrapper's quoted argument as a command (`powershell -Command "git push --force"` and four other spellings passed straight through before), refuses `commit --amend` once HEAD is on a remote, and resolves `git -C <dir>` / a leading `cd <dir>` once so the checks read the repository git will actually run in. The review's fourth piece, a content gate on ranking-engine paths, was built and then dropped on request: it was the one part that added a new stop rather than restoring a guarantee CLAUDE.md already made, and the friction was not wanted. `dry-run-check.sh` now fires when a tracked file gains a Supabase write, not only on brand-new files. Measured before changing anything: wrapper-plus-git usage across 5,618 calls was zero, so blocking it costs nothing, while `git commit --amend` had 7 legitimate uses, which is why that one keys on whether HEAD is pushed rather than refusing outright.
  Glicko-2 where production runs Glicko-2, and four adjacent claims in the blocks it touched were
  wrong too and were corrected against code: ML alpha is 0.08 not 0.12, the residual floor is 12
  games not 6, `RANKING_CONFIG` is the v53e parameter set rather than the Glicko-2 one, and
  `rankings_full` is the primary output table rather than `current_rankings`. `--ml` turned out to
  be a no-op: `Layer13Config.__post_init__` overwrites `enabled` from `ML_CONFIG` whatever the
  caller passed, so `ML_LAYER_ENABLED` is the real switch (#1035). `docs/` went from 123 files to
  36 — the 87 that nothing in the repo references, verified afterwards to leave zero dangling
  links; the stricter reading would have taken 111 and was not used (#1038). The 39
  `origin/claude/*` branches are deleted, with a manifest committed first because six of them held
  work that never landed anywhere (#1036). The `C:/PitchRank_tournament_beta` worktree is gone; its
  branch was already on `origin` at the same commit, so only its loose edits needed keeping
  (#1037). `claude-review` no longer runs on PRs (#1039, closing IMP-104).
  **The review's own numbers were wrong twice.** It said 87 orphaned docs and the last handoff
  re-measured that as 78; two independent methods both return 87, so the review was right and the
  correction was the error (#1034). Two findings in this arc were also introduced *by* a fix —
  disabling `claude-review` left `CLAUDE.md` and the PR template telling reviewers it still runs,
  and the archived `run_intake.ps1` kept a usage line that cannot work from `.turbo/reports`.
  Codex caught both, plus a real bug in `pr_wait.py`: it read `headRefOid` to check Codex's review
  and then merged without `--match-head-commit`, so it could merge a commit it never inspected —
  the exact hole that ruled out `gh pr merge --auto` (#1040).

### UnknownOpponentLink subline duplicates club_name visible in composed line above

- **ID**: IMP-031
- **Status**: dropped
- **Type**: plan
- **Category**: readability
- **Where**: `frontend/components/UnknownOpponentLink.tsx` (search dropdown row :549-552 + selected-team confirmation panel :677-679); same pattern likely exists in `RankingsTable.tsx` after PR #722
- **Why**: After the composeTeamDisplay rollout, the composed top line begins with `abbreviateClubName(club_name)`, and the muted subline immediately below renders raw `team.club_name` again — e.g. `Phoenix Rising SC ECNL White` / `Phoenix Rising Soccer Club • AZ • U14 Boys`. Visually duplicates club identity in two forms. PR #722 introduced this for the rankings table by design ("keep club identity and region visible at a glance"), but in a search dropdown row where vertical space matters more, the redundancy is more pronounced. Fix: drop `club_name` from subline in UnknownOpponentLink dropdown + selected-team confirmation; keep state/age/gender. Consider mirroring in rankings table for consistency. Pre-existing PR #722 design choice; flagged 2026-05-05 during /polish-code on the rollout PR. **Partially addressed 2026-08-18** (branch fix/search-result-labels): both sublines now delegate state/age/gender to composeTeamMeta, fixing a literal U0 and a double bullet in the confirmation panel. The club_name redundancy this entry describes is unchanged as of that date.
- **Noted**: 2026-05-05
- **Refs**: branch `show-team-name-in-rankings` (teamDisplayName rollout, which inverted this entry's premise)
- **Update (2026-08-27)**: Premise inverted, closing as dropped. The rankings/search top line is no longer `abbreviateClubName(club_name)` — `teamDisplayName` renders the registered `team_name` (branch `show-team-name-in-rankings`), so the subline's club is no longer a second form of the line above it. The same PR *added* the subline to `GlobalSearch` and `TeamSelector` for exactly that reason: `useTeamSearch` matches on `club_name`, so without it a row matched by club looks unrelated to the query. The redundancy this entry describes does survive for the ~39% of ranked teams whose `team_name` embeds its `club_name` (46,248 of 119,949 measured 2026-08-27) — that is now an accepted cost of club-matched search legibility, not an oversight.

### Fix `fetchModular11TeamIds` silent empty-Set under anon RLS — MLS Next short-circuit no-op in global search

- **ID**: IMP-034
- **Status**: dropped
- **Type**: investigate
- **Category**: reliability
- **Where**: `frontend/hooks/useTeamSearch.ts` (`fetchModular11TeamIds`, lines ~24-46); Supabase RLS on `team_alias_map` + `providers`
- **Why**: PR #722 added a `has_modular11_alias` short-circuit in `composeTeamDisplay` so MLS Next teams render their clean raw `team_name`. The flag is populated by `fetchModular11TeamIds()` querying `team_alias_map` joined to `providers!inner` filtered by `code = 'modular11'`. Under the anon Supabase key, this returns an empty Set — verified live during PR #726 testing: `Phoenix Rising AD` search showed MLS Next teams as `Phoenix Rising FC MLS Next AD AD` instead of clean `Phoenix Rising FC U13 AD`. ~14k MLS Next teams affected. No console warning fires (zero rows ≠ error), so the failure was invisible until manual UI verification. Likely RLS on `team_alias_map` and/or the embedded join blocking anon SELECT — service-role queries from Python confirm the data is present. Fix candidates: (a) grant anon SELECT on `team_alias_map` + `providers` (low risk, both reference data), or (b) move the modular11 lookup server-side and ship the flag in `useTeamSearch`'s payload (cleaner). Either way, also harden `fetchModular11TeamIds` to log a warning when the Set is empty so future regressions surface in the console. PR #726 (`70d9a097c`) mitigates the UX impact via the disambiguator subline but the short-circuit itself remains broken.
- **Noted**: 2026-05-06
- **Refs**: superseded by IMP-119 (remove `has_modular11_alias` end-to-end)
- **Update (2026-08-27)**: Superseded by IMP-119 — do not fix this, remove it. `teamDisplayName` (branch `show-team-name-in-rankings`) means `composeTeamDisplay` now runs only for blank/`unknown_` names, so the short-circuit this entry wants working can no longer affect any rendered string. Repairing the RLS grant would restore a branch that IMP-119 shows is counterproductive.

### Reclaim scrape_requests rows stranded in 'processing'

- **ID**: IMP-127
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/process_missing_games.py:434` (sets 'processing'), `scripts/drain_queue.py:319-371` (`_finalize_queue_items` / `_release_queue_items`), `supabase/migrations/20260526100000_claim_queue_items.sql` (claims only 'pending')
- **Why**: Measured 2026-08-27, `scrape_requests` holds **6,482 rows permanently in `processing`** — ~4% of the 169,999 ever created (160,550 completed, 2,690 failed, 279 pending). Nothing reclaims them: no lease, no expiry, no reaper, and `claim_queue_items` selects only `pending`. CLAUDE.md documents the mechanism but not that it has accumulated at this scale. Each stranded row is a team whose scrape never completed and which cannot be re-enqueued, because `enqueue_scrape_request` keeps at most one pending row per team and these are not pending — so those teams are silently dropped from the queue-driven pipeline. It also makes queue depth unreadable: at 279 pending the queue is starved, not backlogged, which the raw table does not make obvious.
- **Noted**: 2026-08-27
- **Refs**: PR #1050 (release on interrupt), `scripts/retire_stranded_scrape_requests.py` (cleanup)
- **Update (2026-08-28)**: the "cannot be re-enqueued" reasoning above is **wrong**. `idx_scrape_requests_pending_team` is `UNIQUE … WHERE status = 'pending'`, so a `processing` row does not block a fresh pending one, and 1,974 of the 6,392 stranded teams had already been re-queued. The cost was unreadable queue depth, not lost teams. Root cause was also not gradual decay: a cancelled `clear-queue` run stranded 5,981 rows in one second on 08-23, and a second event added 500. Fixed by releasing claims on interrupt (`BaseException`, since a cancellation is SIGINT) and by `scripts/retire_stranded_scrape_requests.py`, which retired all 6,482 to `failed`. No lease or reaper was needed.

### `has_protected_division` matches ' EA' as a substring, excluding East/Eagles teams from dedup

- **ID**: IMP-135
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py:761-775`
- **Why**: The check intends the MLS NEXT `EA` division but tests the uppercased name for the substring `' EA'`, so it matches any word beginning EA that is not the first word. Verified: `FC EAST 2012` and `SC EAGLES 2013` are treated as protected, while `EAST MEADOW 2012` is not (leading word, no preceding space). 3,256 live rows contain `' EA'`, 2,148 of them East/Eagles names with no connection to the division — every one silently ineligible for duplicate detection, with no log line. Fix: match a whitespace-delimited `EA` token rather than a substring. Same file's ` AD`/` HD` tests should be checked for the same shape.
- **Noted**: 2026-08-27
- **Refs**: fix-protected-division-token-match

### The unknown-opponent exporter reads four payload keys that do not exist, so the matcher filters on the wrong state

- **ID**: IMP-141
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/export_unknown_opponents.py:131-137`, consumed at `scripts/auto_match_unknown_opponents.py:175-195,242-243`
- **Why**: The resolver reads `full_name`, `state`, `age` and `gender`; team_details returns none of them (the real fields are `team_association`, `display_age_group`, `display_gender`, and there is no `full_name`). So `unknown_state` is `""` on every call, `build_unknown_profile` falls through to `top_known_team_state` — the state of the team this one PLAYED — and `fetch_candidates` uses that as a hard `.eq("state_code", …)` filter, searching the wrong state for exactly the interstate games that generate unknown opponents. Age and gender fall through to the known side's cohort the same way. The identical bug in `discover_teams_from_opponents.py` was fixed on 2026-08-29; this copy was left alone because it feeds MATCHING rather than creation, so correcting it shifts match-versus-create outcomes across ~6,400 teams a week with no test coverage, visible only on the Tuesday cron. Wants a measured before/after over a sample. Note `full_name` has no target and should be dropped rather than repointed, since changing it would change the fuzzy-matching name.
- **Noted**: 2026-08-29
- **Refs**: `fix/opponent-cohort-inheritance`
- **Update (2026-08-30)**: Fixed on `fix/opponent-cohort-inheritance`. The keys now read `team_association`, `display_age_group` and `display_gender`, and `full_name` was dropped rather than repointed, as this entry recommended. The measured before/after over a sample was NOT done: the fix shipped because review established this is the only stage the weekly workflow passes `--resolve-gotsport-details` to, so leaving it broken made every other stage's fix inert. Behavioral coverage now exists (`tests/unit/test_unknown_opponent_resolvers.py`), but the match-versus-create shift across ~6,400 teams/week is still unmeasured — watch the first Tuesday run.

### Two team-state readers page without ORDER BY, so a concurrent write can duplicate or skip a row

- **ID**: IMP-154
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` — `fetch_live_teams` and `fetch_revert_blocks`
- **Why**: Both hand-roll a `.range(offset, offset + PAGE_SIZE - 1)` loop with no `.order()`. postgrest-py's `range` emits `offset`/`limit` and adds no ordering, and LIMIT/OFFSET without ORDER BY has no defined row order across statements — `EXPLAIN (COSTS OFF)` on `fetch_live_teams`' query at OFFSET 150000 returns a bare `Seq Scan` under a `Limit`. The concrete writer is `_log_team_scrape`, updating `teams.last_scraped_at`; that column is indexed, so the update is non-HOT and moves the tuple to a new heap page, and a tuple crossing the cursor during a 200-page read is returned twice or not at all. Two consequences: a skipped row that is the lone dissenting `state_source='tier_a'` team in a genuinely split club flips `build_anchor_index` from "omit" to "anchor", turning every club-mate into a paid GotSport probe; and a dropped `fetch_revert_blocks` row means R17 silently fails to suppress a re-apply the operator already rejected. `fetch_recent_probes` and `fetch_queue_rows` already order by `id`. Not urgent — the `teams` heap is 73 MB against the 512 MB `synchronize_seqscans` threshold, so realistic loss is a handful of rows with no bad-write path — but the contradiction audit now makes its whole candidate population depend on that read being complete. One `.order()` per reader; check the plan does not regress, since `fetch_live_teams` is the tool's heaviest query at 201,032 rows. Raised by an api-usage review on the contradiction-audit branch and kept out of it as pre-existing.
- **Noted**: 2026-09-01
- **Refs**: branch state-audit-2026-09-02 — both readers now order by their key

### Two operator-facing prints interpolate a team name into Rich markup unescaped

- **ID**: IMP-160
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` — `assign_by_hand`, the two `console.print` calls rendering `team['team_name']`
- **Why**: The same class as the fix the contradiction-audit PR applied to the probe outcome histogram, which now calls `rich.markup.escape`. Team names are provider-written and Rich reads square brackets as markup: a name carrying a closing tag like `[/dim]` raises `rich.errors.MarkupError` and aborts the run between the state write and the ranking mirror — so a retry crashes at the same line and that team can never be mirrored — while one shaped like `[red]…[/red]` renders as styling and quietly falsifies the operator's record of what was written. Not reachable today: production holds 8 team names containing `[`, all bracket-literal like `SGA U17 [MLS Next HD]`, none shaped as a closing or style tag. Pre-existing, in a region that PR does not touch, so it was kept out; the fix is `escape()` at each site. Raised independently by a security review and an api-usage review on the contradiction-audit branch.
- **Noted**: 2026-09-01
- **Refs**: branch state-audit-2026-09-02 — `escape()` at the three `assign_by_hand` prints, which that branch rewrote

### Make the Python birth-year filter dynamic so it stays in sync with SQL RPC

- **ID**: IMP-014
- **Status**: done
- **Category**: reliability
- **Where**: `scripts/scrape_games.py:352`
- **Why**: Hardcoded `birth_year in [2005, 2006, 2017, 2018, 2019]` will drift on 2027-01-01 from the SQL RPC `get_teams_to_scrape_limited` (which computes the same set via `EXTRACT(YEAR FROM NOW())`). Correct today; wrong next year. Either derive from `datetime.now().year` (`[yr-21, yr-20, yr-9, yr-8, yr-7]`) or drop the Python post-filter entirely now that the RPC enforces it. Flagged by review-correctness during /polish-code on scrape-games-perf; the plan's own tech-debt section also called this out.
- **Noted**: 2026-04-22
- **Refs**: #1018 — `scrape_games.py:390` and `drain_queue._excluded_birth_years` both delegate to `team_utils.scrape_excluded_birth_years`, which derives from `_soccer_season_year`; migration 20260824120000 moved the SQL side to match.

### Untrack committed Python bytecode (`__pycache__/*.pyc`)

- **ID**: IMP-047
- **Status**: done
- **Type**: direct
- **Category**: dx
- **Where**: tracked `*.pyc` under `scrapers/`, `config/`, `src/` (and elsewhere)
- **Why**: Committed bytecode shows as modified on every spider/test run, creates dirty-tree noise, and blocks clean `git worktree remove`. Add `__pycache__/` + `*.pyc` to `.gitignore` and `git rm -r --cached` the tracked files.
- **Noted**: 2026-06-01
- **Refs**: #1005 — `git ls-files "*.pyc"` returns 0.

### Add a pytest job to CI

- **ID**: IMP-061
- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `.github/workflows/ci.yml`
- **Why**: CI runs only ruff lint for Python, so test regressions merge silently — PR #884 broke `tests/unit/test_ranking_history_relocation.py` undetected. `tests/unit` is ~1,600 tests in ~5 min, viable CI scope.
- **Noted**: 2026-06-12
- **Refs**: #1016 — `ci.yml:43` runs `pytest tests/ --ignore=tests/test_enhanced_pipeline.py` as a required check.

### GoogleAnalytics leaks Stripe session_id to GA4 on /upgrade/success

- **ID**: IMP-064
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/components/GoogleAnalytics.tsx` (GoogleAnalyticsContent gtag config)
- **Why**: GA4 still sends `session_id` in the auto-collected `dl=` param despite the component sanitizing `page_location` — a prod browser smoke test observed `google-analytics.com/g/collect?...dl=...session_id=...`. session_id is a replayable bearer secret for the anonymous `/api/stripe/sync` path; same class of leak just fixed for the Meta/Google Ads pixels (which skip the page via usePathname). GA's page_location strip doesn't cover dl=, so fully fixing it needs either gating GA on pathname (loses the GA pageview for that page) or a server-side URL scrub — warrants a plan. Pre-existing; out of scope of the pixel PR (payment flow left untouched).
- **Noted**: 2026-06-20
- **Refs**: #887 — closed by a different route than this entry proposed: `/upgrade/success` calls `router.replace` to strip `session_id` before the sync round-trip, so GA4 never sees it in `dl=`. The GA component was left alone.

### Switch the webhook set-password email to a token_hash callback URL (not raw action_link)

- **ID**: IMP-066
- **Status**: done
- **Type**: investigate-then-plan
- **Category**: reliability
- **Where**: `frontend/app/api/stripe/webhook/route.ts` (anonymous-checkout set-password email: `linkData.properties.action_link` → `sendPasswordSetupEmail`)
- **Why**: The webhook emails Supabase's raw `action_link` to new guest-checkout users. A server-generated recovery link forwarded to a browser that never started the flow hits the PKCE `code` path in `auth/callback/route.ts` with no `code_verifier` cookie and falls through to `/login` instead of the recovery session — the same P1 the monitor was fixed for (PR #928), and it matches the manual rescue runbook ([[stripe_guest_checkout_lockout]]) which uses `?token_hash=<hashed_token>&type=recovery`. This is the PRIMARY set-password path and currently "works" for many users, so do NOT change blindly: validate end-to-end in staging (does the current action_link actually succeed, or do most users fall back to forgot-password?) before switching `properties.action_link` → a `${SITE_URL}/auth/callback?token_hash=${properties.hashed_token}&type=recovery&next=/reset-password` URL. Owner deferred for safety during PR #928.
- **Noted**: 2026-06-30
- **Refs**: #967 — the webhook builds `${SITE_URL}/auth/confirm?token_hash=${hashedToken}&type=recovery&next=/reset-password`; `route.test.ts:992` pins it.

### Two operator-facing prints interpolate a team name into Rich markup unescaped

- **ID**: IMP-193
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` — `assign_by_hand`, the two `console.print` calls rendering `team['team_name']`
- **Why**: The same class as the fix the contradiction-audit PR applied to the probe outcome histogram, which now calls `rich.markup.escape`. Team names are provider-written and Rich reads square brackets as markup: a name carrying a closing tag like `[/dim]` raises `rich.errors.MarkupError` and aborts the run between the state write and the ranking mirror — so a retry crashes at the same line and that team can never be mirrored — while one shaped like `[red]…[/red]` renders as styling and quietly falsifies the operator's record of what was written. Not reachable today: production holds 8 team names containing `[`, all bracket-literal like `SGA U17 [MLS Next HD]`, none shaped as a closing or style tag. Pre-existing, in a region that PR does not touch, so it was kept out; the fix is `escape()` at each site. Raised independently by a security review and an api-usage review on the contradiction-audit branch.
- **Noted**: 2026-09-01
- **Refs**: #1082 — `rich.markup.escape` is applied at both `assign_by_hand` print sites (`scripts/assign_team_states.py:2065,2072,2097`).

### Infographics Biggest Movers generator fabricates rank changes

- **ID**: IMP-114
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `frontend/components/infographics/rankingMoversRenderer.ts:247`, call sites in `frontend/app/infographics/page.tsx`
- **Why**: `generateMoverData` fills `change` with `Math.floor(Math.random()*15)-7`, so downloaded social graphics name real teams with invented rank changes; the rows already carry real `rank_change_7d/30d` and `/api/infographic/movers` shows the correct pattern. Violates the no-fabricated-data rule.
- **Noted**: 2026-08-24
- **Refs**: `fix/infographics-fabricated-rank-changes` — `generateMoverData` now reads `rank_change_7d` and `rank_in_cohort_final`, with `frontend/components/infographics/rankingMoversRenderer.test.ts` as the first test under `components/infographics/`. Deliberately not routed through `selectTopMovers`, which would decide IMP-115 for this surface alone.

### `fetch_teams` pages without `.order()`, silently dropping ~16% of every cohort

- **ID**: IMP-134
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/find_fuzzy_duplicate_teams.py:197-225`
- **Why**: The paginated fetch pulls 1,000 rows at a time with no `.order()` clause. PostgREST does not guarantee a stable row order across pages without one, so each cohort scan silently drops and duplicates part of its own input. Reproduced on `u19`: an ordered pass returns 26,756 distinct rows, an unordered one 22,508 — 16% never fetched. Those teams are not skipped by a rule, they never arrive, so they appear in no count, no verdict and no report, and the loss is invisible from the output. Every per-cohort figure the duplicate pipeline produces is therefore a floor. Fix is `.order("team_id_master")`; sweep the other paginated fetches for the same gap while there. Found while building `scripts/check_merge_skill_assumptions.py`, whose own figures disagreed until the clause was added.
- **Noted**: 2026-08-27
- **Refs**: `fix/fuzzy-duplicate-unordered-paging` — `.order("team_id_master")` on `fetch_teams`, plus `tests/unit/test_find_fuzzy_duplicate_teams.py`, whose Supabase double refuses `range()` before `order()`. The wider sweep of the other 85 unordered paginated reads across `src/` and `scripts/` belongs with IMP-055 (shared pagination helper) and is deliberately not done here.

### Fix _backfill_game_stats_python NOT NULL failures for unpublished teams

- **ID**: IMP-106
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/calculate_rankings.py:564` (`_backfill_game_stats_python`)
- **Why**: It upserts stats for every team seen in games; teams with no `rankings_full` row make the INSERT violate the `age_group` NOT NULL constraint, killing whole 500-row batches (incl. retry) so existing teams in those batches keep stale stats. Filter to team_ids present in `rankings_full` first. Seen in the 2026-08-17 run log ("Backfill batch 318 failed").
- **Noted**: 2026-08-24
- **Refs**: `fix/backfill-total-game-stats-paged` — dropped rather than fixed, because `_backfill_game_stats_python` was deleted there. The diagnosis in this entry was right and was the reason IMP-128's fallback had never written a row: 44,855 of 184,692 teams with games have no `rankings_full` row, and `age_group`/`gender` are NOT NULL, so nearly every 500-row upsert raised and was swallowed (measured 2026-09-07). Repairing it would have created a second definition of the four `total_*` columns that could not resolve merges — the ranking-change reviewer held the PR on exactly that, per the single-source-of-truth rule — so the path was removed instead.

### backfill_total_game_stats is cancelled on every run and its fallback writes nothing

- **ID**: IMP-128
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `supabase/migrations/20260325100000_batch_backfill_game_stats.sql:35`, `scripts/calculate_rankings.py:1006-1016` (`_backfill_game_stats_python`)
- **Why**: Its `SET LOCAL statement_timeout = '300s'` is inert. PostgreSQL arms that timer once per top-level client command and statements inside a function never re-arm it, so the budget in force is the session's — `pg_db_role_setting` gives `authenticator` 8s and has no `service_role` entry. Verified 2026-08-27: a `DO` block setting 1s still completed a `pg_sleep(3)`, while the same value set before the statement cancelled with 57014. `.turbo/backfill-review-2026-07-27.md` already documents the RPC failing weekly and the Python fallback never having written a row, but diagnoses it as outgrowing a 300s budget — the budget was never in force. So `rankings_full.total_games_played/wins/losses/draws` have been frozen for months. Fix by paging from the caller, as `refresh_team_scrape_activity` now does.
- **Noted**: 2026-08-27
- **Refs**: `fix/backfill-total-game-stats-paged` — new keyset-paged `backfill_total_game_stats_page` (migration `20260907120000`), walked by `calculate_rankings._backfill_total_game_stats` with per-page retry. The diagnosis held: measured 2026-09-07, 13,159 of 139,837 ranked teams (9.4%) disagreed with a live recount and 32,972 played games were missing. The new function also resolves `team_merge_map`, which the old one did not, and excludes the 985 games a merge put on both endpoints of one team.

### Fold U18 to u19 in the pasted-roster heading parser

- **ID**: IMP-172
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `src/tournaments/roster_paste.py` `_parse_heading`
- **Why**: A `Male U18` heading resolves to `u18`, and PitchRank holds zero `u18` teams — verified 2026-09-04 by calling `parse_roster` directly. Every U18 division pasted into the Seeding tab then resolves against an empty cohort: `make_exact_name_lookup` filters `.eq("age_group","u18")` and matches nothing, and `build_search_params` sends `search[age]=18` upstream. The package already owns the correct fold at `seeding_optimizer.normalize_age_group`, which `event_team_matcher` imports; `gotsport_event_roster.resolve_cohort` folds correctly too, so the two seeding intake paths currently disagree. Shipped in PR #1081. Same U18-has-no-rows root cause as "Make U18-named queue entries matchable after the age rollover" above, different code path. User decision 2026-09-04: own PR, not mixed into the event-scraper branch.
- **Noted**: 2026-09-04
- **Refs**: `fix/roster-paste-u18-fold` — `_parse_heading` now calls `seeding_optimizer.normalize_age_group`, the fold the package already owned, rather than formatting the digits itself. Three regression tests; reverting the call fails two.
- **Update (2026-09-07)**: The "Shipped in PR #1081" claim in the text above is **wrong** — verified live, `_parse_heading('Male U18')` still returns `('u18', 'Male')` and `roster_paste.py` contains no U18 fold. Whatever #1081 shipped, it was not this. Still open.

### Neutralize formula-leading fields in the seeding review CSV

- **ID**: IMP-180
- **Status**: done
- **Type**: direct
- **Category**: security
- **Where**: `tournament_intake.py` `_render_seeding_tab`'s review `st.download_button`, `_seeding_result_frame`
- **Why**: The downloadable review CSV carries provider-authored text in its `Team`, `Matched to` and `Candidates` columns with no formula-prefix guard, so a team registered as `=WEBSERVICE(...)` is live the moment an operator opens the file in Excel or Sheets — CSV quoting does not neutralize a formula. Pre-existing rather than introduced here: verified 2026-09-05 that `HEAD` already has the same `to_csv` call and already routes GotSport search results into `Candidates` via the pasted path. The fix belongs at the export boundary, prefixing a leading `=`, `+`, `-` or `@` so the original name is kept for matching and display.
- **Noted**: 2026-09-05
- **Refs**: `fix/seeding-csv-formula-injection` — the review CSV is mapped through `csv_safe` at the export boundary. That helper already existed in `src/tournaments/reports/render_csv.py` with the OWASP prefix set including tab/CR/LF; it was promoted from `_csv_safe` to public rather than a second copy being written. Ten tests drive `_render_seeding_tab` and assert on the downloaded bytes; dropping the map fails seven.

### data-hygiene Step 1b goes red when its grep finds nothing

- **ID**: IMP-133
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `.github/workflows/data-hygiene-weekly.yml:184`
- **Why**: `DISTINCTION_UPDATED=$(grep -oP ... | tail -1)` sits inside the step's `set -o pipefail` region. Actions runs `run:` under `bash -e`, so a no-match grep exits 1, the pipeline takes that status, and the step ends at the assignment — the `${DISTINCTION_UPDATED:-0}` on the next line never executes and the `$GITHUB_OUTPUT` write is skipped. The step's own comment argues for that default over `|| echo 0`, which is right about `tail` but does not survive pipefail. So a run whose backfill succeeded reports failure whenever the summary line is absent. Found by the new `pipefail-substitution` check in `review-workflows`; fix is `|| true` inside the substitution, as `refresh-team-scrape-activity.yml` now does.
- **Noted**: 2026-08-27
- **Refs**: `fix/hygiene-step1b-pipefail` — `|| true` inside the substitution, matching `refresh-team-scrape-activity.yml`. `tests/unit/test_workflow_pipefail_substitutions.py` now globs every workflow for the shape so it cannot return. Writing that guard corrected the entry's own reasoning: `|| echo "0"` IS a sound fallback under pipefail (`||` binds looser than `|`), so the 21 assignments using it were never broken; what strands a step is a piped substitution with no or-else at all.

### Due diligence batches .in_() at 500 ids against the documented 100-id limit

- **ID**: IMP-146
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/due_diligence_unknown_opponents.py:405`
- **Why**: Root `CLAUDE.md` and the `supabase-pitchrank` skill both cap `.in_()` at 100 ids for URI length. This call passes 500, so it works only while the ids stay short enough; it fails as a request-too-long error rather than a partial result, which makes it a silent-until-sudden break.
- **Noted**: 2026-08-30
- **Refs**: `fix/due-diligence-in-batch-size` — the cohort fetch now batches at a module-level `IN_BATCH = 100`, mirroring `assign_team_states.py`'s constant and its comment rather than repeating the literal.

### enqueue_active_teams' game_date docstring contradicts the RPC

- **ID**: IMP-169
- **Status**: done
- **Type**: direct
- **Category**: docs
- **Where**: `scripts/enqueue_active_teams.py` `enqueue_team`
- **Why**: It claims "The RPC's UPDATE branch uses COALESCE, so existing pending rows keep their original game_date when upserted." The RPC does `game_date = COALESCE(p_game_date, game_date)` (`supabase/migrations/20260520044853_enqueue_scrape_request_rpc.sql:34`) and every caller passes a non-null date, so the UPDATE overwrites it — verified directly, 2026-09-03. Not cosmetic: this is the comment that would talk the next person out of the pending-row protection `enqueue_viewed_teams.py` and `enqueue_user_interest_teams.py` both depend on, and `enqueue_user_interest_teams.py`'s own docstring describes the mechanism correctly, so the two contradict each other today.
- **Noted**: 2026-09-03
- **Refs**: `fix/due-diligence-in-batch-size` — docstring corrected. Checking it also corrected this entry: the "pending-row protection" it says the viewed-teams and user-interest jobs depend on is not the COALESCE at all. All ten callers of the RPC pass a non-null `p_game_date`, so none preserves the stored date; what the RPC actually protects on an existing pending row is priority, via `LEAST`.

### Set the response encoding in the other GotSport HTML fetch

- **ID**: IMP-173
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `src/scrapers/gotsport.py` `_fetch_event_page`
- **Why**: It never sets `response.encoding`, and GotSport declares no charset — verified 2026-09-05, none of the 55 fixture pages under `tests/fixtures/gotsport/` carries a `<meta charset>` while 53 hold non-ASCII including Arabic. `requests` then falls back to ISO-8859-1 for `text/*`, so accented and non-Latin text on the event landing page decodes to mojibake. This is the same defect fixed in `gotsport_event_roster._fetch_once`, and the fix is that same line: when the content-type carries no charset, set `response.encoding = "utf-8"` before anything reads `.text`. Lower impact than the roster case (the landing page yields event metadata, not the team names matching depends on), but it is the only other GotSport HTML fetch site. Found during a skill review; left out of that change because it was documentation-only.
- **Noted**: 2026-09-05
- **Refs**: `fix/due-diligence-in-batch-size` — `_fetch_event_page` sets `response.encoding = "utf-8"` when the content-type carries no charset, the same line and reasoning as `gotsport_event_roster._fetch_once`.

### Silence the false "SUPABASE_KEY is not set" warning in ranking runs

- **ID**: IMP-107
- **Status**: done
- **Type**: direct
- **Category**: dx
- **Where**: startup logging in the calculate-rankings path (module logs "SUPABASE_KEY is not set — database calls will fail" while the run proceeds on SUPABASE_SERVICE_ROLE_KEY)
- **Why**: Every weekly run log opens with a scary false warning, training readers to ignore real credential errors. Accept SUPABASE_SERVICE_ROLE_KEY as satisfying the check.
- **Noted**: 2026-08-24
- **Refs**: `fix/dry-run-labels-and-key-warning` — `config/settings.py` warns only when BOTH `SUPABASE_KEY` and `SUPABASE_SERVICE_ROLE_KEY` are absent. The documented entry points read the service-role key and never the anon one, so the old check warned on every ranking run.

### A dry run of the club/state chain reports "Updated: N", which reads as a live write

- **ID**: IMP-140
- **Status**: done
- **Type**: direct
- **Category**: readability
- **Where**: `scripts/backfill_missing_club_names.py:404`, `scripts/extract_missing_club_names.py` (same summary line)
- **Why**: With `dry_run=true` these steps print `Updated: 43` / `Updated: 57`, identical to a live run. The writes really are skipped (`if args.dry_run: ... continue` at :344 and :387, before the `.update()`), and `Mode: DRY-RUN` appears earlier in the step, but the summary line is what the workflow's Pipeline Summary greps and surfaces. Steps 0, 3 and 4 already label theirs correctly ("DRY RUN - no changes were made", "[DRY RUN] Would apply 285 club name fixes"). Verifying that nothing had been written on run 33235368592 took reading both scripts, which is the cost this imposes every time. Fix is a mode-aware label: `log(f"{'Would update' if args.dry_run else 'Updated'}: {updated:,}")`.
- **Noted**: 2026-08-29
- **Refs**: `fix/dry-run-labels-and-key-warning` — both summary lines are now `{'Would update' if args.dry_run else 'Updated'}`, and the two greps in `update-missing-club-and-state.yml` that consume them were widened to `^(?:Would update|Updated):` so the count still reaches the Pipeline Summary in dry-run mode.

### ComparePanel's tests cannot fail on a team-name regression

- **ID**: IMP-121
- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `frontend/components/ComparePanel.test.tsx:199,231-236`, `frontend/components/EnhancedPredictionCard.tsx:87`
- **Why**: The suite's only assertions are `toContain('Match Prediction')` and a mocked `explanation.summary` string that `EnhancedPredictionCard` renders verbatim, independent of the `teamAName`/`teamBName` props. All ten team-name call sites in `ComparePanel.tsx` are therefore unfalsifiable — reverting every one of them leaves both tests green. The fixtures compound it: `team_name: 'Alpha FC'` with `club_name: 'Alpha'` differ only by a suffix no assertion reads. Assert on the two comparison-table `<th>` cells with a fixture whose `club_name` is not a prefix of its `team_name`.
- **Noted**: 2026-08-27
- **Refs**: `test/comparepanel-team-names` — the two comparison-table `<th>` cells are now asserted, with fixtures whose `club_name` is not a prefix of `team_name` (`Alpha FC 2013 Red` under `Northside United`). Reverting a `teamDisplayName` call site to the club fails it. The mocked `explanation.summary` assertion beside it is kept but annotated: it is a canned string the card echoes verbatim, so it can witness nothing about naming, which is the reason this gap existed.

### Restructure middleware to cover API routes or audit self-contained auth

- **ID**: IMP-001
- **Status**: dropped
- **Category**: reliability
- **Where**: `frontend/middleware.ts:128`
- **Why**: Middleware excludes all /api paths. Premium-gated APIs must self-enforce auth, creating fragile dual-auth surface. `/api/chat` and `/api/create-team` have zero auth enforcement (confirmed 2026-04-13).
- **Noted**: 2026-03-26
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Deprecate national_power_score in favor of power_score_true

- **ID**: IMP-002
- **Status**: dropped
- **Category**: refactor
- **Where**: `src/rankings/data_adapter.py` (national_power_score derivation at lines ~614 and ~921), `src/etl/glicko_engine.py:1378`, `scripts/calculate_rankings.py:276`, `rankings_full` table, `rankings_view`, frontend API consumers
- **Why**: After PR #540, `national_power_score` is derived from `power_score_true` with a legacy fallback. The column is still actively written in 3+ places despite a DEPRECATED comment. Frontend types already mark it as `?: never`. Full removal requires migrating all write paths, updating DB migrations, and auditing ~15 consuming files.
- **Noted**: 2026-03-27
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Fix data leakage in ML training (temporal splitting)

- **ID**: IMP-003
- **Status**: dropped
- **Category**: reliability
- **Where**: `scripts/train_ml_match_predictor.py:79-123`, `src/predictions/ml_match_predictor.py:301`
- **Why**: Backtest fixed in PR #551 (temporal split + point-in-time snapshots via `prediction_feature_history`). Training script still uses current rankings snapshot as features for historical games and sklearn random train/test split. The `prediction_feature_history` infrastructure needed for the fix already exists but is not wired into the training pipeline.
- **Noted**: 2026-03-27 (updated 2026-04-13)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update**: Backtest fully fixed. Training script still affected.

### Upgrade TypeScript 5→6

- **ID**: IMP-004
- **Status**: dropped
- **Category**: dx
- **Where**: `frontend/package.json`
- **Why**: TypeScript 6.0 released stable 2026-03-23. Project is on TypeScript 5.9.3. Large scope, needs separate PR.
- **Noted**: 2026-03-27 (updated 2026-04-13)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update**: Now actionable — TS 6.0 is stable.

### Test coverage gaps (consolidated)

- **ID**: IMP-005
- **Status**: dropped
- **Category**: testing
- **Where**: Backend (`src/`, `scripts/`) and frontend (`frontend/app/api/`)
- **Why**: Significant test coverage gaps remain across the codebase. Progress has been made on ML pipeline, ETL, calculator, and payment routes, but critical API routes and utility modules remain untested.
- **Noted**: 2026-03-26 (consolidated 2026-04-13, updated 2026-04-13)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Checklist**: 
  - [x] `layer13_predictive_adjustment.py` — `test_ml_layer13_sos_scaling.py` exists
  - [x] `data_adapter.py` — `test_data_adapter_predictive_priors.py` exists
  - [x] `handleCheckoutCompleted` — `route.test.ts` exists
  - [x] `_build_features`, `_aggregate_team_residuals`, `compute_rankings_with_ml` — tests in `test_glicko_sos_role.py` and `test_ml_layer13_sos_scaling.py`
  - [x] ETL pipeline, scrapers — tests in `test_enhanced_pipeline.py`, `test_glicko_full_pipeline.py`, `test_scrape_games.py`
  - [x] `calculator.py` — tests in `test_glicko_sos_role.py` and `test_same_age_evidence_gates.py`
  - [x] `game_matcher` — tests in `test_game_matcher.py`
  - [x] `validators` — tests in `test_enhanced_pipeline.py` and `test_same_age_evidence_gates.py`
  - [ ] `agent-webhook` route (295 lines, state machine) — zero tests
  - [ ] `team-merge` route (272 lines, 3 methods) — zero tests
  - [ ] `link-opponent` route (353 lines, complex backfill) — zero tests
  - [ ] `requireAdmin` guard — used by 10+ routes, no dedicated tests
  - [ ] Stripe portal/sync routes — zero tests
  - [ ] `MergeResolver` (290 lines) — zero tests
  - [ ] Frontend `utils.ts` (138 lines) — zero tests
  - [ ] `confidenceEngine.ts` — zero tests
  - [ ] `shared.py` (rankings module) — zero tests
  - [ ] `insights engine` (frontend components) — zero tests
  - [ ] `predictMatch` calibrated draw-override branch (`matchPredictor.ts:1294-1297`) — only fires for u13/u15 ages per `heuristic_outcome_calibration.json`; existing tests use 14B (U12) so it's never exercised. Need a u13 near-symmetric test that awaits `warmMatchPredictorCalibration()` and verifies override fires when `rawDrawProbability >= drawOverrideThreshold && rawWinGap < draw_override_max_win_gap`. Surfaced 2026-04-29.

### Vectorize compute_game_explainability inner loop

- **ID**: IMP-006
- **Status**: dropped
- **Category**: performance
- **Where**: `src/etl/glicko_engine.py` `compute_game_explainability()` inner per-game loop
- **Why**: The scalar Python loop over each team's games (~15K iterations per cohort) could be vectorized with NumPy for 5-10x speedup. The non-cross-age path (majority case) is pure math suitable for array ops. The sibling `derive_offense_defense` already demonstrates the vectorized pattern.
- **Noted**: 2026-04-01
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Consolidate duplicated code patterns (Q-5, Q-7)

- **ID**: IMP-007
- **Status**: dropped
- **Category**: refactor
- **Where**: Q-5: `_fuzzy_match_team`/`_create_new_*_team`/`_match_team` in 5 provider matchers in `src/models/` (~80 lines each; TGS+SincSports are 95% identical). Q-7: watchlist fallback in 3 route files (`frontend/app/api/watchlist/{add,init,remove}/route.ts`).
- **Why**: Two cross-file duplication issues. Q-5 is highest impact (~300+ lines across 5 files).
- **Noted**: 2026-04-07 (updated 2026-04-13 — Q-6 removed as resolved; updated 2026-05-07 — Q-3 removed as resolved: `sigmoid_zscore_normalize()` helper at `glicko_engine.py:843` and `v53e.py:427` inline is intentional hybrid blend)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Replace in-memory rate limiter with external store

- **ID**: IMP-008
- **Status**: dropped
- **Category**: reliability
- **Where**: `frontend/lib/api/rateLimit.ts`
- **Why**: In-memory Map grows unbounded and is ineffective on serverless (Vercel) where each invocation may get a fresh instance. Actively used by 3 routes: `newsletter`, `match-prediction`, `reports/team-card`. Replace with Upstash Redis or similar for production rate limiting.
- **Noted**: 2026-04-07
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Audit P2 code quality refactors (Q-8, Q-9, Q-10)

- **ID**: IMP-009
- **Status**: dropped
- **Category**: refactor
- **Where**: Q-8: `_determine_result` in 4 scrapers (gotsport, sincsports, surfsports, template). Q-9: `_init_http_session()` in 5 scrapers (gotsport, gotsport_event, sincsports, surfsports, template). Q-10: TEAM_COLORS drift — `game_matcher.py` has 16 colors (set), `team_name_utils.py` has 19 (frozenset, includes royal/crimson/teal).
- **Why**: Three P2 quality findings involving duplicated logic and drifted constants. Lower priority than Q-5/Q-7 but contribute to maintenance burden. (Q-11, Q-12, Q-13, Q-14, Q-15 resolved as of 2026-04-13.)
- **Noted**: 2026-04-07 (updated 2026-04-13 — Q-11 through Q-15 removed as resolved)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-05-07 audit)**: All three still valid. Q-8: 4 scrapers; Q-9: 6 occurrences across 5 scrapers (sincsports has 2 — see also separate `_sincsports_http` extraction item); Q-10: still 16 vs 19 colors.

### Add reverse-sync for orphaned Stripe customers

- **ID**: IMP-010
- **Status**: dropped
- **Category**: reliability
- **Where**: `scripts/reconcile_stripe_subscriptions.py` or new script
- **Why**: If the anonymous checkout webhook fails (e.g., Supabase down during user creation), the user pays in Stripe but has no `stripe_customer_id` in DB. Current reconciliation only queries users WITH `stripe_customer_id`, so these orphans are invisible. A reverse-sync would query all active Stripe subscriptions and check for missing DB links.
- **Noted**: 2026-04-10
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add user_id column to report_card_leads for authenticated user tracking

- **ID**: IMP-011
- **Status**: dropped
- **Category**: feature
- **Where**: `supabase/migrations/`, `frontend/app/api/reports/team-card/route.ts`
- **Why**: The spec requires `optionalAuth` on `/api/reports/team-card` to track authenticated users, but `report_card_leads` has no `user_id` column. Add `ALTER TABLE report_card_leads ADD COLUMN user_id UUID` migration, then wire `user?.id` into the insert payload to capture which authenticated users request report cards.
- **Noted**: 2026-04-13
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-05-07 audit)**: Migration `20260329000000_create_report_card_leads.sql` defines table without `user_id` (anonymous-by-design); route uses `optionalAuth()` correctly. Confirm whether spec intent is still to track authenticated users, or accept anonymous-only as the design.

### Consolidate duplicated matcher/scraper logic across TGS, Affinity WA, and PlayMetrics

- **ID**: IMP-012
- **Status**: dropped
- **Category**: refactor
- **Where**: `src/models/{tgs,affinity_wa,playmetrics}_matcher.py`, `scripts/scrape_{playmetrics_league,affinity_wa_tournament}.py`, `src/utils/team_utils.py`
- **Why**: Three drift points worth closing before a fourth provider is added: (1) Autocreate-on-miss is triplicated in the matchers — MD5 fallback for missing `provider_team_id`, pre-lookup on `(provider_id, provider_team_id)`, UUID insert, gender normalization, `23505` duplicate-key race recovery, and the surrounding `_match_team` override (base miss → autocreate → `_create_alias` with `direct_id`/`import` + `confidence=1.0` + `review_status=approved` → `{matched: True, created: True}`). Extract a `CreatingMatcherMixin` or `_auto_create_team_on_miss()` helper on the base `GameHistoryMatcher`. (2) HTTP retry helpers drift between scrapers (`_post` in PlayMetrics: `1*(attempt+1)` backoff; `_fetch` in Affinity: `1+attempt`; neither jitters). Extract `src/utils/http_retry.py` with a single idiom. (3) `"Male" if gender.upper() in ("M","MALE","BOYS","B") else "Female"` is inlined 3x. Add a single `normalize_gender_label()` helper in `src/utils/team_utils.py`.
- **Noted**: 2026-04-21
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Fix pipeline metric attribution for PlayMetrics (and likely AffinityWA) matchers

- **ID**: IMP-013
- **Status**: dropped
- **Category**: reliability
- **Where**: `src/etl/enhanced_pipeline.py` (metric-increment logic), `src/models/playmetrics_matcher.py`, `src/models/affinity_wa_matcher.py`
- **Why**: First PlayMetrics import reported `Teams created: 0` and `Auto-matched: 0` while actually creating 431 new teams and fuzzy-matching ~92 to existing TGS teams (verified via SQL counts on `teams` and `team_alias_map`). The matcher returns `{"matched": True, "created": True, "method": "direct_id", ...}` from the autocreate branch but the pipeline isn't crediting that to `teams_created`. Likely because the counter branches on `method` (treating `direct_id` as an existing-team match) rather than on the `created` flag. AffinityWA returns the same shape so it probably has the same misreport. Data integrity is fine; only the console/build_log summaries are wrong. Fix by having the pipeline read `metrics.teams_created` from the `created=True` signal, independent of `method`.
- **Noted**: 2026-04-21
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add integration tests for the three scrape-games RPCs

- **ID**: IMP-015
- **Status**: dropped
- **Category**: testing
- **Where**: `supabase/migrations/20260422*_*.sql`, a new `tests/integration/test_scrape_rpcs.py` or similar
- **Why**: `bulk_update_last_scraped_at`, `get_approved_aliases`, and `get_teams_to_scrape_limited` encode real business logic (hash sharding via `hashtext() % p_shard_count`, dynamic birth-year exclusion, NULLS-FIRST priority order, covering partial index) that Python `FakeSupabase` tests cannot verify. A migration-level test against real Postgres (pytest-postgres or a disposable Supabase local instance) would verify: (a) 5-shard disjointness sums to full set, no duplicates; (b) birth-year filter element-parity with the Python post-filter; (c) NULLS-FIRST ordering preserved; (d) `bulk_update_last_scraped_at` returns correct rowcount when some team_id_master values miss; (e) covering partial index is actually picked by the planner. Noted from /polish-code /review-test-coverage on scrape-games-perf.
- **Noted**: 2026-04-22
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add explicit `REVOKE EXECUTE FROM PUBLIC, anon, authenticated` to service-role RPCs

- **ID**: IMP-016
- **Status**: dropped
- **Category**: reliability
- **Where**: `supabase/migrations/20260422000000_*.sql`, `20260422000001_*.sql`, `20260422000002_*.sql` (and retroactively on earlier service-role-only RPCs for consistency)
- **Why**: The new RPCs rely on the Supabase platform default (which revokes EXECUTE from `anon`/`authenticated`) rather than stating the access posture in the migration. With `SECURITY INVOKER` + RLS, there is no exploit path today, but an explicit REVOKE makes the grant-level intent auditable in the migration file itself and hardens against future Supabase platform default changes. Flagged by review-security on scrape-games-perf as P3 hygiene.
- **Noted**: 2026-04-22
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-05-07 audit)**: All 3 migration headers state "service_role-only RPC; no GRANT needed", suggesting REVOKE omission is intentional. Decide: keep platform-default reliance (close item) or add explicit REVOKE for auditability (hygiene-only).

### Consolidate duplicated `STATE_CODE_TO_NAME` mapping into `src/utils/us_states.py`

- **ID**: IMP-017
- **Status**: dropped
- **Category**: refactor
- **Where**: `scripts/backfill_state_from_state_code.py:28-80`, `scripts/backfill_missing_state_codes.py:35-87`, `scripts/match_state_from_club.py:37+`, `scripts/match_missing_state_codes.py:41+`, `scripts/update_single_team_state.py:28+`
- **Why**: The 50-state postal-code → full-name dict is duplicated across 5 scripts with no shared source. Some copies include DC, others don't, showing real drift risk. The SincSports discovery plan (`.turbo/plans/sincsports-team-discovery.md`) extracts the mapping to a new `src/utils/us_states.py` for the new scraper only (scope control). Once that lands, sweep the 5 existing scripts to import from the shared module — one commit per script for easy review, no functional change. Every future change to state handling (territories, DC normalization, etc.) currently requires 5 parallel edits.
- **Noted**: 2026-04-23
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-05-07 audit)**: `src/utils/us_states.py` now exists; `discover_sincsports_teams.py:57` migrated. The 5 older scripts still inline STATE_CODE_TO_NAME (consciously deferred per us_states.py:13 header). 5 of 6 callers pending.

### Make `match_state_from_club.py:617` UPDATE write-time monotonic

- **ID**: IMP-018
- **Status**: dropped
- **Category**: reliability
- **Where**: `scripts/match_state_from_club.py:617` (invoked by `.github/workflows/data-hygiene-weekly.yml` Step 2)
- **Why**: The UPDATE uses `.in_("team_id_master", batch)` with no `state_code IS NULL` re-assertion at write time; the batch is built from a stale snapshot at line 173. Any concurrent process that writes `state_code` between the snapshot and the UPDATE gets its authoritative value overwritten by the club-inferred inference. Real concrete risk: the SincSports discovery workflow writes authoritative `state_code` from explicit filter inputs; a concurrent hygiene run silently overwrites with a guess. One-line fix: add `.is_("state_code", "null")` to the UPDATE filter. Backward-compat for the intended use case (NULL rows are what the script targets). **Deployment blocker** for automating discovery on a schedule — until this lands, discovery and hygiene must be manually serialized (discovery workflow has a best-effort pre-flight `gh run list` check but can't prevent a hygiene run that starts mid-discovery).
- **Noted**: 2026-04-23
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Extract shared `_init_http_session` between SincSports scrapers

- **ID**: IMP-019
- **Status**: dropped
- **Category**: refactor
- **Where**: `src/scrapers/sincsports.py:85-112`, `src/scrapers/sincsports_clubs.py:_init_http_session`
- **Why**: The new discovery scraper's `_init_http_session` is byte-identical to the existing event scraper's: same `HTTPAdapter(pool_connections=10, pool_maxsize=10)`, same `Retry(total=3, backoff_factor=0.5, status_forcelist=[500,502,503,504], allowed_methods=["GET","HEAD"])`, same browser UA + headers block. The clubs scraper only adds docstring prose. Next UA bump or retry-policy tweak will silently drift between the two. Move to `src/scrapers/_sincsports_http.py` exposing `build_sincsports_session()` and import from both.
- **Noted**: 2026-04-24
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Consolidate Supabase / provider / alias-pre-check boilerplate across driver scripts

- **ID**: IMP-020
- **Status**: dropped
- **Category**: refactor
- **Where**: `scripts/discover_sincsports_teams.py` (load_dotenv block at :65-69, `ensure_provider_exists` at :87-102, `bulk_existing_aliases` at :280-298), `scripts/extract_and_import_tgs_teams.py:39-44,144-161,296-300`, `scripts/import_sincsports_teams.py:47-68`
- **Why**: Three recurring blocks are now cloned across 3+ driver scripts: (1) the `.env.local`→`.env` fallback loader, (2) the 100-row batched `team_alias_map.in_()` pre-check, (3) `ensure_provider_exists` (the new discovery driver even has an inline comment flagging it as a "Synchronous copy of scripts/import_sincsports_teams.py::ensure_provider_exists"). The TGS and SincSports-discovery drivers also silently differ on Supabase key fallback (TGS reads only `SUPABASE_SERVICE_ROLE_KEY`; discovery accepts either). Extract to `src/utils/provider_bootstrap.py` exposing `load_env()`, `ensure_provider(supabase, code, name, base_url)`, `bulk_existing_aliases(supabase, provider_id, ids)`. One cleanup commit per caller for easy review.
- **Noted**: 2026-04-24
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add driver-level unit tests for SincSports discovery classification, resume gate, and enrich batching

- **ID**: IMP-021
- **Status**: dropped
- **Category**: testing
- **Where**: `scripts/discover_sincsports_teams.py` — bucket classifier (`:543-570`), `load_resume_artifacts` + mode/fingerprint/integrity gates (`:198-234`, `:393-420`), `enrich_state_codes` grouping + chunking (`:288-325`)
- **Why**: The 596-line driver has zero unit tests despite branch-heavy pure logic. The scraper + matcher extensions are well-covered (37 tests), but the driver's classification (5 buckets + unclassified `else`), resume gating (mode / scope-fingerprint / integrity), and state-code enrichment (51 buckets × 100-row chunking with monotonic `.is_("state_code", "null")`) only get exercised by the live dry-run today. A silent regression in any of these would corrupt a 1,020-combo run. Mock `supabase` + `scraper` and add a small targeted suite.
- **Noted**: 2026-04-24
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### SincSports discovery workflow blocked on GitHub-hosted runners

- **ID**: IMP-022
- **Status**: dropped
- **Category**: reliability
- **Where**: `.github/workflows/sincsports-team-discovery.yml`, `src/scrapers/sincsports_clubs.py::_validate_response_shape`
- **Why**: The ubuntu-latest runner IP range gets a 29 MB non-envelope response from `sicclubs.aspx` (vs. the expected ~100 KB-700 KB EO callback CDATA from residential IPs). Observed on PR #663 first live GHA invocation with WI/u14/female (2026-04-24). The scraper correctly treats the malformed response as a shape-fail, hits the 3-strike block threshold, and aborts with `CaptchaOrBlockError("blocked")`. No regression — the discovery workflow is simply unusable from GHA today. Operator workaround: run the driver locally (residential IP), which works cleanly. Three long-term options: (1) route the scraper through a residential-IP proxy (ScraperAPI / Bright Data, cost per run); (2) self-hosted runner on a residential connection; (3) script a Playwright warm-up step inside the workflow to pre-acquire cookies before the requests-level scrape. Until then, the workflow stays in-repo for the GHA ergonomics (pre-flight hygiene check, artifact upload, permissions) but documented as operator-local-only in the workflow file's top comment.
- **Noted**: 2026-04-24
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### [HIGH PRIORITY] SincSports re-scrape path breaks after team merges

- **ID**: IMP-023
- **Status**: dropped
- **Category**: reliability
- **Where**: `scripts/scrape_games.py` (sources teams via `teams.provider_id = sincsports`), `src/utils/merge_resolver.py`, `supabase/migrations/20251230000001_fix_merge_idempotency.sql::execute_team_merge`
- **Why**: `scrape_games.py --provider sincsports` queries the `teams` table filtering on `provider_id = sincsports`. When `find_fuzzy_duplicate_teams.py` (or the weekly `data-hygiene-weekly.yml` Step 5) merges a SincSports-originated team into a canonical GotSport team, the canonical row's `provider_id` stays `gotsport`. The merged team's SincSports alias lives in `team_alias_map` pointing to the canonical `team_id_master`, but the scraper driver never looks at `team_alias_map` — so future `--provider sincsports` invocations silently skip every merged team. Concrete scope from the 2026-04-24 u14 Female full-grid discovery: ~666 teams `fuzzy_auto_linked` at run time, plus another ~5-8 hygiene merges on Tuesdays. All of them lose their SincSports re-scrape path after merge. GotSport's weekly cron still covers their GotSport games, but SincSports-only events (regional tournaments, certain leagues) go un-scraped going forward. **Fix (~1-3 hours)**: write `scripts/scrape_sincsports_games_via_aliases.py` that sources teams from `team_alias_map WHERE provider_id = sincsports AND match_method = direct_id` joined to `teams` for `last_scraped_at`, then runs the same scrape loop as `scrape_games.py`. Provider-agnostic, safe alongside existing crons. Longer-term: refactor `scrape_games.py` to always query via `team_alias_map`, deprecating the `teams.provider_id` sourcing path — that's the root-cause fix but heavier. Flagged by operator 2026-04-24 immediately after the u14 Female full-grid run as "super super important to take care of asap."
- **Noted**: 2026-04-24
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### [HIGH PRIORITY] import_games_enhanced.py drops records silently when ingesting tournament-schedule data

- **ID**: IMP-024
- **Status**: dropped
- **Category**: reliability
- **Where**: `scripts/import_games_enhanced.py`, `src/etl/enhanced_pipeline.py` (especially around `_check_duplicates` and the master-id-regenerated `game_uid` recheck at line ~485)
- **Why**: The pipeline reports four buckets in IMPORT_RESULT (`accepted`, `duplicates_skipped`, `duplicates_found`, `quarantined`). Validated 2026-04-25 against Puri Cup schedule.aspx ingest: 882 records processed → 442 dup, 0 accepted, 0 quarantined, 0 duplicates_found. **440 records vanished into an unreported 5th bucket.** Plus, because `game_uid` is symmetric (sorted team IDs), per-team-perspective JSONL emits two records per physical game that collide within a single batch, accounting for the 442 dup. Net: ~219 genuinely-new schedule.aspx games for Puri Cup didn't land. Scope: every tournament we scrape via `scripts/scrape_sincsports_tournament_schedule.py` will under-import until this is fixed. Diagnostic path: (1) feed 3 known-new games through the importer in isolation, query `build_logs` table for their disposition, identify the silent filter; (2) decide whether the scraper-side emit shape should change (one record per game instead of H+A perspectives) or the importer should accept a non-perspective shape; (3) handle master-id `game_uid` overlap with prior per-team imports — likely UPDATE-on-match for richer schedule fields (clean scores, division name, game number) rather than skip. Estimated 1-2 hours diagnostic + 30 min fix on each side. Validation: re-ingest Puri Cup, expect ~219 new games inserted on top of the existing 224.
- **Noted**: 2026-04-25
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-05-07 audit)**: Per build_logs query 2026-04-29, all 9 internal counters DO sum (drift=0). The "5th drop" is `failed_games_count` already in IMPORT_RESULT JSON (line 636) but hidden from rich-console summary at `enhanced_pipeline.py:2395-2454` — surface it in `print_modular11_summary()`. Downscoped from data-loss to console-UX fix; symmetric H+A collision still warrants validation.

### Auto GotSport Event Scrape never re-scrapes events after first capture

- **ID**: IMP-025
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/scrape_new_gotsport_events.py:822` (`excluded_event_ids = scraped_event_ids | blocked_event_ids`) + `data/raw/scraped_events.json`
- **Why**: `scraped_events.json` is a permanent allow-list. Once an event_id is scraped once, the cron auto-scrape (Mon + Thu) never returns to it. Original design assumed short-lived tournaments; long-running league/season events (NPL/CCL/ECNL season brackets running Feb–May) get discovered once when registered, then continuously add played games over months that the cron never picks up. Today only manual `Scrape Specific GotSport Event` re-runs catch them. Fix: add a stale-window re-scrape policy — re-include event_ids whose `last_scraped_at > 7 days` AND `event_end_date` is in the future or recent past. Complements the per-team schedule walk fix in PR #703 (which solves the page-coverage gap; this is the discovery-side gap).
- **Noted**: 2026-04-30
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Bump `lookback_days` default for Scrape Specific GotSport Event workflow

- **ID**: IMP-026
- **Status**: dropped
- **Type**: direct
- **Category**: dx
- **Where**: `.github/workflows/scrape-specific-event.yml:13` (input default `'30'`) + `scripts/scrape_specific_event.py:246` (argparse default `30`)
- **Why**: Filter applied at `src/scrapers/gotsport.py:2287-2290` drops `game_date < (today − N)` post-parse. For manual runs against season-long events (now the dominant use case after PR #703's per-team walk surfaces full history), 30d silently drops most of the season — confirmed on event 51028 (games back to Feb 15; 30d run only captured Apr 4 onward). Doesn't reduce HTTP work either, since per-team page is fetched whole then filtered. Bump default to 365 in both places, OR treat `0` as "no filter" and switch the workflow default to 0. Don't touch the auto-scrape default (different script).
- **Noted**: 2026-04-30
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### canonicalize_age_group slash branch contradicts the older-cohort business rule

- **ID**: IMP-027
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `src/utils/team_name_utils.py:503-512` (logic), `:443` (docstring example), `:453-456` (rationale comment)
- **Why**: Slash dual-age branch uses `max(y1, y2)` for 2-digit slash tokens like `'10/11`, picking the YOUNGER birth year (→ u15 in 2025-2026). PR #711 just merged the older-cohort fix into `scripts/fix_team_age_groups.py` and `scripts/normalize_team_names.py` per the PitchRank business rule (Dallas, 2026-05-01): dual-age teams classify as the OLDER cohort — older birth year for year pairs, higher U-age for U-age pairs. The canonical helper still has the inverted logic. Low blast radius today (helper takes single fullmatch token, narrow scope vs. the scripts' free-form parsing) but any caller that flows slash 2-digit tokens silently gets the wrong cohort. Fix: flip `max` → `min` on `:508`, update docstring example `'10/11 → u15` to `→ u16`, rewrite rationale comment to state older-cohort rule. Audit callers of `canonicalize_age_group` and `_RE_SLASH_DUAL` first to confirm no downstream depends on younger-cohort behavior. Add tests for both 2-digit (`'10/11`, `15/16U`) and 4-digit (`2010/2011`) slash forms.
- **Noted**: 2026-05-01
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Matcher autocreate writes ignore pipeline dry_run

- **ID**: IMP-028
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `src/models/game_matcher.py` (base `_create_alias`), `src/models/playmetrics_matcher.py`, `src/models/tgs_matcher.py`, `src/models/affinity_wa_matcher.py`, `src/models/sincsports_matcher.py`, `src/models/modular11_matcher.py` (each subclass `_create_new_*_team`), `src/etl/enhanced_pipeline.py` (`_ensure_initialized`)
- **Why**: `EnhancedETLPipeline.dry_run` only gates the games-table insert. Base `_create_alias` writes to `team_alias_map` and each subclass `_create_new_*_team` writes to `teams` unconditionally. Confirmed live 2026-05-01: `import_games_enhanced.py --dry-run` for `playmetrics_tournament` provider silently inserted 193 `teams` + 262 `team_alias_map` rows into production despite the flag — required manual SQL DELETE cleanup. Affects all 5 matcher subclasses. Fix: add `dry_run: bool = False` to `GameHistoryMatcher.__init__` (partially started — base accepts kwarg, but `_create_alias` and `_create_new_*_team` don't gate yet); gate all writes; return a deterministic stub UUID (`uuid.uuid5` over `(team_name, age, gender, provider_team_id)`) without inserting; thread `dry_run=self.dry_run` from `EnhancedETLPipeline._ensure_initialized()` to all 5 matcher constructors. Until landed, treat `import_games_enhanced.py --dry-run` as unsafe — use a standalone analytics dryrun that monkey-patches `_create_new_*_team` and `_create_alias` post-construction for safe simulation.
- **Noted**: 2026-05-01
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-05-07 audit)**: PR #729 (origin/main `136e292c0`) added dry_run gating for playmetrics path. Verify scope — base `_create_alias` and the other 4 subclasses (tgs, affinity_wa, sincsports, modular11) likely still write unconditionally.
- **Update (2026-08-19)**: Hit again in production. A `--dry-run` TGS import of event 4125 created 118 `teams` and 117 `team_match_review_queue` rows while printing "Teams created: 0" and "no changes were made"; the queue rows were deleted, the teams were kept since the authorized real import would have created them. Root cause was two-part and the same shape everywhere: `_ensure_initialized` never passed `dry_run` to `TGSGameMatcher`, so the base class's *existing* gates on `_create_alias` and the review-queue insert saw `dry_run=False`, and `tgs_matcher._create_new_tgs_team` had no gate of its own. **Fixed for tgs in PR #974** (constructor threads the flag, insert is gated, 5 regression tests in `tests/unit/test_tgs_matcher_dry_run.py` incl. one asserting the pipeline wiring). **Still open: `sincsports` and `affinity_wa`** — both constructed without `dry_run` in `_ensure_initialized`, both with unconditional inserts (`sincsports_matcher.py:741`, `affinity_wa_matcher.py:396`). modular11 and playmetrics already receive the flag. The stub-UUID idea above was not adopted: the TGS fix returns the real generated UUID unwritten, which keeps downstream match reporting accurate.
- **Update (2026-09-07)**: Closed in error during the 2026-09-07 sweep and reopened the same day. The six named matcher subclasses do all receive `dry_run=self.dry_run` (#977, #974, #729), and the base `_create_alias` does gate on it -- but `_ensure_initialized`'s final `else` branch (`src/etl/enhanced_pipeline.py:289-291`) constructs the bare `GameHistoryMatcher` with no `dry_run` argument, so it keeps the parameter's `False` default. **`gotsport` takes that branch**, having no matcher of its own, so `import_games_enhanced.py <path> gotsport --dry-run` can still write `team_alias_map` and review-queue rows. That is the primary provider and a documented entry point. Remaining work is the one missing argument on that construction, plus a test that pins it. Raised by the Codex reviewer on #1106.

### Add `.vercel/` to repo-root `.gitignore`

- **ID**: IMP-029
- **Status**: dropped
- **Type**: direct
- **Category**: dx
- **Where**: `.gitignore` (repo root)
- **Why**: The Vercel CLI generates a `.vercel/` link directory containing project IDs and a deployment-protection bypass token. Currently untracked but un-ignored, so a careless `git add -A` would leak the token. Discovered while running `vercel curl` against preview deployments during /finalize on PR #722.
- **Noted**: 2026-05-05
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Token-aware truncation for canvas infographic renderers

- **ID**: IMP-030
- **Status**: dropped
- **Type**: plan
- **Category**: readability
- **Where**: `frontend/components/infographics/{canvasRenderer,headToHeadRenderer,rankingMoversRenderer,stateChampionsRenderer,teamSpotlightRenderer}.ts` — the `while (ctx.measureText(name).width > max && name.length > N) { name = name.slice(0, -4) + '...' }` block in each
- **Why**: After PR #722 + the composeTeamDisplay rollout PR, all 5 renderers truncate the post-`composeTeamDisplay(team).toUpperCase()` string. Composition deliberately puts the differentiator at the end (e.g., `Carolina Rapids ECNL White`); end-anchored slice-by-4 truncation removes the squad-distinguishing tail first, collapsing distinct teams into `{club abbrev}…` on tight platforms (Instagram landscape rows in BiggestMovers/rankingMovers; small State Champions cards). Two adjacent fallers can lose their distinction simultaneously and become indistinguishable. Fix: token-aware truncator that drops `formatLeague(league)` before `formatDistinction(distinction)`, or drops common-prefix tokens before differentiator tokens. Pre-existing pattern from PR #722's renderer truncation; flagged 2026-05-05 during /polish-code on the rollout PR.
- **Noted**: 2026-05-05
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Update (2026-08-27)**: The rationale above is now wrong and the fix must change with it. The renderers truncate `teamDisplayName(team).toUpperCase()` as of branch `show-team-name-in-rankings`, so there are no longer `formatLeague`/`formatDistinction` tokens to drop in a preferred order — the input is the registered `team_name`. Registered names are also materially longer than the club label they replaced, so the loop now fires on rows that never truncated before. Re-scope to a single shared `truncateToWidth(name, maxWidth, measure, floor)` helper (the loop is duplicated six times inline against a live `CanvasRenderingContext2D`, which is why none of it is tested) and decide truncation strategy against raw names.

### Finish the composeTeamDisplay unit tests (now partially covered)

- **ID**: IMP-032
- **Status**: dropped
- **Type**: plan
- **Category**: testing
- **Where**: new `frontend/lib/utils.test.ts` (or co-located test file)
- **Why**: `composeTeamDisplay` was introduced in PR #722 and has been adopted in the rankings table, GlobalSearch, ComparePanel, TeamSelector, RecentMovers, and (via the rollout PR shipping today) 5 infographic preview components, 5 canvas renderer scripts, and UnknownOpponentLink — but has never had a unit test. Verified by grep across `frontend/**/*.test.*` and `git log -S 'composeTeamDisplay'` across all branches: zero results. Discrete branches to cover: (a) modular11 short-circuit (`has_modular11_alias === true` returns raw `team_name`), (b) `club_name === null` fallback, (c) base composition `[abbreviateClubName, formatLeague, formatDistinction].join(' ')`, (d) `.filter(Boolean)` empty-string filtering when league/distinction are null, (e) `abbreviateClubName` regex replacements (Soccer/Football/Sports/Athletic Club, case-insensitive), (f) `formatLeague` table lookup + underscore-to-space fallback, (g) `formatDistinction` ordering (words reversed → numerals last), roman→arabic, UPPERCASE_HINTS preservation. Helper is pure + deterministic + critical to rendered correctness across ~16 surfaces. Flagged 2026-05-05 during /polish-code on the rollout PR; rollout's "no new tests" stance was defensible (mechanical swap of an already-shipping helper) but the original plan rationale ("already unit-tested upstream") was factually incorrect. **Superseded in part 2026-08-18**: frontend/lib/utils.test.ts now covers (a) the modular11 short-circuit, (b) the club_name null fallback, (c) base composition, the leakage safety net, formatLeague, formatDistinction, the new includeAge option, and composeTeamMeta. Still uncovered: (e) abbreviateClubName regex replacements and formatDistinction UPPERCASE_HINTS preservation.
- **Noted**: 2026-05-05
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add CI integration smoke test + parity/regression guard for ranking RPCs

- **ID**: IMP-033
- **Status**: dropped
- **Type**: plan
- **Category**: testing
- **Where**: new `tests/integration/test_ranking_rpcs.py` (or `tests/sql/`) + CI workflow gated on `supabase/migrations/*.sql` changes; `frontend/lib/utils.ts:219-251` (normalizeAgeGroup contract); `scripts/backfill_rankings_full.py:112` (storage-invariant watch item)
- **Why**: PR #722 shipped a `get_state_rankings` regression that threw `22P02` on every call ("Network connection" on every state page); the bug only surfaces at call time, so SQL-syntax migration tests didn't catch it. A smoke test that exercises each ranking RPC across u10–u19, both genders, and ≥5 states would have failed CI before merge. This is the **second** time `get_state_rankings` regressed similarly (see also `feedback_check_all_rpc_fix_migrations.md`). Run via supabase-py against a `SUPABASE_TEST_URL` secret, assert non-error response + non-empty rows for known-populated cohorts. Hotfix landed in PR #724 / migration `20260505200000`. **Extended 2026-06-04 (migration `20260603000000_sargable_age_filter_rankings_rpcs`):** the sargable age-filter rewrite was proven byte-identical to the prior regex behavior only via a one-off EXCEPT parity diff + EXPLAIN in a session transcript — nothing in the repo encodes it. The new equality-list predicate silently depends on two invariants the test should also pin: (a) callers always pass `p_age` as a bare integer string via `normalizeAgeGroup` — the new `p_age::INTEGER` cast raises `22P02` on `'u12'`-style input that the old regex tolerated; (b) `rankings_full.age_group` is stored exclusively as lowercase `uNN` — non-canonical forms (`u14b`, `14-ECNL`, `U12`, `2014`) the old regex's 3rd arm matched are now silently dropped (fails closed). The committed test should encode a per-RPC EXCEPT parity check and assert the 18→19 fold divergence (national list/count + state count fold; state list does not). Project currently has **no SQL test harness**, so this was out of scope for the timeout-fix PR.
- **Noted**: 2026-05-05 (extended 2026-06-04 with sargable-rewrite parity-guard + age_group storage/input invariants)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Parallelize watchlist bulk remove

- **ID**: IMP-035
- **Status**: dropped
- **Type**: direct
- **Category**: performance
- **Where**: `frontend/app/watchlist/page.tsx:182-185` (`removeTeams` callback)
- **Why**: `removeTeams` loops `await removeFromSupabaseWatchlist(id)` sequentially per ID. Selecting N teams and hitting Remove makes N round-trips back-to-back. Switch the loop to `Promise.all(teamIds.map(removeFromSupabaseWatchlist))` so the API calls fire in parallel. Bulk-delete UX feels slow because of this. Deferred from PR #774 session.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Persist watchlist filter + sort state to localStorage

- **ID**: IMP-036
- **Status**: dropped
- **Type**: direct
- **Category**: dx
- **Where**: `frontend/app/watchlist/page.tsx:47-50` (`filterAge`, `filterState`, `filterGender`, `sortBy` useState calls)
- **Why**: Dropdown filter values + sort key reset on every page load. Save the chosen values to localStorage keyed by user id and restore on mount so returning users keep their last-used view. Deferred from PR #774 session.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Show next-game on watchlist card

- **ID**: IMP-037
- **Status**: dropped
- **Type**: plan
- **Category**: feature
- **Where**: `frontend/app/api/watchlist/route.ts` (add upcoming game query) + `frontend/app/watchlist/page.tsx` (card UI)
- **Why**: Highest user-facing improvement for the Season Dashboard. For each watched team, pull the next scheduled game from `games` (where `game_date >= today` AND scores are null) and render "vs Lightning FC, Sat 11/15" on the card. The current card answers only "what happened" — next-game answers "what's next", which is the watchlist's actual purpose. Deferred from PR #774 session.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Wire ComparePanel to watchlist multi-select

- **ID**: IMP-038
- **Status**: dropped
- **Type**: plan
- **Category**: feature
- **Where**: `frontend/app/watchlist/page.tsx` (batch actions row near `removeSelected`); reuse `frontend/components/ComparePanel.tsx`
- **Why**: The ComparePanel component is already built. The watchlist already has a multi-select checkbox UX (`selectedIds`). Add a "Compare (N)" button next to Remove that opens the panel with the selected team IDs. Highest "feature ROI" because the heavy lifting already exists. Deferred from PR #774 session.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Inline insight badge on watchlist cards

- **ID**: IMP-039
- **Status**: dropped
- **Type**: plan
- **Category**: feature
- **Where**: `frontend/app/watchlist/page.tsx` (card body, near the stats grid)
- **Why**: API already returns `rank_change_7d` and `new_games_count`. Surface a one-line insight ("↑5 this week — biggest mover", "3 games in last 7 days", "Tournament winner") inline on the card so users don't have to click into the Insights modal to see meaningful changes at a glance. Deferred from PR #774 session.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Per-team notification preferences in watchlist UI

- **ID**: IMP-040
- **Status**: dropped
- **Type**: plan
- **Category**: feature
- **Where**: `frontend/app/watchlist/page.tsx` (card actions row); reuse `frontend/components/NotificationBell.tsx`
- **Why**: The NotificationBell exists on the team header but per-team preference management is one team at a time. The watchlist is the natural place to bulk-manage which teams trigger weekly digests / rank-change alerts. Deferred from PR #774 session.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Audit frontend `/api/*` routes for missing team_merge_map resolution

- **ID**: IMP-041
- **Status**: dropped
- **Type**: investigate
- **Category**: reliability
- **Where**: `frontend/app/api/**/route.ts` — any route that reads a user-stored `team_id_master` (watchlist_items, future favorites/saves, comparisons, etc.)
- **Why**: PR #774 found that `/api/watchlist` (read) and `/api/watchlist/remove` (write) both ignored `team_merge_map`, so deprecated team IDs in `watchlist_items` returned stale pre-merge data and Remove silently failed when the canonical ID was posted back. The team detail page at `app/teams/[id]/page.tsx:140-144` already resolves correctly via redirect, and the insights API was fixed previously (see `gotcha_insights_api_no_merge_map.md`). Sweep every remaining `/api/*` route plus server components for the same gap. When the third surface adds inline merge-resolution logic, extract a shared `resolveCanonicalTeamIds(ids: string[])` helper into `frontend/lib/` so the rule lives in one place. See [[architecture_frontend_merge_resolution]] for the read/write resolution pattern.
- **Noted**: 2026-05-14
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Make GotSport event-side scrape paths WAF-breaker-aware

- **ID**: IMP-042
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `src/scrapers/gotsport.py` — `_resolve_api_team_id_from_event_page` (~line 2096-2208), `extract_event_teams` (~line 1670-1740), `extract_event_teams_by_bracket` (~line 1820-1880)
- **Why**: PR `feat/gotsport-waf-circuit-breaker` (2026-05-18) scoped the CloudFront WAF breaker to `scrape_team_games` only. The three event-side methods above hit the same `system.gotsport.com/api/v1/*` host but silently convert CloudFront 403 to "team/event not found" or generic transient errors and drop the row — partial data loss instead of the clean abort the breaker provides. Defensive `except WAFBlockedError: raise` guards are already in place in two of the three methods. Wire `_is_cloudfront_waf_block(e.response)` checks + `_waf_breaker.trip(...)` calls into their HTTPError branches following the `scrape_team_games` pattern. Surfaced by codex peer review.
- **Noted**: 2026-05-18
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Investigate ~13K gotsport teams with successful scrapes but zero games in `games`

- **ID**: IMP-043
- **Status**: dropped
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/etl/enhanced_pipeline.py`, `src/models/game_matcher.py`, `team_alias_map`, `quarantine_games`
- **Why**: 2026-05-19 deprecation candidate-detection found 13,215 gotsport `teams` rows with recent `last_scraped_at` (i.e., the scrape pipeline ran on them) but zero rows in `games` joined on their `team_id_master`. Eyeball sample showed real club teams ("SLSG MO B 2010 Aberdeen", "Broomfield SC 2010 Academy NPL", "2009 MLS NEXT", etc.) — not test data or dead IDs. Hypothesis: gotsport returns matches for these provider_team_ids, but the importer's team-matching pipeline fails to attribute them to the existing master, so games land in `quarantine_games` or under a different master. Triage: pick 3–5 candidate provider_team_ids, hit `system.gotsport.com/api/v1/teams/{id}/matches?past=true` via ZenRows MCP, trace where the returned games end up. This blocks any "is this team active?" criteria built on `games` table absence (see [[feedback-deprecation-criteria-gotcha]] in auto memory).
- **Noted**: 2026-05-19
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### WAFBreaker doesn't propagate to outer drain loop — cascade-fails entire batch after first trip

- **ID**: IMP-044
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `src/scrapers/gotsport.py:114` (WAFBreaker) + `scripts/process_missing_games.py:501-514` (broad except) and `:516` (process_all loop)
- **Why**: When `WAFBlockedError` is raised on second WAF trip, the broad `except Exception` in `process_request` catches it and the outer `process_all` loop continues to the next request. Each subsequent request still hits the GotSport API, gets blocked, and is marked `failed`. Observed 2026-05-26 manual run at limit=150: 40 succeeded, 110 cascade-failed in sequence (~110 wasted API calls keeping the WAF counter pegged). PR #838 (limit=40) mitigates but doesn't fix — bug bites again if threshold drifts or priority-1 requests bunch up. Fix: catch `WAFBlockedError` explicitly in `process_all`, break the loop, leave remaining requests as `pending` (don't mark `failed` if they never fetched). ~10-line patch.
- **Noted**: 2026-05-26
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add `--date` CLI flag to `enqueue_yesterday_games.py` for backfilling missed-cron days

- **ID**: IMP-045
- **Status**: dropped
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/enqueue_yesterday_games.py:60` (hard-coded `date.today() - timedelta(days=1)`)
- **Why**: Script only handles "yesterday". When the daily cron fails (2026-05-24 + 2026-05-25 from the now-fixed RPC timeout), backfilling requires writing inline Python — no first-class way to enqueue an arbitrary historical date. Caught during May 23/24/25 backfill (~20 lines of inline Python that should have been `python scripts/enqueue_yesterday_games.py --date 2026-05-23`). Fix: add `--date YYYY-MM-DD` argparse arg overriding the default; optionally accept multiple `--date` flags or `--dates` CSV. Makes future backfills a documented operational procedure instead of ad-hoc recovery.
- **Noted**: 2026-05-26
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Pin Scrapy to a tested major; stop unpinned installs in scraper workflows

- **ID**: IMP-046
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `requirements.txt` (`scrapy>=2.13.0`); `.github/workflows/modular11-events-weekly-scrape.yml` + `modular11-weekly-scrape.yml` (`pip install scrapy twisted`)
- **Why**: No upper bound means a future Scrapy major can silently re-break every spider the way 2.13 did — an overridden `start_requests()` is never called, so the spider makes 0 requests with green CI and 0 data. Add `scrapy>=2.13,<3` (or pin the tested version) in requirements.txt and drop/pin the workflows' unpinned `pip install scrapy`. See auto-memory `gotcha_scrapy_async_start`.
- **Noted**: 2026-06-01
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Wire brand fonts + logo into `@vercel/og` infographic endpoints

- **ID**: IMP-048
- **Status**: dropped
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/app/api/infographic/{movers,spotlight,state}/route.tsx`
- **Why**: All three endpoints fall back to `fontFamily: 'Arial, sans-serif'` and render "PITCHRANK" as letter-spaced gold text instead of the real logo. Both assets already exist and are deployed: fonts at `frontend/public/fonts/{Oswald,DMSans}-{Regular,Bold}.woff`, logos at `frontend/public/logos/logo-primary.svg` + variants. Fix: fetch the .woff files at edge runtime and pass to `ImageResponse`'s `fonts:` option (per memory `feedback_brand_fonts_in_generated_images.md`), and replace the text wordmark with an `<img src="https://pitchrank.io/logos/logo-primary.svg" />` block. ~30 LOC per file. Autogenerated weekly IG/X posts will then match the brand system used in `campaigns/creative/` hero images.
- **Noted**: 2026-06-02
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Rewrite `SOCIAL_TEMPLATES` with brand-voice-aware copy

- **ID**: IMP-049
- **Status**: dropped
- **Type**: plan
- **Category**: refactor
- **Where**: `scripts/marketing_pipeline.py` (`SOCIAL_TEMPLATES` constant)
- **Why**: Current templates are functional string substitutions with light personality (e.g. "🚀 {team_name} just climbed..."). Doesn't carry the audience-informed voice from `brand/positioning.md` / `brand/audience.md` / the curated IG carousel drafts in `campaigns/content/social/`. Rewrite with brand-voice templates + coherent hashtag strategy. Weekly posts currently feel like template fills rather than authored content.
- **Noted**: 2026-06-02
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Classify remaining modular11 events + handle MIXED-division events (Fest)

- **ID**: IMP-050
- **Status**: dropped
- **Type**: investigate
- **Category**: reliability
- **Where**: `scrapers/modular11_scraper/modular11_scraper/spiders/modular11_events.py` (`EVENT_DIVISIONS` map)
- **Why**: The events spider now skips any event not in `EVENT_DIVISIONS` (only `87`=HD classified). Other events (Gen adidas, Flex, future Cups) stay un-imported until classified. Fest (event 75) is `MIXED` (both HD and AD teams, no per-team division signal in the feed), so it needs a per-team division strategy before it can import at all. See memory `modular11_events_division.md`.
- **Noted**: 2026-06-03
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Backfill HD division label on the 37 division-less U19 Cup teams

- **ID**: IMP-051
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `teams` table (`{num}_U19` records that played event 87)
- **Why**: 37 U19 Cup teams are `{num}_U19` with no `HD` distinction/label (created division-less by earlier events scrapes). Games are correctly placed, but the cohort label is missing. Deferred from this session because rewriting `provider_team_id`/alias to `_U19_HD` risks breaking the match that currently works; safe minimal version is `distinction=hd` only. Needs a verified approach.
- **Noted**: 2026-06-03
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Align SOM Sports import-time scoring with Monday hygiene queue resolver

- **ID**: IMP-052
- **Status**: dropped
- **Where**: `src/models/somsports_matcher.py::SomSportsGameMatcher._calculate_match_score` + `src/models/game_matcher.py::GameHistoryMatcher._fuzzy_match_team` (lines ~1245-1274)
- **Why**: The override delegates to hygiene's `score_team_pair` (which already applies +0.15 club / +0.05 RL/ECNL / -0.08 RL-mismatch). Base `_fuzzy_match_team` then applies the SAME boosts AGAIN on top of the returned score, so SOM Sports import-time auto-merges score higher than the same pair would in the Monday queue resolver. Net effect on U15: ~1-2 extra auto-merges per cohort. Accepted for now because the user explicitly wanted more matches and the missed ones still flow through the queue → Monday hygiene path. The docstring documents this divergence honestly.
- **Noted**: 2026-06-05
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Trigger**: revisit if a false-positive merge surfaces from the SOM Sports import that hygiene's review queue would have caught.
- **Fix path**: Override `_fuzzy_match_team` to copy the gated funnel from base but skip the post-score boost block (~40 lines). Strictly mirrors hygiene scoring; reduces auto-merges to ~7-8 per cohort.

### Extract cross-provider canonicalize-club wire-in into shared helper

- **ID**: IMP-053
- **Status**: dropped
- **Where**: `src/models/{sincsports,playmetrics,affinity_wa,somsports}_matcher.py` — each has a near-identical 5-line block: extract club if missing → canonicalize via state → log if changed.
- **Why**: The pattern is now duplicated in 4 places (extraction threshold passed per three-strikes principle). Each matcher freelances small variations: log prefix format (`[SincSports]` vs `[PlayMetrics]`), state source (call arg vs `self.default_state_code` vs module `STATE_CODE`), edge handling on empty inputs. A shared `canonicalize_provider_club(club_name, state_code, logger, provider_tag) -> str` helper in `src/utils/` would consolidate this.
- **Noted**: 2026-06-05
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Trigger**: do alongside the next provider matcher addition, or before the 5th `canonicalize_club_name` wire-in.
- **Fix path**: Create `src/utils/canonicalize_provider_club.py` (~30 lines), update 4 matchers each lose ~5 lines and gain 1 call. Add tests asserting the shared helper logs uniformly and handles None inputs.

### Complete the openclaw decommission — ambiguous-docs judgment pass (clearly-dead set now planned)

- **ID**: IMP-054
- **Status**: dropped
- **Type**: plan
- **Where**: ~14 persona-mentioning SEO/content/data-quality docs that may be live references: `docs/{SEO_ACTION_PLAN,BLOG_CONTENT_PLAN,CONTENT_TEMPLATES,SOCIAL_MEDIA_IDEAS,PARENT_PAIN_POINTS,INSTAGRAM_SETUP,METRICS_BASELINE,DATA_QUALITY_CHECKLIST,DATA_QUALITY_ROADMAP,ALGORITHM_DEEP_DIVE,CANONICAL_TAG_AUDIT,blog-platform-summary(.md/.pages),SEO_OPPORTUNITIES,SEO_WEEKLY_REPORT}.md`, `scripts/blog_research.py`.
- **Why**: The 12 clearly-dead persona artifacts (8 docs + 3 scripts + 1 report) #879 missed are now captured in plan `.turbo/plans/complete-openclaw-decommission-conservative.md` (status: ready) — run that via `/implement-plan` first. This remaining entry is the per-file judgment pass on the AMBIGUOUS docs: verified 2026-06-08 that NONE are consumed by live code/workflows, so each is a standalone-value keep/delete (and de-persona) decision, not a breakage risk.
- **Noted**: 2026-06-08 (clearly-dead set split out into a ready plan 2026-06-08)
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.
- **Trigger**: after the conservative-cleanup PR merges. Validate footprint against `origin/main` (a follow-up branch may predate the cleanup). See auto-memory `feedback_decommission_full_vocab_grep`.
- **Fix path** (per-file judgment, do NOT bulk-delete): DELETE the pure persona operational artifacts / stale reports — SEO_ACTION_PLAN, BLOG_CONTENT_PLAN, CONTENT_TEMPLATES, SEO_OPPORTUNITIES, SEO_WEEKLY_REPORT, blog-platform-summary(.md/.pages). KEEP + strip persona attribution from genuine standalone assets — PARENT_PAIN_POINTS, SOCIAL_MEDIA_IDEAS, ALGORITHM_DEEP_DIVE, METRICS_BASELINE, DATA_QUALITY_CHECKLIST, DATA_QUALITY_ROADMAP. BORDERLINE (decide) — INSTAGRAM_SETUP (likely obsolete, Instagram now via Postiz), CANONICAL_TAG_AUDIT (stale point-in-time), scripts/blog_research.py (working but orphaned). Exclude `memory/2026-02-15.md` and `frontend/supabase/migrations/*`.

### Extract shared PostgREST 1,000-row pagination helper

- **ID**: IMP-055
- **Status**: dropped
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/app/api/insights/[teamId]/route.ts` (fetchAllRows), `frontend/app/api/mission-control/model-snapshot/route.ts` (fetchAllProspectiveRows), `frontend/app/api/instagram-review/route.ts`
- **Why**: Three hand-rolled copies of the same .range() paging loop; lift the generic insights version into `frontend/lib` so bounds/termination logic can't drift between copies.
- **Noted**: 2026-06-11
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Test compute_rankings_with_ml cache-invalidation branch

- **ID**: IMP-056
- **Status**: dropped
- **Type**: plan
- **Category**: testing
- **Where**: `src/rankings/calculator.py` (~line 2113, games_used cache load)
- **Why**: Corrupt games_used parquet on a cache hit now raises to force a full rebuild (audit C15); behavior is unpinned — needs parquet cache fixtures + engine mocks.
- **Noted**: 2026-06-11
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Commit the Glicko backtest harness to the repo

- **ID**: IMP-058
- **Status**: dropped
- **Type**: plan
- **Category**: testing
- **Where**: `experiments/glicko_backtest/` (fetch_data.py, glicko_engine_exp.py, backtest.py, analyze_scf_split.py, guardrail_isolated.py, verify_port.py, test_fork_equivalence.py)
- **Why**: It validated the SCF/tier production change (164K-game holdout, 72/72 cells) but is untracked, and its docs live in gitignored `.turbo/glicko2-backtest-results.md` — future accuracy work or CI regression-gating can't reuse it. Plan: decide parquet-cache handling and whether the engine fork stays a fork or becomes a fixture.
- **Noted**: 2026-06-11
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Verify email recipients before sending (double-opt-in)

- **ID**: IMP-059
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/app/api/reports/team-card/route.ts`, `frontend/app/api/newsletter/route.ts`
- **Why**: Both public endpoints email attacker-supplied addresses unverified (audit S9) — sender-domain reputation risk. Needs a confirm-before-send step designed around the report-card lead funnel and Beehiiv flows; per-IP rate limits currently blunt volume.
- **Noted**: 2026-06-12
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Age-group rankings page — progressive loading (Option B) to cut mobile interaction jank (TBT)

- **ID**: IMP-062
- **Status**: dropped
- **Type**: plan
- **Category**: performance
- **Where**: `frontend/app/rankings/[region]/[ageGroup]/[gender]/page.tsx`, `frontend/components/RankingsTable.tsx`, `frontend/hooks/useRankings.ts`
- **Why**: Seeding the table from the RSC fetch (PR on branch `perf/mobile-rankings-homepage`) killed the duplicate client fetch (verified: 0 `/api/rankings` calls on load) but mobile TBT only went ~650ms→~576ms (noisy 177–576ms). Lighthouse shows ~1,180ms scriptEval; the biggest piece (~770ms) is hydrating the full seeded cohort + heavy page components. Fix: server-render only top ~50–100 teams, load the rest on scroll. **Design decision**: instant client-side search relies on the full cohort in memory — move search server-side OR lazy-load the full set on search focus. Consider deferring/code-splitting the SEO modules/filters too (page is heavy beyond the table). Needs a fresh plan; Option B is documented in `.turbo/plans/fix-mobile-perf-rankings-homepage.md`.
- **Noted**: 2026-06-15
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Dedupe ML∩cap overlap in diagnose_bubble_teams attribution math

- **ID**: IMP-063
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/diagnose_bubble_teams.py` `check_attribution()`
- **Why**: `n_base = n - n_ml - n_cap` and the `(n_ml + n_cap)` verdict threshold assume ML-lifted and cap-bound are disjoint, but a team can be both — double-counting the overlap understates the "base/SCF-driven" bucket and can overstate the attribution verdict. Pre-existing; currently inert (cap-bound = 0 on both the 2026-06-16 prod and SCF-off boards). Surfaced by Codex peer review during the SCF-off staging review. Fix: count `cap_bound` and `(ml_lifted AND NOT cap_bound)` separately.
- **Noted**: 2026-06-19
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Complete the prod→base rename in ranking_stability_check.py compare functions

- **ID**: IMP-065
- **Status**: dropped
- **Type**: direct
- **Category**: readability
- **Where**: `scripts/ranking_stability_check.py` (compare_movement / compare_top_movers / compare_stage_shift / compare_topn_composition)
- **Why**: The `--baseline-table` change rebranded print headers, help text, verdict strings, and the block comment to "baseline" but left the internal SQL CTE/aliases and locals as `prod` / `r_prod` / `prod_avg` / `prod_med`, so one line prints `baseline avg {prod_avg}`. Rename prod→base / r_prod→r_base / prod_avg→base_avg / prod_med→base_med across the four functions to remove the var/label mismatch. Rendered output is already correct; pre-existing naming, skipped for scope discipline during the `--baseline-table` change (surfaced by the consistency reviewer).
- **Noted**: 2026-06-22
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### De-dup the stuck-signup monitor so it doesn't rotate recovery tokens every run

- **ID**: IMP-067
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/check_stuck_signups.py` (`find_stuck_users` calls `generate_recovery_link` for every stuck user every 6h run)
- **Why**: Each scan mints a fresh recovery token, invalidating the prior digest's link, so forwarding a stale admin digest yields a dead link. Mitigated for now with a "use the latest alert" digest note (PR #928); the plan already deferred per-user alert de-dup as a V1 follow-up. Proper fix: track per-user "already alerted / link still fresh" state (or skip users whose `recovery_sent_at` is recent) so links aren't churned, and/or send the customer a stable link directly. Keep the admin-digest design (owner chose to keep it).
- **Noted**: 2026-06-30
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Align HomeStats fallback floors with getPublicStats to avoid outage-time cross-page mismatch

- **ID**: IMP-068
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `frontend/components/HomeStats.tsx` (`fallbackGames=16000`, `fallbackTeams=2800` defaults) vs `frontend/lib/stats.ts` (`FALLBACK_STATS` 59,000 / 1,100,000)
- **Why**: During a Supabase outage the homepage renders 2,800 teams / 16,000 games while /rankings, /report-card, and /upgrade render 59,000 / 1.1M via `getPublicStats` — a ~20x contradiction for the same site-wide numbers. Raise HomeStats' fallbacks to match `FALLBACK_STATS` (or feed HomeStats from the shared source). Flagged by consistency review during /finalize on the dynamic-count change, skipped as out-of-scope.
- **Noted**: 2026-07-10
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Reconcile remaining hardcoded site stats (blog MDX teams + games count) with the live-count approach

- **ID**: IMP-069
- **Status**: dropped
- **Type**: plan
- **Category**: docs
- **Where**: `frontend/content/blog/what-predicts-winning-beyond-goals.mdx` ("77,000+ teams" / "700,000+ games", 2 spots); games-count copy: `1.1M+` in report-card/upgrade tiles vs `700K+` in `app/rankings/[region]/page.tsx` national metadata + `RankingsPillar.tsx` prose
- **Why**: The dynamic-count change unified the "Teams Ranked" number but deliberately left (a) editorial blog prose still citing stale 77,000+/700,000+ figures, and (b) the games count, itself inconsistent across the site (1.1M+ tiles vs 700K+ rankings copy). Decide a canonical games number and wire tiles/copy to it the way teams was; reconcile or refresh the blog figures. Flagged as follow-ups during /finalize.
- **Noted**: 2026-07-10
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Add a deterministic sort tiebreak to getAllBlogPosts

- **ID**: IMP-071
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/lib/blog.tsx:54,62` (5 consumers incl. `app/blog/page.tsx:41`, `app/sitemap.ts:61`)
- **Why**: Sorts by date only, over an unsorted `fs.readdirSync`, so same-date markdown posts inherit filesystem order — alphabetical on Windows/NTFS, hash order on Ubuntu CI ext4. `public/llms.txt` is generated from that order and drift-checked in CI (`ci.yml:97-114`), so local and CI output can disagree and fail the build despite correct regeneration. Latent today: nine duplicate-date groups exist but none yet pairs two non-pillar markdown posts. Needs its own PR — two of the five consumers are user/crawler-facing, so adding a tiebreak reshuffles the live `/blog` order and `sitemap.xml` and is not an additive change.
- **Noted**: 2026-07-27
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Make U18-named queue entries matchable after the age rollover

- **ID**: IMP-073
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py` `extract_age_group` Priority 1/1b (U-age-token paths, ~592-605)
- **Why**: The U-age path deliberately preserves `u18` — an in-code comment explains Priority 1b must not route through `_canonicalize_age_token`, which remaps U18→U19 and would diverge from Priority 1. The rollover migration merges u17 and u18 into u19, leaving zero `u18` rows, so an entry named "Rush U18 Red" derives `u18`, `build_age_group_filter_clause` hard-filters on it, and it matches nothing on both the primary query and the cohort fallback. Fail-closed — lost matching, not wrong matching, so nothing is corrupted. Verified NOT introduced by the rollover PR: that path is unchanged there and the birth-year paths now correctly yield `u19`. Fix by folding 18→19 in the U-age path too, or widening the filter to `{u18, u19}` during the transition; either must land AFTER the migration, since u18 rows are the correct target until then. Surfaced by review-consistency during /polish-code on the age rollover.
- **Noted**: 2026-07-31
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Escape the bare % in find_queue_matches argparse help so --help stops crashing

- **ID**: IMP-074
- **Status**: dropped
- **Type**: direct
- **Category**: dx
- **Where**: `scripts/find_queue_matches.py:1425` (`--include-high` help string)
- **Why**: The help text reads `"Include 90%+ matches in auto-merge (not just 95%+)"`. argparse %-formats help strings when rendering, so `%+ m` parses as a format spec and `parser.parse_args()` raises `ValueError: unsupported format character 'm' (0x6d) at index 13` out of `_expand_help` — `python scripts/find_queue_matches.py --help` exits 1 with a traceback instead of printing usage. Normal execution is unaffected; only help rendering breaks, after the module and parser build fine. The script is driven by `data-hygiene-weekly.yml` Step 4 and `auto-merge-queue.yml`, so anyone debugging those cannot read its own usage. Fix is `90%%+` / `95%%+`; grep the other `scripts/` argparse help strings for bare `%` at the same time. Pre-existing since `52bded4f6` (2026-02-03), verified absent from the age-rollover diff. Found by smoke test during /polish-code on the age rollover.
- **Noted**: 2026-07-31
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Drive age-group matching and ingestion from explicit U labels, not birth-year inference

- **ID**: IMP-075
- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py` (`extract_age_group`), `scripts/fix_team_age_groups.py`, `src/etl/enhanced_pipeline.py:467-473`, `src/utils/team_utils.py:calculate_age_group_from_birth_year`, plus the five provider matchers that auto-create teams from the derived value
- **Why**: Cohorts are derived by parsing a birth year out of a team name (`2016`, `B2016`, `14B`) and applying `season_year - birth_year + 1`. That derivation moves on a wall clock every Aug 1 while stored labels move only when someone hand-applies a migration, and the gap between them is exactly what the 2026-27 rollover freeze exists to hold. It recurs every season. Trusting explicit provider/division U labels (`U11`, `11U`), with a U token in the name as fallback and no hard candidate filter when neither exists, removes the drift and a whole class of failure where a graduation or event year is mistaken for a birth year. Product-direction change, not a bug fix: it reverses what CLAUDE.md's Domain Knowledge section teaches (`14B` = 2014 = U12), so that section changes with it. Overlaps rollover-plan deferred items 3, 5, 6 and 9 — do as one pass. Explicitly NOT introducing a separate U18 board; PitchRank's U19 deliberately spans U18 and U19, and the rollover map `u17->u19` + `u18->u19` is correct. From peer review of PR #942.
- **Noted**: 2026-08-01
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Rotate and untrack the live Supabase service-role key committed to the public repo

- **ID**: IMP-076
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `.env.local` (tracked since `904e8a809`, 2026-03-25), `.gitignore`
- **Why**: `.env.local` is tracked in git and is not gitignored, on a **public** repo. It holds `SUPABASE_SERVICE_ROLE_KEY` (a 219-char JWT) and a credentialed `DATABASE_URL`. Hash comparison against the working local key confirms the committed value is the **current live key**, not a rotated one. A service-role key bypasses RLS entirely: full read/write on every table. Order matters — rotate in the Supabase dashboard first (the key is already public and may be harvested), then update Vercel + GitHub Actions secrets + local `.env.local`, then `git rm --cached .env.local` and add to `.gitignore`. History purge via `git filter-repo` is optional; assume the key is compromised regardless, so rotation is the actual remedy. Rotate the `DATABASE_URL` password too.
- **Noted**: 2026-08-11
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Correct the drain-rate figure in four enqueue script docstrings

- **ID**: IMP-077
- **Status**: dropped
- **Type**: direct
- **Category**: docs
- **Where**: `scripts/enqueue_active_teams.py:10`, `enqueue_discovery_teams.py:8`, `enqueue_safety_net.py:8-9`, `enqueue_yesterday_games.py:7`
- **Why**: All four state "process_missing_games (every 15min, 200/run) drains", but `.github/workflows/process-missing-games.yml:42` runs `--limit 40`. Real throughput is ~3,840 teams/day, not 19,200 — a 5x overstatement. The figure is load-bearing for capacity reasoning: it is why the queue backs up and why the manual "Help Clear Queue" action exists at all. Either correct the docstrings to 40/run or raise the workflow limit, but stop them disagreeing.
- **Noted**: 2026-08-11
- **Refs**: Aged out of the live backlog on 2026-09-08 — noted more than 21 days earlier and cleared in a date-based purge, not judged on merit. Re-open by ID if still wanted.

### Use composeTeamDisplay for the report-card selector's team label

- **ID**: IMP-081
- **Status**: dropped
- **Type**: plan
- **Category**: readability
- **Where**: `frontend/components/ScopedTeamSelector.tsx:207-211,222-224`, `frontend/app/api/teams/search/route.ts`
- **Why**: It renders `team.team_name` raw where every other search surface renders `composeTeamDisplay(team)`, so one team reads "Dynamos SC U10" in global search and "Dynamos SC - Dynamos SC 2017 SC" in the report-card flow — the unabbreviated duplicated-club name that composeTeamDisplay exists to clean up. Blocked on a prerequisite: `ScopedTeam` carries no `league`, `distinction`, or `has_modular11_alias`, so the search route must select those columns first. Caveat: do **not** give this component `composeTeamMeta` — it is gated on age + gender + state being chosen before it searches, so that subtitle would print identical values on every row.
- **Noted**: 2026-08-18
- **Refs**: Premise inverted by PR #1043, which retired `composeTeamDisplay` from GlobalSearch/TeamSelector/UnknownOpponentLink in favour of `teamDisplayName` (`frontend/lib/utils.ts:218-222`). That returns the raw `team_name` for a normal team — exactly what `ScopedTeamSelector.tsx:207` already renders — so the cited discrepancy no longer reproduces and applying this would cause divergence, not convergence. The live remnant is tracked as IMP-123. Verified 2026-09-08.

### Middleware drops rotated Supabase session cookies on early redirects

- **ID**: IMP-087
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `frontend/middleware.ts` (the `NextResponse.redirect` returns after `getUser()`)
- **Why**: `setAll` writes refreshed tokens onto the local `response`, but each early redirect builds a new response carrying none of them, so a rotation in flight is lost and the browser keeps an already-consumed refresh token. Supabase documents this exact pattern as a cause of users being randomly signed out. Fix is `redirectResponse.cookies.setAll(response.cookies.getAll())` before each return.
- **Noted**: 2026-08-18
- **Refs**: PR #1100 (merged 2026-09-07) — `frontend/middleware.ts:55-62` `redirectWithSession` copies rotated cookies onto every post-refresh redirect, used at :110,115,132,138,145,153. Guarded going forward by the `no-restricted-syntax` eslint rule documented in `frontend/CLAUDE.md:294-308`. Verified 2026-09-08.

### normalize_gender turns an unknown gender into "Male"

- **ID**: IMP-092
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/extract_and_import_tgs_teams.py:226` (empty input) and `:234` (else fallback)
- **Why**: An unparseable gender becomes a confidently wrong one instead of a rejection, so the team is created as Male at confidence 1.0 with `review_status: approved` and no queue entry for anyone to catch it. Reachable from any division label without a B/G prefix — `U11 Girls`, `U10 GIRLS 7v7`. The TGS scraper now resolves gender from the provider's `divisionGender` field so it no longer feeds this path, but the default is still live for every other caller. Prefer returning None and queueing for review over guessing. Related to the shared `normalize_gender_label()` helper proposed above.
- **Noted**: 2026-08-19
- **Refs**: `5b4a24a23` — `normalize_gender` returns `None` and the caller at `scripts/extract_and_import_tgs_teams.py:354-360` skips team creation entirely rather than defaulting to Male. Verified 2026-09-08. Residual, not part of this entry: skipped rows are dropped rather than queued for review.

### Decide whether data/master belongs in git

- **ID**: IMP-095
- **Status**: done
- **Type**: plan
- **Category**: dx
- **Where**: `data/master/` (11 CSVs, 345 MB), `scripts/weekly/update.py:255`
- **Why**: After PR #1005 untracked venv, node_modules, and the generated data trees, this is by far the largest tracked tree left. It was kept because it holds source CSVs rather than generated output, but its only reference in the repo is a path named in one script's help text. Either confirm it is a real input and document how a fresh clone obtains it, or untrack it.
- **Noted**: 2026-08-22
- **Refs**: PR #1008 (`82b1b9c25`, merged 2026-08-23) untracked `data/master/`; `.gitignore:7` is now `data/*`. `git ls-files -- data/master` returns nothing. Verified 2026-09-08.

### Retire the "never git stash" rule once PR #1005 merges

- **ID**: IMP-096
- **Status**: done
- **Type**: direct
- **Category**: dx
- **Where**: `.claude/rules/git-workflow.md`
- **Why**: The rule exists because `git stash pop` failed on `.pyc` binary conflicts, which cost implementation work outright. That was caused by 9,381 tracked bytecode files, which PR #1005 untracks. Once it merges and a stash round-trips cleanly, the prohibition is a workflow amputation with no remaining cause. Confirm in practice before deleting.
- **Noted**: 2026-08-22
- **Refs**: PR #1006 (`64f3ca575`) rewrote `.claude/rules/git-workflow.md`; the prohibition is gone and only the `--index` caveat remains. Prerequisite PR #1005 merged 2026-08-22. Verified 2026-09-08.

### Fix the .pre-commit-config.yaml install instruction, or route ruff through lint-staged

- **ID**: IMP-099
- **Status**: done
- **Type**: direct
- **Category**: dx
- **Where**: `.pre-commit-config.yaml:3`, `frontend/package.json` (lint-staged), `CLAUDE.md:594`
- **Why**: The header says `pip install pre-commit && pre-commit install`, which refuses while husky owns `core.hooksPath`, so the Python pre-commit hook has never run on any clone. Either add a `*.py` lint-staged entry that runs `python -m ruff check --fix` (same scope) or rewrite the header to say CI and `.claude/hooks/ruff-fix.sh` are the ruff gates. CLAUDE.md:594 also still says pre-commit "may silently revert edits".
- **Noted**: 2026-08-23
- **Refs**: `.pre-commit-config.yaml:1-3` now states that CI is the ruff gate and that the file documents intended scope only; the uninstallable `pre-commit install` instruction is gone. Closed via the doc-rewrite option rather than lint-staged. Verified 2026-09-08.

### Pick one owner for the age-groups reference (CLAUDE.md vs pitchrank-domain skill)

- **ID**: IMP-112
- **Status**: done
- **Type**: plan
- **Category**: docs
- **Where**: `CLAUDE.md` "Age Groups (2026-27 Season)" vs `.claude/skills/pitchrank-domain/SKILL.md:16-53`
- **Why**: Near-verbatim twins (same table, naming rule, U18-merge paragraph, counts) that drift independently — the season-trap note landed only in the skill copy. One owner (or generation from one source) keeps a future rollover edit from leaving them disagreeing.
- **Noted**: 2026-08-24
- **Refs**: `.claude/skills/pitchrank-domain/SKILL.md` now names CLAUDE.md as canonical, says not to re-add a copy, and keeps only the season-arithmetic trap. Single ownership established. Verified 2026-09-08.

### The tier provenance string is built in SQL as well as Python, and nothing pins the two together

- **ID**: IMP-156
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/assign_team_states.py` `state_source_for`; `supabase/migrations/20260829200000_add_team_state_review_actions.sql:56`
- **Why**: Python now derives `TIER_A_SOURCE` from `state_source_for("A")`, so its writer and the anchor reader can no longer drift. But `approve_team_state` builds the same format independently in SQL as `'tier_' || lower(v_row.tier)`, and a dashboard approval of a Tier A queue row is what mints many of the anchors `build_anchor_index` reads. If the SQL half drifts, `--audit-contradictions` finds no anchors and reports "0 contradict a confirmed club-mate" — a clean zero that reads as "nothing to fix" rather than as a broken audit. No Python change reaches it and no test covers it. Live scale 2026-09-01: 5,921 teams carry `state_source='tier_a'`, 1,467 `tier_b`, 15 `tier_r9`. `tests/unit/test_team_state_provenance_migration.py` exists and is the right home for a pinning assertion, but does not currently assert this format. Kept out of the contradiction-audit PR because that PR touches no migrations.
- **Noted**: 2026-09-01
- **Refs**: PR #1102 (`250a70e7`, 2026-09-07) — `tests/unit/test_team_state_provenance_migration.py:605-620` pins the SQL literal `'tier_' || lower(v_row.tier)` against `state_source_for("E")`. Verified 2026-09-08.

### Non-US clubs carry a US state and bounce between two states every sweep

- **ID**: IMP-163
- **Status**: dropped
- **Type**: plan
- **Category**: feature
- **Where**: `teams.state_code` for touring clubs; `scripts/assign_team_states.py` Tier B; the state boards
- **Why**: Hyde United FC, AFC Sudbury, AFC Greenwich Borough, Macclesfield FC, Red Lions UK, 7 Elite Academy (GB), Paris FC and Valencia CF are UK/European clubs that entered US tournaments; their teams hold US states from whichever event stamped them and Tier B now proposes UT→MI and MI→UT for Hyde United, WA↔KS for AFC Sudbury, MI↔CA for AFC Greenwich in the same run. 17 more live teams carry codes that are not a state or province at all (`RJ`, `SP`, `NW`, `13`, `EC`, `SJ`…) because their home region was imported verbatim. None of these belongs on a state board. Wants a decision — NULL with a country marker, or a `non_us` flag the boards exclude — before the sweep keeps writing US states onto them.
- **Noted**: 2026-09-02
- **Refs**: Out of scope per the 2026-09-03 decision that non-US clubs get no calls, code or backlog attention. Verified 2026-09-08 to describe only foreign touring clubs' own rows (Hyde United, AFC Sudbury), with no spillover onto US clubs' Tier B counts — they key on distinct `club_name` values.

### The association map cannot read a Canadian province, so Tier A is mute for every Canadian club

- **ID**: IMP-164
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `src/utils/team_association_map.py` `to_state_code`; `scripts/assign_team_states.py` Tier A
- **Why**: GotSport reports a Canadian team's association as its province — 83 of 2,545 probes on 2026-09-02 came back `ON` (65), `QC` (11), `AB` (5), `NB`, `BC` — and the map fails closed on all of them, so the paid answer is discarded and Tier B decides the team from its club instead. Today that agreed for the Ontario and Alberta clubs, and was wrong for AS Gatineau, which the provider placed in Québec and the club count sent to Ontario. The map already knows `CND` as Canada-national; adding the ten provinces lets the record answer directly. Check the policy wording first: a *stored* province is never corrected, but filling a blank or correcting a US state to a province is exactly what these clubs need.
- **Noted**: 2026-09-02
- **Refs**: Same 2026-09-03 non-US decision. Verified 2026-09-08: `CANADIAN_PROVINCES` (`src/utils/team_association_map.py:63`) is documentation-only — its own comment says nothing consults it — and `to_state_code` returns `None` for every province. Real and unfixed, but describes no US-team damage.

### A state approved through the review queue is not protected by the provenance gate

- **ID**: IMP-165
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `supabase/migrations` (`approve_team_state`); `scripts/assign_team_states.py` `outranked` / `vouched_for`
- **Why**: `approve_team_state` stamps an approval as `tier_<x>` (action `'approve'`; 98 rows as of 2026-09-02), so the gate cannot tell a hand-approved Tier C fill from an automatic one and an operator-run sweep's Tier B correction overwrites it unreported. The scheduled job (`--no-tier-a --fills-only`) cannot trigger it. Fix: a migration so approvals stamp an operator-distinguishable provenance the gate reads from the one column, with the ledger repair note; the skill's Step 5 already says the gate does not protect approved values. Raised by the correctness reviewer on the state-audit branch.
- **Noted**: 2026-09-02
- **Refs**: PR #1102 (`250a70e7`, 2026-09-07) — `fetch_approved_states` (`scripts/assign_team_states.py:392-421`) reads the `team_state_audit` ledger directly and `decide()` (:1186-1188) grants operator authority to those pairs; `test_no_tier_overturns_a_state_a_person_approved` reproduces the 98-approved/64-overwritable figures. Verified 2026-09-08.

### Weekly digest emails a live recovery token to a shared admin mailbox

- **ID**: IMP-091
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/check_stuck_signups.py` `generate_recovery_link` (~line 156)
- **Why**: The job mints an unsolicited, live 24h recovery token for every paying-but-never-signed-in customer and mails it to `pitchrankio@gmail.com` for an admin to forward. That token grants a full session on the customer's paid account, so anyone with access to that mailbox, the forwarded copy, or Resend's delivery history can take the account over. `reset_password_for_email(email)` sends the same token to the account owner instead, leaving the digest to carry only the list of who is stuck.
- **Noted**: 2026-08-18
- **Refs**: Branch `lock-down-scrape-requests-writes`. `generate_recovery_link`, the `LINK_FAILED` sentinel and the digest's Recovery column are gone; `find_stuck_users` no longer calls `auth.admin.generate_link` at all, pinned by `test_no_recovery_token_is_minted_for_a_stuck_user`. No replacement email is sent — the digest points at an absolute `/forgot-password` URL instead, because the customer already holds a set-password link from checkout. The same change stopped the run log printing customer email addresses: this repo is public and Actions logs on a public repo are readable unauthenticated, and a list of people awaiting a set-password email is a pre-qualified phishing target. Counts by status are logged instead; the digest keeps the names. `main()` is now covered by three tests, each verified against the mutation it exists to catch.
- **Update (2026-09-08)**: Premise re-verified and accurate as written — this is a token-custody problem, and `scripts/check_stuck_signups.py` still mints a live 24h recovery token per stuck customer and mails it to `ALERT_EMAIL` (`send_alert_email`, the only sender in the file, `to: [ALERT_EMAIL]`). **The remedy has changed from what this entry proposes.** The digest will drop the link and **no** replacement email will be sent; the `reset_password_for_email(email)` call this entry suggests is deliberately not being added. The customer already receives a working set-password link at checkout from `sendPasswordSetupEmail` (`frontend/app/api/stripe/webhook/route.ts:416`), and anyone still locked out can self-serve through `/forgot-password`, so mailing an unrequested reset every six hours would be a second unsolicited credential rather than a fix. Decided with the operator 2026-09-08. Planned in `.turbo/plans/batch-1-outsider-reachable-security.md`.

### scrape_requests accepts unauthenticated inserts

- **ID**: IMP-168
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `supabase/migrations` (`public.scrape_requests` policies and ACL)
- **Why**: Live policies are `Enable insert for all users` (`FOR INSERT TO public WITH CHECK (true)`) and `Enable read for authenticated users` (`FOR SELECT TO public USING (true)`), with `relacl` granting `anon=arwdDxtm`. `game_date` and `priority` are the only NOT NULL columns and `priority` defaults to 5, so the insert is trivial: anyone holding the public anon key can queue priority-1 paid scrapes. `enqueue_scrape_request` is correctly locked to `postgres`/`service_role`; the table underneath it is not. Fix shape is the one `20260903120000_add_team_page_views.sql` uses — deny-all for anon/authenticated, a service_role policy, `REVOKE ALL` — but needs care so the frontend routes and Python jobs keep writing. Found by the security reviewer tracing the viewed-teams change, 2026-09-03.
- **Noted**: 2026-09-03
- **Refs**: `20260908120000_lock_down_scrape_requests_writes.sql` on branch `lock-down-scrape-requests-writes`. Closed reads as well as writes: `error_message` is written from raw exception text and the ZenRows key travels in a query string, so the column can absorb a live credential — 0 of 220,498 rows hold one today, so nothing needed rotating. The deny-all policy is `AS RESTRICTIVE`, since permissive policies OR together and a `USING (false)` among them would deny nothing. Also added the `priority BETWEEN 1 AND 5` CHECK the column only ever had in a COMMENT, and revoked EXECUTE on `claim_queue_items` from PUBLIC, anon and authenticated — it is SECURITY INVOKER, updates this table, and its default ACL left EXECUTE with PUBLIC, which a grant-line reading misses. Guarded by `tests/unit/test_scrape_requests_rls_migration.py`, which resolves effective final state rather than the statements this migration wrote; views, SECURITY DEFINER functions and role membership are deliberately out of its scope and covered by catalog queries in the migration header instead.

### `_GENDER_WORD` contains literal backspace bytes where a word-boundary escape was intended, so the branch is dead

- **ID**: IMP-136
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `src/utils/team_name_utils.py` (`_GENDER_WORD`, consumed by `birth_years`)
- **Why**: The compiled pattern holds raw 0x08 bytes in place of word-boundary escapes, so it can never match real input. Verified: `birth_years('Club 12 Boys')` and `birth_years('Club Boys 12')` both return the empty set, while `birth_years('Club 2012 Boys')` returns {2012} via a different branch. 2,953 live rows use the two-digit-plus-gender-word form and so state no birth year at all, which silently disarms `birth_years_conflict` on them — the one guard that stops a 2008 team absorbing a 2009 team. Fix the escapes and add a regression test; `scripts/check_merge_skill_assumptions.py` asserts the current broken behaviour, so that assertion must be inverted in the same commit.
- **Noted**: 2026-08-27
- **Refs**: `imp-136-gender-word-boundaries`
- **Update (2026-09-08)**: The byte-level claim holds, and understates the spread — six raw 0x08 bytes across three files: three in `team_name_utils.py` (two of them the escapes in `_GENDER_WORD`, one in a comment), one in the copy of that same comment in `scripts/_team_distinction.py`, and two in a comment in `frontend/lib/matchPredictor.ts`. All six are repaired here; only the `_GENDER_WORD` pair affected behaviour. The 2,953 figure does not: it came from a stand-in regex in `check_merge_skill_assumptions.py` that counts any `NN Boys/Girls` shape including the U-age forms the extractor strips before reading. That count now reads 4,531; the population the branch actually decides is **427** live rows. Fixing the escapes alone was not safe: it revived the branch onto U-age labels and derived a wrong year for 106 rows (`'U13/14 Girls'` → 2014, `'Under 10 Boys'` → 2010, `'U 17 Girls'` → 2017), which feeds `birth_years_conflict` in `game_matcher`, `modular11_matcher` and `decide_team_merges`, and `is_aged_out` in `retire_aged_out_teams.py`. So `_UAGE_TOKEN` now consumes a whole band label instead of its first half — which also removes 156 rows' pre-existing wrong years, where `_AFFIX_2` was reading the `/14B` remnant of `'GSA U13/14B Grey'` as 2014 (132 of the 156 disagreed with the row's own cohort by two bands or more). Measured over all 207,991 live names. `tests/unit/test_birth_years_guard.py` pins both halves and scans the source text of every `.py` file under `src/`, `scripts/` and `config/` for a control character — reflection over compiled patterns was tried first and rejected, because it cannot see a pattern held as a string, an inline literal in a function body, or a comment, and one of the six bytes was in a comment. `frontend/lib/` is outside the guard's reach. Eighteen mutations of the fix all redden it. Review also added `_FORMAT_TOKEN`, so a game format (`11v11`) is no longer read as a birth year, and it is stripped before the U-age pass rather than after.

### Decide whether a group page's header can supply a missing gender

- **ID**: IMP-176
- **Status**: done
- **Type**: plan
- **Category**: data-quality
- **Where**: `src/tournaments/gotsport_event_roster.py` `parse_header_gender` / `names_no_gender` / `_read_divisions`
- **Why**: Measured over the captured corpus 2026-09-05: of 39 group pages with a readable division label, the page header names a gender on 5 where the fixture-table label does not. Those 5 teams currently land with a blank gender, and a blank gender is not inert downstream — `seeding_optimizer.normalize_gender_label("")` answers `"Male"`. The header is not a free win, though: it leads with a U-age stamped in the season the event ran, which `parse_division_label`'s own docstring records as disagreeing with the durable birth year on 3 other captured divisions. So the question is whether the header can be read for gender alone while its age is still ignored, which needs its own look at the corpus rather than a one-line change.
- **Noted**: 2026-09-05
- **Refs**: `fix/seeding-scrape-gender-and-lost-roster`
- **Update (2026-09-09)**: Yes, for the gender alone. Re-measured over the same corpus: the two sources never disagree about gender, while they disagree about age on 3 pages — so the season-stamped U-age is an argument against reading the header for the age and not against reading it at all. `_read_divisions` now takes the gender from the header when the label named none, and still takes the age from the label. The case this entry did not raise turned out to matter more: `resolve_cohort` answers `""` both for a label that named no gender and for one that named *both*, so `names_no_gender` separates them and a `Boys/Girls U10` division is left blank rather than filed as Male.

### Two Backtest tabs on one event can lose each other's team links

- **ID**: IMP-209
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `_sync_links` in `src/tournaments/backtest_event_intake.py`; `plan_sync` and `save_links` in `src/tournaments/backtest_link_store.py`
- **Why**: The sync is a load-merge-save with nothing serializing it — verified 2026-09-11, neither module mentions a lock. Two sessions rendering different partial walks of the same event both read the same snapshot, merge only their own links, and the later save drops the first session's manual fixes. Atomic replacement via `_io.write_json` protects the file's integrity, not against a lost update, and the scrape lock is released long before these renders. The links are an operator's hand lookups, which is the work the store exists to keep. Deferred from PR #1130 (found by Codex) because the fix is a per-event lock and adding machinery at the end of a review loop is how the preceding four rounds happened; `_acquire_scrape_lock` in `tournament_intake.py` and `acquire_scenario_lock` in `src/tournaments/storage/scenario.py` are both available to model it on.
- **Noted**: 2026-09-11
- **Refs**: `codex/matchbalance-intake-infrastructure` (2026-09-11); locked per-event merge updates and editable all-team Backtest review, with concurrent-save and Streamlit regression tests.

### Saved backtest links are auto-applied as overrides, which they do not fit

- **ID**: IMP-210
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `_sync_links` in `src/tournaments/backtest_event_intake.py`; `plan_sync`, `restore_overrides` and `merge_links` in `src/tournaments/backtest_link_store.py`
- **Why**: Restoring a saved link writes it into `st.session_state[keys.overrides]`, and an override is a mechanism built for a decision the operator just made: it beats the resolver, and `_render_seeding_progress_metrics` drops overridden rows from `outstanding`, which is what renders the "Use this team" control. A revived link is therefore uneditable — verified 2026-09-11 by reading both functions — and re-walking restores it again, so a wrong saved link cannot be corrected through the UI at all. Two further edges come from the same mismatch: with the merge map down, `restore=False` lets an automatic match replace a saved manual link through `merge_links`, and a restored id can be stale where an override can never be re-resolved. Both raised by Codex on PR #1130 and deferred there. The fix that closes all of them is to stop auto-applying: surface a saved link as information beside the row with a one-click re-apply, so nothing revived is silently authoritative. Saving is unaffected and is well covered; this entry is about the restoring half only.
- **Noted**: 2026-09-11
- **Refs**: `codex/matchbalance-intake-infrastructure` (2026-09-11); locked per-event merge updates and editable all-team Backtest review, with concurrent-save and Streamlit regression tests.

### find_discovery_teams recomputes what teams.last_fixture_at now stores

- **ID**: IMP-131
- **Status**: done
- **Type**: direct
- **Category**: performance
- **Where**: `supabase/migrations/20260827100300_scrape_eligibility_skips_inactive_teams.sql` (the `team_flags` CTE)
- **Why**: `has_future` is 1 exactly when `MAX(game_date) > CURRENT_DATE` and `has_recent` exactly when `MAX(game_date) >= CURRENT_DATE - 90`; both are `t.last_fixture_at` comparisons, which the same migration set materialises and refreshes. The column is also more correct, since it resolves `team_merge_map` while the CTE joins raw master ids. The CTE scans ~3M game rows every Sunday to recompute two booleans. Trade-off to accept explicitly: `last_fixture_at` is up to a refresh interval stale, so a fixture imported mid-week would not suppress that team's discovery enqueue until the next refresh — a wasted scrape, not a wrong result.
- **Noted**: 2026-08-27
- **Refs**: `fix/discovery-query-statement-timeout` (2026-09-15); migration `20260915130000_find_discovery_teams_reads_fixture_dates.sql` reads `last_fixture_at` as proposed and filters a sorted subquery with the predicate, so the probe stops once the LIMIT is filled (0.5s under EXPLAIN ANALYZE). This accepts the staleness trade-off in Why; each such team also takes a row-limit slot another team would have had.
- **Update (2026-09-15)**: Now failing, not just slow. `enqueue-discovery.yml` died on 2026-09-13 with a 57014 statement timeout on the `find_discovery_teams` RPC, 8.7s after the script started; the two prior runs got their RPC response 4s (09-06) and 7s (08-30) after start, against PostgREST's 8s budget, so the next Sunday run is likely to fail too. A 2026-09-15 EXPLAIN shows the plan led by two parallel seq scans of `games` feeding `team_flags`. EXPLAIN ANALYZE later that day overturned that reading: the `games` aggregate was about 2s of 15s, and the rest was the eligibility predicate's `ranking_history` probe, run once per candidate team before the sort.

### Game imports lose write access after 1,000 games

- **ID**: IMP-215
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `EnhancedETLPipeline` periodic client refresh (the `connection_refresh_interval` block) in `src/etl/enhanced_pipeline.py`; `SUPABASE_KEY` in `config/settings.py`
- **Why**: Read 2026-09-14: the refresh rebuilds the client with `create_client(SUPABASE_URL, SUPABASE_KEY)`, and `SUPABASE_KEY` is the anon key, while `scripts/import_games_enhanced.py` built the original client from `SUPABASE_SERVICE_ROLE_KEY`. A SincSports import on 2026-09-13 then failed every later insert with RLS `42501` on `games` and still exited 0; the workaround was `SUPABASE_KEY=<service role key>` in the process env. Rebuild the client with the key the original client used. Needed before any scheduled import that can exceed 1,000 games.
- **Noted**: 2026-09-14
- **Refs**: branch `fix/importer-refresh-key`

### Fox Soccer Academy 2010 B Black was created as a U16 duplicate of its U17 team

- **ID**: IMP-218
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `teams` / `team_alias_map` rows for SincSports team `NCM1100C1E`; duplicate-merge process (`merging-duplicate-teams` skill)
- **Why**: The 2026-09-14 Carolina Champions League team import created `NCM1100C1E` as a new u16 team (SincSports' ID and page say U16) after the matcher held a 1.0-score match for review. The same squad already exists as u17 from GotSport (`506677`) and TGS (`102205`), its name says 2010, and it plays in the league's Under 17 division, so u17 is right. Its 2 played fall league games were held out of that import; merge the u16 row into the u17 team, then import them.
- **Noted**: 2026-09-14
- **Refs**: data fix 2026-09-14, closed on branch `fix/importer-refresh-key`: SincSports `NCM1100C1E` and TGS `102205` rows merged into GotSport `506677`'s team, and the 2 held league games imported

### Two SincSports team rows hold two squads each, and league games now land on them

- **ID**: IMP-219
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: team rows "Barça Academy U11 Blau" (SincSports `NCM15006B1` + `NCM15006B2`) and "U13 Boys- Carolina Eclipse Premier 2" (`SCM140018D` + `SCM140018E`); their `fuzzy_auto` aliases in `team_alias_map`
- **Why**: Both second ids were fuzzy-linked on 2026-09-13 and are not among the five fused rows that day's run record lists. After the 2026-09-14 Carolina Champions League Fall import, verified by query: `NCM15006B1` and `NCM15006B2` played each other on 2026-08-23 (5-1), which is stored as a game against itself, and both rows carry games from two squads on the same days (5 team-days and 2 team-days). Repoint each second alias to its own team and re-attribute that id's games; games are immutable, so the re-attribution needs a decision.
- **Noted**: 2026-09-14
- **Refs**: data fix 2026-09-15, closed on branch `fix/importer-refresh-key`: `NCM15006B2` (Barça Academy A U12 Blau) and `SCM140018D` (Carolina Eclipse Premier 1) each moved to their own team, their league games relinked through `unlink_game_team`/`link_game_team`. The Eclipse stray was `SCM140018D`, not the `SCM140018E` named above: `SCM140018E`, `SCM14001BE` and `SCM14001D8` are all Premier 2 and stay together. The May tournament id `NCM150DE` ("Barça Academy 2015 Blau") names neither squad A nor B, so it stays on the `NCM15006B1` row.

### Treat a `cancel_at`-only cancellation as canceling wherever the profile flag is written

- **ID**: IMP-244
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `frontend/app/api/stripe/webhook/route.ts` (`handleSubscriptionUpdated`, `handleInvoicePaid`), `frontend/app/api/stripe/sync/route.ts` (`POST`), `scripts/reconcile_stripe_subscriptions.py` (`check_stripe_subscription`); the same single-field read in `frontend/lib/admin/subscription-metrics.ts` (`buildTrialPipeline`) and `frontend/lib/admin/month-projection.ts` (`computeTrialProjection`) miscounts a trial canceled through `cancel_at` as still actionable
- **Why**: All four read `cancel_at_period_end` alone when writing `user_profiles.cancel_at_period_end`, and the webhook docstring assumes the Customer Portal sets that flag. On 2026-09-16, 10 of the 14 active subscriptions with a scheduled cancellation had `cancel_at` set and `cancel_at_period_end` false, so those customers never get the flag stored or the Beehiiv `canceling` lifecycle sync. Fixing one writer is not enough: the 6-hourly reconcile or the next `invoice.paid` resets the stored flag, and the webhook re-fires `canceling` on the following update. `getSubscriptionMetrics` already treats either field as a scheduled cancellation.
- **Noted**: 2026-09-16
- **Refs**: branch `fix/self-serve-cancel-canceling`. Shipped differently from the entry: the fix is the opposite of "every writer reads both fields". The webhook sends the canceling and reactivation emails only when it sees the stored flag change, so any writer that does not also route the Beehiiv lifecycle swallows that email (PR review found it twice). Only subscription.updated, subscription.deleted and checkout fulfillment write the flag now, through `isCancellationScheduled`, and checkout routes `canceling` itself when a late event finds the cancellation already scheduled. `invoice.paid`, the sync route and the reconcile job no longer write it. The Beehiiv `canceling` lifecycle is sent only for `active` subscriptions (trials and past_due get the stored flag but not the sequence), and `computeTrialProjection` also excludes canceled trials. Cancellations already scheduled through `cancel_at` before deploy get the stored flag from a one-off records-only write with no Beehiiv sync, so they do not receive the Cancellation Save sequence late, as the owner chose.

### The canonical club map merges distinct clubs, and `are_same_club` never looks past it

- **ID**: IMP-211
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `are_same_club` and `similarity_score` in `src/utils/club_normalizer.py`; the canonical map they read via `normalize_to_club`
- **Why**: `are_same_club` returns on canonical id alone when both names resolve, so raw similarity is never consulted — and the map over-collapses. Measured 2026-09-11 over the 106 distinct `state_code = 'OR'` club names: `portland_timbers` swallows eight separate clubs (Portland Timbers, Eastside Timbers, Eugene Timbers FC, Rogue Valley Timbers, FC Portland Academy, ADF Portland and two more), `surf` merges Cascade Surf with Oregon Surf, and `vancouver_whitecaps` merges Vancouver West SC with Vancouver Lightning. `are_same_club('FC Portland', 'Rogue Valley Timbers')` is therefore `True` at threshold 0.9 while the two names score 0.21. The fallback is no safer: `similarity_score` is `token_set_ratio`, which scores containment, so `('FC Portland', 'Portland City United SC')` is a perfect 1.0. Both defects were caught matching distinct Oregon squads at confidence 1.0 in an `affinity_or` dry run. `affinity_or` works around them locally in `_is_same_club`; `affinity_wa` and every other caller still take the shared path, and WA has been importing against it on a weekly cron.
- **Noted**: 2026-09-11
- **Refs**: fix/club-name-normalizer (2026-09-18). A name resolves to a registered club only when its light form, club suffix kept, is a registered variation: no fuzzy match against the registry, names in `SHARED_CLUB_NAMES` are never keys, and a branch ("Albion SC San Diego") is its own club. `are_same_club` still decides on canonical id when both names resolve; `similarity_score` compares the names' cores instead of scoring containment. The importer no longer replaces provider club names with the canonical one.

### Bring the age-group correction tools into the repo, with tests

- **ID**: IMP-242
- **Status**: done
- **Type**: plan
- **Category**: testing
- **Where**: `scripts/fix_band_cohorts.py` (`apply_plan`, `name_contradiction`, `attach_fixture_evidence`) and `scripts/weekly_age_recheck.py` (`pending_population`); both were gitignored, plus the Windows task "PitchRank Weekly Age-Group Recheck" that runs the second every Tuesday
- **Why**: These two wrote `teams.age_group` for 12,083 teams on 2026-09-15/16 and carry the plan/apply/revert path any later batch will reuse, but they sit under `data/` so no CI job has ever imported them. Their correctness rests on parsing rules that fail silently when wrong — IMP-240 is exactly that shape, and it reached a live write. A scheduled task now depends on one of them, so a break is invisible until a week of reports goes missing. Moving them to `scripts/` with unit tests over the decision helpers (band forms, contradiction detection, verdict thresholds) puts them behind the same gate as everything else they write to.
- **Noted**: 2026-09-16
- **Refs**: branch `feat/team-cleanup-pipeline-foundation`. Both scripts are tracked under `scripts/` and import as package modules, so the lint and test gates cover them. The weekly re-check imports the applier as `scripts.fix_band_cohorts` rather than loading it from a file path. `tests/unit/test_fix_band_cohorts.py` pins the three write predicates one at a time, the dry-run and hold guards, and both revert paths; `tests/unit/test_weekly_age_recheck.py` pins each population rule and that the pass writes no database rows. Every guard was checked by mutating it alone: one disjunct of the already-moved rule is an equivalent mutant and is documented as such in the test. The Windows task "PitchRank Weekly Age-Group Recheck" was repointed at the new path by hand; it needs the checkout it names to hold the file.

### Cancel the in-flight batch when an event walk is blocked

- **ID**: IMP-175
- **Status**: done
- **Type**: direct
- **Category**: cost
- **Where**: `src/tournaments/gotsport_event_roster.py` `_in_pool`
- **Why**: A `WafChallengeError` propagates out of the pool while pages are still queued, and every one of those is a paid request that would meet the same challenge. The exposure is smaller than it looks: `Executor.map`'s result generator cancels its un-yielded futures when the exception closes it, so only the batch already in flight is paid for — driving the repo's own `_in_pool` over 200 entries at `max_workers=8` and raising on the first entered 32 of them (2026-09-05, CPython 3.13; the exact count is scheduling-dependent, the bound is not). So `shutdown(cancel_futures=True)` would add nothing, and what is left is the handful of pages already dispatched. Worth an explicit cancel only if that batch grows with concurrency.
- **Noted**: 2026-09-05
- **Update (2026-09-23)**: `_in_pool` no longer uses `Executor.map`: it submits every page and waits on `FIRST_COMPLETED`, so leaving the pool waited for, and paid for, every queued page, and the bound above no longer held.
- **Refs**: branch `fix/seeding-walk-block-stops-spend`. `_in_pool` calls `executor.shutdown(cancel_futures=True)` when a block or any `BaseException` escapes, and the team-ID phase hands back the pages already read.

### Seeding sheet state ranks mix full state names and codes

- **ID**: IMP-251
- **Status**: done
- **Type**: direct
- **Category**: readability
- **Where**: `src/tournaments/seeding_content.py` (`format_state_rank`), `src/tournaments/seeding_sheet.py` (`_state_rank`)
- **Why**: One sheet showed both "Texas #60" and "TX #101" because Compare could provide a full state name while the state-ranking view provided a code. Both PDF and workbook state-rank labels now normalize recognized US names and codes to postal codes, and the public sample was rebuilt from the current renderer.
- **Noted**: 2026-09-16
- **Refs**: branch `fix/seeding-sample-regeneration`; closed 2026-09-25 with the deterministic sample generator and renderer manifest

### Keep clip_outlier_goals from changing a game's result

- **ID**: IMP-281
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `clip_outlier_goals`
- **Why**: Goals for and against are capped separately at mean + 2.5σ for the team's own age/gender, then rounded. In the frozen Sept 30 games that flips 255 team-perspective results (8–6 becomes 6–6) and changes the outcome score of 7,702 rows (0.39%). Because each side is clipped against its own cohort, the same game can count as a win from one side and a draw from the other.
- **Noted**: 2026-10-02
- **Update (2026-10-02)**: Re-measured on the frozen Oct 1 games before the fix: across all ages 85,025 rows were capped and 257 changed result (125 losses and 120 wins to draws, 10 losses to wins, 1 draw to a win, 1 win to a loss), and clipping left the two sides of 39 games with different results. On the U10–U19 rows the engine rates, 82,739 rows were capped and 241 changed result (118 losses and 112 wins to draws, 10 losses to wins, 1 draw to a win).
- **Refs**: branch `fix/goal-clipping-keeps-results`. Each column is still clipped, and a result the clip changed is then restored: the loser's goals drop to one below the winner's, and a draw stays level. No result changes, and the same 85,025 rows stay capped.

### Check how much the Glicko-2 round cap leaves unsettled

- **ID**: IMP-297
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `run_glicko2_cohort` (the loop over `cfg.MAX_ITERATIONS`)
- **Why**: Most board passes stop at the round cap while ratings are still moving.
  - On the frozen Sept 30 inputs (shadow run, 2026-10-02), 30 of 36 board passes logged "did not converge after 30 iterations". At the cap they were still moving a rating by 5.3–7.8 points per round. The other 6 settled in 23–29 rounds.
  - The Sept 25 and Sept 28 production run logs were read as showing the same 30 of 36.
  - Before changing the cap, measure how far ranks move with more rounds.
- **Noted**: 2026-10-02
- **Update (2026-10-02)**: Measured offline on the Oct 1 freeze with a 500-round cap and a 0.05 threshold.
  - **Settling:** 18 of 36 passes settled, in 271–441 rounds.
  - **Movement:** 61,375 of 61,766 Active teams changed rank, 11,601 of them by more than 300 places.
  - **Agreement (in-sample):** it fell 0.48 points overall. U10–U12 rose 0.3–0.6, and U13–U19 fell by up to 2.6.
  - **Cost:** the run took 46 minutes longer.
  - **U10–U12 only:** inconclusive on September games (+0.05).
  - The cap stays at 30.
- **Refs**: branch `docs/later-games-scorer`. Measured offline, with no code change.

### Check whether the 30-game selection favours wins

- **ID**: IMP-298
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/etl/glicko_engine.py` `select_games_balanced` (with `cfg.MAX_GAMES`)
- **Why**: Teams score better in the games the ranking uses than in their full record.
  - Among the 12,494 Active teams with more than 30 games in the 393-day window, the ranking's game record earns 57.3% of available points (win 1, draw ½), against 54.4% across all their games. For top-100 teams it is 74.5% against 71.4%.
  - Measured 2026-10-01 by SQL. It compared the Sept 28 run's `rankings_full` wins, draws and games played with every scored, non-excluded game after merge resolution.
  - Find out whether the selection's quality weighting or its recency rules cause the lean before changing either.
- **Noted**: 2026-10-02
- **Update (2026-10-04)**: The 7 same-age quality picks sort by `is_non_loss` first, the 3 bridge picks by `is_same_age` and then `is_non_loss`, and the backfill breaks ties within a date by `is_non_loss`.
  - **The lean:** on the Aug 31 snapshot, capped teams' games used earn 56.6% of points, against 54.4% over all their games.
  - **Removing the key failed on September games:** −0.47 points against today's engine and −0.48 on top of the October candidate (Holm p 0.008 and 0.002). The games used then earned 52.6%.
  - **Caution:** the loss-heavier selection does not by itself explain the decline.
  - The result-first sort stays. Untested alternatives are optional research (IMP-302).
- **Refs**: branch `docs/later-games-scorer`. Measured offline, with no code change.

### Bound the open-invoice fetch the way the paid one beside it is bounded

- **ID**: IMP-186
- **Status**: dropped
- **Type**: direct
- **Category**: performance
- **Where**: `frontend/lib/admin/subscription-metrics.ts` (`getSubscriptionMetrics`, the `{ status: 'open' }` call)
- **Why**: The paid-invoice fetch carries `created: { gte: now - COHORT_FETCH_DAYS }`; the open one carries no date floor and no page cap, so it auto-paginates every unpaid invoice the account has ever accumulated on each render of a `force-dynamic` page with a Refresh link. Not a regression — the pre-existing `safeList({ status: 'canceled' })` is unbounded the same way — and fine at today's 47 invoices. It scales badly, and unlike the canceled list the open list only grows while collection keeps failing, which is exactly the condition under which someone reloads the page. **A `created` floor is the wrong remedy here**, despite the symmetry with the paid fetch: the paid list is evidence for a bounded conversion cohort, while this one feeds `buildUnpaidInvoices` (`month-projection.ts:472`), a *current* outstanding-debt total that sums `amount_remaining`. Bounding it by creation date would silently omit any invoice still owed from before the window and could show "No unpaid invoices" while collection is failing on an old one. Take the cost off pagination instead — a page cap with an explicit "showing N of M" affordance, or a cached total — and leave the date range open. The unbounded `safeList({ status: 'canceled' })` beside it is a separate call and can take the cohort floor safely, since nothing reads it as a current total.
- **Noted**: 2026-09-04
- **Update (2026-10-07)**: Dropped with the feature. The owner had the Unpaid Invoices section removed from `/mission-control/subscriptions`, and the open-invoice fetch and `buildUnpaidInvoices` went with it, so there is no unbounded fetch left to bound.
- **Refs**: branch `feat/subscriptions-last-month-conversion`

### Get RankingsTable under unit test despite the virtualizer

- **ID**: IMP-120
- **Status**: done
- **Type**: plan
- **Category**: testing
- **Where**: `frontend/components/RankingsTable.tsx` (648 lines, no test file), `frontend/vitest.config.ts`
- **Why**: The rankings table is the primary surface of the team-name display change and has zero unit coverage — a revert of any of its four `teamDisplayName` call sites (visible cell :582, sort comparator :148-149, aria-label :525, Schema.org payload :337) would ship with all seven required `ci.yml` checks green. `e2e/rankings.spec.ts` does not gate: `vitest.config.ts:9` excludes `e2e/**` and Playwright is not a required check. The obvious test is not writable as-is — a scratch probe reusing this repo's harness showed `useVirtualizer` renders **zero** rows under happy-dom (the scroll element measures zero height), so everything inside `virtualItems.map` never executes. Either mock `@tanstack/react-virtual` (no precedent here) or scope the test to the Schema.org payload and sort comparator, both of which sit outside the virtual list.
- **Noted**: 2026-08-27
- **Update (2026-10-11)**: The virtualizer is gone: the table renders its rows as page content (top 100 plus "Show more"), and `frontend/components/RankingsTable.test.tsx` now asserts all four `teamDisplayName` call sites against an `unknown_<id>` placeholder: the visible cell, the row's aria-label, the Team sort and the Schema.org payload.
- **Refs**: branch `fix/mobile-rankings-ux`

### Let the weekly age re-check read reconcile logs from a run store

- **ID**: IMP-308
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/weekly_age_recheck.py` `EXPORTS` and the glob over `reconcile_teams_with_gotsport_*.csv` that builds its candidates
- **Why**: The reconcile, triage and age-fix scripts take `--exports-dir`, so the cleanup loop can write their logs outside the repo, but this script still reads only `<repo>/data/exports` and has no such option. A reconcile run logged elsewhere never reaches the weekly re-check. Add `--exports-dir` the way `fix_band_cohorts.py` takes it, default unchanged.
- **Noted**: 2026-10-10
- **Update (2026-10-11)**: `weekly_age_recheck.py` takes `--exports-dir` (default unchanged): it reads the reconcile logs from that folder, writes its report, plan, history and last-run log there, and the apply command it prints carries the folder.
- **Refs**: branch `feat/age-owner-decisions-everywhere`

### Read a name's birth years against a cohort one way in the triage and the age applier

- **ID**: IMP-306
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `.claude/skills/reconcile-gotsport/scripts/triage_reconcile.py` `cohort_years` (with `birth_years`); `scripts/fix_band_cohorts.py` `name_contradiction`
- **Why**: The triage decides a record holds another squad when the name's birth years miss GotSport's cohort; the applier holds a relabel when the name's years miss the target cohort. They use different year readers and fold U18 differently: `cohort_years(19)` holds 2009, while `name_contradiction` allows only 2008 and 2007 for u19. A name can pass one stage and be held by the next.
- **Noted**: 2026-10-09
- **Update (2026-10-11)**: `cohort_years` moved to `fix_band_cohorts.py` (u19 holds 2009, 2008 and 2007) and the triage imports it, so both stages fold U18 one way; the applier's U-age check now folds it too. `name_contradiction` and `evidence_tier` read years with `name_years`, which reads every year `birth_years` does and more. The triage keeps `birth_years` and its overlap test on purpose: the owner holds a move whenever the name states any year outside the new group ("Hold every span"), a stricter question than the triage's "is this another squad". So a name can still pass the triage and be held at apply, never the reverse, and a held row is left unwritten.
- **Refs**: branch `feat/age-one-birth-year-reader`

### Read a two-year band written with apostrophes

- **ID**: IMP-240
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/normalize_team_names.py` `_resolve_band` (its two-digit alternation); `src/utils/team_utils.py` `_BAND_RUN_RE`
- **Why**: Verified against `main` 2026-09-16: `_resolve_band("BRAUSA '11/'12 Blue")` returns `None` while `_resolve_band("BRAUSA 11/12 Blue")` returns `U15`, and a single leading apostrophe (`"Club '11/12 Blue"`) is enough to lose it. A band is the one season-independent cohort fact in a name, so a name that carries one reads as carrying no cohort and no year at all. That silence is what let a wrong cohort write through on 2026-09-15: `BRAUSA '11/'12 Blue` was moved u16 -> u12 on GotSport's `U12 Girls (2014/15)` record, which is a different squad; it was caught by hand and reverted. `extract_band_birth_year` refuses both apostrophe forms the same way, so the queue matcher, TGS and PlayMetrics lose the band too. Accepting `'` before either year in both patterns is the whole fix.
- **Noted**: 2026-09-16
- **Update (2026-10-11)**: Both readers take a straight or curly apostrophe before a two-digit year; the accepted and refused spellings are pinned in `test_extract_band_birth_year.py` and `test_normalize_team_name_age_tokens.py`. Over the saved exports 442 names newly read a band (436 under `_resolve_band`) and one stopped (IMP-320). Once `data-hygiene-weekly.yml` runs again, `normalize_team_names.py` would rename 335 live teams, 8 of them `'06/'07` names whose U19 IMP-258 corrects first; the owner approved the list on 2026-10-11, curly quotes included. `fix_band_cohorts.py` gains 75 candidates and loses 2 that their own band now refuses, BRAUSA '11/'12 Blue among them.
- **Refs**: branch `feat/age-apostrophe-bands`

### Test useTeamSearch — it silently feeds every search subtitle

- **ID**: IMP-084
- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `frontend/hooks/useTeamSearch.ts` (select list ~:60, transforms ~:83 and :139-142), new `frontend/hooks/useTeamSearch.test.ts`
- **Why**: Sole producer of the three fields every dropdown subtitle reads — `state` ← `state_code`, `age` ← `normalizeAgeGroup(age_group) ?? 0`, `gender` ← a `'Male'|'Female'` → `'M'|'F'` coercion that silently defaults to `'M'`. Zero tests, and `GlobalSearch.test.tsx` mocks it away with fixtures hardcoding all three. If someone trimmed the `.select()` column list — the obvious move against the known full-table-download cost — `composeTeamMeta` would return `''` and every subtitle would render blank with the whole suite still green. ~40 lines mocking `@/lib/supabase/client`, capturing the `.select()` argument and asserting it contains `state_code`, `age_group`, `gender`, plus one row-transform assertion pinning `age: ageInt ?? 0` and the gender coercion.
- **Noted**: 2026-08-18
- **Update (2026-10-12)**: The hook no longer selects columns or reads Supabase: it maps the search route's rows, and `frontend/hooks/useTeamSearch.test.tsx` pins that mapping (`state` from `state_code`, `age` through `normalizeAgeGroup` with U18 folded to 19, gender `M` and `F`).
- **Refs**: branch `feat/server-side-team-search`

### Correct the searchable_name comment in useTeamSearch

- **ID**: IMP-125
- **Status**: dropped
- **Type**: direct
- **Category**: docs
- **Where**: `frontend/hooks/useTeamSearch.ts:89-91`
- **Why**: The comment says the `searchable_name` tokens exist "so users can search using the same string they see in the rankings table". The rankings table now renders `teamDisplayName` over club + state, so U{age}, league and distinction appear in no visible row — they are index-only, feeding the hidden filter string at `RankingsTable.tsx:201`. State what the index actually widens past. Split out of IMP-123, which is a component refactor this does not depend on.
- **Noted**: 2026-08-27
- **Update (2026-10-11)**: Re-anchored: the rankings search haystack cited as `RankingsTable.tsx:201` is now `RankingsTable.tsx:331`.
- **Update (2026-10-12)**: Moot: `searchable_name` and the comment describing it are gone; search runs server-side over `team_search_text`.
- **Refs**: branch `feat/server-side-team-search` deleted `searchable_name` and the comment, so nothing was left to correct

### Give the phone header search one clear button and a wider dropdown

- **ID**: IMP-330
- **Status**: done
- **Type**: direct
- **Category**: feature
- **Where**: `frontend/components/GlobalSearch.tsx` (`GlobalSearch`: the `Input type="search"`, its custom clear button, and the results `Card`)
- **Why**: A 375 px phone smoke test (2026-10-12) showed two clear controls side by side: the browser's own for `type="search"` and the custom X. The results `Card` is `absolute w-full` inside the input's wrapper, so it is only as wide as the input and team names truncate to a few words ("FLYTE SC B..."). Both predate server-side search.
- **Noted**: 2026-10-12
- **Refs**: PR #1289 (branch `fix/search-box-and-polish`)

### Show one header search box at tablet widths

- **ID**: IMP-334
- **Status**: done
- **Type**: direct
- **Category**: feature
- **Where**: `frontend/components/Navigation.tsx` (`Navigation`: the desktop slot `hidden md:flex` and the phone row `flex lg:hidden`, each holding a `GlobalSearch`)
- **Why**: From 768 to 1023 px both slots render, so the header shows two search boxes side by side (191 px and 241 px wide, measured 2026-10-12). One breakpoint should own the box.
- **Noted**: 2026-10-12
- **Update (2026-10-12)**: The desktop slot starts at `lg`, so the phone row's box serves 768–1023 px. From 1024 to 1279 px the header row is capped at 1,024 px and overflowed it by 19 px (more when signed in), so in that range Sign in shows only its icon (as Sign out already did), the signed-in name is hidden, and the nav gap is `gap-3`.
- **Refs**: branch `fix/small-ui-backlog`

### Give clickable cards one hover style

- **ID**: IMP-335
- **Status**: done
- **Type**: plan
- **Category**: readability
- **Where**: `frontend/components/ui/card.tsx` (`interactive` variant), `frontend/components/BlogCard.tsx` (`BlogCard`), `frontend/app/watchlist/page.tsx` (team cards), `frontend/app/upgrade/page.tsx` (plan cards)
- **Why**: Feature tiles zoom to 102% over 300 ms with a press effect, blog cards zoom to 102% over 200 ms, watchlist cards lift 4 px, and the plan cards only deepen their shadow, so a change to clickable-card feedback has to be made in four places. The 2026-10-11 audit suggested the `interactive` variant for all of them.
- **Noted**: 2026-10-12
- **Update (2026-10-12)**: Only blog cards and the /upgrade plan cards are clickable as a whole, so only they lift (`<Card interactive>`, a boolean beside `variant`; `variant="interactive"` is gone); the owner chose to stop the feature tiles and watchlist cards moving, since clicking the card itself does nothing there.
- **Refs**: branch `fix/small-ui-backlog`

### Make "Sign in" one control instead of a button inside a link

- **ID**: IMP-336
- **Status**: done
- **Type**: direct
- **Category**: feature
- **Where**: `frontend/components/Navigation.tsx` (`Navigation`: the `nav-signin` Link wrapping a `Button`, and any other Link-wrapped Button)
- **Why**: Two nested interactive elements give keyboard users two Tab stops for one action (confirmed in a 2026-10-12 smoke test) and are invalid HTML; `<Button asChild><Link /></Button>` renders one.
- **Noted**: 2026-10-12
- **Update (2026-10-12)**: All 19 Link-wrapped Buttons in `app/` and `components/` render as `<Button asChild><Link>`; `frontend/test/no-nested-link-button.test.ts` fails on a new nesting either way round.
- **Refs**: branch `fix/small-ui-backlog`

### Let next/font build its size-matched fallback fonts

- **ID**: IMP-337
- **Status**: done
- **Type**: plan
- **Category**: performance
- **Where**: `frontend/app/layout.tsx` (the `Oswald`, `DM_Sans` and `JetBrains_Mono` calls, each passing `fallback`), `frontend/app/globals.css` (`@theme inline` font tokens)
- **Why**: With `fallback` set, the production (Turbopack) build emits no size-adjusted "… Fallback" face, so text swaps from the system font to the web font with no metric match and can reflow on a slow first visit; the local `next dev --webpack` build does emit the fallback faces, so a local check hides this (two reviewers, 2026-10-12, against production CSS and a scratch Next 16.2.6 app). Dropping `fallback` and moving `system-ui, sans-serif` into the theme tokens lets next/font generate the adjusted faces; measure CLS before and after, since five throttled phone runs showed no difference from the body-font fix alone.
- **Noted**: 2026-10-12
- **Update (2026-10-12)**: Shipped for Oswald and DM Sans; a Turbopack build carries their size-adjusted faces. CLS was not measured. JetBrains Mono keeps `fallback: ['ui-monospace', 'monospace']`, because its generated stand-in is scaled Arial (proportional, digits a third taller); Turbopack ignores `adjustFontFallback: false`, so `fallback` is the only way to opt out.
- **Refs**: branch `fix/small-ui-backlog`

### Stop losing scored TGS games that carry no date

- **ID**: IMP-338
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/scrape_tgs_event.py` (`normalize_api_game`, `is_future_game`), `src/utils/enhanced_validators.py` (`validate_game`: required `game_date`, year >= 2000)
- **Why**: AthleteOne sends `gameDate` as null or `0001-01-01T00:00:00` for some played games (event 3866 flight 32768: 104 of 104 scored and null-dated; event 3451 match 743276: scored 1-2, dated 0001-01-01). The importer quarantines every one, again on each weekly rescan: 19,462 TGS rows for a missing `game_date` since 2026-04-02 (~730 distinct games by team pair and score) plus 146 dated 0001-01-01, all scored (queried 2026-10-12). Deciding how to date them (the event's own dates for a one-weekend tournament?) or to drop them at the scraper is the open call.
- **Noted**: 2026-10-12
- **Update (2026-10-12)**: Owner chose to stop re-sending undated games rather than date them: every undated game measured that day came from five May-July 2025 tournaments, all past the ranking window.
- **Refs**: PR #1295 (branch `fix/tgs-skip-undated-games`): `process_single_flight` leaves undated games out of the CSV and counts them

### Decide whether a U17 name moving to u19 counts as two groups away

- **ID**: IMP-323
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/fix_band_cohorts.py` `name_contradiction` (its `_NAME_UAGE` check)
- **Why**: The check holds a move when the name's U-age is two or more from the target (`abs(age - n) >= 2`), so a team named U17 moving to u19 is held as "2 away". There is no u18 board: u17 and u19 are neighbouring groups here, and the same move from U16 to U17 passes. Whether a U17-named team may move to u19 is an owner question; the answer decides whether the check should measure distance in boards rather than in years. Found while planning the age-skill fixes (team-cleanup plan step 8), 2026-10-11.
- **Noted**: 2026-10-11
- **Update (2026-10-13)**: `name_contradiction` reads U-ages with the shared `name_u_ages` and measures their distance with `_group_steps`, which files U18 into u19, so U17 is one group from u19 and `name_contradiction("Club U17 Boys", "u19")` returns no hold.
- **Refs**: #1283

### Fix the five rankings e2e tests that fail against every target

- **ID**: IMP-315
- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `frontend/e2e/helpers.ts` (`waitForFirstRankingsRow`), `frontend/e2e/rankings.spec.ts` (`page has correct metadata title`)
- **Why**: Run on 2026-10-11 against both www.pitchrank.io and a local dev server, the same five tests fail. Four go through `waitForFirstRankingsRow`, directly or from the Sort block's `beforeEach`: it waits for `a[href*="/teams/"]` *inside* `rankings-row-0`, but the row element is itself the link, so the descendant query never matches. The fifth expects a title matching `/Ranks.*PitchRank|Youth Soccer Teams.*PitchRank/`, while the rankings layout title is "2026 Youth Soccer Rankings by State & Age Group". Because e2e is not a CI gate, these read as noise and hide real regressions in the same file.
- **Noted**: 2026-10-11
- **Update (2026-10-14)**: Fixed all five. `waitForFirstRankingsRow` and the two specs that repeated its descendant query now assert the row's own `href`, and the title test matches "Youth Soccer Rankings"; all five pass against www.pitchrank.io on both Playwright projects.
- **Refs**: branch `fix/rankings-view-prompt`

### Team page swallows notFound(), so a bad URL reaches the queries

- **ID**: IMP-202
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: the `try`/`catch` wrapping `notFound()` in `frontend/app/teams/[id]/page.tsx`; `getTeamTrajectory` in `frontend/lib/api.ts`
- **Why**: Verified 2026-09-09 by reading the file: four `notFound()` calls (lines 118, 132, 146, 168) sit inside a `try` opened at 113 whose `catch` at 171 logs and continues, and `unstable_rethrow` appears nowhere in `frontend/`. Next's `notFound()` throws an ordinary Error, so a malformed id falls through to `TeamPageShell` and is interpolated into the PostgREST `.or()` expression with no `isValidUuid` guard — unlike the sibling insights route, which validates first. Exposure is bounded: `games_anon_select` already grants `anon` SELECT `USING (true)`, and supabase-js percent-encodes the expression, so a crafted link spoofs which team's games are shown rather than reaching private data. The same swallowed `notFound()` also disables the deprecated-team `redirect()` and the zero-games 404, which is why the fix belongs at the `catch` and not as a per-query guard. Logged rather than patched by user decision on 2026-09-09: a single-query guard would read as fixed while the page's other queries kept the gap.
- **Noted**: 2026-09-09
- **Update (2026-10-14)**: Fixed at the `catch`: it calls `unstable_rethrow(error)` before logging, so `notFound()` and the merged-team `redirect()` reach Next again. The zero-games 404 was removed instead of revived, by owner decision on 2026-10-14. It would have sent 25,601 teams that search still lists to a dead end in place of the page's Missing Games form, and the page is members-only and noindex, so the soft-404 reason never applied. The merged-team lookup now reads only the team's own merge row, and a failed lookup renders instead of answering 404. Tests in `frontend/app/teams/[id]/__tests__/page.test.tsx` pin the redirect, the 404s for a malformed id and for a merged team with no survivor, a team with no games rendering, and the page rendering when a query errors or the check throws.
- **Refs**: branch `fix/ui-audit-leftovers`

### MomentumMeter samples 8 scheduled games, not 8 played ones

- **ID**: IMP-201
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `calculateMomentum` in `frontend/components/MomentumMeter.tsx`
- **Why**: It slices the 8 most recent rows and only then skips games with a null score, so a team whose scores have not been scraped yet gets its momentum from whatever is left — 5 games instead of 8. The two sibling generators do the opposite deliberately and say so: `formBadge.ts` and `consistency.ts` both walk newest-first and collect until they hold N *played* results. Verified 2026-09-09 against production: 34,540 of 187,266 teams (18.4%) currently have at least one unscored game among their last 8 played-or-past fixtures. Nothing on screen is false — the card labels the count it actually used — so this is sample quality, not a wrong number. Fix is to mirror the sibling walk. Kept out of the trajectory/insights fix on 2026-09-09 by user decision, because it shifts a headline metric for a fifth of the site.
- **Noted**: 2026-09-09
- **Update (2026-10-14)**: Fixed: `calculateMomentum` walks the games newest-first and stops once it holds 8 played results, as `formBadge.ts` does. `frontend/components/MomentumMeter.test.tsx` pins it with unscored fixtures ahead of the played ones.
- **Refs**: branch `fix/small-site-fixes`

### Final trajectory period reports period_end as the current time

- **ID**: IMP-205
- **Status**: done
- **Type**: direct
- **Category**: correctness
- **Where**: the tail-period push in `getTeamTrajectory`, `frontend/lib/api.ts`
- **Why**: Every other period ends at `periodStart + periodDays`, but the last is pushed with `new Date().toISOString()`, so a team whose last result was months ago gets an eleven-month span described as a 30-day period. Invisible today — `components/TeamTrajectoryChart.tsx` reads only `period_start`, `avg_goals_*`, `games_played` and `win_percentage` — but any consumer that renders the range would print a window the data does not cover.
- **Noted**: 2026-09-09
- **Update (2026-10-14)**: Fixed: every period, the last one included, ends `periodDays` after it starts (`periodEndOf` in `getTeamTrajectory`); pinned in `frontend/lib/api.test.ts`.
- **Refs**: branch `fix/small-site-fixes`

### Watchlist activity counts games that have been excluded

- **ID**: IMP-220
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `GET` handler in `frontend/app/api/watchlist/route.ts` — the recent-game `homeRecentResult`/`awayRecentResult` queries and the fallback `homeLastResult`/`awayLastResult` queries
- **Why**: Read on `origin/main` 2026-09-14. Those four `games` queries lack `.eq('is_excluded', false)`, although the same file's other queries (`:355`, `:364`) and `getTeamGames` (`frontend/lib/api.ts:720`) filter it. So `new_games_count` and `last_game_date` still count excluded rows: futsal, merge duplicates, and the ~4,850 phantom games `scripts/exclude_none_opponent_games.py` excludes. Add the filter to all four queries, plus a route test showing an excluded game changes neither field.
- **Noted**: 2026-09-14
- **Update (2026-10-14)**: Fixed: the four recent and last-game queries filter `is_excluded = false`, and `last_game_date` keeps the newest of the home and away dates (it kept the first one read, so a newer away game lost to an older home one). `frontend/app/api/watchlist/__tests__/route.test.ts` gives each query its own excluded row through `filteringClientMock`, which gained `.gte`, and its Quiet FC rows pin the newest date.
- **Refs**: branch `fix/small-site-fixes`

### Route the hand-written gender labels through formatGender

- **ID**: IMP-316
- **Status**: done
- **Type**: direct
- **Category**: refactor
- **Where**: `frontend/components/RankingsTable.tsx` (`description`), `frontend/components/TeamHeader.tsx` (gender `Badge`), `frontend/lib/constants.ts` (`formatGender`)
- **Why**: Two places map M/F/B/G to Boys/Girls with their own ternaries instead of `formatGender`. `formatGender` also looks `GENDER_LABELS` up case-sensitively, so `formatGender('m')` is "Unknown", while `genderSlug` beside it accepts any case. Unknown values would change from echoed raw to "Unknown" when the ternaries go, so check callers' expectations.
- **Noted**: 2026-10-11
- **Update (2026-10-14)**: The share title now goes through `formatGender` (`teamShareTitle` in `TeamHeader.tsx`), leaving two hand-written ternaries: the `RankingsTable` description and the `TeamHeader` gender badge. Until the badge moves too, an unexpected gender value shows raw on the badge but as "Unknown" in the share text.
- **Update (2026-10-14)**: Fixed: the `RankingsTable` description and the `TeamHeader` badge call `formatGender`, which now reads single-letter codes in any case, so `'m'` is Boys. The same pass moved the infographic previews, renderers and caption generator, the infographics page, the movers image route, the club embed page (whose own copy echoed unknown values) and the prediction-conflict text onto it. Only Male and Female are stored (checked 2026-10-14), so no stored value reads Unknown; the movers image prints UNKNOWN for an unrecognised `?gender=` value and leaves the gender out when none is given.
- **Refs**: branch `fix/small-site-fixes`

### Keep the phone filter row readable at 320px and narrower

- **ID**: IMP-317
- **Status**: done
- **Type**: direct
- **Category**: feature
- **Where**: `frontend/components/RankingsFilter.tsx` (the phone grid on `CardContent`, `grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)_minmax(0,1fr)]`)
- **Why**: At a 300px viewport (seen 2026-10-11 in a smoke-test screenshot) the gender trigger truncates to "Boy" and the "AGE GROUP" label wraps to two lines, pushing that dropdown below its neighbours. Phones this narrow are rare (Galaxy Fold, zoomed Android), so a shorter label or a two-row fallback below ~340px would do.
- **Noted**: 2026-10-11
- **Update (2026-10-14)**: Fixed: below 340 px the filter card puts Region on its own row, with Age Group and Gender side by side under it. Measured on the live site 2026-10-14: the gender value clipped at 330 px and AGE GROUP wrapped at 320 px; 340 px and wider were already fine and keep one row.
- **Refs**: branch `fix/small-site-fixes`

### Centre the header row like the page content

- **ID**: IMP-339
- **Status**: done
- **Type**: direct
- **Category**: feature
- **Where**: `frontend/components/Navigation.tsx` (`Navigation`: the header row `<div className="container flex h-16 ...">`)
- **Why**: The row uses `container` without `mx-auto`, so from 769 to 1279 px it is capped at the breakpoint width (768 or 1,024 px) and sits flush left, while page content uses `container mx-auto` and is centred, so the header's edges and the content's disagree (measured 2026-10-12: at 1,100 px the header row spans 0–1,024 px with 76 px empty on the right).
- **Noted**: 2026-10-12
- **Update (2026-10-14)**: Fixed: the header row and every other uncentred `container` row (the mobile menu, five on the watchlist page, mission control) gained `mx-auto`. `frontend/test/centred-containers.test.ts` fails on any `container` row without it.
- **Refs**: branch `fix/small-site-fixes`

### Filter excluded games in the two admin pages that still count them

- **ID**: IMP-352
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `GET` in `frontend/app/api/team-merge/suggestions/route.ts` (the opponent-overlap and schedule `games` queries); `fetchScoredGamesCount` in `frontend/app/api/mission-control/model-snapshot/route.ts`
- **Why**: Every other team-facing `games` read in the frontend filters `is_excluded = false` (the admin link-opponent preview deliberately shows excluded rows too, since linking rewrites them); these two admin-only reads do not, so futsal, merge duplicates and phantom rows feed merge-suggestion scores and the snapshot's scored-games counts. Kept out of the small-site-fixes PR by owner decision (2026-10-14) because the filter changes merge-suggestion scores; measure that change before applying.
- **Noted**: 2026-10-14
- **Update (2026-10-14)**: Fixed: both merge-suggestion `games` queries and `fetchScoredGamesCount` filter `is_excluded = false`. Of the 24,915 excluded games (counted 2026-10-14), about 13K are unscored and 6.4K sit on the same day and side as a real game with a different opponent, so they only added noise to the opponent-overlap and schedule-alignment signals. `frontend/app/api/team-merge/suggestions/__tests__/route.test.ts` pins both queries, and `frontend/app/api/mission-control/model-snapshot/__tests__/route.test.ts` pins the snapshot count.
- **Refs**: branch `fix/hidden-games-and-played-walk`

### Make the match predictor's recent form read N played games, or state that it needs them

- **ID**: IMP-353
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `buildRecentProfile` in `frontend/lib/matchPredictor.ts`
- **Why**: It sorts newest-first and takes `.slice(0, n)` before skipping unscored games, and `sampleWeight = teamGames.length / n` counts those unscored rows: the shape the momentum meter had before IMP-201. Latent today because `predictMatch`'s callers pass scored-only games (`fetchPredictionGames` filters both scores not null). Changing it would move calibrated predictions, so either document the scored-only precondition at the function or measure before walking to N played games.
- **Noted**: 2026-10-14
- **Update (2026-10-14)**: Documented, by owner choice: `buildRecentProfile` states that `allGames` must hold scored games only and why, and `calculateRecentForm` and `predictMatch` point to it. No prediction changes.
- **Refs**: branch `fix/hidden-games-and-played-walk`

### Share one "newest N played results" walk across the insight code

- **ID**: IMP-354
- **Status**: done
- **Type**: plan
- **Category**: refactor
- **Where**: `calculateMomentum` in `frontend/components/MomentumMeter.tsx`; `generateFormBadge` in `frontend/lib/insights/formBadge.ts`; `extractRecentPlayedResults` in `frontend/lib/insights/consistency.ts`; the recency walk in `frontend/lib/insights/seasonTruth.ts`; the form strip in `frontend/app/api/watchlist/route.ts`
- **Why**: The same newest-first, skip-unscored, stop-at-N loop is written out by hand in each. The momentum meter's copy drifted (slice first, then skip) until IMP-201, and nothing lists the copies, so the next change to what counts as played has to find them all. One helper yielding the game, side, both scores and the result would let each caller derive its own figure.
- **Noted**: 2026-10-14
- **Update (2026-10-14)**: Fixed: `newestPlayedResults` in `frontend/lib/insights/recentPlayed.ts` is the one walk, used by `calculateMomentum`, `generateFormBadge`, `extractRecentPlayedResults` (which `analyzeConsistencyPattern` now reuses, so both read one 15-game window and one ±6 cap), `getCurrentStreak` and the watchlist form strip. The exception is `buildRecentProfile` in `frontend/lib/matchPredictor.ts`, kept slice-first on purpose (IMP-353). `frontend/lib/insights/__tests__/recentPlayed.test.ts` pins the walk, and each caller has a test.
- **Refs**: branch `fix/hidden-games-and-played-walk`

### Decide the future of the pitchrank-alias-normalizer skill

- **ID**: IMP-359
- **Status**: done
- **Type**: plan
- **Category**: docs
- **Where**: `.claude/skills/pitchrank-alias-normalizer/SKILL.md`
- **Why**: 24 lines, one commit, last touched 2026-01-30 — the only project skill never revised. It predates the club-normalizer rewrite and every data-hygiene skill, and its stated job (raw name to canonical club_id plus extracted birth year, gender, tier and branch) now overlaps `normalizing-club-names` on the club half and `correcting-team-age-groups` on the age half. It describes a CSV-producing workflow with no driver script in the repo, so a session it triggers gets guidance written against a codebase that has moved. Retire it, narrow it to what nothing else covers, or bring it current.
- **Noted**: 2026-09-20
- **Update (2026-10-15)**: Retired: the skill folder is deleted. Its club half is `normalizing-club-names` and its age half `correcting-team-age-groups`; its one merge rule (never auto-merge when the gender conflicts or birth years differ by more than one, unless the evidence is strong) was looser than the cohort and tier rules `merging-duplicate-teams` enforces. Of its competition tags, all but USYS are named in `pitchrank-domain` or the `matching-tournament-rosters` name-decomposition reference.
- **Refs**: branch `docs/skill-corrections-step-8`

### The fuzzy duplicate finder reads a band's second year as a squad name, so a band never pairs with a bare year

- **ID**: IMP-344
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/find_queue_matches.py` `extract_team_variant`, read by `scripts/find_fuzzy_duplicate_teams.py` `score_team_pair` and by the queue matcher in the same file
- **Why**: `extract_team_variant("NTH NASA ECNL RL B2012/13", "nasa tophat")` returns `"/13"` while `"ECNL RL 2013"` returns None (origin/main, 2026-10-13), so `score_team_pair` returns None and Doorway A never scores a band-named row against a bare-year one -- the shape this season's re-registrations take. 19,495 live team names carry a `YYYY/YY` band. IMP-231 is the same misread in `game_matcher`'s separate copy. Fixing it moves merge proposals, so measure the merges it adds and removes against adjudicated pairs first, as the merging-duplicate-teams skill's Step 3 describes.
- **Noted**: 2026-10-13
- **Update (2026-10-15)**: All three `extract_team_variant` copies now widen their age token through `team_name_utils.age_token_span`, built on `team_utils._BAND_RUN_RE` and a U-age run pattern, so a band or U-age range is one token and the label after it is read. Measured with the shipped code over the 212,732 unique live team names (2026-10-15): 17,822-18,571 names per copy read a `/NN` label before and 69-72 after, every changed reading on a name carrying a band or range; in Doorway A the fix adds 465 pairs over 0.90 (405 on u19) and removes 5, and `decide_team_merges` sends none of the u19 bare-versus-band additions to MERGE. The u19 board holds two squads sharing a birth year, so `u19_shared_year_ambiguous` holds a bare 2008 against a band back from an automatic link in the base importer, the queue matcher, the event-team matcher and the unknown-opponent auto-match, leaving it for review (owner, 2026-10-14: "Send it to review"), and the base review insert now clamps its confidence below the table's 0.90 CHECK so a demoted match is not dropped. The three club extractors and the queue matcher's `extract_program_tier` widen their age token the same way (owner, 2026-10-15: "Fix it now"): each extractor reads a different club for 4,669 of the unique live names, and clubs ending in `/` fall from 4,560 to 74. A U-age written "Under 13B" or "13/14U" is one token too.
- **Refs**: branch `fix/band-variant-reader`

### Stop the band-aware club extractors reading a club's own number as a band year

- **ID**: IMP-367
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `src/utils/team_name_utils.py` `age_token_span` (over `team_utils._BAND_RUN_RE`), shared by `find_queue_matches.extract_club_from_name`, `game_matcher.extract_club_from_team_name` and `team_name_utils.extract_club_from_team_name`
- **Why**: A club number joined to a year reads as a band, so 13 live names lose part of their club that they kept before the band fix: "CF10 - 2013 White" and "T11 - 2014B" give no club, "SSE90 - 2017" gives "SSE" (also R45, R64, "Extreme Touch 90 - 2012", "Team LA 59-62 - 2008"). Two rules were replayed over the 212,732 unique live names and rejected on 2026-10-15: consecutive-years-only reverts about 187 real combined cohorts ("B2007/09" reads "/09" again), and "non-consecutive and glued to a letter or holding a year outside 2005-2020" also turns "T11 - 16/17B" into club "T11 - 16/", because the true band sits inside the rejected run. A fix has to recover the band inside a rejected run.
- **Noted**: 2026-10-15
- **Update (2026-10-16)**: Fixed: `age_token_span` reads each band run through `_band_run_span`, which treats a run's lead as a club number when it is two digits not written as a year (no apostrophe, no gender letter after it, and none before it unless glued to a word, as in "CF10"), glued to the word before them or naming no birth year, joined to the next year by a dash rather than a slash, and the years after it do not run on from it. Each club number is left to the club and whatever follows is read whole, band, combined cohort or year ("T11 - 16/17B" reads 16/17B, "T11 - B2007/09" reads B2007/09). Replayed over the 212,732 unique live names through the three club extractors, the three variant readers and `extract_program_tier`: 17 names change, all of them club numbers, 13 back to their pre-#1320 reading and four to a cleaner one ("Extreme Touch 90 - '15B" now gives "Extreme Touch 90", "T11 - 16/17B" gives "T11").
- **Refs**: branch `fix/club-number-band`

### Compare the squad words after a band in Doorway A's pair scorer

- **ID**: IMP-368
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/find_fuzzy_duplicate_teams.py` `score_team_pair`, also called by `scripts/auto_match_unknown_opponents.py` `match_row` and `src/tournaments/event_team_matcher.py` `rank_db_candidates`
- **Why**: Replaying the 2026-10-13 unknown-opponent aggregate with the band fix, three different squads still score 1.0 and auto-link: "PDA White PRE-ECNL G2014/15 Mon" to "... One ll" (GotSport 755882), "SEFPL B2015/16 PBG DEV SWOOSH" to "... PBG PRE ECNL SWOOSH" (821995), "Connecticut FC United Pre ECNL G2015/16 1" to "... 2" (755087). A read-only check reported all three applied by the 2026-10-13 Tuesday run. A squad number, a DEV/PRE ECNL tier and a coach-like word after the band are not compared. The scorer is Doorway A's, part of the frozen duplicate tooling, so a change is the owner's call.
- **Noted**: 2026-10-15
- **Update (2026-10-16)**: The unknown-opponent auto-match now passes over a candidate whose squad label differs from the unknown's (`team_name_utils.squad_labels_differ`, checked in `match_row` before scoring), so the next candidate can win and a row with none left is a no-match that discovery turns into its own team; the shared scorer is unchanged. The label is the words after the first birth year a name states; a word either name writes before that year, or that either club's name or initials hold, is the club's. A gender letter, a lone letter on one side, or a league tag beside other squad words ("Red" against "Red NPL") does not part a squad. Measured 2026-10-16 against `origin/main`: over the 09-22, 09-29, 10-06 and 10-13 aggregates (6,816 unknowns, teams as of that day) no decision becomes an auto-link, 14 auto-links become no-matches, 14 move to the squad's own row and 13 review rows become no-matches. By name every lost link was a different squad except Mutiny "USA G17/18 Rise Red" against "WFPL G17/18 Red", which the names cannot settle, and one review row reads as one squad with a note added ("(Folded)"). Against approved merges, which are one squad by definition, the rule refuses 137 of the 16,548 pairs the scorer accepts at 0.90 or above, mostly where a label made only of league words gains another ("2007 Aspire" against "2007/2008 GA Aspire"; Aspire is itself a league tag) or a name abbreviates its club after the year. Doorway A's distinction gate refuses both kinds of pair; the event-team matcher does not always, which IMP-373 tracks. Names that state only a U-age ("Club U12 Elite") are outside the rule.
- **Refs**: branch `fix/auto-match-squad-words`

### Make the merge decider see every band birth_years reads, before duplicate scans resume

- **ID**: IMP-372
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/decide_team_merges.py` `decide` and its `_BAND` regex, against `cohort_of`, which reads years through `birth_years`
- **Why**: `decide` sends "a two-year band on one side only" to review with `_BAND`, which misses an en dash ("B08–09"), a four-digit second year ("09/2008") and a four-digit pair ("2009/2008"). `fix/band-variant-reader` taught `birth_years` the first two spellings: `birth_years("Club B08–09 Red")` is now {2008, 2009}, where it was {2008} (checked 2026-10-16). So on u19 such a name against "Club U19 Red" can skip both review branches and reach MERGE. A review of that branch reproduced MERGE for all three spellings with a fake evidence object (not re-run). Owner, 2026-10-16: "Note it, fix before unfreezing." This is latent today: scans are frozen, proposals are reviewed by hand, and none of the 465 pairs the branch newly adds to Doorway A took this path. Widening `_BAND` alone changes band detection for 84 unique live names, but it also lets one band spelled two ways ("B08–09" against "B08/09") reach MERGE. Read the band through `birth_years` instead, and measure the result against approved merges.
- **Noted**: 2026-10-16
- **Update (2026-10-17)**: `decide` reads the band through `states_a_band`: one run of the registered name holding two U-ages ("U13/14", "U9/10", "13/14U") or two birth years that pair as a band. A run is one match of the shared band grammar (`_BAND_RUN_RE`, its club number trimmed by `_band_run_span`), and two adjacent years in it pair the way `birth_years` pairs them: a four-digit year with any year after it ("B2007/09"), a two-digit year with a four-digit one it runs on from ("09/2008"), and two two-digit years that run on or carry a gender letter or an apostrophe, curly included ("B08–09", "’12–’13"). So a season ("25/26"), a club number ("CF10 - 2013"), a squad number beside a year ("Elite 11 - 2008") and two years written apart ("(est. 2009) B2008") make no band. A `_BAND` match also counts when it holds two years from 2005 to 2020, which keeps the spellings the grammar refuses ("2014/15's", "G08/09United"). Past 200 characters only `_BAND` reads, as in the shared name helpers, so `decide` sends any pair holding a registered name that long to review instead (owner, 2026-10-17); no live name is over 120. Three rules were tried and rejected: `birth_years` alone stops reading U-age bands, including one owner Keep-separate pair ("PDA-SCP 2013 Girls" against "PDA-SCP U13/14 Girls"); `_BAND` or two `birth_years` years lets a band through against a season tag ("Rush U19 Red (26/27)") or a year written apart; and reading each run on its own through `birth_years` loses a letter glued in front ("RB10/2013 (est. 2010)") and every curly band. Codex reproduced each reaching MERGE where `main` reviews the pair. Over live names the rule reads 5,486 bands `_BAND` missed, nearly all four-digit pairs, so the 84-name figure above undercounted, and drops 819 `_BAND` readings that each hold a number outside 2005-2020: seasons, aged-out "04/05", club numbers. Replayed against `origin/main`: the 66 active Keep-separate pairs and the 378 season re-registration pairs keep every verdict (15 REVIEWs change only their reason). Of the 502 approved merges whose band check changes, each side's schedule rebuilt from its own games, 32 move from REVIEW to MERGE (26 one band spelled two ways, "FCB 2015/16 B" against "FCB 2015/2016 B", and 6 a season tag `_BAND` read as a band) and 11 from MERGE to REVIEW (a four-digit band or a U-age range against a single year, "GU8/9 Blue" against "GU9 Blue"), the treatment every other band spelling already got. So one band spelled two ways reaching MERGE is right: every such pair in the replay was an approved merge, and none was Keep-separate.
- **Refs**: branch `fix/merge-decider-band`

### Batch the team lookup that auto-hides twins of excluded games

- **ID**: IMP-274
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `src/etl/enhanced_pipeline.py` `EnhancedETLPipeline._propagate_exclusions_to_new_games`
- **Why**: It builds one `.or_()` filter naming every master team on a date (`home_team_master_id.eq.X,away_team_master_id.eq.X` per team) and sends it in a single request. `_check_duplicates_by_master_ids` batches the same query with `self._chunks(..., 50)`; this second copy does not. A date with enough teams can exceed the URI limit, and the method's broad `except` then logs a warning and skips the date, so a new copy of an already-excluded game is inserted live (failure mode reported by review, not reproduced). Apply the same batching, with a test whose two teams fall in different batches.
- **Noted**: 2026-09-24
- **Refs**: branch `fix/exclusion-propagation-batch-ids` (PR #1331); `tests/unit/test_enhanced_pipeline_exclusion_propagation.py`

### Three tables in the team-state provenance migration still carry anon's default grants

- **ID**: IMP-152
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `supabase/migrations/20260829120000_add_team_state_provenance.sql` — `team_state_audit`, `team_state_review_queue`, `tgs_events`
- **Why**: `pg_default_acl` grants anon and authenticated `arwdDxtm` on every new public relation here, and RLS governs SELECT/INSERT/UPDATE/DELETE but not TRUNCATE or REFERENCES — so a deny-all policy leaves those two intact. Verified live 2026-08-31: all three read `anon=arwdDxtm/postgres,authenticated=arwdDxtm/postgres` in `pg_class.relacl`, while the two tables shipping `REVOKE ALL ON public.<table> FROM anon, authenticated` (`20260801000000_age_group_rollover_2026_27.sql:84-85`) read only `postgres` and `service_role` — the remedy works and does not lock out the ETL writer. `team_state_audit` is the append-only ledger every state write lands in; emptying it destroys the provenance `revert_team_states` depends on. `team_state_probe_log` ships the REVOKE plus a test scoped to itself, because widening that assertion to all four would fail for these three. Fix: one REVOKE per table in a follow-up migration, then widen the test to loop over `NEW_TABLES`. Worth deciding at the same time whether the REVOKE belongs in the shared RLS convention so new tables get it by default. Raised during the probe-ledger review and kept out of that change to keep it scoped.
- **Noted**: 2026-08-31
- **Update (2026-10-31)**: `20261031120000_revoke_public_grants_on_state_ledger_tables.sql` revokes all three tables and the three ledger sequences (`team_state_audit_id_seq`, `team_state_review_queue_id_seq`, `team_state_probe_log_id_seq`) from anon and authenticated; a table REVOKE does not reach a sequence, and `tgs_events` has none. The test now loops over `NEW_TABLES` plus the sequences and reads each relation's newest GRANT or REVOKE, so a later grant back fails it. Hand-applied by the owner.
- **Refs**: branch `feat/state-ledger-revoke`

### MergeResolver pages team_merge_map without an order, so a ranking run can miss merges

- **ID**: IMP-392
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `MergeResolver.load_merge_map` in `src/utils/merge_resolver.py`
- **Why**: It reads `team_merge_map` in 1,000-row `.range()` pages with no `.order()`, so Postgres may order each page differently and a page boundary can skip or repeat rows; the table held 27,129 rows on 2026-11-02, about 28 pages. `scripts/calculate_rankings.py` builds a `MergeResolver`, so a skipped row leaves that merged-away team's games unresolved for the run. Order by the unique `deprecated_team_id`, as `load_merge_map` in `scripts/exclude_merge_duplicate_games.py` does. A ranking-engine change, so it needs the ranking-change review. Distinct from IMP-260, which is about the spread of merge resolvers rather than this defect. Found by a consistency review on 2026-11-02.
- **Noted**: 2026-11-02
- **Update (2026-11-04)**: Order each page by the unique `deprecated_team_id`. Five loader regressions cover unstable row order, exact/partial page boundaries, refresh, and a failed later page; removing ordering or ordering by the nonunique canonical ID fails the completeness regression. The read-only live check loaded all 27,132 mappings across 28 pages. The same frozen-input reader comparison retained every mapping and resolved game field; the full 18-board local run completed with no database writes.
- **Refs**: branch `fix/merge-map-pagination-20261104`; `tests/unit/test_merge_resolver.py`

### Keep a SincSports team pair's second game of the day

- **ID**: IMP-394
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `SCHEDULE_ID_SUFFIX_PROVIDERS` in `src/models/game_matcher.py`; `rematch_game_uid` in `src/etl/enhanced_pipeline.py`; `perspective_record` in `scripts/scrape_sincsports_tournament_schedule.py`
- **Why**: A game's uid is date plus team pair and SincSports is not in that set, so a same-day rematch such as a group game then a final takes the first game's uid and is dropped. Measured 2026-11-05 by comparing captures with stored rows: 44 games across the October and September 2026 imports. `TournamentGame.game_num` already reaches the game row and may serve as the schedule id.
- **Noted**: 2026-11-05
- **Update (2026-11-05)**: The schedule driver gives each game a schedule_id on a date its two teams have two differently numbered games, and SincSports joined `SCHEDULE_ID_SUFFIX_PROVIDERS` without joining `REMATCH_PROVIDERS`. Different-score rematches only; same-score repeats behave as for GotSport, recorded on IMP-213.
- **Refs**: branch `fix/sincsports-same-day-rematches`; `tests/unit/test_enhanced_pipeline_sincsports_rematch.py`

### Stop re-dated Kitman games storing a second copy

- **ID**: IMP-395
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `hold_reason`, `moved_event_ids` and `stored_games` in `scripts/build_mlsnext_kitman_games_csv.py`
- **Why**: Stored games match on date and teams, and Kitman re-dates games already stored, so a played game moved to a later date is held until that date and then imports as a new row. Compared all 6,739 stored rows with the standings files on 2026-11-08: 12 scored games now sit at a later date with the same score (7 land Nov 21-22, 5 in 2027), and 4 were reopened as unplayed and can double if replayed. The first import doubles none. Due before the Monday 2026-11-23 run, which would release those 7 and give 14 teams a duplicate game. One way: hold a played event whose squad pair has a stored game no current event explains.
- **Noted**: 2026-11-08
- **Update (2026-11-09)**: 11 moved games, not 12: Woodside v Modesto's stored 0-1 and Kitman's June 2027 entry have opposite home teams, so they are treated as separate games, though they may be one fixture with the sides flipped. The builder holds a played event with the same home team, away team and score as a stored game no current event explains, hidden games included; the home team must match, or a same-result return leg would be lost for good. A different score imports as new. The owner hid the 9 of the 15 moved or reopened games that were 0-0; the undo log is `C:\PitchRank\data\backups\hide_kitman_redated_zero_zero_2026-11-09.json`, which is gitignored.
- **Refs**: branch `kitman-hold-redated-games`; `moved_event_ids` in `scripts/build_mlsnext_kitman_games_csv.py`

### Decode Affinity pages as UTF-8

- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `_fetch` in `scripts/scrape_affinity_or_tournament.py`
- **Why**: It returns `r.text`, and the live Oahu League page answered `Content-Type: text/html` with no charset on 2026-11-05, so `requests` decodes it as ISO-8859-1. No Oahu team name is non-ASCII today, so nothing is garbled yet, but a name with an okina or kahako would be. The name feeds `_team_hash`, so count the non-ASCII names already scraped in Oregon and Utah first: changing the decode changes their team ids.
- **Noted**: 2026-11-05
- **Update (2026-11-11)**: 0 of the 1,331 teams created under `affinity_or`, `affinity_ut`, `affinity_hi` and `affinity_ga` have a non-ASCII name. An alias linking an Affinity name to another provider's team stores no name, so those were not counted. A declared charset is still honoured.
- **Refs**: branch `feat/oregon-state-cup-scrape`; `TestPageDecoding` in `tests/unit/test_scrape_affinity_or.py`

### Escape the team name in the report card email

- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `buildReportCardHtml` in `frontend/lib/email/report-card.ts`, which interpolates `teamName` unescaped; `escapeHtml` in `frontend/lib/email/feedback.ts` is the helper to share
- **Why**: Read on 2026-11-06: a team name scraped from any league reaches this HTML, so markup in one would land in an email PitchRank sends. Reported by a review as reachable through `/api/reports/team-card` once a team has a published rank; the route was not traced here. Email clients run no scripts, so the exposure is links and images. It predates the Georgia provider.
- **Noted**: 2026-11-06
- **Refs**: branch `feat/report-card-redesign`; `renders markup in a team name as text` in `frontend/lib/email/__tests__/report-card.test.ts`

### Pin the playmetrics_tournament pipeline branch in the dry-run wiring tests

- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `AUTOCREATING_MATCHERS` in `tests/unit/test_provider_matcher_dry_run.py`
- **Why**: The list names `playmetrics` but not `playmetrics_tournament`, so `test_pipeline_passes_dry_run_to_every_autocreating_matcher` never reads the tournament branch of `EnhancedETLPipeline._ensure_initialized`. That branch passes `dry_run=self.dry_run` today (checked 2026-11-12), but nothing fails if a later edit drops it, and the tournament import is the one the operator dry-runs before every real import.
- **Noted**: 2026-11-12
- **Refs**: branch `test/pin-playmetrics-tournament-dry-run`; `test_pipeline_passes_dry_run_to_every_autocreating_matcher[playmetrics_tournament]` and `test_every_pipeline_branch_is_listed_here_or_pinned_elsewhere` in `tests/unit/test_provider_matcher_dry_run.py`, `test_the_pipeline_builds_the_tournament_matcher_unscoped` in `tests/unit/test_playmetrics_matcher_row_state.py`

### Keep deprecated rows out of the Affinity and PlayMetrics fuzzy candidates

- **Status**: dropped
- **Type**: plan
- **Category**: reliability
- **Where**: the candidate query in `AffinityORGameMatcher._fuzzy_match_team` in `src/models/affinity_or_matcher.py`, which filters age group, gender and state but not `is_deprecated`, unlike `AffinityUTGameMatcher._squad_key_match` beside it; and `PlayMetricsGameMatcher._get_candidates` in `src/models/playmetrics_matcher.py`, which filters the same three columns and not `is_deprecated` either
- **Why**: On 2026-11-06 a deprecated `Savannah United 10B Blue` tied with the live `Savannah United 09/10B Blue` (u17 Male GA) and `refuse_tied_best` refused both, which would have created a duplicate. Georgia's exact-name lookup covers that case and two ties between live rows, which this filter would not fix, so the lookup stays either way. Oregon, Utah and Hawaii still share the query. Filtering changes which teams those leagues link to, so measure that first.
- **Noted**: 2026-11-06
- **Update (2026-11-12)**: PlayMetrics has the same shape. The u11 Female pool for a tournament `AFC Union U11G Premier` held the live team and its deprecated same-name copy from the 2026-11-10 merges; a guarded dry run linked the live one, at equal confidence. No PlayMetrics matcher has a tie refusal, so the pick between the two rests on pool order.
- **Update (2026-11-12)**: Measured read-only: aliases created after their target team had been merged away number 47 for `playmetrics`, 17 for `playmetrics_tournament`, 4 for `affinity_or` and 3 for `affinity_ut`. No matcher resolves `team_merge_map` when it links. Dropped by the owner the same day ("Isnt it ok if this happens since ultimately the games go to the survivor anyways?"): rankings resolve every id through the merge map, so those games count for the survivor. The one known harm, a deprecated row tying its own survivor under `refuse_tied_best`, is rare and the after-import copy check catches the copy it makes.
- **Refs**: dropped by the owner 2026-11-12, since games on a merged-away row count for its survivor; recorded on branch `fix/playmetrics-name-gates`

### Let the PlayMetrics distinction gates pair same-club names that only spell the squad differently

- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: the Stage 2 distinction checks (`squad_words`, `location_codes`, `team_number`) in `PlayMetricsGameMatcher._fuzzy_match_team` in `src/models/playmetrics_matcher.py`
- **Why**: Replaying the 46 tournament rows the Harvest Classic cleanup of 2026-11-10 merged, through the fixed matcher against the live pools, still created 8, each a same-club name refused before scoring: `PSG-NORTHSHORE U14 BOYS` against `PSG ACADEMY NORTHSHORE U14 BOYS` (six PSG rows in all), `Pegasus FC Boys U11 Grey` against `PEGASUS FC 15/16 GRAY`, and `North Shore United Germantown U11 White` against `NSU Germantown U11 Boys White`. Until then each needs the after-import copy check in the scraper-patterns skill.
- **Noted**: 2026-11-12
- **Update (2026-11-12)**: Grey and Gray now read as one colour (`COLOR_SPELLINGS`), and a club's initials count without its code words (`NSU` beside `NSUSC`) unless those initials are a squad mark themselves (`SFV`, a location code). The six PSG rows stay refused by the owner's decision: "Academy" in `PSG Academy Chicago` keeps counting as a tier word, as "GA" does in "GA Rush". Replayed under both scorers, the 46 rows now create those 6 and no others, with none linked to a wrong team.
- **Refs**: branch `fix/playmetrics-name-gates`; `test_grey_and_gray_are_one_squads_color`, `test_the_clubs_initials_without_its_soccer_club_are_not_a_location` and `test_club_initials_that_spell_a_location_code_still_mark_a_squad` in `tests/unit/test_playmetrics_matcher_fuzzy.py`

### Redact the ZenRows key before a missing-game scrape error is stored

- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `GotSportScraper._make_zenrows_request` / the team-matches fetch in `src/scrapers/gotsport.py`; `MissingGamesProcessor.process_request`'s `except Exception` branch in `scripts/process_missing_games.py`
- **Why**: The team-matches path sends `apikey` as a query parameter and calls `raise_for_status()`, whose message quotes the full URL; the drainer then stores `str(e)[:500]` in `scrape_requests.error_message`, so a run with `ZENROWS_API_KEY` set saves the key in the database (read 2026-11-17). The event-page path already strips it with `_redact_key`; apply the same before the error is stored.
- **Noted**: 2026-11-17
- **Update (2026-11-17)**: The team-matches fetch, the module-level `_zenrows_get`, the event-page render and the SincSports `ZenRowsSession` now send through `_redacted_zenrows_get` in `src/scrapers/_zenrows.py`, which re-raises a request error of the same type with the key stripped and the keyed original kept out of its traceback, and strips it from `response.url`. Importing that module attaches a filter to every urllib3 logger already loaded, which strips it from urllib3's own retry and header-parse warnings, written before the request returns; the event-roster fetcher imports its endpoint from there so its process gets the filter too.
- **Refs**: branch `fix/redact-zenrows-key-in-scrape-errors`; `tests/unit/test_zenrows_key_stays_out_of_scrape_errors.py`

### Let the Athletes2Events importer take any page of an event, not only its bare URL

- **Status**: done
- **Type**: direct
- **Category**: dx
- **Where**: `parse_event_url` and its `_EVENT_URL` pattern in `scripts/import_athletes2events_event.py`
- **Why**: `--event-url` accepts only `https://<host>.athletes2events.com/events/<id>`. The `/groups` link an operator copies from the site (`…/events/198/groups`) is refused with "not an Athletes2Events event URL", and the run exits before any fetch. Accept a trailing page segment and read the host and id from it, as the Tourney Central importer takes any page of a tournament.
- **Noted**: 2026-11-19
- **Refs**: branch `feat/a2e-somsports-matching`; `test_any_page_of_the_event_yields_its_host_and_event_id` in `tests/unit/test_import_athletes2events_event.py`

### Give the unknown_ placeholder predicate one definition

- **ID**: IMP-126
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/drain_queue.py:70` and `scripts/scrape_games.py:51` (byte-identical `_is_placeholder_unknown_team`), `frontend/lib/utils.ts:201` (`UNRESOLVED_NAME`)
- **Why**: One canonical shape, three definitions, and the frontend one already drifted. It shipped as `/^unknown_/i`, which classifies any name starting with `unknown_` as a placeholder; a real team with a club would then render its club label instead of its name, recreating the cohort collapse PR #1043 fixed. Caught in review and tightened to `/^unknown_\d+$/i`, but `tests/unit/test_scrape_games.py:98` had asserted `unknown_elite` is a real name the whole time and nothing stopped the frontend disagreeing. The two Python copies are identical and want one import. The frontend cannot do the backend's exact `team_name == f"unknown_{provider_team_id}"` comparison because the payload carries no `provider_team_id` — decide whether that column should reach the frontend or whether the regex stays the sanctioned approximation.
- **Noted**: 2026-08-27
- **Update (2026-09-08)**: Verified — the frontend half already shipped: `frontend/lib/utils.ts:201` is now `/^unknown_\d+$/i`, pinned by `tests/unit/test_scrape_games.py:98`. Still open: `scripts/drain_queue.py:70-78` and `scripts/scrape_games.py:51-59` remain byte-identical copies with no shared import.
- **Update (2026-11-20)**: Every Python reader, both copies above included, now calls `is_placeholder_team_name` in `src/utils/placeholder_team_names.py`. The frontend regex stays the sanctioned approximation: `frontend/lib/utils.ts` is hash-pinned for the Compare research, and it needs no change for the new "Unknown team" name, which it shows as stored.
- **Refs**: branch `fix/placeholder-team-names`; `src/utils/placeholder_team_names.py`, `tests/unit/test_placeholder_team_names.py`

### Name unresolved GotSport teams without their provider id

- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: every writer and reader of `unknown_<provider_team_id>`; grep `unknown_` across `scripts/`, `src/`, `frontend/lib/` and `supabase/migrations/` (the scrape-eligibility functions match it in SQL). The writer is the fallback name in `build_unknown_profile` (`scripts/auto_match_unknown_opponents.py`)
- **Why**: A team GotSport has not named yet is stored as `unknown_<provider_team_id>` (3,559 live rows on 2026-11-20), and the public key reads `team_name`, so with the provider-id columns hidden (`20261121000100`) these names are the last place it can read a provider team id. Changing the placeholder means changing every reader of the pattern with it; IMP-126 (one definition for the predicate) is the natural first step.
- **Noted**: 2026-11-20
- **Update (2026-11-20)**: Discovery stores "Unknown team"; the readers recognise both names and the six scrape-eligibility functions skip both. One step remains after merge: run `scripts/rename_placeholder_team_names.py --execute` on the existing rows, under the preconditions its docstring lists.
- **Refs**: branch `fix/placeholder-team-names`; `src/utils/placeholder_team_names.py`, `tests/unit/test_placeholder_team_names.py`

### List the Elite Academy League (EA) in the state guides whose states have EA teams

- **Status**: done
- **Type**: direct
- **Category**: docs
- **Where**: the league list and the "What youth soccer leagues operate in <state>?" FAQ in `frontend/content/blog/<state>-youth-soccer-rankings-guide.mdx`, the matching answers in `BLOG_FAQS` (`frontend/lib/blog-faqs.ts`); the California and Texas guides are `BlogPost` objects in `frontend/content/blog-posts.tsx`
- **Why**: A customer reported on 2026-11-20 that the Washington guide left out EA, which their team has played for two seasons; Washington was fixed with this entry and Nevada already lists EA. Live teams with a `modular11_ea` alias, by `teams.state_code` (2026-11-20): CA 504, CO 65, TX 60, IL 57, NY 55, OR 44, GA 35, FL 25, UT 20, IN 15, WI 15, NJ 10, AZ 10, and none of those 13 guides names the league (Utah's "7 Elite Academy" is a club; the Texas mention is in the Texas data report, not the guide). The seo skill's State Guide Posts step 4 covers naming EA clubs by club rather than squad label and not taking an age span from the import.
- **Noted**: 2026-11-20
- **Refs**: branch `content/state-guides-add-ea` (Washington in #1480); 18 more guides now list EA. Connecticut, Idaho, Massachusetts, Missouri and Tennessee (5 EA teams each) were added beyond the 13 listed above; Arizona and Colorado have no league list, so EA went into their league sentence; California and Texas into their tracked-leagues list

### Ingest North Puget Sound League once Demosphere publishes scores

- **ID**: IMP-191
- **Status**: done
- **Type**: investigate
- **Category**: feature
- **Where**: `scripts/import_demosphere.py` (a `LEAGUES` row for `74274`)
- **Why**: A WA league PitchRank does not ingest, on Demosphere (OttoSport) rather than Affinity. The public page `northpugetsoundleague.ottosport.ai/fall-2026-schedule` renders nothing server-side; the content is an embedded Demosphere element at the URL above, which is clean static HTML needing no JS — an index of ~50 divisions (BU9-BU19, GU9-GU19) each linking to a per-division schedule page. Division labels are U-age with no birth year (`BU13 Division 1`), and the season is unambiguous from the URL path, so cohorting is safe. **Blocked on scores**: the game tables carry only `GAME# | Time | Home | Away | Location` — no score column exists, so there is nothing to import yet. Season opens 2026-09-12; re-check a week or two after to see whether scores land in the same table or a separate results view, which decides the scope. Verified live 2026-08-31.
- **Noted**: 2026-08-31
- **Trigger**: Demosphere publishes played scores for North Puget Sound League. The season opens 2026-09-12 and the schedule endpoint returned HTTP 403 on 2026-09-08, so there is nothing to import yet. Confirmed 2026-09-08 that no Demosphere/OttoSport scraper exists anywhere in the repo, so this is not a duplicate.
- **Update (2026-10-29)**: `scripts/import_demosphere.py` takes a site id and walks outward from a seed club, so it needs no division index; NCSL (`80738`) is its only `LEAGUES` entry, and this league needs a row with a seed club key. NCSL also answers 403 for a bare directory (`/80738/schedules/Fall2026`), so the 2026-09-08 403 here is likely the site's normal answer for that path rather than a block. Still blocked on scores: a game row with no score cell reads as unplayed, so a run against this site today would import nothing and exit 0.
- **Update (2026-11-22)**: The trigger fired: the BU16 Division 1 schedule page shows played scores in `td.sch-main-sc`. The league's pages carry no `var tgname` (the division name is only in `td.hdr`) and no team codes, so the driver reads `td.hdr` when `tgname` is absent and the league's row sets `team_codes=False`. The driver reads Fall and Spring seasons only, so the league's Winter season (older girls) is not read; IMP-408 tracks it.
- **Refs**: branch `feat/import-north-puget-sound-league`; `LEAGUES["74274"]` in `scripts/import_demosphere.py`, the site matrix in `.github/workflows/demosphere-scraper.yml`, `tests/fixtures/demosphere/division_116590805.html`

### process_missing_games advances last_scraped_at after a window-limited scrape

- **ID**: IMP-132
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: `scripts/process_missing_games.py` (`scrape_games_for_date`, `_flush_scrape_log`), `scripts/drain_queue.py:687-700` (`scrape_dates_cache`)
- **Why**: `teams.last_scraped_at` is not only the re-probe clock; it is the incremental watermark `drain_queue.py` and `scrape_games.py` pass as `since_date`, and `GotSportScraper.scrape_team_games` enforces it hard. But this path scrapes only `[game_date-90, game_date+90]`, and `game_date` is today or yesterday for essentially every request. Stamping `now()` therefore claims coverage the scrape did not have: for a never-scraped team the history older than 90 days becomes unreachable, inside the 365-day ranking window, and the provider caps a response at 30 matches so a later full scrape cannot recover it. Rated P2 in review only because the watermark's consumers are manual-dispatch — but those are the same surface the activity filter benefits. Consider advancing only when the scraped window starts at or before the existing watermark, or keeping the re-probe clock in its own column.
- **Noted**: 2026-08-27
- **Update (2026-11-23)**: `drain_queue.py` and `scrape_games.py` no longer read `last_scraped_at` as a watermark: every scrape by the drainer, Clear Queue and `scrape_games.py` starts at the earlier of Aug 1 of the season and 90 days before the date it is for (`scrape_start_date` in `src/scrapers/gotsport.py`), so advancing `last_scraped_at` no longer hides older games. Still open: the scraper (not GotSport, which paginates) keeps only a team's 30 newest matches, so a team with more since the start loses the oldest. Owner decision (2026-11-23): no default scrape reads before that start, so a team's first scrape skips last season's games even inside the 365-day ranking window; `scrape_games.py --since-date` reaches further.
- **Refs**: branch `fix/gotsport-scrape-window`

### Pin the find_topup_teams and refresh RPC REVOKE and GRANT as whole statements

- **ID**: IMP-229
- **Status**: done
- **Type**: direct
- **Category**: testing
- **Where**: `test_topup_is_locked_down_to_service_role` and `test_refresh_is_locked_down_to_service_role` in `tests/unit/test_scrape_activity_predicate.py`
- **Why**: The top-up test asserts four separate substrings of the newest migration defining `find_topup_teams` (a SECURITY DEFINER RPC), so `TO service_role, anon;` still contains `TO service_role`, and nothing checks for an extra `GRANT EXECUTE ... TO authenticated` line; both stay green. Nothing is exposed today (live ACL 2026-09-15: `postgres` and `service_role` only). Assert each full-signature REVOKE and GRANT through its closing `;`, against `_executable` text, and that no other GRANT on the function appears. The refresh test pins the signature but has the same two holes, so fix both together. Surfaced by review of the top-up timeout fix.
- **Noted**: 2026-09-15
- **Refs**: feat/smarter-scrape-selection — `test_no_browser_role_can_execute_a_server_only_rpc` (replays every migration through `_function_grantees`) and `test_the_newest_definition_restates_the_lockdown` cover `find_topup_teams`, `refresh_team_scrape_activity` and `find_recently_active_teams`

### Let header search and Compare's team picker find a team by its rankings board name

- **ID**: IMP-426
- **Status**: done
- **Type**: plan
- **Category**: feature
- **Where**: `parseTeamSearchQuery` in `frontend/lib/teamSearchQuery.ts` and the `search_teams` call in `GET` of `frontend/app/api/teams/search/route.ts` (reached through `useTeamSearch` from `GlobalSearch`, 8 results, and `TeamSelector` in `ComparePanel`, 10)
- **Why**: Rankings boards show a shared name that leaves out the age (`boardTeamName` in `frontend/lib/rankingsBoardName.ts`), while this search spans every age. On 2026-12-03, 400 live searches typing the board name exactly found the team in the header's top 8 for 332 teams, against 357 when typing today's registration (Compare's top 10: 349 vs 360). The club's other age groups push the team out. Typing the age too found 54 of the 68 misses (386/400), so age context comes first (a board-scoped search, or ranking the viewer's current board age first). Most of the last 14 use SC, SA, FC or YS where the stored club spells the words out ("Athletic SC" vs "Athletic Soccer Club"), so the parser should read those short forms too. The board's own search already matches the shown name. Measurements: `data/backups/display_name_review_2026-12-01/shared_frontend/REPORT.md`, "Re-check (2026-12-03)".
- **Noted**: 2026-12-03
- **Update (2026-12-03)**: #1513 shipped the short-form half: header search and Compare's picker show up to 15 results, and `/api/teams/search` also searches SC, FC, SA and YS spelled out (`shortFormReadings` in `frontend/lib/teamSearchQuery.ts`). Through the route handler on the same 400 live teams, the board name now finds the team in 381 (was 332 in the top 8). The age-context half is still open.
- **Update (2026-12-03)**: The age-context half: header search reads 50 matches and lists a one-age board's age and gender first, or an age page's age first, and each Compare picker lists the other selected team's age and gender first (`useTeamSearch`'s `cohort` option). On the same 400 live teams with the board's age known, the board name puts the team first for 342 (was 178) and in the 15 shown for 396 (was 381). Header search on every other page is unchanged, team pages included; `/rankings` was left out on purpose: it shows National U12 Boys by default, but only 17% of header-search clicks made there were U12 Boys teams (GA4, 28 days), so the owner left it out.
- **Refs**: branch `feat/search-age-context`

### Fix the stray punctuation and dropped club initials the rankings name formatter leaves

- **ID**: IMP-425
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `rankingsName` and its steps (`tidy`, `stripYears`, `stripClassYears`, `clubInitialsWord`) in `frontend/lib/rankingsDisplayName.ts`
- **Why**: Checked on 24,383 live national rows (2026-12-02), 32 shown names carry a stray bracket or separator ("Carolina United (CUSA) Lightning - U12 B (Gomez)" shows "Carolina United SA ) Lightning - B (Gomez)"; "Manhattan Kickers FC - 2015's" shows "Manhattan Kickers FC 's"); "VISTA HL92 Soccer Academy U12B Yellow" loses its club to "HL92 SA Yellow"; a removed class year leaves "Class of" behind. The module is an exact port of a frozen, owner-approved formatter, so a fix goes through the owner's research process: a fresh untouched set read row by row plus the programme-word check, then the port's parity harness.
- **Noted**: 2026-12-02
- **Update (2026-12-04)**: Fixed in `tidyPunctuation`, the `classYears` patterns in `cohortRules` and `dropRosterGenderWord` (`frontend/lib/rankingsDisplayName.ts`), and in the reference formatter: empty or unmatched brackets, a lone `'s`, a dash or underscore with a word on one side and a space on the other (also one a registration wrote, e.g. "Blue- Foxes"), and the "Class of" before a removed class year now go. Of the 96,961 live national rows, the names with these defects fell from 687 to 1 (IMP-431), and 686 names changed: 665 punctuation only, 14 a lone "'s", 7 a Boys/Girls that a glued dash had hidden from the roster-word rule; no club line changed. "VISTA" stays dropped: it is the stored umbrella's initials, and the line keeps the team's own club (owner, 2026-12-04). Checked the owner's way: rules frozen before fetching 17 untouched boards (282 rows), all read blind; 275 of the 276 ordinary rows keep club, programme and squad (the other 6 are MLS NEXT rows, whose names stay exactly as before), and the one failure predates this change (IMP-432); programme check unchanged; Python and TypeScript identical on 6,818 reviewed rows and 80,000 fuzz cases.
- **Refs**: branch `fix/rankings-name-punctuation`

### Tidy the punctuation the rankings name formatter still leaves after IMP-425

- **ID**: IMP-431
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `tidy`, `tidyPunctuation` and `dropRosterGenderWord` in `frontend/lib/rankingsDisplayName.ts`, mirrored in the frozen Python reference formatter, which changes first
- **Why**: Left after IMP-425. An underscore is left when the roster-word step removes Boys/Girls after `tidy` has run: "TSC U13 Boys_Johnson (24-25)" shows "Topton SC U13 _Johnson (24-25)", 1 of 96,961 live national rows on 2026-12-04. A "*" left by a removed age stays ("GR SPURS 12U*" shows "GREEN RIVER SPURS *"), and so does a registration's own "•" ("Teton FC U11 Girls • Lund" shows "Teton FC • Lund"; whether a written bullet should go is the owner's call); both were found in the 2026-12-04 blind review of untouched boards. A dash or underscore next to an accented letter is not tidied, because the rules read `[A-Za-z0-9]`: a made-up "Hawks U12 _Águilas" keeps its "_" (no live row has one).
- **Noted**: 2026-12-04
- **Update (2026-12-04)**: Fixed in `tidyPunctuation`, `dropRosterGenderWord`, `composeFresh` and the apostrophe-year form in `cohortRules` (`frontend/lib/rankingsDisplayName.ts`), and in the reference formatter first. The roster-word step tidies what it leaves ("Topton SC U13 _Johnson (24-25)" shows "Topton SC U13 Johnson (24-25)"); a dash or underscore beside an accented letter is tidied; a single quote (straight or curly), period or backslash standing alone goes, what a removed year leaves of its spelling ("Pittsgrove SC Spurs '", "Real FC Diablitos Elite N1 .", a curly "‘17’"); a year written with a left curly quote goes like '17 ("Las Vegas Alliance FC ‘17"); a "+" written onto the club's own word goes with it ("90+ Project SC + Carper"); and *, ~ or > standing at the end of a name goes, also when a strip exposes one ("Premier ~ |"), while a "•" or "|" between words, or a "+" or "#" a club typed at the end, stays (owner, 2026-12-04: * ~ > only). Of the 96,961 live national rows, 174 names change for these and the names carrying one of them fall from 174 to 0; no gray line changes.
- **Refs**: branch `fix/rankings-name-leftovers`

### Keep a programme word that the club's name also ends with

- **ID**: IMP-432
- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: the club-run and repeated-word steps of `rankingsName` (`clubAndSquad`, `dedupe`) in `frontend/lib/rankingsDisplayName.ts`, mirrored in the frozen Python reference formatter, which changes first
- **Why**: The 2026-12-04 blind review of untouched boards found one identity failure in its 276 ordinary rows, and it predates IMP-425. "GSA U11 Academy I Green" stored under the club Global Sports Academy shows "Global Sports Academy I Green", so the Academy squad reads like the club's other team ("GSA U11G Green 2" shows "Global Sports Academy Green 2"). The owner's release criterion treats a lost programme word as a failure.
- **Noted**: 2026-12-04
- **Update (2026-12-04)**: Fixed in `dedupe` (`programmeAfterInitials`) and the club-run walk (`walkClubRun`) in `frontend/lib/rankingsDisplayName.ts`, reference formatter first. A programme word the club's name ends with stays when the registration wrote the club's initials, an age or year, then the word, as written or as the cohort step read it ("GSA U11 Academy I Green" and "GSA ‘16 Academy I Green" show "Global Sports Academy Academy I Green"); the match reads ASCII letters and digits only, so the site and the reference agree on look-alike letters (İ, ı, ſ, K); and Academy is skipped as an organisation word only inside a club whose own name has one (Academy, Academia or SA; "Alabama FC U11B Academy South White" under Alabama FC South shows "Alabama FC South Academy South White"). The repeated word is the accepted cost. 3 live names change. Checked the owner's way: rules frozen before 6 untouched boards (321 rows) were fetched and read blind; 311 of the 313 ordinary rows kept club, programme and squad (the other 8 are MLS NEXT rows, whose names stay as they are), and the 2 failures (the Alabama rows) were fixed by the Academy rule above, which changes none of the 6,818 earlier reviewed rows; the programme-word check over the reviewed rows is now clean; Python and TypeScript identical on 7,139 reviewed rows, 80,000 generated names and 63 of 64 hand-made edge cases (the other is an older look-alike gap, IMP-439).
- **Refs**: branch `fix/rankings-name-leftovers`

### Report card team search flashes "No teams matching" when the second letter is typed

- **ID**: IMP-403
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: the scoped-results fetch effect and results panel in `ScopedTeamSelector` (`frontend/components/ScopedTeamSelector.tsx`)
- **Why**: When the deferred query reaches two characters, `isLoading` is still false and `results` empty, so one render (~15 ms, every run in a 2026-11-16 smoke test) shows the empty state before the fetch effect sets loading. Distinct from the cancelled-request `.finally` race fixed on `fix/site-quick-wins-1116`. Owner chose to log rather than fix it there.
- **Noted**: 2026-11-16
- **Update (2026-12-04)**: Fixed in `ScopedTeamSelector`: the box shows "Searching your group..." until a search has answered the query and filters on screen (`answeredKey`, set when a search returns or fails, cleared when a search starts or the query drops below two letters), instead of a loading flag the fetch effect set a render late; the panel opens on the trimmed query, so one letter and a space starts no search. Tests record every node the box adds while typing, and cover retyping a query, retrying a failed one, a search cancelled by the same trimmed query, a padded letter and a failed search; each fails with its own guard removed.
- **Refs**: branch `fix/report-card-search-flash`

### Remove the board's age written with a space, and the gender letter a removed band leaves

- **ID**: IMP-438
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: the age forms `cohortForms` reads whole, and `tidyPunctuation`, in `frontend/lib/rankingsDisplayName.ts`, mirrored in the frozen reference formatter (`data/backups/display_name_review_2026-12-01/formatter/rankings_display_formatter.py`, local), which changes first
- **Why**: Seen in the 2026-12-04 blind review of untouched boards and counted on all 96,961 live national rows the same day. The board's own age written with a space stays on 39 names ("Radnor Soccer Club U 10 Girls Premier" shows "Radnor SC U 10 Premier"), and a band written straight after a gender letter leaves the letter on 14 ("Monroe United - G(16/17)" shows "Monroe Township SC United - G"). An age band that holds the board's age ("U9/U10") is a multi-age label the formatter keeps on purpose and is not part of this.
- **Noted**: 2026-12-04
- **Update (2026-12-05)**: The board's own age written with a space ("U 10", "GU 12") is now read as U10 and goes, and the board's gender letter before a bracketed band ("G(16/17)", "B (15/16)") goes with the band. 51 of 96,961 live names change, none on the club line.
- **Refs**: branch `fix/rankings-name-age-leftovers`

### Make the site's and the reference's multi-age checks agree on look-alike letters

- **ID**: IMP-439
- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `MULTI_AGE` in `frontend/lib/rankingsDisplayName.ts`, and `MULTI_AGE` in the frozen reference formatter (`data/backups/display_name_review_2026-12-01/formatter/rankings_display_formatter.py`, local), which changes first
- **Why**: The reference compiles `MULTI_AGE` with `re.I`, so its `(?![A-Za-z0-9])` also refuses İ, ı, ſ and K; the site's pattern is case-sensitive, so after a digit followed by one of those letters the two disagree. A made-up "Hawks U11 / 9ıBlue" (Rush SC, TN U11 boys) shows "Rush SC Hawks U11 / 9ıBlue" on the site and "Rush SC Hawks / 9ıBlue" in the reference (both checked 2026-12-04). It predates IMP-432, and none of the 7,139 reviewed rows has the shape. IMP-432 settled the same class for the programme-word match by making it ASCII-only in the reference and porting that.
- **Noted**: 2026-12-04
- **Update (2026-12-05)**: `MULTI_AGE` in the reference now matches ASCII letters only, with no `re.I`, as the site does; the site needed no change. The look-alike probes now agree 64 of 64.
- **Refs**: branch `fix/rankings-name-age-leftovers`

### Create teams for unmatched GotSport opponents more often than weekly

- **Status**: done
- **Type**: plan
- **Category**: feature
- **Where**: `scripts/discover_teams_from_opponents.py`, run only by `.github/workflows/unknown-opponent-hygiene-weekly.yml` (Tuesdays)
- **Why**: In the 2026-11-24..30 scrape review, `new_team` requests (almost all created by this stage; the admin create-team route adds a few) were the best producer: 858 scrapes, 87% found new games, 2.82 games per scrape. The daily opponent-frontier runs on 11-29 and 11-30 each saw 1,000-2,200 saved game rows whose opponent has no team (`opponent_master_null`), and those wait up to a week. Discovery looks GotSport team details up through `TeamDetailsPacer`, so measure its lookup volume and block rate before raising the cadence.
- **Noted**: 2026-11-30
- **Update (2026-12-04)**: `unknown-opponent-hygiene-weekly.yml` now runs daily at 18:17 UTC (owner, 2026-12-04). The lookup volume and block rate were measured first: the 2026-12-02 run made 4,071 GotSport lookups with no failures, and the 2026-11-10 block predated `TeamDetailsPacer` (#1425). It came off the team-cleanup autopilot's wait list, since a daily cron fires inside every apply window.
- **Refs**: branch `feat/queue-catchup`

### Let the drainers' top-up take a freshly sighted team without the 14-day wait

- **Status**: done
- **Type**: plan
- **Category**: performance
- **Where**: `find_topup_teams` (the `last_scraped_at < p_cutoff` gate) in `supabase/migrations/20261201120100_scrape_selectors_read_own_scrapes_and_sightings.sql`; `_update_team_scrape_dates` in `src/etl/enhanced_pipeline.py`
- **Why**: The importer stamps `last_scraped_at` on both teams of every game it saves, so the game that sights a team also holds it out of the top-up for 14 days. Gating on our own scrapes (`own_scraped_at`) would admit a team we last scraped ourselves more than 14 days ago the day after it is sighted; a team with no own scrape on record needs its own rule, since falling back to `last_scraped_at` keeps it waiting. The owner kept the wait on 2026-11-30 because the sighted teams' 66% hit rate and 1.49 games per scrape were measured with it. The faster version is unmeasured, overlaps the opponent-frontier job's rescrape list, and needs the top-up query re-timed.
- **Noted**: 2026-11-30
- **Update (2026-12-04)**: `find_topup_teams` (`20261205120000`) now also admits a team we last scraped ourselves before the cutoff once a sighting is more than a day newer than that scrape, and never while any own `team_scrape_log` attempt since the cutoff is logged (owner, 2026-12-04). Teams with no own scrape keep the old rule. The drainers log which picks only this rule admitted, for the re-measure about 2026-12-12.
- **Refs**: branch `feat/queue-catchup`

### Stop the live SincSports team-list fetch creating club-less teams from Team | State lists

- **Status**: done
- **Type**: plan
- **Category**: reliability
- **Where**: `scripts/discover_sincsports_via_tournament.py` `main` (the live `fetch_teamlist` branch); `SincSportsEventsScraper.parse_teamlist` in `src/scrapers/sincsports_events.py`
- **Why**: Since December 2026 SincSports team lists carry only Team | State (RUMBLEOTR, verified 2026-12-09). The `--from-bundle` path fills the missing club from captured team pages in `load_bundle_teams`, but the live `--tid` path fetches no team pages, so its records reach the matcher with `club_name` None and an unmatched team would be created with no club. Fetch the team page for each club-less record in the live path, or hold those records.
- **Noted**: 2026-12-09
- **Refs**: branch `fix/sincsports-live-club-names`

### Stop the unknown-opponent job attaching one rec league's teams to one row

- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: the matching in `scripts/auto_match_unknown_opponents.py` (and the export it reads, `scripts/export_unknown_opponents.py`), run by `unknown-opponent-hygiene-weekly.yml`
- **Why**: On 2026-11-10, 93 Texas rows held other teams' GotSport records and played themselves (197 games); 196 of the 251 aliases involved were created on Tuesdays, the job's only day then. Small rec leagues reuse generic names, so one row ended up holding `Aces`, `Mustangs`, `Diablos`, `Mambas` and `MP Cowboys`. A check that refuses a link when the candidate record has played the row's own record (or another record on it) would have stopped each one. 84 rows were split by hand; the cause is inferred from link timestamps, not traced in code.
- **Noted**: 2026-11-10
- **Update (2026-12-10)**: The match step (`scripts/auto_match_unknown_opponents.py`) no longer proposes a GotSport id for a team that has played a scored game this season under another GotSport id (`src/utils/second_squad_guard.py`); the refused id leaves the step as `no_match`, so discovery can give it its own team. It covers the check asked for here when the two records met this season in a scored GotSport game, since an id on the row then has a game this season. A meeting before Aug 1, or an unscored fixture, is not covered: in August a candidate whose only meeting with the row was last spring still links when the row has no scored game yet this season. `scripts/audit_second_squad_links.py` replays the rule as of each past link's date: of 694 automatic second-id GotSport links since 2026-08-01 it blocks 314, including 189 of the 234 whose two ids later played different opponents on one day; all 45 it misses were made before any other GotSport id on the team had a scored game that season, 39 of them in August and September.
- **Refs**: branch `fix/unknown-opponent-second-squad-guard`

### Find what links a second GotSport id onto an existing team, fusing two squads

- **Status**: done
- **Type**: investigate
- **Category**: reliability
- **Where**: approved `team_alias_map` writers for GotSport — `GameHistoryMatcher._match_team` fuzzy auto-approve (`src/models/game_matcher.py`), `scripts/apply_unknown_opponent_matches.py`, and whatever bulk job ran in March 2026
- **Why**: A read-only scan on 2026-11-18 found 181 rows whose GotSport ids both played on 2+ days this season at different events; GotSport's own team_details named every pair as two squads, and 156 were split that day (`splitting-fused-provider-ids`). Of the 226 extra ids, 143 aliases were created in bursts on 2026-03-05/06 and 03-16/18 and about 20 since August; none has a `team_link_audit` row, so none came through the website. `match_method` is rewritten to `direct_id`, so the alias cannot say which writer made it. Related: the self-play entry above, which suspects the same cause.
- **Noted**: 2026-11-18
- **Update (2026-12-10)**: Since 2026-08-01 the writer is the unknown-opponent job: of the 694 automatic second-id GotSport links still marked `fuzzy_auto` (`scripts/maintain_gotsport_direct_id_aliases.py` rewrites such aliases to `direct_id` when it runs), 686 carry confidence 1.0, the payload its write step (`scripts/apply_unknown_opponent_matches.py`) and the dashboard's Approve & Link button both store (the match step's own `--execute` also stores 1.0 for a perfect score), and their creation times line up with the job's run times. The other 8 are below 1.0 and none has the two ids on different opponents on one day. The bursts of 2026-03-05/06 and 03-16/18 (143 of the 226 ids) fall before that window and stay unattributed. The job's match step now refuses such a link when another GotSport id on the team already has a scored game this season (314 of the 694 in the replay); `scripts/audit_second_squad_links.py` is the measurement.
- **Refs**: branch `fix/unknown-opponent-second-squad-guard`

### Pass `--exports-dir` and `--actor` through the archive split

- **ID**: IMP-309
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/skills/reconcile-gotsport/scripts/archive_split.py` `run_tool` and its three calls, to `reassign_games_between_teams.py`, `apply_team_fields.py` and `scripts/fix_band_cohorts.py --apply`
- **Why**: All three now take `--exports-dir`, and `apply_team_fields.py` and `fix_band_cohorts.py` also take `--actor`, but the split passes none of them, so a split run always logs to `data/exports` under the default actor, outside the run store the cleanup loop reads.
- **Noted**: 2026-10-10
- **Refs**: branch `feat/reused-ids-age-lane-holds`: `archive_split.py apply` now refuses every plan, and `run_tool` is deleted

### Make the archive split's relabel line report what the apply did

- **ID**: IMP-326
- **Status**: dropped
- **Type**: direct
- **Category**: reliability
- **Where**: `.claude/skills/reconcile-gotsport/scripts/archive_split.py` `apply`, the `relabel:` print after `run_tool([... "fix_band_cohorts.py", "--apply", ...])`
- **Why**: It prints `relabel: <log>` whatever the apply did, so the per-record line and the run log's `relabel_log` read as a relabel even when the apply's guarded write matched nothing (the team moved since the plan, say). By then the games have moved and the record is renamed, so an unwritten relabel leaves a half-finished split that reads as complete. (A record the owner decided on is skipped before any step.) Read the result from the apply log, or print the apply's updated and held counts.
- **Noted**: 2026-10-11
- **Refs**: branch `feat/reused-ids-age-lane-holds`: `archive_split.py apply` now refuses every plan, and its relabel step is deleted

### Log held rows in a pilot apply too

- **ID**: IMP-327
- **Status**: done
- **Type**: direct
- **Category**: reliability
- **Where**: `scripts/fix_band_cohorts.py` `apply_plan`, `todo = writable + ([] if limit is not None else sorted(held, ...))`
- **Why**: With `--limit`, every held row (owner decisions and name contradictions alike) is left out of the apply log, so a pilot's log cannot show which teams were held or why. The full run logs them; a pilot should too, without counting them against the limit.
- **Noted**: 2026-10-11
- **Refs**: branch `feat/reused-ids-age-lane-holds`
