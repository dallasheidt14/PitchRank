---
name: scraper-patterns
description: "Web scraping patterns for PitchRank - rate limits, error handling, existing scraper conventions, per-provider endpoint quirks, and team-name parsing for provider matchers. Use when writing or debugging a scraper, adding a provider, building a provider matcher's fuzzy gates, or resolving provider review-queue items by hand."
---

# Scraper Patterns Skill for PitchRank

You are working on PitchRank's web scrapers. Follow these patterns to match existing code.

## Rate Limiting (CRITICAL)

### GotSport Limits

Do not copy numbers from here or from any other doc. Every knob is an env
override — `GOTSPORT_DELAY_MIN`, `GOTSPORT_DELAY_MAX`, `GOTSPORT_MAX_RETRIES`,
`GOTSPORT_TIMEOUT`, `GOTSPORT_RETRY_DELAY` — and the two classes in
`src/scrapers/gotsport.py` deliberately default differently: `GotSportScraper`
(team API, polite) and `GotsportScraper` (event scraping, aggressive). Read the
constructor you are subclassing, then the workflow that runs it — the scrape
workflows override the delay pair inline, and most of them the retry count and
timeout too. None sets `GOTSPORT_RETRY_DELAY`, and no env template carries any
of them, so in CI the constructor default is the only value that knob has.

### Delay Pattern
```python
import random
import time

class MyScraper(BaseScraper):
    def _delay(self) -> None:
        """Random spacing so requests stay under the provider's rate limit."""
        if self.delay_min > 0 or self.delay_max > 0:
            time.sleep(random.uniform(self.delay_min, self.delay_max))

    def scrape_all(self, teams):
        # Use between EVERY request
        for team in teams:
            data = self.scrape_team(team)
            self._delay()  # Always delay
```

### NEVER Bypass Limits
```python
# BAD - No delay
for team in teams:
    scrape_team(team)  # Will get IP banned

# BAD - Fixed delay (bursts line up with other workers and trip the limiter)
time.sleep(1.0)

# GOOD - Random delay across the range this scraper was configured with
time.sleep(random.uniform(self.delay_min, self.delay_max))
```

## CloudFront WAF (gotsport)

GotSport fronted `system.gotsport.com/api/v1/*` with a CloudFront WAF (per-IP
burst rate limiter) circa 2026-05-01. A tripped IP returns **HTTP 403 with
`Server: CloudFront`** and a CloudFront-branded HTML error body — distinct from
a real "team not found" which is `HTTP 404` with `Server: nginx` and JSON body
`{"error":"Team Not Found"}`. Lockout persists for multiple minutes; fresh
sessions and cookies don't help.

Coordination: the module-level `WAFBreaker` singleton in
`src/scrapers/gotsport.py` detects the 403+CloudFront combination via
`_is_cloudfront_waf_block`, then opens the breaker. All concurrent workers
sharing the scraper pause on the `WAFBreaker._async_event` (orchestrator) and
`WAFBreaker.wait_if_open_sync` (per-thread retry loop) until a `threading.Timer`
fires `_resume()`. A second trip in the same run raises `WAFBlockedError`,
which the orchestrator catches and exits with code 2.

Cooldown defaults to 300 s (`_WAF_COOLDOWN_DEFAULT`), overridable via
`GOTSPORT_WAF_COOLDOWN_SEC`.

CLI default `--concurrency` is **5** for residential IPs in
`scripts/scrape_games.py`. CI picks concurrency adaptively in
`.github/workflows/scrape-games.yml`: **8 per shard** with ZenRows, **10** for direct
requests (20 was rolled back after a 97% WAF error rate).
Do not raise the local default without re-measuring the sustained rate — empirically
~15 req/s sustained from one IP trips the WAF (measured 2026-05-18). Back off when it
trips; do not route around it.

## Sequential Walks on `team_details`

A plain `requests.Session` loop — no ZenRows, no concurrency — is its own rate regime: egress
is a single direct IP rather than proxied residential, so the concurrency defaults and the
`WAFBreaker` machinery above do not apply. `scripts/reconcile_teams_with_gotsport.py` walks
this way.

**Pace at a fixed 3 s.** The fixed-delay warning under Rate Limiting guards against several
workers lining their bursts up; one process has no one to line up with, so a constant sleep is
correct here. Measured across every US state, 2026-09-09 to 2026-09-16: 3 s carried ~166,000
calls with near-zero failed lookups; 2 s degraded before it failed, chunk time climbing from 19
to 38 minutes at a constant setting and then blocking; 1.5 s blocked hard after ~9,000 calls.
Budget `delay + ~0.35 s` per **call** — ~1,075 calls/hour at 3 s, and ~1,250 teams/hour, since
~85% of teams carry a resolvable alias and the rest cost no request. Raise the delay when chunk
times drift upward rather than lowering it.

**A short one-off loop needs the same pace.** On 2026-11-08 a curl loop on this endpoint, one
process and one IP, sleeping 0.6 s per call got 403s after saving 233 answers. Resumed a minute or
two after it stopped, with a 2.5 s sleep, it read 998 more with no 403, too few calls to show 2.5 s
holds at the volumes above. Save each 200 and 404 so a tripped run resumes, and never save a 403.

**Separate a provider block from a local network outage before reacting.**
`TeamDetailsResolver` collapses a WAF 403, a timeout and a DNS failure into `{}` alike, and
`reconcile_teams_with_gotsport.py` stops after `--abort-after` (default 10) consecutive
**failed** lookups with **exit code 75**. A 404 is the origin answering and clears the streak,
so an abort means nothing answered — not that ten teams were missing. Resolve one id the
current slice already answered for, through `src/utils/gotsport_team_details.TeamDetailsResolver`,
and read the result:

- **Reachable** — a real block. Wait out a cooldown (300 s, the documented WAF default) and add
  a second to the delay.
- **Unreachable** — the network. Retry in a few minutes at the same pace, and spend none of the
  `--abort-after` allowance on it.

**Walk a large population in chunks, and record each chunk's offset and exit code.** No script
in the repo emits such a log, so a driver has to write one. 500 rows per chunk (`--limit`'s
default); resume from the last recorded chunk, where exit 0 advances to the next offset and
anything else redoes the same one, since an aborted chunk examined only part of its slice.
`fetch_target_teams` sorts on the immutable `team_id_master`, so the window cannot re-sort
between runs even after the walk renames teams. *Checkpointing* below covers the same job for
the scraper classes; this endpoint's response is described under *Team details payload
contract*.

## ZenRows Tiers and Routing

Credit tiers: base request 1, `js_render` 5, `premium_proxy` 10, both 25. The scrapers default
to `premium_proxy=true, js_render=false`, so every proxied GotSport API call costs **10
credits**. Measured three times on 2026-09-03 against the live API, the same
`/api/v1/teams/{id}/matches` fetch costs **1 credit** on default params. `mode: 'auto'` is worse
than either — it escalates on failure and billed 25 credits for one dead team id.

**Treat the cheap tier as unproven at volume.** Those 1-credit measurements come from 10- and
11-URL probes, and the operator reports that running with ZenRows off entirely usually trips the
CloudFront WAF, which is why `use_zenrows` stays on. Whether datacenter IPs survive a few
thousand URLs is open; residential is the known-good configuration. Recommend the cheap tier
only alongside volume evidence.

**A 422 under `wait_for` is not a bot block, even on every attempt.** With `js_render`, ZenRows
answers 422 whenever the selector never appears, and ordinary GotSport pages do that. On a live
one-division dry run of event 55368 (2026-09-23), the event page failed twice before loading,
one team page once, and one team page on all three attempts while every other page loaded.
Keep a walk going on "422 on every attempt": detect a block from a challenge body, or from
failures across several different pages, since one page's attempts cannot tell the two apart.
`make_zenrows_fetcher` in `src/tournaments/gotsport_event_roster.py` retries a 422, then raises
an ordinary `RuntimeError`. A team or division page is then recorded as unreadable; an event
landing page that exhausts its attempts ends the walk.

**Inside `GotSportScraper.scrape_team_games`, only the match-list call routes through
ZenRows.** `_extract_club_name` (`src/scrapers/gotsport.py:638`) and
`_fetch_club_name_for_team_id` (`:797`) both use `self.session` directly, so 1–31 requests per
team leave the runner's IP sequentially, inside the parse loop. `drain_queue.py` at concurrency
20 measured 0.45–1.6 teams/sec with **zero** WAF or CloudFront hits in the slowest run — those
runs are latency-bound, not block-bound, and work that only speeds up the match-list call
addresses the smaller half. The event-scraping class is not affected: `_subpage_fetcher`
(`:3427`) and the API resolver both route through ZenRows already.

### Keep the key out of errors and logs

**Send every request to `ENDPOINT` (`https://api.zenrows.com/v1/`) through
`_redacted_zenrows_get(session, params, *, timeout)` in `src/scrapers/_zenrows.py`.** The key rides in
the query string: `requests` quotes the percent-encoded path and query in a request error and the full
URL in `raise_for_status()`'s HTTPError, and urllib3 logs the keyed URL itself before the caller sees
anything (WARNING on a connection-error retry and on a reply whose headers it cannot parse, DEBUG on
every request). The helper re-raises the same exception type with the key stripped and strips it from
`response.url`, so callers' `except` branches still match and a later `raise_for_status()` is safe.
GitHub's log masking cannot reach the error text the drainer stores in `scrape_requests.error_message`
or a file written under `reports/`.

**Import `src/scrapers/_zenrows.py` in any process that sends to `ENDPOINT`.** Importing it attaches
the key filter to each urllib3 logger already loaded. Keep the filter on each logger rather than on the
parent `urllib3` logger, whose filter never sees its children's records. The one sender that skips the
helper is `_fetch_once` in `src/tournaments/gotsport_event_roster.py`: it redacts with its own
`redact_secret` and imports `ENDPOINT` from `_zenrows`, which is what attaches the filter.
`tests/unit/test_zenrows_key_stays_out_of_scrape_errors.py` fails on any other sender under `src/` or
`scripts/`.

**A status a session retries reaches the caller as `RetryError`, not a response**: one in its
`status_forcelist`, or a 413, 429 or 503 carrying `Retry-After`. `GotSportScraper`'s session lists 429,
500, 502, 503 and 504; `GotsportScraper.render_session` lists none. Give a status-code test double a
status no session retries, such as 422.

### ZenRows Batch API

Base `https://async.api.zenrows.com/v1`, header `X-API-Key`.

**Three sources, in this order: a live capture of the deployed service, then the
schema, then the prose.** Read the vendor OpenAPI schema — docs/openapi.yaml in the
GitHub repository `ZenRows/zenrows-python-sdk`, 2026-09-03 — which corrected four prose
claims that each fail only on a paid run. But a capture from the running service
outranks it in turn for anything operational: the
schema says a result link lasts 24 hours and the observed one carried
`X-Amz-Expires=7200`, and plans built on the longer figure silently lose bodies.

**Submissions cap at 1,000 tasks.** `maxItems: 1000` on both `SubmitJobRequest.tasks`
and `AddTasksRequest.tasks`; the prose says 10,000.

- ≤1,000 tasks: `POST /jobs` with `status:'closed'`, tasks inline.
- Above that: `POST /jobs` with `status:'open'` → `POST /jobs/{id}/tasks` in ≤1,000 batches →
  `POST /jobs/{id}/close`. An **open run fetches immediately** rather than waiting for the close,
  so later chunks stream in while earlier ones are in flight; `last_batch_received` stays false
  until close. One job means one `run_id` and one cumulative spend.

**The poll response is a run; a create response is a job.** `GET /jobs/{id}/runs/{run_id}`
answers with `status` and `stats` at the root. Only a create nests the run under
`latest_run` — and a create's own root `status` is the *job's* (`open`/`closed`), so a
reader that accepts either shape files a job status as a run status.

**`stats.spend` is an object**, carrying an integer `credits` and a currency `cost`.
Reporting it whole prints a dict where an operator expects a number.

**`POST /jobs/{id}/stop` answers 409 once the run is already terminal.** Re-read the run
and treat it as terminal rather than as a failure; the vendor documents one meaning for
that status and never enumerates its `code` values, so the run's own status is the
discriminator. `POST /jobs/{id}/close` behaves the same way on an already-closed job.

**Settle on the run's counter, never on result rows.** `RunStats` requires `total`,
`completed`, `successful` and `failed`, with `completed` defined as `successful + failed`.
A `TaskResult` row exists from task creation and carries a `pending` status, so counting
rows counts work that has not happened. After a stop the counter cannot reach `total` at
all: `stopJob` leaves pending tasks "as-is — not re-queued, not synchronously failed", and
`RunStatus.stopped` *means* `completed < total`. Wait for `completed` to stop advancing,
under a cap — the counter going quiet is the signal, and the cap is what stops a stalled
run waiting forever.

**`Idempotency-Key` is declared on `submitJob` and `rerunJob` only.** `addTasks` takes no
such parameter and offers no dedupe, so replaying a lost add-tasks response appends the
chunk again and bills every task in it twice. Send the key on job creation, reuse it on an
unknown outcome, and rotate it on an explicit 503.

**Send add-tasks once, and read its rejections narrowly.** A 409 or a 429 there means the
chunk was refused rather than taken, so both are safe to repeat — the documented cause of
that 409 is ingestion still in progress. Everything else leaves the outcome unknown and
must not be replayed. **A create's 409 is a different animal**: it is a conflict, not a job
to adopt. The `Problem` envelope defines no job id, a genuine same-body replay returns the
original 2xx instead, and no endpoint looks a job up by key — so a job that may exist is
found through `GET /jobs` or the dashboard.

**`result_url` comes in two forms.** A presigned link, which must not carry the
credential, or a relative `/v1/jobs/<id>/runs/<run>/tasks/<tid>/content` path, which
requires `X-API-Key`. That path already includes `/v1`, so appending it to a base that ends
in `/v1` yields `/v1/v1/...` and a per-task 404 — `urljoin` handles it. Attach the
credential per request rather than as a session default, and set `allow_redirects=False`
so each hop is authorised on its own origin: `requests` strips only `Authorization` when a
redirect changes host and carries a custom header verbatim, so a key attached to the
content endpoint would otherwise follow a 302 to whatever storage host it names.

**Bodies are raw JSON even though a result row's `type` field reports `html`.** Separately,
the body response's own `Content-Type` carries no charset, which is what drives `requests`
to ISO-8859-1: `response.text` then mojibakes every accented name while still parsing
cleanly. Parse the bytes — `json.loads(response.content)`.

**Results are cursor-paginated** at `GET /jobs/{id}/runs/{run_id}/results` →
`{results, next_cursor}`; follow the cursor until it is absent, and stop if a page returns
the one just used.

**Statuses, and what each obliges.** `RunStatus` is exactly `running`, `pending`,
`completed`, `stopped`, `failed`, `deleted`; `failed` is an account-level fault
(insufficient credits, inactive subscription) carrying a `failure_reason`, so it must
reach the operator as a failure rather than as an empty but successful sweep. `TaskStatus`
is `pending`, `processing`, `successful`, `failed`. `result_url` and `error` are exclusive
across the two *terminal* states only — a non-terminal row has neither — so read per-task
outcome from `status`. The run-level `failure_reasons` is a rollup that cannot identify
which task failed; its buckets are `bad_target` (bad host, 404, 410, too large) and
`blocked` (anti-bot denials). No per-task code means "target returned 403" — `RESP002` is
404-specific, `AUTH009`/`BLK0001` are ZenRows-side.

**`ScraperParams` rejects an unknown key with `400 invalid_argument`**, and lists
`premium_proxy` and `proxy_country` among the supported ones, so a typo fails the
submission rather than silently billing the other tier.

**`TaskInput.external_id`**: `maxLength: 128`, pattern `^[A-Za-z0-9._-]+$`. Match it with
`re.fullmatch` — Python's `$` admits a trailing newline that the vendor's ECMA pattern
rejects, and one bad id fails the whole chunk.

## GotSport Endpoint Quirks

### Team details payload contract

`https://system.gotsport.com/api/v1/team_ranking_data/team_details?team_id=<id>`

Verified live 2026-08-30 across 32 samples. The response holds exactly:

```
id, name, club_name, city_state_country, website_url, login_url,
primary_coach_name, coach_names, primary_manager_name, manager_names,
team_logo_url_full, image, team_association, display_gender, display_age_group
```

There is **no `full_name`, `state`, `age` or `gender` key**. Reading those four returns `""`
on every call and never raises, so the failure is silent and the caller falls through to
whatever fallback it has. Seven hand-copied resolvers in `scripts/` read the wrong set; the
symptom was discovered teams inheriting their opponent's cohort and state.

- `team_association` is a registration body, not a postal code. Map it with
  `src/utils/team_association_map.to_state_code` — `CAN` is California North, not Canada.
- `display_age_group` is a label, not a number: `Open` for adult teams, `U8`/`U9` for cohorts
  PitchRank does not board, `U18` and `U20` for the u19 board (`U19` itself appeared in none
  of the 32 samples), and `U21` for aged-out 2006 teams. Normalize with
  `src/utils/age_group.normalize_age_group`, which folds both boundary ages into u19.
- `display_gender` is `Male` or `Female`, and `Coed` for some young teams and for many English youth
  clubs (seen in the 2026-11-09 and 2026-11-10 unknown-opponent exports, not in the 32 samples above),
  so a burst of Coed records usually tracks a scrape of young or English teams rather than a code
  change. Coed is an answer, not one gender: `TeamDetailsResolver.resolve()` (through `_gender`) and
  `src/utils/team_gender.stored_gender` return `None` for it, and the resolver keeps no raw copy, so a
  reader must test the raw `display_gender` for Coed before that `None` hides it. PitchRank does not
  rank coed teams (owner, 2026-11-10): `scripts/due_diligence_unknown_opponents.py` holds any record
  whose export value, carried as `unknown_provider_gender`, is Coed — as `gender_check` `"coed"`,
  whatever its other gender readings — and `scripts/discover_teams_from_opponents.py` creates a coed
  team already in `team_ranking_exclusions` and does not queue it for a scrape, though the scheduled
  enqueue sweeps still can.
- A missing id answers **HTTP 404** with a valid JSON body (`{"message": "Can not find team"}`).
  Without `raise_for_status()` that body parses into an all-empty dict that looks like a real
  team with no metadata. A 404 is a permanent answer worth caching; a 403 WAF block is not.

### Schedule pages

GotSport event pages expose three different schedule URLs with very different
contents. Pick the right one for the event type, or you will silently miss
games.

### Per-group page (`/schedules?group={X}`)

- One big match table per page, columns: `Match # | Time | Home Team | Results | Away Team | Location | Division`.
- Tournament-style events: shows played + upcoming. Parser-friendly. Default walk target.
- League/season events (NPL, CCL, ECNL season brackets): shows **upcoming fixtures only**. Played history is NOT here. The "Results" column is `-` for every visible row.

### Per-group results page (`/results?group={X}`)

- Round-robin standings matrix (NxN team grid). Cells contain `2-0`, `3-1`, `-`, etc.
- **No per-game dates, no venues, no match IDs** — useless to the existing `_parse_games_from_schedule_page` parser.
- Do not try to add this as a parser target.
- `{X}` is the page's own group id. The payload's `schedule_id` field (not the match `id`) is a
  different number: passed as `group` it opened another event's division (verified 2026-11-09,
  event 54028). This page loaded without a CAPTCHA while that event's main and schedule pages
  redirected to `verify_captchas`.

### Per-team page (`/schedules?team={REGISTRATION_ID}`)

- One `<table>` per match for the team's full event schedule (past + future).
- Same 7-column layout as the per-group page, so the existing parser handles each table without changes.
- **Required for league/season events** — this is the only endpoint that surfaces played history with real dates.
- **Must use the registration ID, not the API team ID.** `/schedules?team={api_id}` redirects to `home.gotsport.com/login/`. Registration IDs come from the `team={\d+}` query param in per-group page hrefs (also accumulated in `api_team_id_cache` after the per-group walk).
- **No longer exposes `rankings.gotsport.com/teams/{api_id}` or `system.gotsport.com/teams/{api_id}` anchor links** as of 2026-05-01. The legacy HTML-scraping strategies in `_resolve_api_team_id_from_event_page` (rankings link parse, `/teams/{id}` link parse, JS `team_id` parse) are dead — the only team-id-bearing link on the page is `/matches_export?team={reg_id}`, which is the registration ID, not the API ID. Use the JSON API instead (next subsection).

### API endpoint (`/api/v1/teams/{id}/matches?past=true`)

- Source of truth for canonical team_id resolution. **Not CAPTCHA-protected** (verified 2026-05-01) even on events whose HTML pages are CAPTCHA-gated.
- Status-based classifier:
  - `200` + non-empty list → `{id}` is a valid API team ID. Each match has `homeTeam.team_id` (canonical), `home_team_reg_id` (per-event registration), and the away mirrors. Match the queried `{id}` against `home_team_reg_id` / `away_team_reg_id` to pick the right canonical `team_id`.
  - `200` + non-empty list with NO self-match → conservatively treat as unresolved. Promoting `{id}` would risk re-injecting a registration ID into `team_alias_map` as if it were canonical.
  - `200` + empty list → ambiguous (brand-new team, or stale id). Treat as unresolved.
  - `404` → `{id}` is a registration ID, not an API team ID. Deterministic.
- Resolver lives at `src/scrapers/gotsport.py:_resolve_api_team_id_from_event_page` and routes through the module-level `_zenrows_get` helper. It sends `js_render=false` since this is a JSON endpoint, but also `premium_proxy=true` (`gotsport.py:1033-1038`), so it bills at the premium-proxy tier — see the ZenRows section above for what that costs.
- Each match's `id` is GotSport's own per-game id, the only field that tells two same-day meetings
  of one pair apart. The same match carries the same `id` in both teams' lists (verified 2026-10-31
  on a pool game and final between two teams), so either team's scrape gives a meeting the same uid.
  The team scraper sends it as `schedule_id` only on repeat-day games
  (`GotSportScraper._repeat_day_match_ids`), so every other GotSport game keeps the uid it is already
  stored under.
- `GotSportScraper.scrape_team_games` fetches every page before it applies its 30-match cap and its
  `since_date` cutoff. A decision that needs the team's whole schedule belongs before the cap,
  over the full `matches` list.
- `past=true` returns every match dated today or earlier, scored or not; future fixtures need a
  login (verified 2026-11-09).
- A match has no structured status field (`comments` `[]`, `activity_type` and `quality` null).
  `description` is free text that some events use for the reason or a move
  (`Away team does not have enough players (ML)`, `9/20 rain out ER`), and the scraper drops it.
- GotSport records some matches that were not played as plain 3-0 or 0-3 results. Two shapes are
  recognisable: a team's whole league slate on one date, often a placeholder such as the season's
  first day, with no `venue_id` or `pitch_id`; or a score entered weeks before kickoff while the
  fixture keeps its booked venue, so a venue does not show a game was played. Of 240 GotSport 3-0s
  saved more than a day before their date in the year to 2026-11-09, 206 were saved before
  2026-10-01, when the team feed stopped returning future fixtures. A forfeit recorded after its date, where the team played its other
  games, looks like a real 3-0. `scripts/exclude_unplayed_forfeit_games.py` hides the two
  recognisable shapes and their copies.
- GotSport moves matches between dates, and each move reaches the importer as a new date, so a new
  row. In every case checked a moved match kept its home team, while the return leg of a
  home-and-away pair swaps it.

### HTML-CAPTCHA failure vs API-resolution failure

These are different failure modes with different telemetry surfaces:

- **HTML CAPTCHA** (event main page, per-team schedule page): `_fetch_event_page` raises `EventCaptchaGatedError` and `_write_captcha_artifact` writes `reports/<event_key>/intake/captcha_challenge.json`. Operators can replay these via a future CAPTCHA-solver integration.
- **API resolution failure** (4xx/5xx/timeout from `_resolve_api_team_id_from_event_page`): the resolver returns `None`, the parser drops the row, and `scrape_games_from_schedule_pages` increments `self._last_resolution_metrics["dropped_unresolved"]`. The per-event summary JSON (`data/raw/new_events_*_summary.json`) carries `teams_resolved` / `teams_unresolved` / `games_dropped_unresolved`. **No `captcha_challenge.json` is written for API failures** — the API isn't CAPTCHA-protected, so non-200 means a different class of failure (registration ID, gotsport API outage, ZenRows budget exhausted). Look at `_last_resolution_metrics["dropped_unresolved"]` and the workflow logs, not at `reports/<event_key>/intake/`.

### Walking pattern in `scrape_games_from_schedule_pages`

1. Per-group walk first (always — populates `api_team_id_cache` keyed by reg_id).
2. Per-team walk second, iterating `api_team_id_cache.keys()` and calling the same parser.
3. Validator dedup (`provider:date:sorted_team_ids`) collapses the home/away duplicates.
4. Disable per-team walk with `GOTSPORT_SKIP_PER_TEAM_WALK=1`. Cap with `GOTSPORT_MAX_TEAM_PAGES` (default 200).

### Tournament vs season-event runtime

Per-team walk roughly 5x's the HTTP request count vs per-group walk alone (~96 team pages vs ~20 group pages for a typical event). Stays well under the 3-hour workflow timeout but will exceed the `GOTSPORT_EVENT_TIMEOUT=240s` warn-only threshold for some events.

### Silent type traps at the parser boundary

Five adjacent seams disagree about how a team id is typed, and every one fails without raising:

- `_parse_api_match` (`gotsport.py:664`) takes `team_id: int` and matches by strict equality
  against the payload's integer at `:675`. A string id matches nothing, so the team yields
  **zero games and no error**. Its `since_date` is a `date` with no default; a raw timestamp
  raises a `TypeError` the method catches, returning `None`.
- `_game_data_to_dict` (`:845`) takes `team_id: str`, and `src/scrapers/base.py:52` emits
  `"team_id": str(team_id)` — game rows carry the **provider** id as text.
- `club_cache` (`:334`) is string-keyed behind an exact `in` test at `:809`. An integer key
  misses and falls through to a direct `self.session.get`.
- `_finalize_queue_items` (`scripts/drain_queue.py:365`) indexes by **`team_id_master`**, not the
  provider id.
- `str(obj.get("<id key>", ""))` turns a present `null` into the string **`"None"`**, because
  the default fills only a missing key. `"None"` is truthy, so any truthiness test reads it as a
  real id. An approved alias keyed on it attaches every game carrying it from that provider to
  one team; GotSport's did, for thousands of games.
  - Read the raw value through `clean_provider_id` (`src/utils/provider_ids.py`), which maps
    `None`, `"None"`, `"null"` and blanks to `""`, and test later with `is_blank_provider_id`.
    The importer, matcher and admin link routes all refuse a blank id by that definition.
  - `str(v) if v else ""` (`src/scrapers/sincsports.py:427`) handles a real `null` but passes
    an id that is already the string `"None"`.
  - `src/scrapers/template.py:202`, the starting point for new scrapers, still carries the unsafe form.
  - Pin it with a fixture whose id is `null` and assert the parsed id is `""`. A game count
    cannot see this trap.

`src/scrapers/base.py:28-40` is the canonical pattern for the split: provider id for scraping and
for the game dict, master id for `_get_last_scrape_date` and `_log_team_scrape`. Carry both ids
per team, and verify a change here by asserting a **non-zero game count** — asserting that
nothing raised passes while the parser silently returns nothing.

## TGS Endpoint Quirks

### The API host is AthleteOne, not Total Global Sports

Call TGS at `https://api.athleteone.com/api` — the `BASE` constant in
`scripts/scrape_tgs_event.py`. TGS migrated to AthleteOne;
`public.totalglobalsports.com` is only the human-facing site and the value stored in
`games.source_url`, and `providers.base_url` still records it, so both point at the
wrong host for API work.

Requesting an API path on the public host returns **HTTP 200 with HTML**, so the call
fails at `json()` rather than as a clean 404 and reads like a WAF block. Check the host
before investigating a block.

### Event details payload contract

`{BASE}/Event/get-event-details-by-eventID/{event_id}` — verified live across three
events. Under `data`, the fields worth reading:

```
eventID, name, eventTypeID, eventSubTypeID, stateCode, stateID,
city, address, zip, country, countryID, startDate, endDate
```

`eventTypeID` is 1 for a tournament and 2 for a league — the only way to tell them apart,
and it exists nowhere in the database. `stateCode` is **where the event was held**, so it
is a travel signal: use it to gate or cross-check, never as a team's own state. Canadian
events return a province (`ON`, `BC`), not a US state.

`scrape_tgs_event.get_event_details` already fetches this payload on every event and keeps
only `name`, so the other fields cost no extra request.

### Finding the newest event id

TGS creates events well before they are played: on 2026-11-11 id 4511 already held an event dated
August 2027. An id with no event still answers `get-event-details-by-eventID` with HTTP 200 and an
empty `data.name`, so binary-search on a present name for the newest id. When the finalize job's
"Dispatch next chain link" step fails with "TGS events with games now reach the final chain link",
add a link that reaches past the newest id. The links are that step's `case` arms, and
`tests/unit/test_tgs_workflow_chain.py` pins them.

### TGS `schedule_id` is a division, not a game

`scrape_tgs_event.py` writes the flight's division id as `schedule_id` on every TGS row
(in `normalize_api_game`), and the CSV loaders keep it. For the rematch providers, Affinity GA, and GotSport and
SincSports repeat days, the same field names one game. So a rule keyed on "this row has a `schedule_id`" catches every
TGS row. Gate any such rule on the provider set where the field names a game
(`SCHEDULE_ID_SUFFIX_PROVIDERS` in `src/models/game_matcher.py`). Left ungated, it switches off
every TGS score correction. A TGS test fixture must carry a `schedule_id` the way real rows do, or
the tests cannot see that.

### Flights, games, and undated games

List an event's flights from `{BASE}/Event/get-event-schedule-or-standings/{event_id}`:
`data.boysDivAndFlightList` and `girlsDivAndFlightList` hold the divisions, each with a
`flightList`. `get-public-event-nav-settings-by-eventID` returns only the site's menu items.
A flight's games come from `{BASE}/Event/get-schedules-by-flight/{event_id}/{flight_id}/0`.
`process_single_flight` also calls `{BASE}/Event/get-flight-division-by-flightID/{flight_id}` for each
flight, and the importer keeps that call: `extract_gender` reads its `divisionGender`, which game rows
lack. A read-only pass over a whole season can skip it, since each game row carries its `division`
name; without it and with 5 threads, all 166 events of 2026-27 read in about 8 minutes with no failures
(December 2026).

Finished events stay readable: `scrape_event` reads only flights with `hasActiveSchedule` true, and TGS
keeps it true on finished events (event 3967, from Sep 2025, had 20 of 20 flights active on
2026-12-15). So when every chain link succeeds, the weekly chain re-reads every old event in its range,
and a game not yet played or held one week is offered again the next. Undated games and flights skipped
for a pre-cutover U-age label are skipped again every week.

A game's `gameDate` is `null` or `"0001-01-01T00:00:00"` when TGS holds no date for it, and
**played and forfeited games carry both** (verified live 2026-10-12: event 3866 flight 32768
has 104 scored, null-dated games; event 3451 match 743276 is scored 1-2 and event 3906 match
876619 is a 3-0 forfeit, both dated 0001-01-01). Treat both as "no date", never as a game
date: taken as its flight's first game, a 0001-01-01 game made a current-season U-age flight
look pre-cutover and skipped the whole flight, which is why `u_label_season` drops
`UNDATED_GAME_DATE`. `process_single_flight` leaves undated games out of the CSV and counts
them in the flight's status line (`+N undated skipped`), so their results never reach `games`.
The owner chose that over dating them to the event's first day (2026-10-12): the undated
games found then all came from 2025 tournaments too old to rank.

### One TGS game across rows

Each game is two CSV rows, one per side, and the CSV carries no TGS match id (`schedule_id` is the
flight, above). Key a CSV game by its date, the sorted pair of team ids, and the score oriented to
that sorted pair, so both rows of one game give the same key:

- **Same-day rematch.** One pair can meet twice on one day in one flight with different scores:
  event 4160 on 2026-08-16 had a pair play 2-2 at 13:00 and 1-4 at 15:30, so date and pair alone
  merge two games. The CSV's `game_time` tells them apart, but the import drops it, and TGS is
  outside `SCHEDULE_ID_SUFFIX_PROVIDERS`, so the importer keys both games on date and pair and
  stores only one of them.
- **Two events.** A game can be listed under two event ids: 3 of 49,336 scored games in chain
  links 4151-4300 and 4301-4600, read 2026-12-15. De-duplicate across events by that key, not per
  event.
- **Finding the stored copy.** In `games`, match the date and the pair (`home_provider_id` and
  `away_provider_id`, either order), and use the score only to choose among several copies: the
  importer's score correction and `reconcile_tgs_scores.py` both rewrite a stored score through
  `apply_game_correction`.

### Creating TGS teams

`scripts/extract_and_import_tgs_teams.py` decides every new TGS team, once per chain link over
every shard's CSV (the workflow's `match-teams` job), before the import runs. `TGSGameMatcher`
at import only finds a team by its TGS id; it never links by name or creates a team, so a manual
TGS import needs this step run over its CSV first.

- **Link by name only to a team carrying no TGS id** (owner, 2026-11-11): no approved TGS alias
  names it, it did not begin as a TGS row, and neither was merged into it. A claimed team wins a
  score tie, so the refusal cannot be dodged by an equal twin, and a team two new ids both want
  goes to neither. The candidate search reads live rows only, skips a wrong birth year, and reads
  the whole age group in a fixed order when the club names no candidate.
- **Age from the team's own name** (`scrape_tgs_event.name_age_group`, through `read_label`, into
  the CSV's `team_name_age`/`opponent_name_age`). A single birth year fits two groups, and the
  flight chooses between those two only; a name stating no age takes the youngest flight the team
  played, since a team plays up and never down (owner, 2026-11-11). When its flights read the name
  as two ages that are both groups its lone birth year fits, it takes the younger, the one the team
  was seen playing at.
- **Held, not created**: a blank or placeholder id, and a team with no scored game in the scrape,
  created the week its first scored game appears (owner, 2026-11-11); a team with no name, or whose
  rows carry no gender, disagree on gender, or read its name as two ages otherwise, or give no age
  at all; an id whose own TGS row the gender guard refuses to reuse; and an id whose search or
  creation failed (outcome `error: search failed` or `error: not created`), which also fails the
  match job. The import still runs when the match job fails, so the run shows red without holding
  back anyone else's games (owner, 2026-11-12). A scored game naming one held id imports with that
  side unlinked, unless the id is blank or a placeholder, whose games the import's validator
  quarantines; a later run's import fills the side once the id has a team, unless TGS changed the
  score in between. A game whose two teams are both held is not stored at all, and every rescan
  holds them again: a lasting disagreement needs the source fixed or a person to decide.
- **Measured 2026-11-11** against the 1,138 TGS teams created since 2026-08-01 and later merged
  into GotSport teams: 505 would have linked to that team at creation, 627 would have been created,
  6 linked elsewhere (three of them the same squad's duplicate row). Read every link in the step's
  outcomes CSV (`logs/tgs_team_matches_*.csv`) before trusting a change to the scorer
  (`TGSGameMatcher._calculate_match_score`).
- **To measure a scorer change the same way**, replay each of those rows as of its creation. Search
  at the age its name states (`name_age_group(name, 2026)`, else the stored `age_group`), and count
  the surviving team as claimed only when another TGS id linked it before that row's `created_at`;
  every other candidate keeps today's claims. Sort each row into linked to the surviving team,
  linked elsewhere, or created. The merged row is deprecated, so the live-only search cannot find it.

## SincSports Schedule Pages

### Access

SincSports pages sit behind a Cloudflare challenge that answers plain `requests` on the
schedule, rankings and clubs pages with 403; the ZenRows `--via-proxy` option on the tournament
driver is untested against it. A same-origin `fetch()` from a page already open on
`soccer.sincsports.com` passes. Capture in a
real browser with `scripts/sincsports_capture_bundle.js` through the Playwright MCP
`browser_evaluate` tool, then parse offline with
`scripts/scrape_sincsports_tournament_schedule.py --from-bundle`. `browser_evaluate` rejects a
trailing semicolon after the function, and its `filename` must sit under the checkout root in a
folder that already exists. Per-team game histories are gated behind SincVIP.

Since December 2026 SincSports writes team-link URLs in `data-nav` with no `href`, on both the sched2
layout and the older `form-row game-row` one; `_link` in `src/scrapers/sincsports_schedule.py` reads
either. When one SincSports reader comes back empty, check every reader against a fresh capture, not
only the one that failed: the two layouts broke separately. A division page reading "The schedule for
this division is not available yet" is unpublished, yet `--from-bundle` reports it as "hold no games (a
challenge or error page was captured)" and refuses the whole event. Search the capture for that text
before re-capturing: a re-capture cannot help, and the event can be imported only once it posts those
divisions, or with those pages dropped from the bundle, which loses no games.

### Tournament teams: link before importing games

Game records carry no club, state or per-team age, so the game import can link a team only by
its SincSports id; an unlinked team would be created by the game importer with its team name as
its club. A `divisions` capture also saves the event's `teamlist.aspx` and, for every scheduled
team that list gives no club and state for, the team's own page header. Since December 2026 every
team list shows only Team | State (and a host can publish no list at all), so the club is on the
team page alone; the header names the club and links `sicClub.aspx?id=NC337` or `?id=NCB54`, whose
first two letters are the state. So link teams first:

1. `python scripts/discover_sincsports_via_tournament.py --from-bundle <bundle> --dry-run`, then
   again without `--dry-run`. The dry run runs the matcher and reports what it would link, create
   and hold.

   Its held table lists every team whose name settles no age or that names no club, including teams
   whose SincSports id already has an alias from an earlier import; those still import by id. Read
   what stays out from step 2's dry run, which counts unlinked teams from approved aliases, not from
   that table.

   Before the real run, take every team the dry run logs as `creating new team` and look for a
   same-named live team of its cohort with the query in *Check a roster pass's new teams for
   near-duplicates after the import* below: exact-name copies are common when the club is spelled
   differently (78 on 2026-11-30). Link a confirmed copy by hand as *Resolving provider review items
   by hand* says, first checking that no other team of the same event links to it; the matcher refuses
   that for its own links only. For each team the dry run skips as already aliased, compare the linked
   team's `gender` with the division's: a mismatch means that alias already misfiles games, so fix it
   with the splitting-fused-provider-ids skill before importing that team's games.

   After the real run, compare its created teams with the dry run's: a team the dry run linked
   but the real run created is a duplicate to merge: a real run's new rows join the candidates
   for every later team and none can be linked to (see the same-event rule under Provider
   Matcher Name Parsing), so a later team matching one gets a new row too, even where the dry
   run, which has no such rows, linked it to a stored team. Merge one with the
   `execute_team_merge` RPC, which also repoints its aliases; deleting the duplicate `teams` row
   instead has timed out. The RPC raises a JSON serialization error even when it commits, so read
   `"success": true` from the error text as `scripts/apply_vetted_team_merges.py` does.
2. `python scripts/scrape_sincsports_tournament_schedule.py --from-bundle <bundle> --dry-run`.
   It checks links by default on both `--from-bundle` and `--tid` (`--no-check-aliases` turns
   that off) and lists any team still unlinked instead of importing its games.

A team's age comes from its own name only, on both `--from-bundle` and `--tid`. A bundle reads the
name against its event's season, taken from the event's game dates; `--tid` has no game dates, so it
reads the name as this season's. The division it is listed under is never used, because teams play
up: `13U`, `9UB`, `UN16B` and `Under 12G` are U-ages, and a bare year is a birth year (`16B`,
`'10`). A U-age wins over a bare year (`14 (12U)` is U12). A name stating no age, two conflicting
U-ages or bands, or an odd year span is held for review rather than created. The SincSports team id does not
settle an age either: its digits track the age a team registered under, not its birth year.

Some clubs write the U-age as a bare number: `12G Premier` played U12 and `16G Premier` U16, yet the
age reader takes both as birth years, U15 and U11. Judge each reading against the division it is
listed under as the measuring rule closing *Reading a Provider's Age Labels* says: a reading two or
more boards older is that misread, since teams play up, never down, and check by hand each reading two
or more boards younger, which passes as a team playing up. Give a misread team the division's age
before linking (owner, 2026-11-30), or it name-links to a real birth-year team of the same club years
away. No committed script option sets it: the `AGE_FILE` override in
`data/raw/sincsports_tools_2026-11/` (gitignored, so in the main checkout only) replaces
`resolve_team_age`'s answer for the ids it lists.

`--tid` loads the page of each team its list gives no club or state for, once its age keeps it,
so no page load is spent on a team that would be dropped. It retries a 403, 422 or 429, up to
`SINCSPORTS_MAX_RETRIES` attempts in all, `SINCSPORTS_RETRY_DELAY` seconds apart: SincSports
refuses page loads at random even through ZenRows (about one in four on RUMBLEOTR, 2026-12-09),
and ZenRows answers a load it could not complete with a 422. On both paths a team that neither
the list nor its page names a club for is held, never created club-less.

Games already imported for the same event under a longer competition name are renamed in place
with a plain update of `competition`: `prevent_game_updates` lets a locked game change any column
other than its date, teams, scores, `game_uid`, `provider_id` and `is_immutable`.

The SincSports spellings (`UN16B`, `13U`, `'10`) are applied by `respell_ages` before the shared
age reader (both in `scripts/import_athletes2events_event.py`). SincSports and Tourney Central call
it; Tourney Central does because its registrants write ages as `12u` and `13U`. Before moving any name-reading rule into the shared
reader, count per provider how many stored teams it would read differently: Affinity OR's `14B`
teams sit on u12, where the SincSports reading puts them on u13.

### Layouts and paging

- `schedule.aspx` renders either the old `div.form-row.game-row` layout or the newer `sched2`
  layout. A league division opens on standings, so request `&mode=schedule` to get games.
- Both layouts show 50 games per page via `&gpage=N`. The pager (`sched-pager` or `sched2-pager`)
  links only nearby pages: a 312-game division's page 1 links pages 1–4 of 7. Take the page count
  from its "N games" total as well as its links (`parse_page_count`); trusting links alone
  truncates silently.
- A sched2 root links every division. An old-layout root links only the one it shows and lists
  the rest as `<select>` option values; the capture script reads both, while
  `parse_tournament_index` reads links only. Codes are `UxxM##` boys, `UxxF##` girls.
- Team ids are `a[data-team]` in sched2 and `teamid=` in old-layout links. Old-layout league
  pages link team names to `schedule2.aspx`, old-layout tournaments to `schedule.aspx`.

### Status and dates

- Cancelled, postponed and forfeited sched2 games carry `.sched2-gstat-off` in the venue slot
  (`Forfeit`, `Canceled - Weather`, `Blackout - Postponed`), often beside a recorded score such as
  4-0. Take status from it; `.sched2-mark` and `.sched2-typechip` never carry it, so a forfeit read
  from those looks played. `.sched2-gstat-note` (`Kicks from the Mark`) is informational.
- sched2 day headers print a weekday and "Mon D" with no year. Team links (`/team/team.aspx`)
  carry `year=`, the event year; of that year and the years either side, the right one puts the
  date on the printed weekday (`_sched2_day_date`). Read it from team links only: other links can
  carry an older year ahead of them (`TTCheckIn.aspx`).
- Two teams can meet twice on one date (pool game, then final). Where a pair's games on a date carry
  different game numbers, `mark_repeat_day_games` gives them a `schedule_id` from the number, which
  repeats across an event's divisions and can read `Playoff #1`. Every other game keeps the uid it is
  already stored under.
- `Jan 1` is the site's placeholder for games with no real date, printed under either `MON` or
  the event year's own weekday, and it can carry a score (a 0-0 marked played).
  `parse_division_pages` leaves every 1 January game undated so none of them import.

### Rec, small-sided and adult play

PitchRank never imports rec, small-sided (3v3–6v6) or adult play; 7v7 and 9v9 are standard U9–U12
formats and stay in. SincSports' own tags are not enough: a league tagged Competitive can still run
divisions named "Rec First Division". The capture script searches with Recreation and Small Sided
unticked and skips excluded league and division names, and the import command skips any division
or event whose name matches the same pattern (`is_excluded_play`), so an older capture cannot
bring them in either. Keep the two patterns identical.

### Finding leagues

Each league season has its own tid (a spring and a fall tid per league). The Leagues list
(`events.aspx?sinc=Y&leagues=Y`) is an ASP.NET form: set `ctl00$ContentPlaceHolder1$tbFrom` and
submit `ctl00$ContentPlaceHolder1$btnSearch`. Unlike the tournament view it accepts past From
Dates, filters on end date, and returns at most 30 leagues with no pager, so walk the From Date
forward. Featured leagues render the same card with an `F` in every control id
(`lnkFEventName`, `lblFDate`).

### Finding past tournaments

The tournament view of `events.aspx` lists upcoming events only and ignores a past From Date.
Past events with results are on `usarankevents.aspx`:

- Set `ctl00$ContentPlaceHolder1$tbFrom` and `ctl00$ContentPlaceHolder1$tbEnd` (M/D/YYYY) and submit
  `ctl00$ContentPlaceHolder1$btnSearch`. The date range filters the list; the State dropdown did
  not (2026-09-13).
- The list shows 30 events a page. Page it from inside the page with
  `eo_Callback("cpEvents", "<page>")`, pages numbered from 1, and wait under a cap for its
  "Displaying: X to Y / N" text to change before reading rows or firing the next page. A callback
  fired before the previous one lands cancels it; pages landed in about a second on 2026-09-15,
  where an earlier session allowed up to 120 s. Each row's `schedule.aspx?tid=` link gives the tid,
  beside the event name, start date and state.
- Most listed events are not run on SincSports: their root has no divisions, and their results
  are SincVIP-gated (see Access). Pass the new tids to the capture script's `divisions` mode: it
  reads each root's division links and `<select>` options and captures the genders in its
  `GENDERS` setting (boys and girls by default), so an event with no divisions costs one request
  and yields nothing.
- New tournaments are the listed tids missing from earlier captures under `data/raw/sincsports_*`.
  Re-capturing a recent event is safe: games already stored are skipped and a late score comes in
  as a new game, but a corrected score does not replace the stored one.

## Soccer Events Group Pages

soccereventsgroup.com runs on 3 Step Sports and answers `requests` sent with a browser
User-Agent, no proxy. `scripts/import_soccereventsgroup_event.py` is the driver.

- `/api/program/<id>` returns `{program, divisions}`. `program.start` dates the event and
  `program.affiliationId` feeds the roster call.
- `/api/team/list?affiliationId=<a>&programIds=<id>` is the roster: JSON, teams under
  `programTeams[].divisions[].teams[]`, each with its numeric team id, `origin`
  ("Chicago, IL") and `state`.
- Take a division's birth year from `oldestEligibleBirthdate`, the Aug 1 cutoff: year + 1 is
  the band's younger year. Accept the division only when the cutoff is Aug 1 and the leading
  age of `sessionName` ("U10 Bronze"; the tier follows the age) names one cohort that agrees
  with that birth year in the event's own season; skip it otherwise. File teams on the board
  that birth year sits on this season, never from the label or the team name. A label with no
  U-age ("HS"), one spanning two boards ("U13/U14") or a board below U10 is skipped.
- `/site/teams/details.aspx?TeamID=<id>` carries the division's bracket in the element whose
  id ends `BracketPanel`: one `table.game` per game, `td.team` (classes `winner`/`loser`),
  `td.score`, `td.title` ("Semifinal") and `td.time` ("9/6 3:00P, Field 08"). One page per
  division is enough. The time has no year: use `program.start`'s year, or the next year for
  a date before the start.
- Pool play is not published; brackets are the only results.
- Bracket pages re-case team names, and roster names can end in NBSP. Collapse whitespace
  (NBSP included) and compare case-insensitively against that division's roster only; report
  a name the division does not hold rather than importing the game.
- A drawn game (0-0, 1-1) marks neither side; take the result from the scores, not the classes.
  Import a 0-0 as a draw rather than skipping it.

## MLS NEXT via Kitman

From 2026-27 MLS NEXT Homegrown (HD) and Academy (AD) schedules and results are public JSON files on
Kitman Labs' host, one GET each, no proxy or login. To find next season's files, log the XHR requests
of `mlssoccer.com/mlsnext/schedule/homegrown-division/` and `/schedule/academy_division/` in a headless
browser. The main `/mlsnext/schedule/` page still embeds the Modular11 frame, which returns no HD data
and only placeholder AD fixtures this season. When a page embeds another site, the page's own requests are
only cookie-consent calls: read the `src` of each `iframe` in the page, wait a few seconds for it to load, then
filter the network requests by the iframe's host, and drop the `?_t=` cache-buster from the file URL.

- Files: `https://mls-assist.theintelligenceplatform.com/data/standings/<stem>-26-27.json` with stem
  `mls-next-league` (HD, holding League, Pro Player Pathway and Flex) or `mls-next-2-academy-division` (AD).
  On 2026-11-08 the homegrown-division page requested the League file and no `/data/schedule` file.
  `FEEDS` sets a floor per competition, and `parse_feed` counts only events whose clubs and competition were all found
  and refuses a file below a floor: a floor on the whole file passed with all of Flex gone, and a lookup that missed on
  every event exited 0 with no squads.
- MLS NEXT Fest (Dec 2-13 2026) is in its own file, `mls-next-fest-allstate-homegrown-division` in `EVENT_FEEDS`,
  found 2026-12-03 through the iframe on `https://www.mlssoccer.com/mlsnext/tournaments/fest/schedule-and-standings`,
  which is where to look for next year's. A `mls-next-fest-academy-division` file also exists but held no events that
  day, so `EVENT_FEEDS` lists only the homegrown file, which holds both divisions (some games pair an HD squad with an
  AD one). Its name carries no season, so every game in it must fall inside the current one. It reuses the league
  files' squad ids, some under another club name (`De Anza Force` for `Force`); the league name stands, because the
  club-state table, the play-up list and team renames key on the exact club name. Its all-star `Best of East` /
  `Best of West` squads are no club's team: `ALL_STAR_CLUBS` leaves them out as unreadable, so they never reach the
  club-state sheet or become teams (owner, 2026-12-03).
- An event file that cannot be read for any reason is skipped with a `::warning::` and the league files still import
  (owner, 2026-12-03). Expect that warning between Fests: a file Kitman stops syncing goes stale, and from Aug 1 its
  games belong to the previous season. Check a Fest record in `parse_feed` or `build`, never after `run`'s `try` or in
  a later step: a failure inside the `try` skips the Fest file alone, and one after it fails the whole run. The
  in-season "no scored games" check reads the league files alone, so Fest scores cannot hide league files that lost
  theirs.
- Do not scrape from `/data/schedule/<stem>-26-27.json`. As of 2026-11-08 the League and Academy files still load but last
  synced 2026-10-29, and `mls-next-flex` answers with HTML. A frozen file looks healthy until you check `synced_at`,
  so the scraper refuses a standings file not synced in 8 days. When games stop arriving, check `synced_at` on the
  schedule and standings files, then the pages' XHR requests, before concluding Kitman stopped publishing: on
  2026-11-02 only the schedule files were read, and whether the standings files already held the games that day is
  unknown.
- An unknown file name (last season's `-25-26`) answers HTTP 200 with the site's HTML. Parse the bytes as
  JSON and check `competition_season.key` rather than trusting the status.
- Shape `{version, competition_season, synced_at}`, where `competition_season` holds `key`, `events`,
  `organisations [{id, name}]` and `competitions [{id, name}]`. An event has `id`, `start_time` (UTC) with
  `local_timezone`, `home_squad_id` and `away_squad_id`, and likewise `_squad_name` (`U16` for HD, `U16 AD`
  for AD, `U17B` for a club's second HD squad at that age; oddities `U16 AD*`, `U19 AD**`, `U16 AD Inactive`),
  `_organisation_id` and `_score`, then `completed` and `competition_id`. No gender (boys only) and no state.
  Take the date in `local_timezone`, not UTC.
- A squad id is one squad of a club at one age in one division (usually its only one there; a `U17B` squad
  is a second), and a club has different ids for HD and AD. The same
  club can carry a different name per division, so key on the squad id.
- Club ids are unrelated to Modular11's academy ids. The bridge to existing teams is the exact normalised
  club name + age + division + squad suffix: a `modular11` alias (`{club}_U{age}_{HD|AD}`) marks a team as MLS NEXT and
  gives its division, while age and club come from the team row (u19 teams carry both `_U18_` and
  `_U19_` aliases). Near spellings include different clubs (Los Angeles Sports Club vs Soccer Club, GFI Academy
  North/South), so they go to review.
- A `U17B` squad goes on the u17 board as `<Club> U17 HD II` (`suffix` = `B` in `squads.csv`). It never
  bridges to a plain team, nor a plain squad to a suffixed one. A team's suffix is read from its name only
  when `teams.provider_id` is Kitman, so a Modular11 team always counts as the plain squad and a club's
  first `U17B` squad lands as new.
- Some rows are `completed` with scores but dated weeks ahead (28 on 2026-10-14);
  `build_mlsnext_kitman_games_csv.py` holds them until their date, and also holds a game whose two squads
  are on different boards. Kitman also moves games already stored to a new date, and a stored game keys on date and
  teams, so a moved game would store a second copy. The builder holds a played event with the same home team, away
  team and score as a stored game no current event explains (11 on 2026-11-09, plus 4 reopened as unplayed). The home
  team has to match, or a return leg at the other club with the same result would be taken for the moved game and never
  count; the cost is that a fixture Kitman re-lists with the sides swapped imports as a second game (one possible case
  on 2026-11-09). A different score imports as a new game. 9 of those 15 were 0-0, against 2.3% of past played games,
  so read a moved 0-0 as a placeholder; those 9 are hidden, and hidden stored games still count, so hiding one does not
  let its moved copy in. A stored game counts as left behind only when this run read an event of its competition: a
  skipped Fest file leaves its stored games with no event, which says nothing about a move.
- Pipeline, weekly through `mlsnext-kitman-scraper.yml`: `scripts/scrape_mlsnext_kitman.py`,
  `match_mlsnext_kitman_teams.py`, `link_mlsnext_kitman_teams.py`, `build_mlsnext_kitman_games_csv.py`, then
  `import_games_enhanced.py <csv> mlsnext_kitman`. An operator runs `prepare_mlsnext_kitman_club_states.py`
  first to fill the club-to-state table, because the linker holds a new team for a club with no state. The
  script never changes an entry already in the table, so correct a wrong state by editing
  `config/mlsnext_kitman_club_states.json` by hand; teams already created from the wrong entry keep its
  state, so correct those too. A squad held because its club has no state, when the table already has that
  club under another spelling, usually means Kitman renamed the club (2026-12-04: `Columbus Crew` became
  `Columbus Crew SC`). Near spellings can be different clubs, so first check that the held squad's `club_id`
  in `squads.csv` matches squads already linked under the old spelling; then add the new spelling with the same
  state, and to `config/mlsnext_kitman_play_up_clubs.json` too if the old one is there. IMP-434 tracks keying
  the tables by club id.
  Provider code `mlsnext_kitman`, alias keys `<squad id>:<season>`.
- After the import, `link_mlsnext_kitman_teams.py --names --execute` gives a team carrying a league squad's alias
  that squad's Kitman name (`<club> U<age> <HD|AD>[ II]`), as the owner asked on 2026-11-17: "The gotsport name
  then can be changed to the kitman format". A team Kitman created starts with that name, and the run puts it back
  on any such team whose name drifts: an Aug 1 rollover, a club renamed in the feed, or a hand edit. It renames
  only a team carrying a squad a league file lists (`source` `league` in `squads.csv`), so a guest team (another
  league's club invited to MLS NEXT Fest and linked to its Fest squad) keeps its own name, as the owner asked on
  2026-12-04: "dont change their names. Since they are not mls next teams they are guest teams". A club's own
  Fest-only squad (`Real Salt Lake U13 HD II`) is skipped the same way. Do not decide this from `teams.league`:
  linking leaves it as it was, 175 live Modular11 boys teams have it blank (2026-12-04), and
  `backfill_team_leagues.py` fills it from the alias division, which the guests' aliases carry. It also skips a
  team in another age (bar a play-up club's, next bullet) or gender, one linked to two differently named squads, and one whose new name another live
  team holds or would get. A `II` name goes only to a Kitman-created team (see the `U17B` bullet above). `--names` alone lists the
  renames; `--undo` restores them. A rename that does not take turns the run red after the games are in. The
  GotSport reconcile leaves the name of a team linked in the newest Kitman season alone, so neither run renames a
  linked guest team; the owner chose to keep it that way on 2026-12-04.
- Report a link plan to the owner by its actions, `link`, `create` and `hold`, each with its teams' names
  (`keep`, already linked, needs only a count). On 2026-12-04 a report listing only the six new Fest teams left
  the owner asking "now you are saying there is 15 other teams also? what is going on ?", and they named a team
  for seven of the held squads. To apply a few picks without executing the rest of the plan, copy only those
  squads' rows of `squads.csv` and `match_report.csv` into a folder under the main checkout's data/backups (so
  the link log that `--undo` reads outlives a worktree), write a decisions file (`provider_team_id,your_pick`:
  the bare squad id and a team id), and run the linker with `--in-dir` and `--decisions`, first without
  `--execute`. A subset folder skips the linker's same-team hold, so first confirm no other squad already links
  to a picked team (its approved `mlsnext_kitman` aliases). From a worktree, call `load_dotenv` on the main
  checkout's root `.env` in a small wrapper before running the script, without printing it. To undo some writes
  and keep the rest, pass `--undo` a jsonl holding only those log lines, keeping a created squad's `team` line
  (just before its `alias` line). A held squad's Fest games import only while the scraper still reads the Fest
  file, until 8 days past its `synced_at`; after that they need a one-off import.
- Clubs that play a year up: `config/mlsnext_kitman_play_up_clubs.json`, edited by hand on the owner's word,
  names the Kitman clubs (exact Kitman spelling) whose squads play one division up; each entry records the owner's
  evidence. Teams are filed by real age, so for a listed club a team one board younger than its squad
  (u17 under a u19 squad, since there is no u18 board) still carries the squad: the builder keeps the link, the
  importer matches it, and the linker accepts it. All three read `team_ages_for_squad`, because a link the builder
  keeps and the importer rejects imports the game with that side empty. The rename step gives such a team the squad's Kitman name at
  its own age (owner 2026-11-18: "Rename to real age"), so the name follows its real age across
  the Aug 1 rollover. The match report never pairs or creates a listed club's new squad on its own; it goes to
  review with the club's teams at both ages, because pairing by the squad's age picks the next-older team, and the
  linker's hand-back marks the row `needs review: plays a year up`. Every other club keeps the exact-age
  rule, which is what catches a team stored at the wrong age.

## Athletes2Events Pages

Athletes2Events is a white-label tournament platform: each host club runs its events on its own
subdomain (`crossfire.`, `somsports.` for Surf Cup Sports, and some fifty more in certificate
logs, among them `arizonasurf.`, `utahsurf.`, `vegascup.`, `washingtonrush.`). The provider code
`athletes2events` covers them all; the older `somsports` row predates it and holds no data. Pages
are server-rendered HTML with a declared UTF-8 charset and answer `requests` sent with a browser
User-Agent, no proxy and no bot challenge. `scripts/import_athletes2events_event.py` is the
driver; it takes `--event-url` and reads the host from it, because one provider row covers every
subdomain. Pass the event's own URL, `https://<host>.athletes2events.com/events/<id>`, or any page
of the event, such as `https://<host>.athletes2events.com/events/<id>/groups`; the host and id are
read from either. Event 130 (Crossfire's 2026 ZF Labor Day Challenge) is the event it was built
against. The roster comes only from teams in scored games, so a dry run before an event's
scores post reads its divisions and flights but builds no teams; judge such a run by the
skipped-division lines among its printed problems, not its team report.

### Pages and ids

Every page is `https://<host>.athletes2events.com/events/<event_id>/...`:

- `groups` — every division and flight. A division carries gender, U-age and its birth-date
  cutoff ("Boys-U19 (Born on or after: Aug 01, 2007)"); each flight (Gold, Silver, Silver 2) links
  to `schedules?flight-id=<n>`. A division may write the cutoff as Jul 31, which reads as the same
  Aug 1 season start (owner, 2026-11-18); a cutoff on any other date skips the division.
- `schedules?flight-id=<n>` — `table.schedule-table` holds standings (position, logo, team link,
  MP W D L GF GA GD POINTS, goals capped at 6). Each day is one `table.matches-table`: a colspan
  header row with the date ("Sat Sep 05, 2026"), then nine columns — Game #, Division/Flight, Group
  (A, A/B, Semi-Finals A, Final), Time, Home, Result, Away, Field, Location. Every team cell links
  to `schedules?team-id=<n>`.
- `schedules?team-id=<n>` — the team page, the only source of a team's state and coach. Its header
  reads `<Boys|Girls>-U<n> <team name> (<ST>) - Matches Team ID# <n> Coach: <name> Manager: <name>`
  (sometimes `Managers:`).
- `details` — two layouts, both read by `parse_event`. The current one (events 130 and 183 on
  2026-12-01) writes `Event Date: <Mon DD, YYYY> to <Mon DD, YYYY>`, names the event in the `h1`
  (the body's `h2` reads "Details") and has no fee tables. The older one, which the event-130
  fixtures keep, writes `Event Dates: From <Mon DD, YYYY> to <Mon DD, YYYY>`, names the event in its
  only `h2`, and has Boys/Girls fee tables that repeat each division's birth cutoff beside its
  price. Take the event's season from the dates here: they give it outright, so nothing has to
  infer a season from game dates. Take the per-division cutoffs from `groups`, which is fetched
  anyway for its flight links and lists the divisions that actually *ran* — the older layout's fee
  tables list the divisions *offered* at registration, and the two need not agree (they did at
  event 130, all 17, but a division in `groups` and absent from the fee table would be silently
  dropped). The page carries no team or flight links, so the roster still comes from the flight and
  team pages. The other pages are `fields`, `scoring-rules`, `event-rules`, `event-coaches` and, on
  the current layout, `birth-range`. `event-coaches` lists attending college coaches with their
  emails; do not store it.

Event ids and team ids are one platform-wide sequence, so a team id is unique without its
subdomain. An event requested on the wrong subdomain redirects to that host's home page, which
lists the host's current events. Team ids mostly carry over between events but not always — of
17 teams that played both Crossfire events 124 and 130, 11 kept their id — so name-match an
unfamiliar id before creating a team.

- Results read `7 - 0`; a shootout reads `1 - 1 (3 - 4)`, recorded at its regulation score as a
  draw. A bracket slot the site never filled keeps a placeholder name (`Team-2`) with a score and
  no team link; hold that game.
- There is no club field. A team's logo is its club's — every team of a club shares one image
  file — but the image carries no text, `alt="Logo"` and a timestamp file name, so it names
  nothing.
- Logo `src` values are presigned S3 URLs carrying the host's AWS access key id. The bucket also
  serves them unsigned. Strip every `img` `src` from a captured page before committing it as a
  fixture: the repo is public.

### Reading an Athletes2Events team

The team page header is `<Gender>-U<division age> <Club> <Team> (<ST>)`, with nothing separating
club from team.

- **The age group comes from the team's own name, never the division** — the division is only
  where it played. Read the name through the label key in CLAUDE.md's Age Groups section. A
  division is still an upper bound: a team plays up, never down, so it is the division's age or
  younger (27 of 220 teams in event 130 played up).
- Owner's fallbacks (2026-09-18): no age in the name, or an odd span such as `G2018-2016` — use the
  division's age; two U-ages (`U12/13`, `U11/U12`) — leave the team out; a `B12`-style tag whose
  birth-year reading is older than its division — read it as Boys U12. A single birth year (`B16`)
  fits two ages; take the one the division allows.
- Skip U8 and U9: no board.
- The club is the words before the first age token, league tag or comma. `XF` or a bare
  `Crossfire` is **Crossfire Premier**; `Crossfire Select` is the separate club **Crossfire Select
  Soccer Club** — both are PitchRank's stored names. A nickname before the age token stays
  attached to the club (`NK Dire Wolves BU11`), so compare against PitchRank's clubs rather than
  trusting the split.
- A bare band ends the club as an age does (`Santa Clara Sporting 16/17B White` is Santa Clara
  Sporting), and a 19xx number does not: it is a founding year (`1974 Newark Fc, Ecnl RL B2012/13`),
  not a birth year. Both live in `_A2E_CLUB_STOP`, the Athletes2Events roster pass's own stop,
  because these rules are Athletes2Events only (owner, 2026-11-19); Tourney Central, HTG Sports,
  Heartland and Demosphere keep the default `_CLUB_STOP`. That stop also ends the club at a glued
  EA league (`EA1`, `EA2`), as both stops do at `ECNL2`; the default one stops only at a bare `EA`.
- A comma usually precedes the coach's surname, not the team name (`NSC EBU12, Oviedo`).
- The state is the `(ST)` in the team page header.

### Matching Athletes2Events teams

The gates in Provider Matcher Name Parsing below apply. This platform glues squad marks together.
The readings below live in `_presplit` and `_squad_marks`, so the matchers built on this one
(Tourney Central, Demosphere, Heartland, HTG Sports and YSSL) share them:

- `RCL1`, `RCL 1` and `RCL-1` are one squad label (RCL is a team-name distinction here, not a
  league); count an RCL or N label only when both names carry one. `ECNL2` is ECNL squad 2, a squad
  number, so the squad-number rule below applies.
- A squad letter glued to the age or year is a squad mark: `B-U10B`, `GU10A`, `B15C`.
- `EA2` (also `EA 2`, `EA-2`) is EA's second league, a tier apart from EA, and a glued `EA1` is EA
  itself: 190 stored GotSport names carry EA2 beside 640 plain EA (2026-12-01). `_presplit` writes
  EA2 as one token, read as the tier `ea2` (`_TIER_EXTRA`), and `EA1` as `EA`. A spaced `EA 1` keeps
  its number, because Tourney Central and its subclasses compare squad numbers only when both names
  carry one.
- `_presplit` splits a league tag run into a slash or hyphen band (`GA09/10`, or the RL of an
  ECNL-RL written that way), so the club read from a stored name stops at the band as it does for
  the spaced spelling.
- Surf Cup lists a name's parts between commas (`LV Heat Surf, ECNL, B2009/10, Russell`). The shared
  tier and colour readers do not split at a comma, so `ECNL,` reads as no tier and `ECNL-RL,` as
  plain ECNL (the hyphen splits off `ECNL`, the comma hides `RL`). Event 183's dry run linked
  ECNL-RL teams to ECNL rows that way, and teams whose tier went unread to rows naming none.
  `_squad_marks` hands the shared reader the name with commas and brackets as spaces, so `(ECNL)`
  and `GOLD(DPL)` read too. The importer's `split_club` still ends the club at the comma.
- `_squad_marks` first drops a closing state tag (`without_state_tag`): with brackets read as
  spaces, `(GA)` would read as Girls Academy and `(NE)` as northeast. 703 live stored names end in
  `(GA)` (2026-12-01). It also leaves the birth-year band out, slash or hyphen, because the shared
  reader splits `2009/10` and `09-10` at the separator and takes the `10` for squad 10.
- Coach surnames and nicknames tell squads apart (`Delgado` against `Reyes`, `Attack` against
  `Bravo`), but no gate reads them for this platform, so such squads tie and go to review. The
  `_names_another_squad` hook is where one goes: off here, on for Heartland and HTG Sports through
  `SquadWordRules` (`src/models/squad_word_rules.py`, see Heartland Soccer Pages), which pairs it with a
  review cap for a stored row naming no squad.
- A PitchRank row named by one birth year (`XF 2016 RCL 2`, `XF B13 ECNL`) is usually last
  season's record of the squad. Two event squads landing on one such row (`ECNL 1` and `ECNL 2`
  on `XF B13 ECNL`) is a conflict, not a link; the squad-number rule below keeps `ECNL 2` off it.

The rules below apply to Athletes2Events alone (owner, 2026-11-19). The club table is keyed by
the `somsports.` host; the matcher rules sit behind the class flag `athletes2events_rules`, on for
`Athletes2EventsGameMatcher` and off for `TourneyCentralGameMatcher` (and Demosphere, Heartland and
HTG Sports through it) and for `YSSLGameMatcher`.

- Surf Cup's clubs are in `HOST_CLUBS` (owner, 2026-11-19): LASC is Los Angeles Soccer Club,
  Slammers FC and HB Slammers are CDA Slammers, LAFC is LAFC So Cal, Progressive is Progressive
  Soccer Ozzy, AVSC is Apple Valley SC, NW Elite is Northwest Elite Soccer Club, South Valley is
  South Valley Surf SC and LAOT is LA Overtime. FSC United has no entry: the owner ruled out
  reading it as Flagstaff ("Fsc is not flagstaff").
  Each entry ends at a hyphen as well as at a word boundary, because `LASC-SCV` is its own club,
  not LASC. Read as LASC, `LASC-SCV BU15 N1` would link a generic Los Angeles SC row.
- When the club a table entry filed the team under finds nothing, a second pass gates on the club
  as the team page writes it, as Tourney Central's does.
- When no table entry applied and the club finds nothing, it is cut back a word at a time, to two
  words, and a candidate counts only when its own name carries every cut word, matched whole.
  `Next Level Soccer Southeast` finds `Southeast U12 Boys Red` under Next Level Soccer (AZ), while
  `Legends FC SB` cut to `Legends FC` cannot take a Legends row with no `SB`.
  - Words are split on spaces, `-`, `/`, commas and brackets, the same way on both sides, so a dash
    is never a word: `Legends FC - San Diego` cuts to `Legends FC` carrying `San` and `Diego`.
  - Only the candidate's stored club can vouch for a shortened club, never the club read from its
    own name. Otherwise `City SC Carlsbad Gold GU11-Dennis`, cut to `City SC Carlsbad`, lets the
    stale `City SC - Carlsbad 2016 Gold - Cordeiro` in on its name ahead of the active Dennis team;
    with the rule, the event's team goes to review.
- Squad numbers must agree even when only one name carries one (owner, 2026-11-19, as for YSSL).
  An unnumbered or `1` squad links only a row with no number or a 1, and squad 2 or later links
  only its own number. Numbers are read with the club removed, so `7 Elite Academy` is not squad 7.
  Without the rule, `Sant Cruz United 14-15 Boys Blue` links `14/15 Boys Blue 2`, a squad that played
  another tournament that weekend, ahead of the active `2015 Blue`. A league (`EA2`) and glued squad
  labels (`NL1`, `RCL2`) are not numbers.
- Club names also match when only spacing and punctuation differ (`LeonFC` and `Leon FC`, `SoCal`
  and `So Cal`). The check is this matcher's own: `is_same_club` stays strict because the Affinity
  and Soccer Events Group matchers read it too.
- A spelled compound direction reads as its abbreviation (`Southwest` as `SW`) in the squad gate.
  The fold lives in this matcher's `_squad_marks`, not in `DIRECTION_CANONICAL`, because
  `teams.distinction` stores what `DIRECTION_CANONICAL` produces.
- A name that is only a club (`LeonFC`, `TopBallers`) has no rule of its own, neither one to link
  it nor a guard to hold it back (owner, 2026-11-19: "Leave them for review", then "Drop the
  guard"); it runs through the rules above like any name. On event 198, `TopBallers` went to review
  and `LeonFC` was created. On event 137, `LAFC SO CAL YOUTH BU10` links `LAFC So Cal - The Sharks`;
  nothing confirms or refutes that link, nor `LAFC BU12 PRE-ECNL I PLATINUM` to `25/26 B2015
  PRE-ECNL`, and the owner shipped both ("Ship as is", 2026-11-19), so leave those two be. If one
  proves wrong, repoint its alias, and after an import move its games with the
  `splitting-fused-provider-ids` skill: a merge cannot separate two squads.
- Each retry calls `_fuzzy_match_once`, never `_fuzzy_match_team`, so a subclass that wraps
  `_fuzzy_match_team` is not re-entered mid-call.

### Importing Athletes2Events games

- `EnhancedETLPipeline` selects `Athletes2EventsGameMatcher` and passes `dry_run`, so a
  `--dry-run` import writes nothing. Before that branch existed the provider fell through to the
  bare `GameHistoryMatcher`, constructed without `dry_run`, and a dry run still wrote aliases and
  review rows. Write the team aliases first so every game's teams resolve by id, and import only
  games whose two teams are both settled.
- A game between teams of different stored ages — a team playing up — is **imported**, and also
  listed in the driver's own `*_cross_age.csv`, because the age stamped on the importer's row is
  the home team's. `Athletes2EventsGameMatcher._match_by_provider_id` skips the base class's age
  re-check, so each side resolves through its own alias and the game does not insert
  half-matched; the ranking engine reads each team's cohort from its own row. Tourney Central
  inherits the same matcher and does the same.
- To settle an event's teams before its import, write the owner's confirmed matches as approved
  `manual` `team_alias_map` rows (`provider_id` = the id of the `providers` row whose code is
  `athletes2events`, `provider_team_id` = the Athletes2Events team id), after the same-event check
  in *Resolving provider review items by hand* below. The roster pass reports each in-scope team
  so linked as `already_linked` without consulting the matcher; `off_board_links` still holds a
  link whose row sits on another board or gender than the team's name gives. Keep the DELETE that
  undoes them.
- After each dry run, read the team report's `linked_existing` rows for a shared pattern, such as
  several crossing tiers. Fix the gate that let them through, replay the fix as *Provider Matcher
  Name Parsing* says, and rerun the dry run before handing any team to the owner: correcting such
  links one by one leaves the cause for the next event (event 183, 2026-12-01; the comma rule
  above).
- A roster pass fetches every team page with a 1-3 s pause between pages (`--delay-min`,
  `--delay-max`), about 3 seconds a team: event 183's 418-team dry run took about 22 minutes behind
  the write guard, and `--execute` takes longer (2026-12-01). Run either in the background, with a
  time limit of about twice the team count times 3 seconds.

## PlayMetrics Tournaments

`scripts/scrape_playmetrics_tournament.py --tournament-url <url>` reads a PlayMetrics tournament
through the same public league API as the league scraper. It takes a `league_view.html` or a
`division_view.html` URL, and either one scrapes every division. It needs no `GB_STATE_MAP` entry. Rows carry a blank state,
and a team the import creates gets one only when its club's existing rows agree on a single
state. `playmetrics-tournament-scrape-import.yml` runs it on dispatch.

- A division's age comes from a U-token in its name, else its `min_age`. One resolving to neither,
  which covers U9 and younger, is skipped. A high-school division (`HS-G Gold`) resolves through its
  `min_age`, so every team whose own name states no age (`PPSC`, `FCGB HS Girls`) is filed at a
  guessed age. The owner decided on 2026-11-10 to leave high-school divisions out.
- The workflow cannot leave a division out. To do that, scrape locally, filter the CSV on
  `division_name`, and run `python scripts/import_games_enhanced.py <csv> playmetrics_tournament
  --dry-run` before the real import. A local run is outside the workflow's `AGE_ROLLOVER_FREEZE`
  gate, so import only while that flag reads `'false'`.
- **Before each import, find the teams it would create that already exist, and link them first.**
  The owner, 2026-11-19: "why would we possibly create new teams if we have those teams in
  pitchrank?" Before the import there is no created row to merge, so a confirmed copy is linked.
  - Replay every scraped team through `_match_team` on a `PlayMetricsGameMatcher` built with
    `dry_run=True`, `default_state_code=None` and the import's own provider id, its alias lookups
    left on, under the write guard and scorer of the replay in *Provider Matcher Name Parsing*
    below. Collect the teams it would create.
  - Compare each with the stored teams of its age and gender: the similarity query from *Check a
    roster pass's new teams for near-duplicates after the import* below, without its state
    condition, or the club's rows filtered by the team's squad words, with this season's games per
    candidate. Where a squad has several stored copies, take the one playing this season.
  - Link each confirmed copy with an approved `manual` alias as *Resolving provider review items by
    hand* below says, re-run the replay to see it link, then import.
- **After the import, check the teams it created the same way.** Take the rows the run created (the
  provider's `direct_id` aliases written during it) and settle the hits with the
  merging-duplicate-teams skill, whose Doorway D covers rows created with no state.
- **When either check confirms a copy the matcher missed, record why in
  `src/models/playmetrics_matcher.py`, so the next import links it.**
  - A club PlayMetrics spells differently enough that the club gate refuses it: add the spelling to
    `STORED_CLUB_NAMES` (`RASA - AFC Union` is filed as `AFC Union`).
  - A name carrying letters the club's name does not spell, which the squad-mark check refuses:
    `CLUB_INITIALS` takes initials a club's stored names carry (`"charlotte independence": "cisc"`),
    and `CLUB_PLACE_INITIALS` a place the club writes both as initials and in full
    (`"nm": "North Meck"`). Key both by the club's core name, the lowercase name with its club
    codes peeled off (`_core_and_codes`), and write the initials in lowercase. They are listed
    rather than derived from the name plus a club code, because those letters can spell a squad's
    own name (`RSL Arizona` plus `YS` is `Rays`), and other clubs use the same place letters for
    somewhere else (`NM` is New Mexico).
  - A team is still created whenever no stored team clears the gates at 0.75 or more: of the 46
    tournament rows the Harvest Classic cleanup of 2026-11-10 merged, the matcher as of 2026-11-12
    still creates 6, all PSG Academy Chicago copies: one name carries the club's word "Academy" and
    the other does not, and the tier gate refuses that pair before scoring. The owner decided on
    2026-11-12 to keep "Academy" a tier word even inside a club name, so settle these through the
    checks like any other copy.
- **On this import, a team with a likely match is held in the review queue instead of being
  created.** That covers a candidate scoring 0.75-0.90, and one scoring higher that a birth-year,
  U19-year or gender guard sent to review (`GameHistoryMatcher._match_team`). The weekly league
  import still creates these teams, by the owner's decision of 2026-11-12. A game with one held
  team is stored with that side empty and counts in no ranking until linked; a game between two
  held teams is not stored.
  - Settle each held item as *Resolving provider review items by hand* below says. A held item
    is a pending row with a `suggested_master_team_id` and no approved alias for its provider
    team id; the rows with no suggestion are teams the import already created.
  - The import log names a guard's hold ("routing to review instead of alias"). Where the birth-year
    or gender guard held it, the two names state different birth years or genders, so the suggestion
    is usually another squad and a new team the usual answer. Where the line reads "U19 name states
    only the year both U19 squads share", the names do not conflict: decide from this season's
    fixtures which of the two U19 squads it is.
  - Then import the same CSV again and read the games back as *Repairing a half-matched game*
    below says; a game that was not stored is inserted.

## YSSL Pages

YSSL (Young Sportsmen's Soccer League, yssl.org) is a Chicago-area boys league. Its pages are
server-rendered HTML declaring UTF-8 and answer `requests` sent with a browser User-Agent, with no
proxy and no bot challenge. `scripts/import_yssl.py` is the driver and `yssl-scraper.yml` runs it
weekly. The team pages show only the current term; a finished term's scores stay in the season
archive (*Importing a finished term from the archive* below).

- `clublinks.php` links every club as `club.php?clu_code=<CODE>`, with the club's name as the link
  text.
- `club.php?clu_code=<CODE>` lists the club's teams: a `team.php?tea_id=<n>` link reading
  `<division>&nbsp;<team name>` (`U12/1&nbsp;AAC EAGLES CHICAGO 14/15 GOLD`), then the team code
  in the next cell.
- `team.php?tea_id=<n>` holds the games table: `Num | Date/Time | Opponent | H/A | Field | Result`.
  The Game Changes table below it also starts with `Num`, so match the whole header.

Reading a game:

- A changed game prints its current date first and the original inside `<del>`; the field cell
  does the same. Drop the struck parts before reading either.
- Dates carry no year. Aug-Dec belong to the season's start year, Jan-Jul to the next.
- `Result` is written from this team's side: `2 - 3` on the home team's page is `3 - 2` on the
  away team's. The page's GF/GA totals confirm it.
- An unplayed game has an empty `Result`. Every game appears on both teams' pages under one game
  number, so merge on the number and hold back a game whose two pages disagree.
- The opponent links by `team.php?tea_num=<code>`, never by `tea_id`.

Reading a team:

- The team code (`AACM121`: club code, `M`/`F`, U-age, squad index) carries the U-age, so on
  Aug 1 each code passes to the next cohort's squad. The provider team id is therefore the code
  scoped to its season (`2026-AACM121`): a bare code would carry last season's link onto a
  different squad, and a scoped one starts unlinked and re-matches by name. `tea_id` is per
  season and is not used. The season is the wall clock's, so a club page whose heading names
  another season (still "Spring 2026 Teams" after Aug 1) stops the weekly run before anything is
  registered. That stop exits 0, so a green run during the rollover imported nothing.
- Gender comes from the code's letter, except that a name saying `GIRLS` is a girls team: girls
  teams play in this boys league, and their twin in PitchRank is filed Female. Their games
  against boys teams are imported (owner, 2026-10-07).
- YSSL names a squad by words the shared gates do not read: a branch (`RUSH - WILMETTE WINGS`,
  `RUSH OSWEGO`), a location (`DARIEN`) or a squad name (`SOLAR`, `LUNAR`). `YSSLGameMatcher`
  only considers candidates whose team name carries every such word, allowing a stored word of
  four letters or more to abbreviate it. Without that rule a Wilmette Wings team linked to an
  Oswego one at 0.99. A branch prefix is not stripped as the club, so its words (`NORTH SHORE`)
  stay required unless the club names carry them, since the club map can file two branches
  under one PitchRank club.
- A squad number (`WHITE 2`, `WHITE II`, `2ND TEAM`) must match: squad 2 or later links only to
  a candidate carrying that number, and an unnumbered or first squad only to an unnumbered or
  `1` candidate (owner, 2026-10-08: "White1 and white2 are clearly different teams"). This is
  deliberately stricter than the shared rule under Provider Matcher Name Parsing, which counts a
  squad number only when both names carry one.
- The age comes from the two-year band in the name (`14/15` is U12), and the division's U-age
  only when there is no band. Small-sided divisions carry the format, as in "U08-5V5/4S".
- YSSL abbreviates clubs (`ECLIPSE`) and runs some branches under one club code: `CHICAGO RUSH`
  holds `RUSH NORTH`, `RUSH OSWEGO` and `RUSH - WILMETTE WINGS`. `config/yssl_club_map.csv` maps
  each club code to the club name PitchRank stores, and a row with a `team_prefix` claims the
  teams whose names start with it, ahead of the club's own row. `scripts/propose_yssl_club_map.py`
  proposes rows for a new club. Each row carries the club's `state_code` (blank means IL; four NW
  Indiana clubs are IN), and a club named `(skip)` is left out without failing the run. A row
  with a blank name or `decided_by` is undecided, never "no club". A team no decided row fits is left out, and the run exits 1, as it does for any team
  whose link errored or conflicted and for any played game it could not read. A rained-out game
  (its date cell reads "rainout" once the struck dates are dropped) is listed but does not fail the run.

### Importing a finished term from the archive

Once spring is published, a fall team's page reads "None", so fall games the weekly run missed can
only come from the archive.

- `pastscores.php?l=FALL+2026&d=FALL2026` lists each division with a `SCORES` and a `STANDINGS`
  link, to `/PASTSCORES/FALL2026/U11-5W.TXT` and `U11-5WST.TXT`. The `FALL2026` and
  `SPRING2027` archives are both the 2026 season. The mode reads the scores files of U10 and older
  divisions only.
- A scores file is plain text: `Week: n Date: MM/DD/YYYY` blocks, then one line per game with its
  number, home name, score, `Win`/`Lose`/`Tie`, away name, score and result. A `*` after the result
  marks guest players. `NOSCORE` on both sides is unplayed. A forfeit scores `-2 Forf` on the losing
  side, or on both sides; it is not a result.
- **The date is the Saturday of the week the game was scheduled in, not the day it was played.**
  The weekly runs stored 1,247 fall 2026 games that the archive lists under the same game number
  (checked 2026-11-18). 785 of them were dated that Saturday or the Sunday after it. The other 462
  were 1 to 50 days off, mostly by whole weeks, because they had been moved. No page gives a past
  term's played dates: `gamelookup.php` (a POST of `sgam_num`) answered nothing for fall games once
  spring was up.
- `import_yssl.py --archive` takes only this season's fall term (`FALL2026`). A spring term's games
  stay on the team pages until the next season replaces them, and by then its team codes have
  been reissued.
- Names carry no team code. The mode maps each name to a code from the club pages plus `--roster`,
  an earlier run's team report giving the fall names of teams the club pages have since dropped or
  renamed. Names are compared uppercased with spaces collapsed. A name that names two codes, such as
  two squads sharing `CHICAGO CITY ELGIN 16/17`, or no code at all holds its game.
- A game already stored under its team-page date would otherwise insert a second time under the
  archive's Saturday, so the mode reads the term's stored YSSL games and skips:
  - a game whose number is in `--imported`, an earlier run's games CSV, once a stored game with the
    date, teams and score that CSV recorded is found. A number whose teams differ, or whose recorded
    game is not stored (a dry run writes a games CSV too), is held.
  - a game whose home team, away team and score match a stored game of any date in the term. Each
    stored game answers for one archive game; where at least one is stored but fewer than the
    archive games sharing them, all of those games are held. Home and away count: the archive kept
    the team pages' home side on all 1,247 games above. A first dry run that ignored home and away,
    and let a stored game answer for any archive game, matched 11 games by teams and score alone, and
    10 of them were return legs the same team won by the same score; the first leg was the stored game.
- A new game is held while a stored game between its teams answers for no archive game, since a
  changed score could hide that it is the same game. It is also held when a stored game, or an
  earlier new game, between its teams has its Saturday, since the importer keeps one game between
  two teams a day. The 2026-11-18 dry run held two fall 2026 games by that same-Saturday rule.
- Every held game is a problem: it is listed among the problems, not under "games held back", and
  the run exits 1.
- The mode registers only teams with a game to import, plus teams already linked, so that a new
  link to a team one of them holds still reads as a conflict. A team no club-map row fits fails the
  run only when it has such a game.
- The archive's score is not checked against a stored copy: 6 of the 1,247 games above differ, 4
  with the winner reversed. The mode leaves the stored scores as they are, since games are immutable
  and YSSL is not among the importer's `SCORE_CORRECTION_PROVIDERS`.
- The run stops (`LiveTermError`, exit 1) unless the latest term on this season's club pages is
  later than the archive's. While the term is still on the team pages, the weekly run would later
  import the same games under their played dates, storing a game not played on its week's Saturday
  twice. It compares against the latest term, not any one page's, because a club with no teams in
  the new term keeps showing its last one (on 2026-11-18, Goros FC still read "Fall 2026 Teams"
  beside 119 clubs on Spring 2027). A club page from another season is left out, since its codes are
  not this season's.

## Tourney Central Pages

Tourney Central (Rivershark Inc.) hosts about fifty tournaments, mostly Ohio and Michigan, each on
its own subdomain (`wfc.`, `buckeyecup.`, `copadetroit.`); `https://tourneycentral.com/tournament-calendar`
links them. Every site runs the same CGI and answers `requests` sent with a browser User-Agent, no
proxy and no bot challenge. `scripts/import_tourneycentral_event.py` is the driver; it takes
`--event-url` (any page of the tournament) and reads the host from it. A site shows only its
current year, so a finished tournament has to be imported before the site rolls over. The 2026
Warrior Fall Classic (`wfc.`) is the event it was built against.

### Pages and ids

- `games.html` lists the division codes as the options of the first `select name=t_div`, and the
  play dates as `<option value="YYYY-MM-DD">`. Date the season from those, not the wall clock.
- `cgi-bin/teams.cgi?fnc=adiv&t_div=<code>` is a division's team list. The name cell reads
  `<b>name</b> [<a>+</a>] <br> <i>club</i> <br> City, ST`: the `[+]` website link appears on some
  rows, and some rows have no club line at all. The coach is the next cell; the team id is the
  `input name=t` of the row's form.
- `cgi-bin/teams.cgi?fnc=sked&sny=Y&t_div=<code>` is a division's schedule: a bold day heading
  (`Saturday, Oct 10, 2026`) in a one-cell row, then one row per game — blank, `No.`, Div, Time,
  Field, Home, home score, away score, Away, a separator, Type (`FINAL` on a final). A team cell's
  text carries its pool seed (`Warrior SC B15/16 White - A4`, `A2 - Olimpia ...`), so read the
  team id from its `fnc=sked&t=<id>` link and the name from the team list.
- GET and the forms' POST return the same pages.
- Pages send a bare text/html content type and declare their charset only in `<meta>`, which
  `requests` never reads, so read it from the page. The declared ISO-8859-1 is read as
  windows-1252, as browsers read it: the registration form submits a curly apostrophe or dash as
  its windows-1252 byte, which strict ISO-8859-1 turns into a control character.
- A page that answers 200 without its table (a team list without its "Team/Location" header, a
  schedule without its `No.` header) stops the run before anything is registered, as a failed
  fetch does: it is not a division with no teams or no games.
- The game number is unique across the tournament, and a tournament carries same-day rematches
  (a pool game and the final between the same two teams), so it is the game's `schedule_id` and
  the provider is in `REMATCH_PROVIDERS`. That keeps the two games' uids apart, but a final whose
  orientation and score repeat its pool game's still collides with it on the composite key and is
  lost. Once the pool game is stored, a later run's master-id check also drops a final that
  repeats each team's score with home and away swapped, so import a tournament once, after it
  finishes (IMP-213). `--days-back` defaults to 14, so a tournament older than two weeks needs a
  larger window or imports no games.
- Team ids are one platform-wide sequence, but a team gets a new id for every tournament it enters,
  so matching runs on name, club and state every time.

### Reading a Tourney Central team

- A division code reads `<B|G>[U]<U-age>[-<U-age>][<n>v<n>]<flight>`: `B11Gold`, `B107v7Gold` (U10,
  7v7), `B129v9Red` (U12, 9v9), `G14-15Gold` (U14 and U15 together). Some tournaments spell it with
  a U and run a pair together: `BU9Gold`, `GU11Premier`, `BU1415Black`. A run-together pair is read
  only as consecutive ages not followed by a format (`B1011v11` is U10 11v11), and no age above U19
  is read, so a birth-year code (`B2015Gold`) is refused. Divisions at U9 and below, and
  small-sided ones, are skipped before they are fetched; a code of another shape is reported.
- **The age comes from the team's name alone** — not bounded by the division and never falling
  back to it (owner, 2026-10-08: "it DOESNT matter what Divison they are in in the tournament
  at all"). A name with no age is left out for a person to decide. A single
  birth year reads as a band's younger year (`G2016` is U11), which can put a team older than the
  division it entered (`WOU B14`, U13, in a U12 division).
- The location is `City, ST`, written loosely: `Parkersburg, WV, WV`, `Kettering, OH, QC`,
  `GC Cosmos 2014/2015 white, OH`. Take the one US state code among its comma-separated parts.
  A location can be wrong in a way no rule sees: CUSC West entered Party on the Pitch from
  `Fairfield, AL` and `Ohio, AL`, and Fairfield is a city in both states. Taken as written, it
  would have created five Alabama duplicates of CUSC teams already on the Ohio boards. Read the
  dry run's created teams outside the tournament's home state, and set a wrong one with
  `--state <team id>=OH`. Neither a city-named-like-a-state rule (Delaware, Ohio is real) nor a
  club-majority rule (BSC Premier plays from Batesville, IN under an Ohio club) is safe.
- A bare two-digit age (`G11`, `B12`) reads as a birth year, which is wrong for some clubs that
  mean a U-age (`CUSC B12 South Elite` entered U12, read as U15). No rule separates the two without
  the division, so the operator names such teams with `--leave-out <team id>` for the owner to
  settle; the team report carries each id.
- The club field is the club, except `Tournament Only team`, which is a placeholder; the name's
  own leading club stands in for it, as it does for a row with no club line.
- The club field is often spelled differently from the name's own prefix (`Warrior Soccer Club`
  beside `Warrior SC B15/16 White`, `Valentis` beside `VASC B12/13`). The squad gates strip the
  club **as the name writes it**, so that written club must stop before the squad marks: take the
  club field when it opens the name (`Worthington United Navy 1 U14` strips `Worthington
  United`, not `Navy 1`), else the words before the first age, a bare band such as `13/14`
  included. Taking too much strips a color or squad number with the club, and a markless stored
  row then links in its place. A guessed club can still hold marks (`Lakota FC Pre-ECNL U13`,
  `Ohio Premier North B2014`), so the driver cuts it back before its first squad mark
  (`club_before_squad_marks`). A club field that opens the name is the club itself and stays
  whole: its own words are not marks (`Elite FC`, `Dayton Futbol Academy`), and cutting them
  leaves them in the name, so the club's stored squads read as other squads and duplicate. The
  matcher gates candidates on the club field and, when that matches none, on the written club.

## HTG Sports Pages

HTG Sports (`events.htgsports.net`) hosts tournaments and leagues, Heartland Soccer's Kansas City
events among them, each under an event id: `https://events.htgsports.net/?eventid=14130`. The page
is a single-page app; `https://events.htgsports.net/eventlist` lists current events with their ids
(a boys and a girls side of one tournament are two events). `scripts/import_htgsports_event.py` is
the driver; it takes `--event-url` and imports the Tourney Central driver's roster, conflict and CSV
helper functions, passing their `provider_code` / `provider_name` arguments, rather than copying
them. Its `main` repeats Tourney Central's registration sequence (IMP-389), so pass the provider
argument at every call that takes one: each defaults to Tourney Central's. An omitted
`provider_code` stamps Tourney Central on the games CSV or reads HTG's queued reviews as unsaved;
an omitted `provider_name` names Tourney Central in a conflict reason. `HtgSportsGameMatcher` is `TourneyCentralGameMatcher` with `SquadWordRules` mixed in (see Heartland
Soccer Pages), for every HTG event, not only Heartland's. The 2026
Children's Mercy Heartland Invitational (boys 14130, girls 14129) is the event it was built against.
Like its siblings, a dry run writes the games, cross-age and team-report CSVs, which are the
review sheet before `--execute`; the owner kept that on 2026-11-09 against CLAUDE.md's "a dry run
writes nothing" rule, because each run writes new dated files and nothing reads them back.

### API and token

- JSON lives at `https://events.htgsports.net/api/<path>?format=json`, served as
  `application/json; charset=utf-8`. Every call needs the header `HTGSports-Token: <GUID>`; without
  it the API answers **204 No Content** (measured 2026-11-09), which a reader that only checks
  "2xx" would take for an event with nothing in it. The driver accepts 200 alone, and treats an
  empty 200 body as an error too.
- The token is a constant in the app's public bundle, which the event page loads as
  `<script src="/app/main.js?<build>">`. It appears twice, as
  `headers.common["HTGSports-Token"]="…"` and `{"HTGSports-Token":"…"}`. It is the same for every
  visitor, so the driver reads it from the bundle on each run (`read_api_token`) and stores it
  nowhere. Send it on each API request, never on the session, and refuse redirects: `requests`
  carries a custom header across a host change.
- `eventSummary2/<event>`: `Name`, `StartDateAsString` / `EndDateAsString` ("11/6/2026").
  `StartDate` is a .NET `/Date(ms-0600)/` value; the strings are easier.
- `divisions/<event>`: `{Name, Id, SizeDescr, Format, Publish, MaxDOB}`. Names read
  `U12 Boys Blue (2014/15) 9v9`, `U10 Girls Red (17/18) 7v7`, `U14/15 Girls Green (2012/13) 11v11`,
  `U18/19 Girls Red (2007/08) 11v11` and `High School Boys Blue 11v11`; `SizeDescr` is `7v7`, `9v9`
  or `11v11`.
- `standings/<event>/<division>/false`: one row per team: `Id` (the HTG team id), `Name`,
  `ClubName`, `Location` (`Des Moines, IA`), `Coach`, `PoolName`. **Rows also carry
  `CoachCellPhone`, `CoachHomePhone`, `CoachWorkPhone`, `Manager` and three `Mgr*Phone` fields.
  Never read, log or commit them**; the fixtures blank them and a test checks.
- `GamesForDivision/<event>/<division>`: `Id` (unique to the event, so it is the `schedule_id`),
  `Team1Id`/`HomeTeam`/`HomeTeamScore`, `Team2Id`/`VisitingTeam`/`VisitingTeamScore` (`-1` until
  played), `Date` ("11/07/2026"), `Time` (` 7:00PM`), `Field`, `Type` (`Pool`, `Final`), `Pool1ID`/
  `Pool2ID`, and the flags `Forfeit1/2`, `NoShow1/2` and `IgnoreResult1/2`. A forfeit or no-show is
  counted and not imported; an ignore-result game (left out of the site's standings) is imported and
  counted. Games are read once by `Id`, and a game listed more than once is held when its copies
  disagree or any copy flags a forfeit, regardless of which copy is read first. No `Id` appears twice
  in the test fixtures' two divisions, where `DivisionID`/`DivisionID2` are 0 on every game, so this
  is a guard rather than an observed shape.
- Being in `REMATCH_PROVIDERS` keeps a pool game and a final between the same two teams apart.
  Tourney Central's limits apply (IMP-213): the composite key loses a final that repeats its pool
  game's orientation and score, and a later run's master-id check drops a swapped-side repeat, so
  import an event once, after it finishes.
- `coaches/<event>` is a list of people with dates of birth. Never fetch it.
- **Verify a division from the API, not from the page.** The page redraws a beat after its division
  picker changes, so a snapshot can show one division's table under the next one's id.

### Reading an HTG team

- The age comes from the team's own name by the label key ("14/15B" is U12, `BU12` is U12,
  `2014` is U13). A name with no age, or an odd year span, takes its division's age when the
  division is one cohort: U12, or U18/19, which folds into u19 (owner, 2026-11-09). In a division
  spanning more than one cohort (`U14/15`, `High School`) such a team is left out for `--age`. A name that
  states an age keeps it in any division, because teams play up (`SPORTING BV Pre-MLS Next 15/16`
  played U12 Blue and is U11).
- The club is `ClubName`, or the name's own club when that is blank; the state is the one US state
  code in `Location`. Locations are written loosely (`Lenexa , KS`, `WAUKEE, IA`), which
  `state_from_location` handles.
- The fallback skips a team listed in divisions of different ages (which age it got would depend on
  API order) and a name with two birth years (`Club 2012 Est 2019`, which `age_from_name` reports as
  no age); each is left out with its own reason.
- A standings slot named `TBD`, `TBA`, "to be determined", "to be announced" or `Bye` is reported
  and never registered; the fallback would otherwise give it its division's age and create a team
  of that name (event 14129's U14 Girls Red listed one).
- The roster pass runs `respell_ages`, as Tourney Central's does, so a bare `05`-`19` in a name
  reads as a birth year. Read the dry run's team report for bare-number names before `--execute`:
  at the 2026 Heartland Invitational, CVSC wrote U-ages that way (`CVSC 10B` played U10 7v7 and
  reads as born 2010), so each such team needs `--age`.

## Heartland Soccer Pages

Heartland Soccer Association (heartlandsoccer.net) runs the Kansas City league, with clubs on both
sides of the Kansas/Missouri line. Its tournaments and futsal league are on HTG Sports (above); the
outdoor league is published only on Heartland's own CGI pages, which answer `requests` sent with a
browser User-Agent, no proxy and no bot challenge. `scripts/import_heartland.py` is the driver and
`heartland-scraper.yml` runs it weekly.

- `reports/cgi-jrb/subdiv_results.cgi?level=Premier&b_g=<Boys|Girls>&age=<U-12>&subdivison=<n>` (the
  site spells the parameter `subdivison`) lists a subdivision's teams in a `table.text`, then its games
  in `table.seasonborder`: one `tr.text` per game reading date, game number, time, home, home score,
  visitor, visitor score. The date (`Aug 9 (Sun)`, Thursday written `Thr`) has no year and is printed
  on the first game of its day only. Take the season's year for the date's month (the start year for
  August-December, the next for January-July), or the year before (a site still showing last season
  after Aug 1), whichever falls on the printed weekday. A fall date never moves into the next season.
- Read a Heartland name's age without `respell_ages` (`age_from_name` on the raw name). Names write bare
  and glued two-digit numbers as U-ages
  ("Manhattan Surf Blue 10B" plays U-10) as often as birth years, and respelled, 5 of 941 fall-2026
  names read two to seven boards older than their division; unread, such a name takes its division's age when
  the division is one cohort, and is left out in Boys U-14/15.
- A Heartland name stating two U-ages is left out, except `U18/19`: both sit on the u19 board, so the
  name states one (owner, 2026-11-14).
- A linked team named by one birth year and no other number (`KC Atletico 2012B`) is filed on its
  stored team's board when that board is one younger than the year's own, the band where the year is the
  older one (2012/13 for 2012), and the genders match (`file_on_stored_board`, owner, 2026-11-30). Its
  team report row reads `birth year 2012, linked team's board used`. Only Heartland does this; every
  other driver's `off_board_links` refuses a link off the board its own reading gives.
- A division and subdivision the league does not run answers a "Select Subdivision Error" page of about
  350 bytes, which names an administrator's email: scrub it from any fixture. The Premier form lists U-9
  to U-17 by year plus the combined U-14/15 and U-18/19, subdivisions 1-13. A division can answer only the
  error page for a half-season (fall 2026 boys stopped at U-14/15); the driver walks it anyway.
- `level=Recreational` (form fields `b_g1`, `age1`) is the rec league. Never build it (owner, 2026-11-14:
  Premier only).
- Every team reads `<4-character team number> <name>` (`7210`, `721A`). The number encodes age,
  subdivision and slot and is reissued every half-season, so the provider team id is
  `<year><fall|spring>-<number>`. A bare number would carry a link onto a different team.
- The club codes on the seedings page are member organisations, not clubs: `KPSL` covers dozens of
  clubs and many teams are "Non Member". Read the club from the team name, through the driver's
  `HEARTLAND_CLUBS` table for the clubs PitchRank stores under another spelling.
- The owner's state for a club goes in `CLUB_STATES`, never into `HEARTLAND_CLUBS`, and is used only to
  create a team that matched nothing. Both the club name and a state are matching inputs: a shorter club
  name made already-linked teams match nothing and be created again, and a state sent 12 linked teams to
  review, by scoring their teams stored in the other state lower.
- Kansas City clubs are stored on both sides of the line, sometimes under two spellings of one club
  (`Kansas City Athletics` in KS, `KC Athletics` mostly in MO). Pool every spelling before reading a
  club's state from its stored teams, or the spelling a name happens to use picks the state.
- Search every team against stored teams in Kansas, Missouri and none, in the roster pass only (see
  Provider Matcher Name Parsing). A stateless team that matches nothing is held for the owner
  (`held`), never created.
- Clubs name the squads of one age by words no shared gate reads (KC Athletics' `Borussia`, `Genoa` and
  `Monaco`, Toca Fusion's `Premier` and `Championship`), and the club read from a stored name swallows
  that word (`KC Athletics Genoa u11B` reads as the club `KC Athletics Genoa`), so the squad gates find
  nothing to compare: on 2026-11-14 that shape held 81 teams as conflicts on 32 stored rows, and linked
  `BK Academy FC U10 Zizou` to `Dinho`. `SquadWordRules` (`src/models/squad_word_rules.py`, mixed into the
  Heartland and HTG Sports matchers) refuses a candidate when each name carries a squad word the other
  lacks, and sends a team naming a squad to review against a stored row of its club naming none
  (`SPORTING BV U12G`): once its named siblings are refused it is the only candidate left, and it could
  be any of them.
- Before comparing, it strikes the team's own club spellings. A spelling of one word (`KCL`, `TFAC`), one
  the written club repeats (`KC Legends Maestros` beside a stored `KCL Maestros`), or one not wholly in
  the team's name (the cell's `Kansas City Athletics` for `KC Athletics Borussia`) is struck whole, with
  the initials of every run of its words (`KC` of `Kansas City`). Any other spelling was read from the
  team's name and can carry the squad word, so it is struck only from its first word through the first
  run of words the other name or a whole-struck spelling carries (a code ahead goes too: `SWMO` of
  `SWMO Rush`), and wherever the other name writes a run's initials (`LA` for `Lawrence Arsenal`).
  Stopping at that run keeps `Manchester` in `KC Athletics Manchester City`, where the cell's `Kansas
  City Athletics` vouches for `City`. The check strikes the club the team is filed under even on Tourney
  Central's second pass, which gates on the written club: struck whole, `KC Athletics Courage` would take
  its squad word with it, and the club gate admits a stored `KC Athletics Coraggio`. Never strike the
  candidate's stored club: the club gate admits a near spelling (`KC Atletico` beside `KC Athletics`)
  whose words are what tells it apart.
- Names are read canonical, without case, accents, apostrophes and dots inside a word (`Steamer's`,
  `K.C.L.`), or a trailing state code in brackets (`KC Athletics U11B (KS)`), and split around a glued U-age but never at an inner capital, since club words are struck
  word for word and a club's `McCarthy` must strike a stored `MCCARTHY`. A word of four or more letters
  abbreviates one it begins (`Champ.`); a four-letter code keeping a longer word's first letter and the
  rest of its letters in order stands for it, as BSSA writes squads (`CHTA` for Cheetahs); adjacent words
  stand for the word they spell run together (`Mc Nutt`, `De La Salle`); and a league written as one word
  reads as the tier gate reads it (`ECRL` as `ECNL RL`).
- Never fetch `seedings.cgi`, `team_results.cgi` or the member-clubs page. The first and last list
  coaches', managers' and club officers' names, emails and phone numbers, and the results pages carry
  everything the import needs.
- Season archives hold standings only, so only the current season's games can be imported.

## Demosphere Pages

Demosphere ("Elements", `elements.demosphere.com`) hosts league sites keyed by a numeric site id. NCSL
(Northern Virginia, with some DC and Maryland clubs) is `80738` and the North Puget Sound League (Washington) is
`74274`; Fall 2026 is the season the driver was built against. Pages are server-rendered HTML and answer `requests`
sent with a browser User-Agent, no proxy and no bot challenge. `scripts/import_demosphere.py` is the driver and
`demosphere-scraper.yml` runs it every Sunday night (Arizona), one league after the other; its `LEAGUES` map holds
each site's league name, state, seed club and whether its team names open with a team code. A run with no `--season` tries the
current season and then the one before it, because a season is not listed until it is published, and the last one
stays readable through the seed club's month pages (below). Teams held as conflicts are reported and do not turn the run red; a failed link or an unreadable row does. `robots.txt` disallows `/scripts/` and `/_sin/`, and venue links point into `/scripts/`: never follow one.

### Pages and ids

- `/<site>/schedules/<Season>/<division key>.html` is the source. `td.hdr` carries the division name
  (`GU13 Division 4`), and NCSL also writes it in a `var tgname`; the North Puget Sound League writes no
  `tgname`, so the driver falls back to `td.hdr` and reports a page with neither, since a blank division loses
  every team's age bound and gender. A `tr.gm-hdr-5d1h` row dates each day ("Sat, September 12, 2026"), and each
  `tr.sch-main-gm` is a game with `data-gamekey`. Team cells are `td.schedtm1` (home) and `td.schedtm2` (away)
  with `data-tmkey` (team key) and `data-cbkey` (club key); the text is the full name, which NCSL opens with a
  team code (`NG14107 Villarreal VA Azul G2013/14`). The North Puget Sound League writes no code (`NSC BU16B`),
  so its row sets `team_codes=False` and a name opening with `B10` or `U13` keeps that word. The score cell reads
  `2-1`, `FFT` for a forfeit, or `vs` or nothing for an unplayed game. A row whose two team cells are both blank
  (no `data-tmkey`, no name) and that has no score is an unfilled slot and is skipped; a row blank on one side
  only, blank on both with a score, or missing a team cell is reported as unreadable.
- A club page can list a team in a division that has no schedule page. The site's (Apache) spelling corrector
  answers that address with `300 Multiple Choices` ("could not be found ... similar names") when several pages are
  near, a `301` to the page when one is, and 404 when none is. `_get` follows no redirect and reads a 300, a 301 or
  a 404 as no page; followed, the 301 would read the near-named division's games a second time. The driver notes
  such a division in the run's summary and walks on, since it holds no games. Every other answer stops the run at
  once, any other redirect included, and so does a club page, seed schedule or month page with no page at its address. A walk that
  finds no division of the season, or in which no division has a schedule page, is a problem and turns the run
  red. The
  North Puget Sound League's Fall 2026 walk met three 300s on 2026-11-22, each listed for one team, and one 301
  (division `116590779` to BU12 Division 4, `116590797`) on 2026-11-23.
- `/<site>/teams/club/<club key>.html` names the club (`h1.dii-hdr-cb`, the first text node) and links every
  team as `/teams/<season key>/<team key>-<division key>/TEAM.html`. It lists several seasons' teams; only the
  links carrying the requested season's key (next bullet) are walked. The North Puget Sound League also runs a
  Winter season for older girls (Winter 2026-2027, season key `116592460`), which the driver does not read: its
  season label is neither Fall nor Spring.
- `/<site>/clubs/schedule/<seed club key>.html` proves the site lists the requested `--season` and supplies its
  season key. It opens on the club's upcoming games, so once the club's season is over it reads "No games found"
  and links no division. The driver then reads the month pages it links (`<seed club key>.<year><month>.html`,
  month unpadded) that fall in the season, newest first, and treats the season as not listed only when none links
  a `/schedules/<Season>/` division. A month can hold two seasons' games (the North Puget Sound League's December
  2025 held Fall and Winter), so the season key is read only from team links whose division is linked under the
  requested season.
- A bare directory (`/<site>/schedules/<Season>`) answers 403 and `/<Season>.html` answers 300. Neither is a
  block, and neither lists divisions. NCSL has no league-wide division index that plain `requests` can read, so
  the driver walks outward from the seed club: a division page carries each team's club key, and a club page
  links its divisions.
- No page has a state field.

### Reading a Demosphere team

- **Age** comes from the team name, read through the label key in CLAUDE.md; the division's U-age fills in only
  where the name gives no usable age (owner ruling 2026-10-29). The division also bounds the name, as in
  Athletes2Events: a team plays up and never down, so a `B12` tag in a BU12 division is U12 (not birth year 2012)
  and a bare `2014` there is 2015, while a bare `2014` in a GU13 division could be U13 or U12 and stays U13. A
  four-digit `B2012` older than its division, a name older than its division and a name with two U-ages leave the
  team out.
- **The listed club is not always the club.** VISTA is an association whose listed club ("VA Indpt Soccer Team
  Assoc - Travel") shares no distinctive word with the clubs under it ("VISTA HL92 Soccer Academy"). The driver
  uses the listed club only when the team name opens with one of its distinctive words (Soccer, FC and United
  do not count) and otherwise cuts the club from the name, after cutting a glued birth year (`2011G`, `14B`) or
  band (`13-14`) off it.
- **State.** A team takes its club's state when the club's stored teams agree on one, and the league's when none
  is stored. A name carrying another state's tag (`(MD)`), or a club whose stored teams disagree with each
  other, is held for a person: NCSL spans Virginia, Maryland and DC clubs.
- A game between two boards is imported and also listed in `*_cross_age.csv`, as in Importing Athletes2Events
  games above. `off_board_links` refuses a link whose stored board differs from the one this run files the team on.
- The provider team id is `<site>-<Season>-<team key>` (`80738-Fall2026-114577143`). The season label is in it
  because a team key may outlive the squad behind it, so each season starts unlinked and re-matches by name.
- Fixtures under `tests/fixtures/demosphere/` have club contacts' names, emails and phone numbers replaced by
  placeholders; a test fails on any contact detail that is not a placeholder.

## Sports Affinity Pages

Each state association has a site at `<site>.sportsaffinity.com`, public HTML behind Incapsula. The first hit answers
a 302 to the same URL plus cookies, so use `requests`, which keeps cookies across a redirect; `curl` without a cookie
jar loops. `scripts/scrape_affinity_or_tournament.py` is the shared engine, and the WA scraper is a separate copy. A new
state runs weekly on Sunday night by default, as a copy of `hi-scraper.yml` with its look-back set to the other states'
7 (the `days_back` input default and the `${DAYS_BACK_INPUT:-21}` fallbacks, which scheduled runs use) unless that
league also posts scores late. Its cron has to fire at or after `HARD_STOP_AT`
(`scripts/team_cleanup/apply_stage.py`), and the workflow joins `WRITER_WORKFLOWS` there.

### Finding a state's leagues

- The site's league directory is `https://<site>.sportsaffinity.com/tour/public/info/tournamentlist.asp?section=gaming`.
  Add `&tourtab=past` for past seasons, and drop `section` for the Tournaments tab. Each row links `accepted_list.asp`
  with a `tournamentguid`, sometimes on a league subdomain (`gs-fall26schedule.`) that serves the same pages.
- No list of sites exists: the certificate is a wildcard and search engines do not index these pages. Try likely
  names. An unknown subdomain answers 200 with an empty `<title>`; a real one puts the association in the title.
- Use that directory, not `sctour.sportsaffinity.com`, which opens one league by organization and tournament id and
  lists no organization's leagues.

### Pages

- `accepted_list.asp` takes `&show=boys` or `&show=girls`. Division rows sit inside layout tables, and a layout row
  holds every division link, the first division's first. Skip any row holding a table, or that division is lost.
- Division labels differ by site (`BU13`, `Boys 12U Premier`, `B12U`, `G15-19U`, `12UB Pre GPL`,
  `17/19UB CH/CF North`). A form the parser cannot read matches no flights. The workflows' stale-GUID error fires only when a whole league matches none, so one unread form
  beside readable ones loses its divisions in a green run. When adding a league, compare the `Matched flights` counts
  in the log with the site's division list.
- A division spanning two boards (15/16UB) is no cohort, so a pass skips it unless the tournament sets
  `mixed_age_divisions`, which scrapes it once on its youngest age's pass. Set it only with a matcher that reads each
  team's own age, such as `AffinityStateLeagueMatcher`: the plain OR and UT matchers would file every team at that
  youngest age. `skip_divisions`, a tuple of whole uppercase words, drops a division such as Georgia's rec `19U BOYS RIAS`. The parser reads no age from that
  label, so test the skip on one it does, or the test passes with the skip deleted.
- A ladder division links its Schedule & Results cell to `schedule_ladderview2.asp`, which can be unpublished.
  `discover_flights` takes either link as a flight, and `scrape_flight_games` reads the games from
  `schedule_results2.asp`, which lists a ladder flight's games too.
- Some knockout rounds' rows have no pool-slot cell (`A2 vs A3`): nine cells with `vs.` seventh, against ten with it
  eighth. The engine reads them only once played, in every tournament: an unplayed slot can name a stand-in
  (`Winner SF Game# 787602`) that the importer would create as a team. Eight-cell rows (Hawaii and Utah divisions with
  no score cells) match neither shape and are skipped.
- `schedule_results2.asp` marks a forfeit in the score cell (`2F`, `4 F`) and with `Forfeited Game` in the team cell, and
  a game called off with `0 CC` or `CSC`. None is a result, so import nothing. A shootout reads `1- 2PK` against
  `1- 4PK` and is recorded at its regulation score as a draw, as Athletes2Events records its shootouts.
  `_regulation_score` reads only plain goals or that shape, so every score-cell mark above, and `1D`, drops the game.
- The WA copy (`scripts/scrape_affinity_wa_tournament.py`) reads no ladder link, nine-cell knockout row or shootout:
  it matches only `schedule_results2.asp` links, skips rows under ten cells, and takes digits-only scores.
- The weekly workflows default `DAYS_BACK` to 7, and the engine drops a past game whose score is still blank, so a score
  the league posts after the next weekly run falls outside every later window and never lands. The window only filters
  rows: `main()` in `scrape_affinity_or_tournament.py`, which the GA, HI and UT scrapers reuse, reads every matched
  flight whatever the window. A wider look-back therefore costs no extra page loads. `hi-scraper.yml` defaults to 21,
  because HYSA posts scores more than a week after its games (owner, 2026-12-03). The daily job check's Unscored games
  line flags a scheduled provider whose recent games are mostly unscored (thresholds in `scripts/check_scheduled_jobs.py`). To catch up, dispatch the state's
  workflow once with a larger window (`gh workflow run or-scraper.yml --ref main -f days_back=60`). The import fills a
  stored blank in place, except where the team's provider id now points at another team row; then it adds a row beside
  the old blank. Confirm from the data, not the run log: unhidden past blanks fall and no second copy of a game appears.
- To check a stored blank against the live page, strip a trailing `Forfeited Game` from both team cells before
  matching. The provider id is a hash of the name, so an unstripped forfeit matches no game on its date and reads as
  moved or dropped. A forfeit never imports, so its blank stays blank for good: hide it (`is_excluded = true`) rather
  than wait for a score. Scores reading `1D` import nothing either; leave those blanks alone until someone checks what
  `1D` means.
- Pages answer `Content-Type: text/html` with no charset. The shared engine's `_fetch` decodes them as UTF-8 and keeps
  a charset the header does declare; it reads no `<meta charset>` (*Decoding an HTML response* under Request Pattern
  has the full rule). The WA copy's `_fetch` still returns `r.text`, which reads them as ISO-8859-1. A name feeds
  `_team_hash` in both, so any change to the decode changes the provider id of every team whose name is non-ASCII:
  count those names before making one.

### Competitive or rec

List only a competitive league; PitchRank never imports rec (*Rec, small-sided and adult play* under SincSports). A
league's name does not settle it, so read its team names first. Club names with age labels mark a competitive league
(`13UB - HSC Bulls 13/14B - II`), even when a squad goes by a nickname or a coach's surname (`RUSH Azul`). A town or
rec program, or a nickname or surname with no club behind it, marks rec (`XFRec BU13 Blue Falcons`,
`Duvall B07 Love Hulking Zombie Pig Dogs`). Grade-based divisions (`Grade 3/4 Boys D1`) are town leagues too. Check
the games as well: a league can carry many divisions with no scored games.

### A cup or other knockout event

- Set `results_only` on a cup's `TOURNAMENTS` entry, and leave it off a league's, which keeps its fixtures. A cup can
  post knockout games before their teams are known, under stand-in names the matcher would create as teams; a played
  game names the teams that played it. The engine's own knockout rule covers only nine-cell rows, and every game row
  the 2026-27 State Cup has posted has ten cells.
- Before an event's first import, count each division's played game rows on `schedule_results2.asp` (first cell a
  game number, both score cells filled, by cell count) against the `N games` the engine logs for that division, which
  is half its CSV rows. Run with a `--days-back` that covers the event's dates; forfeits and called-off games account
  for an expected shortfall. A row shape the parser does not know is dropped with no log line in a green run: the 2026 Founders Cup's knockout rounds were lost that way until the owner
  listed one team's real games. A `results_only` scrape emits no unplayed game, so it cannot show whether later rounds
  remain; read the page's round headings (`Quarter Final`, `Semi-Final`, `Final`) before calling an event finished.
- A cup draws squads from other leagues, which hold no Affinity alias. Before the entry reaches a scheduled run,
  build the matcher with `dry_run=True` and the event's own provider id, so existing aliases link, with the client
  wrapped so every insert, update, upsert and delete is recorded and refused (the replay under *Provider Matcher Name
  Parsing*). Pass every scraped team through `_match_team`, count the `created` results, and group them by club,
  board and gender as that replay says. Before the first import, settle with the owner only the created teams that
  look like MLS NEXT or Elite Academy squads: the merge tools hold any pair whose row carries a Modular11 or MLS NEXT
  registration, so a copy of one cannot be merged afterwards. Merge the rest after the import. A dry run of the
  2026-27 Oregon State Cup on 2026-11-11 linked 39 of 80 teams and would have created 41, 11 of them MLS NEXT or
  Elite Academy squads stored under other providers.

## Provider Matcher Name Parsing

Rules for a provider matcher that gates fuzzy candidates on the team name
(`src/models/soccereventsgroup_matcher.py` follows them):

- Avoid `game_matcher.extract_team_variant` and `extract_distinctions()["coach_name"]` as a
  squad gate. Both read a hyphenated tier after the age ("ECNL-RL", "Pre-ECNL") as a coach,
  so two spellings of one squad are rejected and a duplicate team is created.
- Gate squads on `colors`, `directions` and `team_number` from `extract_distinctions`, squad
  codes (N1, S2), and tiers via `squad_name_gates.extract_tier_tokens` / `tiers_conflict`,
  dropping "ga" on a boys team (Girls Academy is girls-only, so there it means Georgia).
  Count a squad number or code only when both names carry one; Utah, YSSL and Athletes2Events are
  stricter, and a squad number on one side only counts there (see their sections). Leave `location_codes` out: it
  collects leftover words ("Lou" of "Lou Fusz") and rejects real matches.
- Strip the club from both names before reading squad marks, or a club's own words
  ("Blue Fire", "Blue Star") read as colors.
- Extract the club yourself before calling `extract_club_from_team_name`. Normalize a glued age
  and gender ("U15G", "14uG", "BU07") to `U<n>`, strip a leading U-age, and cut the name at a
  bare two-digit band ("14/15") or a Boys/Girls word. Left in, a glued form or a bare band stays
  in the club, and a leading `U12` yields no club at all. Collapse dotted initials too:
  `extract_distinctions` reads the "S" of "S.C." as the direction South.
- Break equal scores on an exact name match, then a same-state candidate over a stateless one;
  send a remaining tie to review rather than taking the first candidate.
- Leave review-queue confidence to the base `_create_review_queue_entry`, which caps it at
  `src/tournaments/alias_writer.REVIEW_QUEUE_CLAMP` (0.89); an override that calls `super()` needs
  no clamp of its own. `team_match_review_queue` requires 0.75 <= confidence < 0.90 and the clamp
  covers only the upper bound, so a score below 0.75 is refused, logged and dropped.
- When two teams registered in one event link to the same PitchRank team, they are two squads:
  hold each new fuzzy link to it as a conflict, and keep a link that was already approved or
  whose team row carries the provider team id (`import_soccereventsgroup_event.shared_links`).
  SincSports discovery cannot hold a link (its `held` list is only for names that settle no
  age), so the matcher refuses: a fuzzy match that would auto-link to a team in
  `SincSportsGameMatcher.claimed_team_ids` gets its own row, which a merge can repair. A
  registration already linked keeps its team; otherwise the first in the list to match it does.
- Match a team before holding it for its state. `Athletes2EventsGameMatcher._fuzzy_match_team` returns
  None for a team with no state, and `_fetch_candidates` reads one state or null, so a roster pass that
  holds a team for an unsettled state before matching also keeps it from the stored row it already is:
  a Heartland pilot held 64 of 105 Boys U-12 teams that way. Hold only a team that would be created. To
  match a stateless team in the roster pass, give `_fuzzy_match_team` a stand-in state that equals no
  stored `state_code`, and widen `_candidate_state_filter` to the league's states and null, as
  `HeartlandGameMatcher` does with `REGION_SEARCH`. Keep the stand-in out of `_match_team`, whose create
  gate opens for any truthy state.

To test matching against production without writes, construct the matcher with
`dry_run=True` and a provider id that has no aliases, so every team goes through fuzzy
matching; for teams that already have aliases under the real provider id, patch
`_match_by_provider_id` and `_match_by_alias` to return `None` instead. Teams an earlier real
run created then appear as existing candidates, so the replay's link counts overstate what a
first run on a fresh event does. A dry run creates nothing, so it also cannot show a team
linking to one created earlier in the same import. Check that offline: group the provider's
teams by club, board, gender and the words the matcher compares. Any group of two or more can
fuse into one team on a real run.

Score names in the replay the way production does. `src.models.game_matcher` uses rapidfuzz
wherever it is installed, but no requirements file names it, so CI and the Actions workflows
score with difflib. Set `sys.modules["rapidfuzz"] = None` before anything imports
`src.models.game_matcher`, which picks its scorer at import. Where a link turns on a near-tie
between two stored copies of one squad, replay under both scorers, since they can rank the pair
differently.

When a replay compares a branch with a control, pass both runs the **same** provider id (one with
no aliases, or the real one with those lookups patched): a dry run's created team id is a `uuid5`
of the provider id and the team (`GameHistoryMatcher._new_team_id_master`), so two different ids
make every created row differ. An Athletes2Events or Tourney Central team report holds the club
split of the code that wrote it and no written club, so re-split each row with the code under test
before matching it; a YSSL report carries `club_as_written`.

Run that replay before shipping any matcher, and above all one reused from a sibling
league. Wrap the client so every insert, update, upsert and delete is recorded and
refused, record each would-be creation with its club and state, and read every link by
hand. Treat a high create rate as a finding, not a result: the Oregon matcher reused
unchanged for Utah would have created 167 of 195 teams, most of them already stored, and
linked squads of different coaches, because Utah writes bands, U-ages and coach initials
where Oregon does not. Diff the link list between runs and judge each added or removed link.

Replay a rule written from one event's misses on the provider's other saved team reports as well (for
Athletes2Events, `data/raw/athletes2events/<event>_<timestamp>_teams.csv`; gitignored, so in the main
checkout only), since the event it came from cannot show what it breaks elsewhere: Athletes2Events
rules that took event 198 to 46 right and 0 wrong made 3 wrong-squad links on event 137 (2026-11-19).
Grade those events against where the provider's approved aliases resolve through `team_merge_map`. An
alias whose `match_method` is `fuzzy_auto`, or one pointing at a row the event's own import created,
only corroborates: a matcher made it, so it is not independent evidence. A stored candidate with games
on the event's own dates in another competition is not that event's squad.

Save every input the matcher read in that replay. When a review round edits a matcher rule, keep the
code from before the round (a throwaway worktree filled from the tree the round recorded with
`git write-tree`: `git read-tree <tree>`, then `git checkout-index -a -f` inside it), replay the saved
inputs through that copy and through the current code against the same live rows, and diff the two.
Comparing the branch with `origin/main` shows the change as a whole, never what one round's fix
altered: on 2026-11-16 the round-to-round diff caught 8 regressions a green unit suite and a 37/37
mutation battery missed, because no fixture put a club spelling the written club repeats at the front
of the name (`KC Legends Maestros` against a stored `KCL Maestros`). A replay script that imports from
a tree usually runs inside it, so give every output an absolute path outside both trees: a relative
one lands in the working checkout, or disappears with the throwaway copy.

### Squads, ties and region when names differ from the sibling's

`src/models/affinity_ut_matcher.py` is the worked example; the rules generalize.

- **Match first by squad key.** `squad_key` and `cohorts_compatible` from
  `scripts/find_squad_key_duplicates.py` pair one squad's spellings across providers.
  Take a stored team only when exactly one live row (`is_deprecated` false) agrees, and fall
  back to fuzzy matching otherwise. Pass a band as a band (respelling a glued B1314 as
  13/14), never as a bare year: the reader treats a band as one cohort and a bare year as
  two, so rewriting 13/14B to 2014 first admits a U12 row.
- **Cover the key's blind spots.** It drops league words and any token that reads as the
  club's initials or a noise word, so `Black AS` and `Black SA` share `{black}`, and
  `C Santos ECNL RL` shares a key with `C Santos`. Check coach initials and squad numbers
  separately, and treat a competitive tier named on one side only as a different squad.
  Unlike the both-sides rule for squad numbers above, Utah counts a squad number present
  on one side only as a different squad, because it writes `Black SL` and `Black SL 2` for
  two squads; take that exception only for a league that does the same.
- **Read squad marks anywhere after the club**, not only at the end: `ZZ Black` against
  `MH Black` is two coaches. Read a squad number with the initials removed, or `Black 2 DW`
  hides its `2`. Keep state codes readable as initials, since a coach is often `NV` or
  `CO`, except the league's own code, which its club names carry (`City SC UT`).
- **Refuse a tied best match.** When two stored squads score alike, a name that names
  neither cannot choose. Send the tie to review where the matcher has a review path, as
  the rule above says; an autocreating matcher has none, so refusing there creates a team.
  `refuse_tied_best` is a class attribute on `AffinityORGameMatcher`, false by default and
  set true by the Utah subclass.
- **Ask a club's state only within the league's region.** Asked nationally, a generic
  club word answers for another state (`Avalanche` resolved to Virginia and sent Utah teams
  there). Treat a club containing an ilike wildcard (`%`, `_`, `*`, `\`) as unknown. The
  region is the `region` class attribute on the Utah matcher. `AffinityStateLeagueMatcher` replaces
  it in `__init__` with the league's own state, so a class attribute on its subclasses has no effect.

Where a league names squads in words no gate reads (`RUSH Azul`, Albion's `HNL` and `WND`),
replace Utah's coach-initial and squad-number checks, as `_squads_conflict` does in
`src/models/affinity_state_league_matcher.py`, a subclass of the Utah matcher: any difference in a
squad's own words, one-sided included, is a different squad. U18 and U19 share the u19 board, so
compare stated U-ages too, but not birth-year bands, because HYSA labels an `08/09` squad either
18UB or 19UB.

**An Affinity state league matches each team at its own age.** A division mixes ages and a team can
play up, and `match_game_history` hands both teams the row's one age. Looked up at the other team's
age, a team misses its stored row and is created as a duplicate on the wrong board; it is not
half-matched. So `AffinityStateLeagueMatcher._match_team` swaps in `_own_board(team_name)`, and the
row's age stands in only for a name stating no board's age. Storage needs nothing: `games.age_group`
stays blank on Affinity rows, and rankings read each team's age from `teams`. Utah's scraper holds
these games instead.

**Check a new league for same-day rematches before its first import.** An Affinity provider outside
`SCHEDULE_ID_SUFFIX_PROVIDERS` keys a game on its date and two teams, so the second game of a doubleheader
is dropped, counted only among the ordinary perspective duplicates, and Georgia had two. Joining that set
changes every uid, so do it before any game is stored. It does not cover everything: `_make_composite_key`
and `idx_games_unique` hold no `schedule_id`, so two games with one home team and one scoreline, blank
fixtures included, still collapse to one row. Georgia's swap home and away, so they stay two. Check that
with `_make_composite_key` on the real scrape: `test_enhanced_pipeline_gotsport_rematch`'s `_run` stubs
the insert, so a test on what it records cannot see this.

**In a state league matcher's `_own_board`, read a name's age with `read_label`**
(`src/tournaments/cohort_labels.py`), not `age_from_name`, which reads `B17U` as born 2017. Run it over every real name beside a hand reading
before trusting it, and respell what it misses in the matcher's `_prepared` hook: Georgia's `BA12U`,
`COS CREW14U` and bare `B14`, which `read_label` takes as a birth year. Respell `B14U` and `13UG` as
well, since `_AGE_MARK` misses them: without that the UT club reader takes the whole name as the club
for any club missing from the map, in a green run. Pin the season in any test of a birth-year name,
because `read_label` defaults to the wall clock.

**A written club stops short of a branch.** Every word of a club spelling is struck from the squad,
so `Hinesville Waycross` as a spelling makes Waycross the same squad as Hinesville. Map `Hinesville`,
and `Waycross` stays a squad word. A club the UT reader cuts wrongly still needs an entry mapping
to itself: `Champions FC Boys 13U` would be club `Champions FC Boys`.

**Read every new team beside its stored clubmates, not only the links.** A clean guarded run says no
link is wrong; it cannot say a link was missed. Two causes of a refused real squad show in no safety
count:

- OR's variant gate reads league tags (`GPL`, `CH/CF`), the letter of `U15 B` and the `SC-` of
  `SC-U15B` as squads. Georgia sets `_affinity_variant_gate_required = False` in `__init__`, after
  `super().__init__()` assigns it, because the squad-word rule is the stricter one on real differences.
  Hawaii keeps the gate.
- `refuse_tied_best` refuses a tie, so a stored duplicate can block the right row: `Savannah United
  12B West` tied with `Savannah United 11/12B West`, and OR's fuzzy candidates include deprecated rows,
  so a merged-away row can do the same. Georgia takes the club's one live row under the league's exact
  name first, checking the club because the create path strips a club prefix, so a short stored name such
  as `U13B` is not unique. A test of this has to show the rows tie: with the lookup removed it must find
  no match, not a lower confidence.

Each refusal costs a duplicate the merging-duplicate-teams skill can fold; each wrong link
fuses two squads. Lean toward refusing.

### Mirroring the Soccer Events Group matcher for a new provider

Four things a first-draft port gets wrong. Symbols are named rather than line-numbered: the
shared helpers moved out of the Soccer Events Group matcher on 2026-09-20 and every line
anchor into that file went stale in the same commit.

- **`_fetch_candidates` is on the subclass, not the base.** It is defined on
  `SoccerEventsGroupGameMatcher` and called from its `_fuzzy_match_team`;
  `GameHistoryMatcher` has no equivalent. A new matcher that inherits the base and mirrors only
  the obvious overrides raises `AttributeError` the first time registration reaches candidate
  matching.
- **Never clamp `_calculate_match_score`.** That override adds `club_variant_match_boost` and
  caps at `min(1.0, ...)`. `REVIEW_QUEUE_CLAMP` is 0.89 while `auto_approve_threshold` is 0.90
  (`config/settings.py`, enforced in `GameHistoryMatcher._match_team`), so clamping ordinary
  scores makes `fuzzy_auto` unreachable and turns every auto-link into a review. The base
  `_create_review_queue_entry` caps review rows; a subclass's only clamps are the equal-rank tie
  demotion inside the candidate loop (`_fuzzy_match_team`, or `_fuzzy_match_once` in the
  Athletes2Events matcher) and, where `SquadWordRules` is mixed in, its demotion of a stored row
  naming no squad.
- **The shared name helpers live in `src/models/tournament_name_gates.py`**, which Soccer
  Events Group and Athletes2Events both import: `canonical_team_name`, `club_from_team_name`,
  `without_club`, `without_state_tag`, `tier_tokens`, `is_boys`, `squad_marks` and `squads_conflict`, the
  single-word readers `AGE_WORD`, `begins` and `initials`, and `squad_numbers` with
  `squad_number_fits`: take a new provider's ages, abbreviations, club initials and squad
  numbers from these rather than writing another copy. Two hooks keep
  the providers apart — `pre`, a callable applied before anything is read from a name, and
  `tier_extra`, the tiers the shared set omits. **Bind `tier_extra` explicitly.** Its default is
  empty, and `TOURNAMENT_TIER_TOKENS` (`pre`, `aspire`, `ea`, `ad`, `hd`) is in neither
  `squad_name_gates.TIER_TOKENS` nor that default, so a bare call stops telling "GA Aspire" from
  "GA" and "Pre-ECNL" from "ECNL". Each matcher wraps the shared `squad_marks` in a local one
  that binds it (Athletes2Events binds `_TIER_EXTRA`, that set plus `ea2`); emptying that binding
  flips 9 of the 16 parametrized tier cases in `tests/unit/test_soccereventsgroup_matcher.py`
  (measured).
  `scripts/import_soccereventsgroup_event.py` imports `canonical_team_name` from the matcher
  module rather than from the gates module, so that re-export is load-bearing.
- **A club the host writes under another name must be stripped from both sides.** Where the
  driver expands a written club to the name PitchRank stores, the stored form does not occur in
  either team name, so stripping it alone leaves the club's own words to read as squad marks —
  "Crossfire Select" leaves `select`, a tier token, and every stored row whose name omits the
  word is then refused. Stripping only the written form inverts the defect onto the rows that
  carry it. `Athletes2EventsGameMatcher._without_club` strips both, and the driver carries the
  written spelling on `TeamRow.club_as_written`. The rule holds wherever a matcher maps a
  provider's club spelling to the stored name: `PlayMetricsGameMatcher` maps through
  `STORED_CLUB_NAMES`, keeps the written spelling on `self._written_club`, and passes it to
  `_club_words` beside the stored name.
- **`squad_name_gates.py` is under `src/models/`**, not `src/utils/`.

**Three hand-written test registries must gain the new matcher.** `AUTOCREATING_MATCHERS` in
`tests/unit/test_provider_matcher_dry_run.py` is keyed by provider code, so a new code built on an
existing matcher class needs its own row (`playmetrics_tournament` reuses `PlayMetricsGameMatcher`).
`test_every_pipeline_branch_is_listed_here_or_pinned_elsewhere` fails for a pipeline branch the
list lacks, unless `PINNED_ELSEWHERE` names the test file that pins it. A matcher whose `_match_team`
never creates a team also goes in `NEVER_CREATE_ON_MATCH`, or its identity tests fail on `None`.
`PIPELINE_KWARGS`, beside the list, must carry any constructor argument that changes what the
pipeline's matcher matches or creates (the tournament branch's `default_state_code=None`); nothing
checks it, so a missing entry tests a matcher the import never builds. The other two registries are
unchecked, so omitting one passes green while covering nothing: the `(provider, cls, create)`
parametrize list on `test_autocreate_writes_nothing_in_dry_run` in that same file, which calls the
named create helper with `dry_run=True` and asserts `insert` was never called; and `_SUBCLASS_PATHS`
in `tests/unit/test_birth_year_guard_wiring.py`. A matcher that creates only from a roster pass must
also join `REGISTRATION_MATCHERS` in the first of those files, or its identity tests run against a
team it never creates. A mixin that overrides `_fuzzy_match_team` (`SquadWordRules`) needs its own
`_SUBCLASS_PATHS` row: the test inspects only a class's own `__dict__`, so a mixin's override is never
seen through the matchers that mix it in. The mixin must also come ahead of the matcher it extends in
each class's bases, or it is never reached.

And the matcher needs its own branch in `EnhancedETLPipeline._ensure_initialized`'s provider
chain (`src/etl/enhanced_pipeline.py`): the `else` fallback constructs a bare `GameHistoryMatcher` **without** `dry_run`, so until
that branch exists the provider's `--dry-run` import still writes aliases and review rows.

A new provider is not finished until its driver has dry-run end to end against the production
database (roster pass and the import's own dry run), with the provider's `teams`,
`team_alias_map`, `team_match_review_queue` and `games` rows counted before and after to show
zero writes. Read-only page scrapes and a green unit suite do not count: only that run surfaces a
missing provider row, an unfilled club map and wrong links, so read its team report before calling
the provider done.

Then import, and merge the copies afterwards, as every provider does: link what matches, create what
matches nothing (the provider's own holds still apply), and run *Check a roster pass's new teams for
near-duplicates after the import* below. Asking the owner to settle near-duplicates or hand-paste alias
links before the first import drew "Why is this so different than any other provider we have added?
Why are we trying to re invent the wheel" (2026-11-15). The one exception is in *A cup or other
knockout event* under Sports Affinity Pages: MLS NEXT and Elite Academy squads, which the merge tools hold.

### Carry two seasons, never one

A per-event tournament provider needs both, and they are not interchangeable:

- **Event season** — from the event's own start date (`import_soccereventsgroup_event.py:240-242`).
  Used *only* to interpret labels: validating a division's birth cutoff against its U-age
  (`division_birth_year`, `:245-268`) and reading a U-age in a team's name (`name_age_mismatch`,
  `:283-296`).
- **Board season** — `_soccer_season_year()` from the wall clock, used by `board_cohort`
  (`:271-280`) to decide which board a birth year sits on *now*. `main` passes it at `:752`,
  `build_roster` uses it at `:321`. Its docstring: "Boards move every Aug 1, so a team from an
  earlier season's event is filed by its age now, not by the label it played under."

Collapsing them files a historical event's teams onto a stale board, and base alias matching then
rejects the mismatched stored age (`GameHistoryMatcher._validate_team_age_group`). This is the same point
*Reading a Provider's Age Labels* makes below — a label does not carry its own season — applied to
the two places the season is consumed.

### Check a roster pass's new teams for near-duplicates after the import

A dry run shows no wrong link was made, but not that a link was missed. After each event's import,
take every row whose `outcome` in the run's team report is `created` and compare it
with the live teams (`is_deprecated` false) on the same `age_group` and `gender`, and on the same
`state_code` or none, as `_fetch_candidates` admits. One read-only `mcp__supabase__execute_sql`
query does it: a `VALUES` CTE over the created rows, joined to `teams` on those columns and kept
where `similarity(lower(t.team_name), lower(c.name)) >= 0.55`. Treat 0.55 as a starting point; it
surfaced every pair confirmed among the created teams at the 2026 Heartland Invitational.

It scores a created name with no club far below 0.55 against a stored name that starts with one:
Athletes2Events event 183's `BU15 Black N1` scored 0.26 against Apple Valley SC Storm N1 Black,
which already held an approved Athletes2Events alias under another team id (2026-12-01). For a
created row with a blank club, also compare the squad words left after each stored row's club
(`N1 Black`), the board's rows already holding an alias from the same provider, and the coach, read
from an earlier event's team report or a surname in the stored name (`teams` has no coach column).

A hit is a candidate the matcher's gates refused, not a confirmed duplicate: a club's other squads
match by name as well. Five of the pairs confirmed there had failed the club gate alone, linking as
soon as the gate also accepted a stored name that starts with the provider's club. HTG writes
`SPORTING BV` where PitchRank stores the club as "Sporting Blue Valley", and the stored name carries a
nickname before any age token, so neither the club read from the name (`SPORTING BV Real Madrid` from
`SPORTING BV Real Madrid 16/17`) nor `club_name` passes `is_same_club` against the provider's club.

Settle the hits with the merging-duplicate-teams skill, as copies to merge, not links to write: its
weekly scans skip the per-event providers and never reach a row created with no state, so run its
one-off pass over the event's created rows. Two created rows hitting one stored team are two squads,
and at most one of them is its copy.

### Measure a matcher change by replaying the copies a past import made

Measure a matcher fix meant to stop copies against the copies an import already made, not
against a unit fixture.
- **Find the copies.** A merge list in `data/backups/` (gitignored, so in the main checkout only) (the vetted `*merges*.json`
  file itself, not its `*_log_batch*` files) holds each pair as `merge_*` and `keep_*` fields, with
  `*_as_vetted` holding age group, gender, state and club. A list does not say which side is the
  copy, and either side can be. Take the copy to be the side whose `teams.provider_id` is the
  importing provider and whose `created_at` falls on an import date. Drop pairs with no such side.
- **Use the provider's own club.** `*_as_vetted` holds the club at merge time, so take the
  provider's spelling from any rename's `*_rename_*_before.csv` beside it.
- **Run it.** Build the matcher as `EnhancedETLPipeline._ensure_initialized` builds it for that
  provider (`default_state_code=None` for `playmetrics_tournament`). Run each copy's name and club
  through `_match_team`, on the branch and on `origin/main`, against the live `teams` rows for its
  age and gender minus the copies. Patch alias and provider-id lookups off, and give it an
  in-memory double that answers the gender guard's read and refuses every write.
- **Read the tally**: linked to the other side, linked to another team, held, created. Any link
  to another team is a defect, worse than a copy.

### Resolving provider review items by hand

- Link a team with an approved `team_alias_map` row: `match_method` "manual", or "direct_id"
  when the target team row already carries that provider team id (`teams.provider_team_id`).
  First check that no other team in the same event already links to the target.
- Make a new team through the provider matcher's create helper plus a direct_id alias. Log each
  team and alias as it lands, and keep an undo (delete the alias, then the team) that is safe only
  while the team has no games.
- Read the alias back, then set the queue row's `status` ("approved" for a link, "rejected"
  for a new team), `reviewed_by` and `reviewed_at`. The base `_create_alias` logs a failed
  write and returns normally.
- Write the alias directly rather than through the `approve_team_match` RPC. The RPC inserts
  `match_method = 'manual_review'`, which the `valid_match_type` CHECK from migration
  `20240201000004` does not allow, and where the insert does land its `ON CONFLICT DO NOTHING`
  keeps any existing alias.
- To apply an owner's ruling on the teams a roster pass holds (review, conflict) before its first import:
  - First re-run the dry run under the write guard, with the provider's rows counted before and after,
    and compare it with the run the ruling was made on. Stored teams change in between (2026-11-23: a
    GotSport team was renamed to one squad's exact name, so a squad ruled new had an exact match); a
    team whose outcome moved goes back to the owner.
  - Scan the names about to be created for U+FFFD before writing: it catches a page read as UTF-8 that
    is not.
  - Re-run the dry run after the batch. A team created outside a run is a candidate for the next one,
    and `_created_this_run` excludes only teams created in the same run, so a sibling squad can match it
    and be held as a conflict (2 after 68 created on 2026-11-23). Decide each new conflict under the
    same ruling, creating it through the helper and alias as above when the ruling says new.

### Repairing a half-matched game

In a Soccer Events Group game import, the base `GameHistoryMatcher._validate_team_age_group`
refuses a link whose team's stored age group or gender no longer matches the game, and the
game inserts with that side NULL. Other providers differ: the TGS, SincSports and PlayMetrics
matchers override `_match_by_provider_id` without the check, and so does
`Athletes2EventsGameMatcher`, which the YSSL and Tourney Central matchers inherit.

- Hold such games back before the import (`import_soccereventsgroup_event.off_board_links`).
  **Read what that check actually covers.** It compares each *linked* team's stored age group and
  gender against **its own** roster row's division values (`:475-497`), and skips `created`
  outcomes entirely — which is not a harmless narrowing, because `LINKED_OUTCOMES` (`:140`) *does*
  include `created`, so it declines to examine exactly the outcome the CSV builder will still emit
  rows for. It never compares a game's two teams to each other. So it catches a link whose stored
  board has drifted from its division, and it does **not** catch a correctly assigned U10 team
  playing a correctly assigned U11 opponent — that pair passes cleanly, and `build_csv_rows` then
  stamps the **home** team's age (`:648`) and gender (`:649`) onto both importer rows, inserting
  the away side half-matched on either axis. A provider that must hold cross-age games back needs a
  second, game-level check comparing both teams' boards before either row is emitted. Prior
  art: `hold_reason` in `scripts/build_mlsnext_kitman_games_csv.py` holds any game whose two squads are on
  different boards, a one-year gap included. `src/models/modular11_matcher.py` is a loose fit: it rejects
  the whole game rather than holding it, and only once `abs(home_age - away_age) >= 2` (`:1875`), so the
  U10/U11 pair above passes that.
- To repair a stored one, re-point the alias to the team on the right board, then re-run the
  import with a `--days-back` that covers the game's date. The composite duplicate check
  (provider, both provider ids, date, both scores) finds the stored row, and
  `EnhancedETLPipeline._backfill_duplicate_team_links` fills only its NULL master ids. It skips
  Modular11 and dry runs.
- Read the game back afterwards. A game outside the window is not re-imported at all, a
  changed score inserts a second row beside the half-matched one, and the run's summary does
  not report the fill.
- Leave the game un-excluded: exclusion does not stop the fill, but it stays on the repaired
  row and hides it. Let the backfill write the team id rather than writing it by hand.

## Request Pattern

### Standard Request
```python
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

def create_session():
    """Session with retry logic."""
    session = requests.Session()
    retries = Retry(
        total=2,
        backoff_factor=1,
        # 429 is deliberately absent: src/scrapers/_http.py owns it at the app
        # level ("Do NOT add 429 to urllib3's Retry — it is owned here", :13).
        status_forcelist=[500, 502, 503, 504]
    )
    session.mount('https://', HTTPAdapter(max_retries=retries))
    return session

session = create_session()
response = session.get(url, timeout=30)
```

This sets no `allowed_methods`, so urllib3's default applies and POST is excluded from
*read*-error retries only. The connect-replay gap in **Retry Semantics** below applies to this
session exactly as it does to an explicit `["GET","HEAD"]` mount.

### Decoding an HTML response

**A `Content-Type: text/html` response carrying no charset decodes as ISO-8859-1**, the RFC 2616 default:
`requests.utils.get_encoding_from_headers({"content-type": "text/html"})` returns `'ISO-8859-1'`
(requests 2.32.5). GotSport serves UTF-8 and declares no charset anywhere — of the 55 fixture
pages, 53 carry non-ASCII including Arabic, and not one declares a `<meta charset>`. (The two
without non-ASCII are synthetic fixtures rather than captured pages.)

Set the encoding before anything reads `.text`:

```python
if "charset" not in str(response.headers.get("content-type", "")).lower():
    response.encoding = "utf-8"
```

Skipping it costs matches, not just tidiness. A team the provider gives no id for is matched on
its **name**, so a mojibaked name loses exactly the team a provider id could not rescue.
`_fetch_once` in `src/tournaments/gotsport_event_roster.py` carries the shipped form, placed ahead
of the bot-challenge check because that check reads `.text` too.

Give the test double raw bytes plus an `encoding`, and let its `text` decode them the way
`requests` does. A double that hands back a ready-made `str` makes every charset look identical and
cannot fail when this regresses.

The same default drives the JSON-body trap under ZenRows Batch API above, where the remedy is to
parse `response.content` instead.

**`requests` never reads a charset declared only in the page's `<meta>`**, so such a page also
decodes as ISO-8859-1. Take the header's charset first, then a `<meta charset>` read from the first
bytes, and fall back to the UTF-8 above only when neither exists. For a declared label:

- Decode a declared ISO-8859-1 or ASCII as windows-1252 with `errors="replace"`, as browsers do. A
  registration form on such a page submits curly quotes and dashes as their windows-1252 bytes
  (0x80-0x9F), which strict ISO-8859-1 turns into control characters inside a team's name, and
  Python's windows-1252 leaves five of those bytes undefined.
- Probe the label with `b" ".decode(name, errors="replace")` inside the `try`, not `b""`. Python
  returns `''` for empty input without consulting the codec, so `b"".decode("hex")` succeeds while
  one byte raises `LookupError`.

`_encoding` and `_fetch` in `scripts/import_tourneycentral_event.py` carry the shipped form.

### Retry Semantics

**`allowed_methods` does not keep POSTs out of urllib3's retry.** `Retry.increment` gates its
*read*-error branch on `_is_method_retryable(method)` but leaves the *connection*-error branch
ungated (verified against the installed urllib3 2.5.0). So an `allowed_methods=["GET","HEAD"]`
mount — the shape `ZenRowsSession._build_session` mounts in `src/scrapers/_zenrows.py` — still
lets a POST be replayed when
the connection fails.

`src/scrapers/sincsports_clubs.py` is where this actually bites. Its `_init_http_session`
docstring at `:151-158` records the belief being corrected — *"POST is deliberately excluded
from `allowed_methods` because EO callbacks rotate form state on every response — an
HTTP-level POST retry would resend a stale body"* — and `:286` POSTs through that session. The
app level is sound there: `:284` re-fetches form state on every attempt. The uncovered gap is
the transport-level connect replay, which resends the stale body the docstring is guarding
against. A client that must own replay itself — anything sending an `Idempotency-Key` that
changes between attempts, for instance — mounts `HTTPAdapter(max_retries=0)` and retries at the
app level.

**Decide retriability from the status, not from the backoff value.** `backoff_for_event`
(`src/scrapers/_http.py:86`) returns `0.0` for a 409, for a 200, and for a 503 carrying
`Retry-After: 0` — all three identical (measured). Treating a `0.0` wait as "not retriable"
therefore skips exactly the retry the server explicitly asked for, silently. Branch on status
membership the way `retry_session_get` does at `src/scrapers/_http.py:179-182`, and use
`backoff_for_event` only for how long to wait.

### Headers
```python
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
}

response = session.get(url, headers=HEADERS, timeout=30)
```

## Error Handling

### HTTP Errors
```python
def scrape_page(url: str) -> Optional[str]:
    try:
        response = session.get(url, timeout=30)

        if response.status_code == 429:
            logger.warning(f"Rate limited on {url}")
            time.sleep(60)  # Back off for a minute
            return None

        if response.status_code == 503:
            logger.warning(f"Service unavailable: {url}")
            return None

        response.raise_for_status()
        return response.text

    except requests.Timeout:
        logger.error(f"Timeout on {url}")
        return None
    except requests.RequestException as e:
        logger.error(f"Request failed for {url}: {e}")
        return None
```

### Parse Errors
```python
def parse_team_page(html: str) -> Optional[dict]:
    try:
        soup = BeautifulSoup(html, 'lxml')
        # ... parsing logic
        return data
    except Exception as e:
        logger.warning(f"Parse error: {e}")
        return None  # Return None, don't crash
```

### Provider text in an Actions log

A scheduled scraper's output is a public Actions log, and the runner reads any stdout or stderr line starting with
`::` (after leading whitespace) as a workflow command. Collapse every message that can carry provider text (a club
name, a feed key, an exception message quoting either) to one line before printing it, and replace markup characters
when the line also reaches the job summary. `repr()` and `!r` escape a newline, so switching an f-string from a repr
to the raw value reopens forged `::error::` lines; a squad-clash message did exactly that during the 2026-12-03 Kitman
change. `_public_line` in `scripts/scrape_mlsnext_kitman.py` is the shipped form, used for the Kitman event-file skip
warning and the fatal `ERROR:` line. Keep provider ids out of these lines too, per CLAUDE.md's public-log rule.

## Data Extraction Pattern

### Match Existing Format
```python
def extract_game(row) -> dict:
    """Extract game data in standard format."""
    return {
        'provider': 'gotsport',
        'team_id': clean_provider_id(row.get('team_id')),
        'team_name': row.get('team_name', '').strip(),
        'opponent_id': clean_provider_id(row.get('opponent_id')),
        'opponent_name': row.get('opponent_name', '').strip(),
        'goals_for': safe_int(row.get('goals_for')),
        'goals_against': safe_int(row.get('goals_against')),
        'game_date': parse_date(row.get('date')),
        'event_name': row.get('event', '').strip(),
        'scraped_at': datetime.now().isoformat(),
    }

def safe_int(value) -> Optional[int]:
    """Safely convert to int."""
    try:
        return int(value) if value else None
    except (ValueError, TypeError):
        return None
```

### Decide cross-row facts in the scraper, not the importer

`import_games_enhanced.py` streams a `.jsonl` file (and a large CSV) in fixed-size chunks
(`stream_games_jsonl`, 1,000 lines by default) and runs `EnhancedETLPipeline.import_games` once per
chunk. A cross-row decision in `_validate_and_dedup` therefore sees only its own chunk, and two rows
that belong together can land in different chunks. When a rule needs every row for a team or a pair,
such as "this pair met twice today", decide it in the scraper, where the team's whole list is in
hand, and write the answer onto each row.

## Output Format

### JSONL for Large Datasets
```python
import json

with open('output.jsonl', 'w') as f:
    for game in games:
        f.write(json.dumps(game) + '\n')
```

### CSV for Analysis
```python
import csv

with open('output.csv', 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=games[0].keys())
    writer.writeheader()
    writer.writerows(games)
```

## Progress Tracking

### Use Rich for CLI
```python
from rich.progress import track
from rich.console import Console

console = Console()

for team in track(teams, description="Scraping..."):
    data = scrape_team(team)
    polite_delay()
```

### Checkpointing
```python
import json

CHECKPOINT_FILE = 'scrape_checkpoint.json'

def save_checkpoint(state: dict):
    with open(CHECKPOINT_FILE, 'w') as f:
        json.dump(state, f)

def load_checkpoint() -> dict:
    try:
        with open(CHECKPOINT_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {'last_team_index': 0}
```

## CLI Pattern

```python
import argparse

parser = argparse.ArgumentParser()
parser.add_argument('--provider', required=True, choices=['gotsport', 'tgs'])
parser.add_argument('--limit-teams', type=int, help='Max teams to scrape')
parser.add_argument('--dry-run', action='store_true')
parser.add_argument('--output', default='data/raw/scrape_output.jsonl')

args = parser.parse_args()

if args.dry_run:
    console.print("[yellow]DRY RUN - No data will be saved[/yellow]")
```

## What NOT to Do

### ❌ Concurrent Requests to Same Host
```python
# BAD - Will get banned
with ThreadPoolExecutor(max_workers=10) as executor:
    results = executor.map(scrape_team, teams)
```

### ❌ No User-Agent
```python
# BAD - some endpoints return degraded HTML to an unset UA
requests.get(url)
```

### ❌ Ignore Robots.txt for Heavy Scraping
```python
# Honor robots.txt Disallow rules, and respect rate limits even when robots.txt is silent
```

### ❌ Retry Immediately
```python
# BAD - Hammers server on failure
while not success:
    response = requests.get(url)

# GOOD - Exponential backoff
for attempt in range(3):
    try:
        response = requests.get(url)
        break
    except:
        time.sleep(2 ** attempt)
```

## Testing New Scrapers

1. **Small sample first**
   ```bash
   python scripts/scrape_games.py --provider gotsport --limit-teams 5
   ```

   There is no `--dry-run` on this script. Omitting `--auto-import` skips the game
   import, but the run still writes `team_scrape_log` rows and updates
   `teams.last_scraped_at` (`scripts/scrape_games.py:511`, before the import branch),
   so even a 5-team sample touches the database.

2. **Check output format**
   ```python
   # Validate fields match expected schema
   ```

3. **Verify rate limiting**
   - Watch for 429 errors
   - Check request timing in logs

4. **Full run with checkpointing**
   ```bash
   python scripts/scrape_games.py --provider gotsport --limit-teams 100
   ```

## Reading a Provider's Age Labels

A provider's division label does not carry its own season. `BU11` means one
birth year in the season that wrote it and a different one a year later, so a
cohort inferred from the wall clock silently drifts every Aug 1 on any job that
re-scrapes historical events.

**Corroborate the convention against the provider's own team names.** Team names
usually embed a birth year (`Cook Inlet SC - 2016 Girls`), and that year is
season-invariant, so the dominant year inside a division tells you which season
the label was written in:

```python
implied_season = dominant_birth_year_in_team_names + u_age - 1
```

**Sample several events from different play dates before encoding a rule.** One
event proves nothing. TGS looked like it labelled with the upcoming season until
two older events showed labels two seasons behind their play dates, which killed
the rule a single event had suggested. Divisions whose team names carry no year
give no signal at all, so treat coverage as partial and prefer skipping an
unreadable division over guessing its cohort.

**Reject labels that name more than one cohort.** `U13-U19` and `U15 - U18` are
catch-alls, not cohorts; filing their teams under the first age listed puts
every older team in the youngest group. Accept a multi-age label only when every
age it lists collapses to the same cohort (`GU18/19`, since U18 folds into U19), or
when the matcher reads each team's own age, so the label's age stands in only for a
name stating none (`mixed_age_divisions` under Sports Affinity Pages).

**Resolve gender from the provider's own field where one exists.** Prefix
sniffing misses age-first labels (`U11 Girls` has no leading `G`), and an
unresolved gender holds the team back: the TGS match step creates no team for
an id whose games carry no gender (`gender unknown`; see Creating TGS teams).

**Check a sample before calling a division's ages unreliable.** Read the birth
years in its team names first. When sampling `teams`, skip rows this provider
created or matched, since their age group came from the division, and compare
against the board the division maps to this season rather than its printed label.
Raise the doubt with the operator when that sample disagrees.

**In the Soccer Events Group driver, the division sets the cohort and a team's name can
only veto it.** A U-age in the name that differs from the division's, read against the
event's own season, sends a not-yet-linked team to the review queue instead of linking or
creating it. The name never sets that driver's ages
(`import_soccereventsgroup_event.name_age_mismatch`).

**Read a new operator-run driver's ages from the team's own name; the division sets
nothing.** Call `age_from_name(name, None, season)` from `scripts/import_athletes2events_event.py`. Passing `None`
makes the division neither a bound nor a fallback, and a name with no age, an odd year span or two
U-ages returns no birth year: leave that team out for a person to decide (owner, 2026-10-08: "it
DOESNT matter what Divison they are in in the tournament at all"). Map `NO_AGE_IN_NAME` and
`ODD_YEAR_SPAN` to your own wording, as `import_tourneycentral_event.NAME_WITHOUT_AN_AGE` does:
both say a division was used. Run `respell_ages` first only when the provider writes `12u`,
`UN16B` or `'10`, since it also reads a bare `05`-`19` such as `Elite 11`, and `14B`, as a birth
year; check the provider's names for squad numbers before opting in.
`scripts/import_tourneycentral_event.py` and `discover_sincsports_via_tournament.resolve_team_age`
follow this. The Athletes2Events driver (division as bound and fallback), the Soccer Events
Group driver, the PlayMetrics tournament scraper (name first, division age as fallback) and the
weekly TGS match step (see Creating TGS teams) keep their own rules; leave those drivers as they
are and copy none of their rules into a new one. **For a new driver, the owner-approved exceptions are HTG Sports' division fallback**
(never a bound; see HTG Sports Pages, owner 2026-11-09) and Heartland's, for a name with no age in a one-cohort
division (see Heartland Soccer Pages, owner 2026-11-14). Ask the owner before passing
`division_age_fallback=True` to `build_roster` for another driver.

Before opting a new driver into `respell_ages`, measure: read every name with and without it against
its division. A bare U-age misreads both ways (`10B` in U-10 reads u17, `15` in U-15 reads u12), so treat
a reading two or more boards older than the division as a misread, and check each reading two or more
boards younger by hand, since it passes as a team playing up. Copied unmeasured from a sibling driver,
it would have filed Heartland's `10B` U-10 teams on u17.
