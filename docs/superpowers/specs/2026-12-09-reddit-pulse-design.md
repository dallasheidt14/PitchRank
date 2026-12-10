# Reddit Pulse — weekly youth-soccer Reddit readout

Status: approved by owner 2026-12-09; built on feat/reddit-pulse (see the plan's As built notes)

## Why

Reddit (r/youthsoccer and neighbours) is where youth-soccer parents and coaches argue out loud:
MLS NEXT vs ECNL, tryouts, cuts, costs, "are rankings real". PitchRank's national game database
can answer many of those questions with numbers nobody else has. The owner wants that
conversation turned into growth on every front — subscribers, site visits and name recognition —
through three channels:

1. **Helpful replies the owner posts himself**, as a knowledgeable parent with data. Never
   advertising PitchRank: self-promotion gets accounts banned and subreddits enforce it.
2. **Blog ideas** grounded in what parents actually ask, which also feeds AI-answer citations
   (the levels post already gets ~90% of its views that way).
3. **Site and product signals**: recurring confusion ("why did we drop after a win?") and
   PitchRank mentions.

Why now: Reddit's own JSON returns 403 from our machines, and the weekly trend-research routine
(last30days → X drafts) has produced nothing since 2026-W26. Monid (monid.ai) now gives paid,
fast, read-only Reddit access for about a penny a week.

## Goals

- Every Monday the owner receives one email, ~15 minutes of reading and acting, containing:
  1. **Top 3 reply opportunities** — thread link, why it matters, a ready-to-post reply, and the
     evidence behind every number in it (teams/age group, date range, game count, data limits).
  2. **Top 3 blog ideas** — working title, the question in parents' words, the data angle, the
     source threads, and a score (see Blog scoring).
  3. **Mentions** — PitchRank mentions (any sentiment) and notable criticism of ranking
     competitors, only when present.
  4. **Site ideas** — recurring confusion that a short explanation on the site would fix, only
     when present.
- A wide net: everything youth soccer, not only terms we already know (see Collection).
- A failed or skipped week is noticed within a day, not five months later.

## Non-goals

- Posting to Reddit automatically, or drafting promotional content. Drafts never name or link
  PitchRank unless the thread explicitly asks for a ranking site, and even then the owner decides.
- Data-gap detection (teams/leagues mentioned on Reddit missing from our DB), the parent-language
  bank for ads, and the seasonal worry calendar. These are phase 2, built only if the owner is
  actually using the readout after four weeks.
- Reviving the X-post marketing pipeline.

## Anti-goals (failure even if it technically works)

- **A wrong number in a reply.** Every figure in a draft must come from a query run this week
  and shows beside the draft. If our data cannot answer what the parent actually asked (a
  development question is not a win-rate question), the readout skips that thread.
- **Silent death.** A missing readout must raise an alert.
- **Reddit content kept around.** Raw post text, usernames and thread bodies are not stored past
  the week's run, not committed to the (public) repo, and not logged in Actions.
- **Drafts that read like marketing.**

## Constraints

- Monid paid route, key `MONID_API_KEY` (owner's root `.env`; a GitHub Actions secret for the
  Monday job). Free route rejected: ~5 min per call and thin results.
  Endpoints found 2026-12-09 (prices per call): anyapi `/reddit.subreddit_posts` (~$0.00034),
  `/reddit.subreddit_search` (~$0.00034), `/reddit.post_comments` (~$0.0006),
  `/reddit.post`; litescrape/everyinfra alternatives exist. REST: `POST /v1/run`
  (`provider`, `endpoint`, `input`), `GET /v1/runs/{id}`, `GET /v1/wallet/balance`.
- Weekly spend cap: $0.25. Account started with $1 free credit.
- `r/bootroom` is about soccer boots — exclude. Coaching sub is `r/SoccerCoachResources`.
- Brand rules from `docs/marketing/trend-research-routine.md` apply to anything written for the
  public (pitchrank.io, no "Glicko-2", "group" not "cohort", no fabricated features or stats).
- The repo is public: no Reddit text, usernames or thread links in committed files.
- Email goes through `src/utils/resend_email.send_email_outcome` (`RESEND_API_KEY`, `ALERT_EMAIL`),
  as `scripts/check_scheduled_jobs.py` does, with a per-week idempotency key so a re-run cannot send
  it twice. It is sent from `REDDIT_PULSE_FROM_EMAIL`, an address on its own Resend-verified domain
  (`pulse@alerts.pitchrank.io` in the Monday job). Resend scopes keys by domain, so the job's
  `RESEND_API_KEY` (the `REDDIT_PULSE_RESEND_API_KEY` secret) is a sending-only key restricted
  to that domain (owner, 2026-12-09).

## Approaches considered

- **A. GitHub Action collects, Claude routine writes up.** Most reliable (the daily job-check
  email already watches GitHub workflows), but two moving parts.
- **B. One scheduled Claude routine does everything.** One moving part; its weakness is silent
  failure, which is how the old trend research died. **Owner picked B.** The design closes that
  gap with an explicit alarm (below).
- **C. Script-only email of top threads.** Rejected: no data checks, no drafted replies, no blog
  scoring — loses the point.

## Design (as decided)

**Runs as:** a project skill, `.claude/skills/reddit-pulse/`, invokable by the owner as
`/reddit-pulse`, and run on a schedule by a GitHub Actions workflow (`reddit-pulse-weekly.yml`)
that runs Claude Code headless, locked down, with a prompt that points it at that skill — so the
weekly run and an on-demand run follow one set of instructions. A Claude Code cloud routine was
the first choice; cloud sessions reach the internet only through an HTTPS proxy, so they cannot
open the Postgres connection the evidence queries need (found 2026-12-10).
Mondays early morning Arizona time.

Two modes:
- `/reddit-pulse` — the full weekly readout (the Monday job uses this).
- `/reddit-pulse <topic>` — a focused, on-demand dig (e.g. "MLS NEXT vs ECNL", "tryouts"):
  what parents are asking about that topic now, the questions in their words, and which our data
  can answer. Used when writing a blog post or before replying to a thread. It reads only; it does
  not write the weekly history row or send the email.

**Blog workflow integration:** the existing `seo` skill owns the blog topic backlog
(`brand/blog-topics.json`). It is updated so that:
- Reddit-sourced topics in the backlog carry their origin and demand (a source field, the
  parent questions they answer, and the weeks they recurred), so the backlog can be sorted by
  real demand.
- When writing a blog post, the `seo` skill runs `/reddit-pulse <topic>` and uses the real parent
  questions for the post's FAQ entries and angle, so the FAQ answers what parents actually ask.
- Existing backlog topics that Reddit shows parents asking about are marked with that demand
  (a one-time pass the first week, then weekly as ideas recur).

**Collection (wide net):**
- Listings: new + hot posts from r/youthsoccer, r/SoccerCoachResources, plus any other
  youth-soccer subreddits the builder confirms are active (candidates: r/bootroom excluded;
  check r/SoccerParents-style communities exist before adding).
- Searches, past 7 days: broad terms ("youth soccer", "club soccer", "youth soccer rankings",
  "travel soccer", "tryouts soccer") plus named ones (ECNL, MLS NEXT, GA, NPL, "PitchRank",
  GotSport rankings, other ranking sites); the live list is `scripts/reddit_pulse/terms.py`.
- Comments only for shortlisted threads.
- Each week also reads an unfiltered sample of new posts so unfamiliar concerns surface; search
  terms that return mostly irrelevant results, and new recurring terms, are proposed in the
  email for the owner to approve (nothing is dropped automatically).

**Reply opportunities:** prefer recent, active threads (still being answered) with a question
our data can answer. Check the subreddit's rules for self-promotion before recommending. Each
draft: plain helpful answer, owner's voice, no PitchRank link or name; the evidence block sits
below it in the email, not in the draft.

**Blog scoring:** demand (threads, comments, upvotes this week, plus recurrence across past
weeks), answerability with our data, search demand (Search Console / keyword data where
available), and not already covered by an existing blog post or `brand/blog-topics.json`.
Ideas the owner approves are added to `brand/blog-topics.json`.

**History:** a small private store of past weeks' topics — paraphrased topic label, week, counts,
score — used for recurrence scoring and as the alarm marker. No raw text, usernames or links.
Stored in Supabase (private), not in the public repo.

**Database access (builder-check call):** a dedicated `reddit_pulse` login with SELECT on the
evidence tables and INSERT on `reddit_pulse_weeks` only. The evidence queries run read-only; only
`finish` writes, and only the week's row. Reddit text is untrusted input (it can contain prompt
injection), so the agent treats it as data, and the table's CHECKs and trigger refuse any row an
honest run would not write (owner, 2026-12-09).

**Alarm:** `scripts/check_scheduled_jobs.py` (daily email) gains one check. It reports "Reddit
Pulse missed week <week>" 36 hours after a Monday with no row, "missed this week" once the latest
row is 8.5 days old, "has never run" while the table is empty, a latest week that was incomplete,
a Monid balance that was not read or is below $0.25, and the `reddit_pulse` login missing, unable
to log in, past its password expiry, or with its limits changed.

**Failure behaviour (builder-check call):** the week's history row carries a status
(complete / incomplete). If Monid errors or returns empty, `finish` still writes the row as
incomplete and the email says so plainly ("collection incomplete: N of M calls failed"); the
daily job check then reports it too, so a broken week is flagged in two places and never reads
as a quiet week.

**Owner approvals (builder-check call):** manual. The owner says which blog ideas or new search
terms to keep in an ordinary Claude session, which edits `brand/blog-topics.json` or the term
list through a normal PR. The weekly run never commits. The search-term list lives in the
repo with the helper script (it reveals only what we monitor, which is not sensitive).

## Left to the builder

- Exact cron time and subreddit/search list beyond those named.
- Which Monid endpoint per job (prefer `no-markup`, healthy, cheapest), retry policy within the
  spend cap.
- Shape of the Supabase history table and the migration for it.
- Email layout (plain, scannable; Arizona dates).
- The exact new optional fields in `brand/blog-topics.json` (they must stay optional so the
  dormant `scripts/marketing_pipeline.py` reader still parses the file).
- Whether a small helper script (e.g. `scripts/reddit_pulse_collect.py`) does the Monid calls
  for the routine, which is recommended so collection is testable and the routine prompt stays
  short.

## Success, reviewed after four Mondays

The owner reads most readouts, posts at least some replies, and at least one blog idea gets
written. If readouts sit unread, stop or shrink before building phase 2. Signals to watch: blog
posts born here (visits, signups), branded "PitchRank" searches in Search Console, new
subscribers who say they came from Reddit.
