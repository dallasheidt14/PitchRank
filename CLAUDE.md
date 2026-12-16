# CLAUDE.md — PitchRank AI Assistant Guide

PitchRank is a **youth soccer ranking platform** that scrapes game data from multiple providers, calculates rankings with a joint rating snapshot reused across two scoring passes plus an XGBoost residual layer (ML Layer 13), and serves results through a Next.js frontend. This file is the primary reference for AI assistants working in this codebase.

---

## Quick Reference

| Item | Value |
|------|-------|
| **Backend** | Python 3.11, Supabase (PostgreSQL) |
| **Frontend** | Next.js 16.2, React 19, TypeScript 5.9, Tailwind CSS v4 |
| **ML** | XGBoost, scikit-learn, pandas, numpy |
| **Database** | Supabase (hosted PostgreSQL + PostgREST) |
| **Deployment** | Vercel (frontend), GitHub Actions (backend automation) |
| **Package manager** | pip (backend), npm (frontend) |
| **Primary branch** | `main` |
| **Rankings recalculation** | Weekly (Monday) via GitHub Actions |

---

## Git Discipline
- Never commit to main directly; verify the branch before every commit. `main` requires a PR and the `ci.yml` checks (squash only, no force-push).
- `.claude/hooks/` (wired by `.claude/settings.json`) refuses commit/push on main, blanket staging, force-push, `reset --hard`, whole-file `ruff format`, `.env` edits, and `commit --amend` once HEAD is on a remote. It reads a shell wrapper's quoted argument as a command, so `powershell -Command "git push --force"` is refused too. A `BLOCKED:` message is the hook, not a transient error.
- When creating a new branch, use `git checkout -b <branch> origin/main` only when no staged/WIP work exists. If unsure, run `git status` and `git stash list` first.
- After merging a PR, do NOT perform additional merges or git operations unless explicitly asked. The
  worktree cleanup `pr_wait.py` runs after its own merge is the exception.
- `delete_branch_on_merge` is on, so GitHub removes the head branch the moment a PR merges. Cleanup is
  only the local side; `git push origin --delete <branch>` errors with "remote ref does not exist". It
  also breaks the obvious merge check — `git merge-base --is-ancestor origin/<branch> origin/main`
  reports NOT merged for a branch that merged cleanly, because the ref it names is already gone. Check
  `gh pr view <n> --json state` instead. For the local side, run
  `python scripts/clean_merged_worktrees.py --execute` from the main checkout (it keeps the worktree the
  shell is in); it removes every merged PR's worktree and local branch. A bare `git worktree remove`
  deletes ignored files, sometimes the only copy of a rollback log, which the script first copies to
  `data/backups/worktree-rescue/`; and on Windows it follows a `node_modules` junction and empties the
  main checkout's. Removing a worktree the script keeps (a detached one, say) by hand means `rmdir` on its
  junctions and copying out its `data/` first.
- Sync before analyzing repo state. Work lands on `origin/main` via PRs merged from several machines and agent runs, so this checkout routinely sits weeks behind (38 commits / 4 days, as of 2026-08-22). Any audit, inventory, or "does X exist" question answered against a stale tree will be wrong in both directions: it reports merged work as missing, and flags already-fixed problems as live. Run `git fetch --all --prune` and fast-forward before measuring anything.
- Keep the working tree clean — stage selectively (`git add <paths>`), never `git add -A`.
- When the user asks for a git operation (commit, push, merge), do it immediately without waiting for a second ask.
- `.claude/rules/git-workflow.md` adds the mechanics: verifying the branch before every commit, and `git stash pop --index` when a staged/unstaged split matters.
- Stacking a PR on another open PR costs you one predictable step: `main` takes squash merges, so merging the base rewrites its commits and the stacked branch then reports a conflict against `main` even though the content is identical. Resolve with `git merge origin/main` — a rebase would need the force-push the guard blocks — and expect the conflicts to be exactly the lines both branches edited. Prefer branching from `main` unless the second change genuinely cannot be reviewed without the first.
- After opening a PR, run `python scripts/pr_wait.py`: it waits out the Codex review window (bounded at 10 minutes past open, since Codex reviews roughly half of PRs and has never posted later than that), prints the findings, then merges. A green gate alone is not grounds to merge — `gh pr checks` reports run status, while Codex's findings live on the review, and #1019 shipped a false statement that way. Pass `--no-merge` whenever the merge is still the user's call; the bare command merges. The window is measured from the PR's creation, so a re-review requested later needs its own poll — and that poll must filter review objects and inline comments by timestamp, because the *original* review is still there and its body reads like a fresh clean pass. Every review body carries the commit it reviewed; compare that to the head you pushed. After merging it runs `scripts/clean_merged_worktrees.py --execute`, which keeps any worktree with uncommitted work or still in use; the PR's own worktree is usually the shell's working folder, so it goes at the next merge, or when the command the sweep prints is run from the main checkout.

## Verification & Regeneration
- After any change to blog content, metadata, or site structure, always regenerate derived files (e.g., llms.txt) before committing.
- When running verification/audit scripts, ensure the script does not match its own output files (exclude report files from scans).
- CI executes the prospective-ledger migrations in PostgreSQL. Other migration-content tests still stand in for execution, and two shapes fail silently. **Scope each assertion to the statement it is about** — `"IS DISTINCT FROM" in <whole file>` is satisfied by the migration's own header comment and can never fail; extract the `UPDATE ...;` and assert against that. And **assert the structure, not only the parts** — pinning five predicate branches individually still passes when their joining `OR`s all become `AND`s, which can silently make a function return nothing.
- **Derive a guarded file list; never hand-write one.** A test that enumerates the files it
  checks cannot fail for a file it omits, which is how the same wrong GotSport payload keys
  survived in seven hand-copied resolvers while a guard sat green over three of them. Glob for
  the thing itself — the endpoint URL, the function name — and name known-broken members in an
  explicit set with a second test that fails when one is fixed and left listed.
- **Resolve a guarded SQL object by function name across all migrations, never by filename.** Functions here are superseded by new migration files rather than edited in place, so a test pinned to `20260827100300_*.sql` stops covering `find_stale_teams` the moment anyone redefines it — passing green against a file the database no longer reflects. Glob `supabase/migrations/*.sql`, take the newest definition per name, and assert against that.
- **Searching the whole tree proves a statement was written once, not that it still holds.**
  A later migration can undo what an earlier one established, and a guard that substring-matches
  across every file stays green while the live table has moved on — appending one migration that
  dropped an index and re-granted a table to `anon` was accepted by three separate assertions.
  Parsing `CREATE TABLE` has the same blind spot from the other side: it never folds in
  `ALTER TABLE`, which is how tables here actually evolve. Either resolve the object's effective
  final state, or assert that nothing later touches it, so the next `ALTER` fails loudly and
  forces the guard to be widened deliberately.
- **A double for a deferred builder must record at the terminal call, not at construction.**
  `supabase.rpc(...)` and `.table(...).select(...)` build a request that does nothing until
  `.execute()`. A fake that appends to its call log inside `rpc()` reports a write for a caller
  that never executed: dropping `.execute()` from an enqueue script left the whole suite green
  while every enqueue actually raised and the script's own `except` swallowed it. Record in
  `execute()`, assert on what `execute()` recorded, and make removing `.execute()` one of the
  mutations the guard is checked against.
- **A double must refuse what production refuses.** The rule above is one instance of a
  wider one: wherever the double is more permissive than the real thing, the test passes
  for the wrong reason, and it passes hardest on the defect it was written to catch.
  Streamlit is the second framework this has bitten. Its `session_state` checks for a
  queued rerun before every write and raises from `BaseException`, so a plain-dict double
  accepts writes production would abort on; and a fake `st.rerun` raising an ordinary
  `Exception` is swallowed by a handler the real one bypasses. Both hid ordering defects
  that lose work already paid for, through two review rounds and twenty-six mutation
  checks. Write the double against the contract rather than the call, and when a mutation
  survives, suspect the double before the assertion.
- **A test double that is more permissive than the real thing proves nothing, on four
  axes that each hid a real defect.** A `requests` fake that drops the query string
  cannot see a request that stopped sending its pagination cursor; one that ignores
  `allow_redirects` cannot see an auth header follow a redirect to another host, because
  `requests` strips only `Authorization` on a host change and carries a custom header
  verbatim; one that stores `text` instead of decoding `content` cannot see a JSON body
  served under an HTML content type with no charset decode as ISO-8859-1, mojibaking
  every non-ASCII name; and one with no session-level headers cannot see a credential
  pinned onto the session reach a third-party link. Model what the library does, then
  assert on what the fake recorded: the URL, the headers, the timeout, the bytes.
- **A harness that promises "no network, no child process" must refuse at the interpreter's
  audit events, not at patched names.** The skill self-checks' isolation was bypassed twice
  while it patched library entry points: a `Popen` bound before the guard, `os.system`,
  `urllib`, `socket.gethostbyname`. `scripts/skill_check_offline.py` now refuses inside a guard
  through `sys.addaudithook`. Tests that prove such a guard must net below it, so a broken
  guard fails the test without starting a real process.
- **A test that reads the thing under test on both sides of its assertion cannot fail.**
  `assert build(...)["params"] == MODULE_CONSTANT` passes for every value of that
  constant, including one that bills ten times the intended rate; a parametrization
  drawn from the set it is checking shrinks silently when a member leaves; a fixture
  where the secret *is* the whole JSON value makes the right and wrong redaction
  coincide; and `assert x is not None` cannot distinguish the value a rule is about from
  the one it replaced. Name the expected value as a literal. Five defects in one change
  took this shape, and none of them reddened a suite at 96% branch coverage; only
  mutation runs found them.
- **Deriving the file list is not enough; the in-scope predicate must cover every form
  in use.** A guard can glob correctly and still skip most of what it claims to cover,
  because the condition deciding whether a file *counts* is too narrow — and a guard
  that skips silently reports green, which is worse than not having it. A new guard
  matched the literal `set -o pipefail` while three workflows write `set -euo pipefail`
  or `set -uo pipefail`, so a third of its scope went unexamined. Enumerate the forms
  from the tree (`grep` the construct, not one spelling of it) before writing the test,
  and assert on a sample of each. Where the same construct already has a detector —
  `review-workflows/scripts/audit_workflows.py` carries several — read that one first
  rather than deriving a second.
- **A test that dates its fixtures from a fixed day must hand that day to every clock the code reads.**
  `compute_rankings` counts its 365-day window back from the real clock unless given `today=`, so
  fixtures dated off a constant age out and the test turns red months later with no code change: the
  merge gate went red that way on 2026-11-26. Pass the fixture's own date, and keep it over a year in
  the past so a call that forgets the pin sees no data and fails the day it is written.
- **A scheduled job reporting success is not evidence the step did its work.** When a
  step catches its own failure and falls back, the run's status describes the fallback,
  not the outcome. `backfill_total_game_stats` was "fixed" twice in March 2026 and never
  once completed: the RPC was cancelled every run, the Python fallback swallowed every
  batch exception, and the summary printed `Backfill status: complete` for months while
  the four `total_*` columns drifted further from the games table each week. Nothing was
  red. After shipping a fix to a scheduled job, confirm from the data it should have
  changed — re-derive the figure the step exists to produce and compare — rather than
  from the run log.
- **Reverting a whole fix is the weak mutation check; revert each half of a
  multi-part guard on its own.** Two `.not(...)` filters, a compound `if`, an
  `and`-joined predicate: a fixture that violates *both* conjuncts at once still
  dies when either one survives, so the suite stays green with half the guard
  deleted. A scheduled game carrying two null scores cannot tell the `home_score`
  guard from the `away_score` one, and a test built on it passed with its own fix
  reverted -- written after the double rules above had been read, and missed by a
  seven-reviewer pass. Give the fixture one row per conjunct, each violating
  exactly one, and mutate the guard a line at a time rather than a hunk at a time.
- **A mutation has to kill *your* test, not just redden the suite.** Reading the exit code
  answers "did something fail", which a pre-existing test answers just as well — and that
  is the reading under which a brand-new guard looks verified while asserting nothing. Two
  guards written on 2026-09-19 passed a mutation run this way: one built its corpus from a
  set whose every member the code protects by construction, the other drove a function the
  pipeline never calls for the inputs it supplied, and both times the failures came
  entirely from tests that already existed. Collect the failing test *names* and assert the
  new one is among them. Where no mutation kills it alone, the guard is either redundant
  with what is already there or pointed at the wrong code, and saying which is part of
  writing it. A survivor can also mean no test yet holds the input the guard exists for,
  so "redundant" is a claim to prove before deleting anything: run that input through the
  code without the guard. On 2026-11-16 two guards were removed as covered elsewhere ("the
  canonical name already drops apostrophes", "the club gate never admits that row"); both
  claims were false on real stored names, and the next review round found each one.
- **Bind the test at the altitude where the failure lives.** The double rules above are about
  what a fake *accepts*; this one is about which layer the test drives. A guard whose failure
  mode is in what gets **fetched** cannot be seen by a test that hands the rows to the pure
  function, because the fixture supplies exactly the data the broken fetch would not have
  returned. On 2026-09-22 a candidate row that was live but also carried a `team_merge_map`
  entry had its whole schedule read as zero, because the id set built for the fetch held raw
  ids while the evidence was keyed on resolved ones. The unit test written for that case fed
  the evidence builder directly and passed throughout; a full seven-reviewer round and a
  39-mutation battery passed too, and the defect surfaced only when a reviewer drove the
  scan end to end. Where a composition function (`scan`, `main`, anything wiring fetch to
  decision) has no test calling it, the guards below it are pinned against a fixture rather
  than against the query, so name the composition in the test and let it do its own fetching
  through the double.
- **A test or harness that runs a workflow step's script must not be able to reach the real
  `gh`.** On a machine where `gh` is logged in, one stray `gh workflow run` dispatches a
  production run. Record `gh` both as a shell function in the script text and as a stub first
  on PATH, since `command gh`, `env gh` and `timeout gh` skip a function. An experiment harness
  also takes the GitHub CLI directory off PATH and appends a tripwire `gh`. Run the script as
  `bash -e`, which is what Actions runs for a step with no `shell:`, without pipefail. Carry
  values between steps by running the steps that produce them, not by hand.
  `tests/unit/test_tgs_workflow_chain.py` is the model. Inside a bash script on Windows, put the
  stub on PATH as a POSIX path (`cygpath -u`): Git Bash splits a "C:/..." entry at its colon, and
  the real `gh` answers. Check that `command -v gh` names the stub before running anything.

## Scope & Approach Discipline
- Do NOT make changes beyond what was explicitly requested. If you see opportunities for improvement, mention them but wait for approval.
- When diagnosing issues, verify your initial hypothesis with data before proposing or implementing a fix. Do not jump to implementation.
- In a multi-stage chain, confirm which stage actually performs the operation before fixing it anywhere. The stages here are near-identical copies, and the flags differ: `unknown-opponent-hygiene-weekly.yml` passes `--resolve-gotsport-details` to `export_unknown_opponents.py` alone. Three correct fixes landed in the wrong stage and changed nothing in production until the export stage was found. Read the workflow's arguments, not just the scripts.
  - **But the flag is not the only way a resolver gets built, and this paragraph used to claim it was.** Only `export_unknown_opponents.py:333` and `auto_match_unknown_opponents.py:541` gate on `args.resolve_gotsport_details`; `discover_teams_from_opponents.py:634` and `due_diligence_unknown_opponents.py:289` construct `GotSportResolver()` with no flag, so both stages call GotSport whenever they have eligible rows. Verified 2026-09-08. Be precise about what that means: constructing the resolver only opens a `requests.Session` and makes no request, HTTP starts in `resolve()`, and discovery returns before constructing anything when there are no unmatched opponents, while due diligence resolves only the GotSport `auto_link` rows. So neither is *unconditional* traffic — the point is that no flag stands between them and the provider. Grep for the constructor across `scripts/`, never for the flag: a flag-shaped audit misses two of the four callers.
  - **The chain's last consumer is a person.** `dashboard.py`'s Due Diligence Review tab renders the due-diligence `*_needs_review.csv` check columns with its own rule for which values count as failures, and its Approve & Link writes the alias. A change to what a check's values mean has to change that tab too, or a held row looks approvable.
  - **The match stage refuses a second GotSport squad.** `auto_match_unknown_opponents.py` does not propose a GotSport id for a team that has played a scored game this season under another GotSport id (`src/utils/second_squad_guard.py`). The refused id leaves the stage as `no_match`, so discovery can give it its own team. An id whose check could not run leaves as `review` on every one of its rows, which no later stage consumes, and the job's last step ends the run red; that step also fails a run whose match script did not print its counts, because the stage pipes into `tee` and a crash leaves it green. Neither the write stage nor the dashboard's Approve & Link repeats the check, and a link made before the team has a scored GotSport game this season is not covered. `scripts/audit_second_squad_links.py` replays the rule over past links.
- If the user redirects or corrects your diagnosis, fully abandon the prior theory and start fresh from their correction.
- When estimating data sizes (row counts, backfill scope), query the actual database for counts rather than estimating.
- Automated pipelines and manual operator tools are separate concerns. Do not modify a scheduled, hands-off job to improve a manually-triggered one — fix the manual tool in its own script.
- When a change needs different behavior from a database function shared by several callers, prefer a direct PostgREST query in the calling script. Adding parameters to a Postgres function creates an overload rather than replacing it, so every existing call fails with "function is not unique" until the old signature is dropped, and the drop also wipes its GRANTs.

## Improvement Backlog

`.gitignore` hides `.turbo/*` and then un-ignores **seven** paths inside it (`.gitignore:55-65`):
`.turbo/plans/`, `.turbo/shells/`, `.turbo/specs/`, `.turbo/handoff/`, `.turbo/reports/`,
`.turbo/improvements.md` and `.turbo/improvements-archive.md`. This repo is **public**, so a file
written under any of the seven is published on the next push, and history keeps it after any later
edit. Keep live account identifiers out of all of them (a Stripe `acct_`, a customer email, an
invoice or subscription id); aggregate figures are a disclosure judgement for the owner rather than
a leak. A plan step that checks a scrub worked must not quote what it scrubbed: a grep for three
coaches' surnames publishes the surnames, so check for what should remain (every link reads the
placeholder) instead. Describe a change a customer prompted without naming their team or its record:
beside a public fixture of that team's division, the pair tells any reader who wrote in, with no
contact detail in sight. Only paths *not* on that list are local scratch — run `git check-ignore -v <path>` before
assuming a new `.turbo/` subdirectory is one of them.

Out-of-scope ideas noticed during work go to `.turbo/improvements.md` via
`/note-improvement`, rather than being acted on or dropped. Closed entries move to
`.turbo/improvements-archive.md`.

Several branches append to the backlog on the same day, so an ID taken from a stale branch clashes: IMP-447
was given out twice on 2026-12-11. Leave a new entry's `ID` off (the backlog test accepts that, and
`scripts/sweep_improvements.py` assigns the next free one), or fetch and take the number after the highest
in `origin/main`'s live file and archive just before committing.

Nothing on the PR path closes an entry automatically, so **when a change finishes a
backlog item, close it in the same PR**: set `- **Status**: done` and add a `- **Refs**:`
line naming the PR or branch. An entry that shipped but still reads `open` is worse than
no entry — it sends the next agent to redo finished work.

Closing also means moving the entry into `.turbo/improvements-archive.md`:
`test_live_file_holds_no_closed_entries` fails while a `done` or `dropped` entry sits in the live
file. Its failure message says to run `scripts/sweep_improvements.py`; in a feature PR, ignore that
and cut the entry into the archive by hand. The sweep re-renders every entry, so it reorders fields
in unrelated ones and detaches nested lists from their field (IMP-236), which buries the real
change and widens the conflict surface with other branches that touch the backlog.

`Status` is one of `open`, `done`, `deferred`, `dropped`, and nothing else; a dated
progress note is `- **Update (YYYY-MM-DD)**:`, never a `Status` variant.
`tests/unit/test_improvements_backlog.py` enforces that, because this file previously
recorded closure five different ways and no single grep could find a finished item. The
`sweep-improvements` skill runs the periodic pass; `scripts/sweep_improvements.py` is its
mechanical half and takes `--dry-run`.

## Data Accuracy
- Never fabricate or guess external identifiers (Wikidata Q-numbers, API entity IDs, etc.). Always look them up.
- When querying analytics APIs (GSC, GA4), be aware of privacy thresholds and dimension limitations. If numbers seem low, check whether the query dimension is causing undercounting and try aggregate queries.
- When referencing project status from memory, verify against actual current state before reporting. Flag if your info may be stale.

---

## Repository Structure

```
PitchRank/
├── src/                    # Core Python backend (rankings, ETL, matching)
│   ├── api/                # REST API endpoints
│   ├── etl/                # ETL pipelines + Glicko-2 ranking engine (v53e legacy)
│   ├── models/             # Game/team matching (fuzzy, provider-specific)
│   ├── rankings/           # Ranking orchestration, ML Layer 13, data adapter
│   ├── scrapers/           # Web scrapers (GotSport, SincSports, AthleteOne, Surf)
│   ├── providers/          # External API clients
│   ├── predictions/        # ML match prediction (XGBoost)
│   ├── identity/           # Team identity resolution
│   ├── utils/              # Merge resolver, club normalizer, validators
│   └── base/               # Abstract base classes
│
├── frontend/               # Next.js web application
│   ├── app/                # App Router pages + API routes
│   ├── components/         # React components (shadcn/ui + custom)
│   ├── lib/                # API client, types, utilities, Supabase clients
│   │   ├── api/            # Shared route utilities — inventory in frontend/CLAUDE.md
│   ├── hooks/              # Custom React hooks
│   ├── types/              # TypeScript type definitions
│   ├── e2e/                # Playwright E2E tests
│   └── middleware.ts       # Auth + route protection
│
├── scripts/                # Python scripts + SQL (import, ranking, hygiene)
├── scrapers/               # Scrapy-based scrapers (Modular11/MLS NEXT)
├── config/                 # Centralized settings.py
├── data/                   # Cache, master data, raw imports, backtests
├── models/                 # ML model artifacts
├── supabase/               # Database migrations
├── tests/                  # Python test suite
├── docs/                   # Documentation
├── .turbo/                 # Improvement backlog + archive, plans, shells, specs, handoffs
├── memory/                 # Investigation notes & working logs
├── .claude/                # Claude agent configs + skills
│   ├── agents/             # Sub-agents: ranking-engine + read-only reviewers
│   ├── hooks/              # Claude Code hooks wired by .claude/settings.json (git guard, secrets, ruff, dry-run, replace-all advisory, session sync)
│   └── skills/             # Domain skills (ranking, scraping, SEO, etc.)
├── .github/workflows/      # Automated workflows (ci.yml is the merge gate)
├── dashboard.py            # Streamlit admin dashboard
└── agent_skills/           # Standalone agent skill packages
```

---

## Domain Knowledge (CRITICAL)

### Age Groups (2026-27 Season)

> Rolled over on 2026-08-01. US youth soccer runs on an Aug 1 – Jul 31 window, so
> every cohort moved up one and 2006 aged out. 2007 now sits at the top of U19,
> which is what the table below says and what
> `calculate_age_group_from_birth_year(2007)` returns. A birth year maps to a different
> cohort than it did last season — check the season before trusting any older
> mapping you find in code comments or docs.

| Birth years (Aug 1 - Jul 31) | Real-world | PitchRank |
|---|---|---|
| 2018 / 2017 | U9  | u9 |
| 2017 / 2016 | U10 | u10 |
| 2016 / 2015 | U11 | u11 |
| 2015 / 2014 | U12 | u12 |
| 2014 / 2013 | U13 | u13 |
| 2013 / 2012 | U14 | u14 |
| 2012 / 2011 | U15 | u15 |
| 2011 / 2010 | U16 | u16 |
| 2010 / 2009 | U17 | u17 |
| 2009 / 2008 | U18 | **u19** (merged) |
| 2008 / 2007 | U19 | u19 |

A cohort's birth window runs Aug 1 - Jul 31 and so spans two calendar years,
which is why TGS writes divisions like `U12G (AUG 1, 2014 - JULY 31, 2015)`.
A band is named by its **younger** year: that division is U12 because
`2026 - 2015 + 1 = 12`. Reading it from the leading year, 2014, gives U13 and is
wrong. `normalize_team_names._resolve_band` takes the younger year for every
spelling below, and so does `src/utils/team_utils.extract_band_birth_year`, which the
queue matcher and the TGS and PlayMetrics parsers share. Convert a band's year with
`calculate_age_group_from_band`, not `calculate_age_group_from_birth_year`, whose
age-20 fold files the aged-out 2007/06 band as U19. `_resolve_band` is the deliberate
exception: it still returns the fold's U19 as that band's label, because
`scripts/fix_band_cohorts.single_band` and the `band_of` it is built on (which the
reconcile-gotsport triage imports) read a missing label as "no band" and would stop refusing age
moves the name's own band contradicts. The one age-group parser that takes the older year,
`scripts/fix_team_age_groups.extract_birth_year`, is gated off in both of its callers by
`AGE_DERIVATION_ENABLED` and says so in its own docstring.

**The label key.** Team names write the same band many ways, and every spelling names
the same table row: `2013/2014`, `2013/14`, `13/14`, `14/13`, `2013-2014` and
`B13/14` are all **U13**, and `2014/2015`, `2014/15` and `14/15` are all **U12**. Year
order, two- or four-digit years, slash or hyphen, and an attached B/G change nothing.
A U-label written this season is the same cohort again: `BU11`, `U11`, `15/16` and
`2015/2016` are all **U11**. Look the pair up in the table.

PitchRank deliberately files U18 into U19 rather than running a separate U18
board, so 2009 resolves to `u19`. There are no `u18` teams and roughly 28K `u19`.
Do not "fix" this by splitting the cohort.

**The table above is the stored label; the boards are narrower.** `AGE_GROUPS` in
`config/settings.py` keys `u10`–`u17` and `u19`, so a team stored as `u9` or younger
is a valid, accurate row that appears on no public ranking board — `rankings_full`
excludes it and a customer cannot find it. That is deliberate (GotSport registers real
U8 and U9 teams; PitchRank does not rank them), and it makes "correct" and "visible"
two different questions: moving a mislabelled team to `u9` removes it from a board it
should never have been on, which is a fix, not a regression. Those rows are not
stranded either — `20260801000000_age_group_rollover_2026_27.sql` rolls `u7`→`u8`→`u9`→`u10`
with the rest, so each cohort ages onto the boards on its own.

#### A stored birth year does not pick out one cohort, so who a team plays decides

Because a band runs Aug 1 – Jul 31, a single calendar year sits in two of them: 2014
is the younger year of `u13` and the older year of `u12`. `teams` stores birth
*years*, never birth *dates*, so a row labelled "2014" is genuinely consistent with
either. Leagues then disagree about what a bare year in a team name means — some use
it for the band's younger year, others as shorthand for the whole `2013-2014` band —
so a provider or a name that disagrees with the stored cohort is not on its own
evidence that either side is wrong.

**Settle it from the fixtures — but read the opponent's NAME, not its column.** A
team plays inside its own cohort, so who it plays is the signal. An opponent's
`age_group`, however, is not independent: the same import and hygiene paths that
mislabelled the target set it too, so a systematically wrong slice corroborates
itself unanimously. `scripts/audit_name_age_disagreements.py` states the principle in
`attach_game_evidence` and is the prior art to read before building anything here.

Which opponents count as witnesses depends on the question. Where the dispute is what
a **bare year** means, the independent witnesses are opponents whose names carry a
U-age (`Whitpain U13 Black`) or a two-year band (`2013-2014 Girls White`), because
those state a cohort without relying on the convention under test; a bare-year
opponent is the circular one. Where the dispute is name-versus-column, that filter
inverts, which is why the script above keeps single-birth-year witnesses and excludes
bands — bands agree with each other by construction.

Restrict to the current season: prior-season fixtures describe last year's cohort. On
a live AZ u13 slice, all seven rows GotSport filed as U12 played u13 opposition across
243 games. In PA the same test found six St Thomas More teams a year too high, one of
which a customer had reported. Across five states 52 teams were corrected on stored-
column evidence and then re-checked against name-derived witnesses: 29 supported, none
contradicted, 21 had too few unambiguous opponents to say — which is also the measure
of how much weaker the independent test is, and why it is the one to run first.

Two cautions the same measurements produced. A team that plays a year *up* all season
is correctly labelled and simply strong — Pre-ECNL and ECNL RL squads do it routinely,
and a naive fixture test reads that as an error. And a name that disagrees while the
fixtures back the stored value is usually just stale, which described 1,071 teams.
Neither caution applies to a two-year band in the team's own name (`2010/11`): a band names
birth years, so it cannot go stale, and the owner decided on 2026-09-18 that the schedule does
not overrule it — "it doesn't matter that they play up we need to get their actual age group
correct." A band-named team that plays a year up is filed by its band.

A provider cohort is usable as a **veto** everywhere: withholding a write on a disagreement
costs a skipped update when it is wrong. As a **value** it is limited to GotSport, through the
reconcile-gotsport triage, by the owner's rules (2026-10-11, refined 2026-10-12): GotSport's
age is written when GotSport says older and this season's opponents do not back ours ("Older
wins unless games say ours"), when this season's opponents cannot decide ("Gotsport literally
tells us what age group the team is"), or when the names state GotSport's age and not ours.
Never against a two-year band in the team's own name, a record GotSport handed to another
squad, or an age outside u7-u19, and always through the age fixer's apply-time holds. Every
other provider cohort stays a veto only (IMP-145).

- `14B` = 2014 birth year, Boys = **U13 Male** (NOT U14!)
- `U14B` = U14 age group, Boys = **U14 Male**
- `G2016` = Girls, 2016 birth year = **U11 Female**
- **B/G = Gender (Boys/Girls), NOT part of age number**

The season is derived from the wall clock, not configured:
`src/utils/team_utils.py` `_soccer_season_year()` returns `now.year` from August
onward and `now.year - 1` before it, so `calculate_age_group_from_birth_year`
re-maps itself every Aug 1 with no code change.

`config/settings.py` derives `_BIRTH_YEARS` from the same wall-clock season.
`AGE_GROUPS[..]["birth_year"]` is the band's younger year, not any team's birth
year — never stamp it onto `teams.birth_year`. `CURRENT_YEAR` is fixed at
import, so a process running across Aug 1 keeps last season's map until restart.

**A "played this season" filter empties at every rollover.** On Aug 1 no team has a
new-season game, and the season fills slowly: 4,982 teams had a scored game by
2025-08-08 and 36,260 by 2025-08-31. Any selector that requires a game since Aug 1 runs
nearly dry for the first weeks of each season. Bridge it with a trailing window, as the
top-up does (`last_played_at >= LEAST(<season start>, CURRENT_DATE - 75)`), or confirm the
August gap with the owner before shipping.

### Gender Normalization

`B/Boys/Boy/Male/M` → `Male` | `G/Girls/Girl/Female/F` → `Female`

### Division Tiers — NEVER merge across tiers

- **ECNL** (Elite) ≠ **ECNL-RL** (Regional League)
- **HD** (MLS NEXT Homegrown Division) ≠ **AD** (MLS NEXT Academy Division)
- Other leagues: DPL, NPL, GA, Premier, Elite, Select, Classic

### Data Providers

| Provider | Code | Method | Scale |
|----------|------|--------|-------|
| GotSport | `gotsport` | REST API | 25K+ teams (primary) |
| TGS | `tgs` | Event scraping | Tournament data |
| Modular11 | `modular11` | Scrapy spider | MLS NEXT/HD leagues through 2025-26; Kitman squads find their existing teams through these aliases, so keep them |
| MLS NEXT (Kitman) | `mlsnext_kitman` | JSON files | MLS NEXT Homegrown (HD) + Academy (AD) Divisions from 2026-27, plus MLS NEXT Fest; ids are `<squad id>:<season>` because a squad id is not known to carry over between seasons; weekly via `mlsnext-kitman-scraper.yml` |
| SincSports | `sincsports` | HTML scraping | Supplementary |
| AthleteOne | `athleteone` | API client | Conference schedules |
| PlayMetrics | `playmetrics` | League JSON API | SECL + state leagues (events use `playmetrics_tournament`) |
| Affinity WA | `affinity_wa` | HTML scraping | Washington RCL + state leagues |
| Affinity OR | `affinity_or` | HTML scraping | Oregon (OYSA) leagues, keeps unplayed fixtures; the State Cup and Founders Cup import played games only |
| Affinity UT | `affinity_ut` | HTML scraping | Utah (UYSA) leagues through the OR scraper; games filed by team-name age, keeps unplayed fixtures |
| Affinity HI | `affinity_hi` | HTML scraping | Hawaii (HYSA) Oahu League through the OR scraper; each team matched at the age label its name starts with (`13UB - …`), so a game between two ages imports, games from 2026-08-01 only, keeps unplayed fixtures |
| Affinity GA | `affinity_ga` | HTML scraping | Georgia Soccer's fall league (GPL, Pre-GPL, Championship, Conference) through the OR scraper; each team matched at the age in its own name, so a game between two ages imports, rec schedule skipped, games from 2026-08-01 only, keeps unplayed fixtures |
| Soccer Events Group | `soccereventsgroup` | JSON API + bracket HTML | Tournament brackets only (pool play is unpublished); operator-run per event via `scripts/import_soccereventsgroup_event.py` |
| Athletes2Events | `athletes2events` | HTML scraping | White-label tournament sites, one subdomain per host club; operator-run per event via `scripts/import_athletes2events_event.py`, which takes the event URL and reads the host from it |
| Demosphere | `demosphere` | HTML scraping | "Elements" league sites, one site id per league: NCSL (Northern Virginia, with DC and Maryland clubs) is `80738` and the North Puget Sound League (Washington; its Winter season is not read) is `74274`; played games plus the next 28 days of unscored fixtures (blank goals, result `U`, shown under a team's Upcoming Games); weekly via `demosphere-scraper.yml`, which runs `scripts/import_demosphere.py`: it walks outward from a seed club |
| YSSL | `yssl` | HTML scraping | Chicago-area boys league (Young Sportsmen's), walked club by club; teams take their club's state from the club map (IL, plus four NW Indiana clubs as IN), scored games only, weekly via `yssl-scraper.yml`. Clubs translate through the reviewed `config/yssl_club_map.csv` |
| Tourney Central | `tourneycentral` | HTML scraping | Ohio/Michigan tournament host, one subdomain per tournament, current year only; operator-run per tournament via `scripts/import_tourneycentral_event.py`, which takes any page of the tournament and reads the host from it |
| HTG Sports | `htgsports` | JSON API | `events.htgsports.net`, one event id per tournament or league (Heartland Soccer's Kansas City events among them); operator-run per event via `scripts/import_htgsports_event.py --event-url "https://events.htgsports.net/?eventid=<id>"` |
| Heartland Soccer | `heartland` | HTML scraping | Kansas City Premier league (Kansas and Missouri clubs), one results page per division and subdivision; Premier only, never Recreational, scored games from Aug 1 of the season; every team is matched across KS, MO and stateless stored teams and a linked team keeps its stored state; a new team takes its club's state (the club table in the importer, the club-state registry's KS or MO home, or stored clubmates agreeing within KS and MO), and a new team whose club has none is held for the owner; weekly via `heartland-scraper.yml`, which runs `scripts/import_heartland.py` |

#### TGS U-age divisions are only resolvable from 2026-08-01

Both label styles appear throughout the scrape range: birth year (`B2015`) and
U-age (`BU11`, `GU18/19`). A birth year names the same players forever, so it is
resolvable without knowing the season — though the U-age it maps to still shifts
every Aug 1 (2014 was U12 last season, U13 now). A U-age
names one only against the season that wrote it, and TGS does not say which
season that was, so the label alone is not enough.

2026-08-01 is the date from which a U-age becomes *resolvable*, not the date
those labels start existing. On or after it, the event's own game dates identify
the labelling season. Before it, they do not: event 3430 (Apr 2025) and event
3967 (Sep 2025) both carry U-age divisions whose labels sit two seasons behind
their play dates, which their own team names confirm.

So `scrape_tgs_event.py` resolves a post-cutover U-age against the season its
games fall in, and skips a pre-cutover one rather than guess.
`--u-format-before-cutover` reads the skipped ones as the cutover season for a
manual backfill, and is only safe when the event's team names confirm the cohort.

Resolve against the event, never the wall clock. The weekly chain rescans a fixed
id range indefinitely, so a clock-derived cohort would re-file the same
historical event one group higher every Aug 1.

#### TGS edits scores after posting them

The importer corrects a changed TGS score through `game_corrections` + `apply_game_correction`, as for
GotSport (`SCORE_CORRECTION_PROVIDERS` in `src/etl/enhanced_pipeline.py`). A change moving **both** sides,
other than the stored pair swapped, is held instead (`scores_correct_held`), because TGS has shown a
correct result replaced by an unrelated one. `scripts/reconcile_tgs_scores.py` (`tgs-score-reconcile.yml`)
catches what the importer cannot reach (games outside its scan range, and a stale row whose corrected
twin is already stored, which it hides), holds the same both-sides changes, and applies a change only
once two consecutive scheduled runs see the same score, because TGS has no last-updated field.

#### Every new TGS team is decided once per chain link, before its games import

The `match-teams` job runs `scripts/extract_and_import_tgs_teams.py` once over every shard's CSV,
between scraping and importing. A new TGS id links by name only to a team that carries no TGS id
yet, so two TGS squads never fuse on one team (owner, 2026-11-11); otherwise it gets its own team, at
the age its own name states. A name-based link keeps `match_method = 'fuzzy_auto'`, so a wrong link
can still be found and undone (owner, 2026-11-11). The game import finds a TGS team only by its TGS
id and never creates one, so a manual TGS import needs that step run over its CSV first. When the
match job fails, the import still runs, so one undecided team holds back no one else's games, and
the run shows red (owner, 2026-11-12). The rules, what is held back, and how to measure a scorer
change are in the `scraper-patterns` skill under "Creating TGS teams".

### Adding a new scraper

**First check whether this repo already scrapes it.** Search for the provider's base URL or
endpoint path, not for a feature name — a walker is named for what it produces, so "does anything
scrape events" finds nothing while the URL finds it immediately. Skipping this shipped a second
GotSport event walker: `src/scrapers/gotsport.py:1466` and
`src/tournaments/gotsport_event_roster.py:65` define the identical `EVENT_BASE`, walk the identical
`/schedules?group=` URL, and share no code. When an existing walker is close but blocked on one
thing (a bot challenge it cannot clear, a payload it cannot read), fixing that one thing is the
change — not a parallel implementation.

When planning a new provider, audit what per-team metadata the source exposes (state_code, club_name, coach, gender, age) BEFORE locking in match/create policy. `state_code` availability is load-bearing — without it, auto-created canonical teams land with NULL state and cannot benefit from location-scoped fuzzy matching downstream.

- If state is only on a per-team detail page (not on the index/flight pages), a two-pass scrape (flights → unique team enrichment) is acceptable when the team count is bounded (~hundreds, not tens of thousands).
- Default to auto-create with full metadata (mirrors SincSports/Affinity-WA/PlayMetrics matchers). Strict review-queue-only is only appropriate when meaningful canonical fields cannot be sourced.
- The matcher subclass writes the alias in its overridden `_match_team` via `self._create_alias(...)`, NOT in the `_create_new_<provider>_team` helper. See `src/models/sincsports_matcher.py:549-640` for the canonical pattern.
- `scripts/import_games_enhanced.py` builds each game from a column whitelist, once per loader (`stream_games_csv` at `:83-110` and `load_games_csv` at `:153-180`). A column your scraper writes reaches the matcher only if both whitelists name it; anything else is dropped silently, and a dry run reports success either way. `state_code` was written by the PlayMetrics scraper and discarded by both loaders for months; **both admit it now** (`:96` and `:166`), so check the current lists rather than trusting this paragraph. The columns still dropped by both, which the Soccer Events Group and Affinity-WA drivers nonetheless write, are `scrape_run_id`, `event_id`, `age_year` and `game_time`.

---

## Ranking Algorithm (Joint Snapshot + ML Layer 13)

Production calls `scripts/calculate_rankings.py --ml --force-rebuild --engine glicko`.
The `glicko` engine argument is retained for compatibility, but its default profile
is `joint-field-quality-support-v1`: one shared team/league snapshot, consistent
global opponent inputs, and quality-only publication support that retains own
uncertainty. `--ranking-profile reproducible-v2` restores the previous complete
conditional Glicko-2/publication path; `legacy` selects the older solver.
`--engine v53e` remains the legacy v53e engine.

The joint profile requires an unfiltered all-cohort, all-provider calculation.
Use `requirements-ranking-model.lock` for its runtime, including Numba for the
large exact-curvature calculation. Numerical settings, evidence semantics and
historical evaluation limits are in `docs/ranking-joint-field-investigation.md`.
The uncertainty is joint loss curvature, not calibrated confidence.

### Pipeline Flow

```
Games (Supabase; strict 365-day window)
  -> Merge resolution and ranking exclusions
  -> Existing goal clipping and newest 30 selected records per team
  -> One joint fit: team residuals + shared league effects + fixed age offsets
       Physical likelihood is the union of endpoint-selected games, counted once
       Own selected records and ten-game publication eligibility stay separate
  -> Exact joint uncertainty, including field variance and covariance
  -> Both scoring passes reuse the same snapshot without fitting it again
       OFF/DEF, SOS and connectivity use consistent global opponent strengths
  -> Per-cohort normalization and own provisional uncertainty adjustment
  -> ML Layer 13 per cohort (existing settings)
  -> National/state SOS display columns
  -> Outcome-weighted opponent support, continuous publication adjustment
  -> power_score_true, age-anchored power_score_final, final ranks, rank changes
  -> ranking_history, rankings_full and current_rankings
```

`src/etl/glicko_engine.py` still owns common selection and scoring. The native joint
integration is `src/rankings/joint_field_scoring.py`, using the solver/problem/
curvature/snapshot modules alongside it. `RankingContext` passes one solved
snapshot through both scoring passes. Failed or non-finite solves abort; the
joint path does not read or write the older conditional-fit caches.

### PowerScore

- Column chain in `rankings_full`: `powerscore_core` → `powerscore_adj` → `powerscore_ml`
  → `power_score_true` (post-gates, unanchored) → `power_score_final` (× `AGE_TO_ANCHOR`).
  `rank_in_cohort_final` is the published rank; `national_rank` and `state_rank` are
  always NULL in `rankings_full` (views compute display ranks).
- Two traps: there is no `powerscore` column, and `sos` is on the raw 1500-centred
  scale — the 0.45 / 0.60 gates read `sos_norm`.
- Range: **always 0.0–1.0** (clamped at every stage and before save). Nothing in code
  defines "elite / top tier" bands — the `rankings-algorithm` skill explains how to read
  a score.

### ML Layer 13

- The `--ml` CLI flag is a no-op under Glicko: `Layer13Config` takes `enabled` from
  `ML_CONFIG`, i.e. env `ML_LAYER_ENABLED` (default true). Set it to `false` to run
  without ML. Model, thresholds, and gating live in the `rankings-algorithm` skill.

---

## Key Database Tables (Supabase)

| Table | Purpose | Notes |
|-------|---------|-------|
| `games` | Game records | **Immutable** — never update after import |
| `teams` | Master team registry | UUID primary keys |
| `team_alias_map` | Provider ID → master ID | `match_method`: direct_id, fuzzy, manual |
| `team_merge_map` | Deprecated → canonical ID | Cascade merge support |
| `rankings_full` | All ranking metrics | Primary output table |
| `current_rankings` | Legacy rankings table | Written by the ranking run; kept for backward compatibility |
| `team_match_review_queue` | Uncertain matches | 0.75–0.90 confidence range |
| `ranking_history` | Historical snapshots | 7d/30d rank change tracking |

### Supabase Patterns

```python
# Pagination. PostgREST's max-rows caps a response: 200,000 against the hosted
# project (measured 2026-09-09, content-range 0-199999), but 1,000 under a local
# `supabase start` -- supabase/config.toml commits max_rows = 1000. Page either way,
# ordered by a unique column: without .order() pages can skip or repeat rows.
supabase.table('games').select('*').order('id').range(offset, offset + 999).execute()

# Batch queries (100-ID limit for URI length). games.home_team_master_id /
# away_team_master_id join teams.team_id_master, NOT teams.id — filtering teams
# by .id returns zero rows for a game's team. Resolve merges first, too:
# deprecated team_id values yield duplicate or missing rows.
supabase.table('teams').select('*').in_('team_id_master', batch_of_100).execute()

# RPC for bulk operations
supabase.rpc('batch_update_ml_overperformance', {'updates': data}).execute()
```

---

## Team Matching (3-Tier)

1. **Direct ID** — `team_alias_map` lookup, 100% confidence, O(1)
2. **Fuzzy Match** — Weighted scoring (team name 35%, club 35%, age 10%, location 10%)
   - ≥0.90: auto-approve
   - 0.75–0.90: manual review queue
   - <0.75: reject
3. **Manual Review** — Human verification via `team_match_review_queue`

---

## Development Commands

### Backend (Python)

> **`requirements.txt` declares floors; CI installs `requirements.lock`.** So an API
> newer than a package's declared floor passes every check and breaks only a fresh
> `pip install -r requirements.txt`. `pandas>=2.0.0` with `pandas==2.3.3` locked is the
> live case: `DataFrame.map` arrived in 2.1, and using it went green through the whole
> gate. Check the floor in `requirements.txt`, not the version you happen to have, before
> reaching for a recent API — or raise the floor deliberately in the same change.

```bash
# Install dependencies (CI installs requirements.lock; ruff is in neither file)
pip install -r requirements.txt ruff

# Run ranking calculation (engine defaults to glicko)
python scripts/calculate_rankings.py --lookback-days 365

# Dry run (no database writes)
python scripts/calculate_rankings.py --dry-run

# Force rebuild (ignore cache)
python scripts/calculate_rankings.py --force-rebuild

# Run game scraper
python scripts/scrape_games.py

# Import games from CSV (both args are positional)
python scripts/import_games_enhanced.py <path> <provider>   # provider codes: src/etl/enhanced_pipeline.py

# Lint — the path list is what the python-lint CI job checks
python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py

# Run tests — CI's exact form
python -m pytest tests/ --ignore=tests/test_enhanced_pipeline.py

# Diagnose ranking for specific teams (validates algorithm + simulates path to #1)
python scripts/diagnose_ranking.py <team_uuid> [<team_uuid> ...]
```

`ruff` and `pytest` are not on PATH on a stock Windows checkout — invoke both through
`python -m`. Neither flag above is optional: `tests/test_enhanced_pipeline.py` holds three
failures CI excludes by name, so a bare `pytest tests/` exits 1 and tells you nothing about
your change, and a bare `ruff check .` walks 557 findings in paths the job never scans.

### Frontend (Next.js)

> Canonical: `frontend/CLAUDE.md` § Commands — every script, with the CI gates marked and
> the E2E caveat. It loads whenever you are working under `frontend/`.

The merge-gate subset is reproduced below rather than pointed at, because that block is
about `ci.yml` and must stay copy-pasteable from here.

### Reproducing the CI gate locally

`ci.yml` is the only merge gate: seven required status contexts, all of which run here.
The required **Python Tests** context is an aggregate: it passes only after both the full
Linux suite and a focused Windows/Python 3.13 job pass. The Windows job covers code that runs
on Windows in production through a branch Linux CI never reaches, such as the team-cleanup
apply lock (`msvcrt` there, `fcntl` elsewhere). The jobs run in parallel; the whole set takes
roughly six minutes on a warm checkout.

```bash
python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py
python -m pytest tests/ --ignore=tests/test_enhanced_pipeline.py
python -m pytest tests/unit/test_temp_workspace.py tests/unit/test_seeding_predictions.py tests/unit/test_seeding_pdf.py tests/unit/test_compare_predictor_bridge.py
python -m pytest tests/unit/test_team_cleanup_run_store.py
python -m pytest tests/unit/test_clean_merged_worktrees.py

cd frontend
npx eslint .
npx prettier --check .
npm run typecheck
npm run test
npm run generate-llms && git diff --exit-code public/llms.txt
```

The pytest lines jointly feed the required **Python Tests** context; every other line
maps 1:1 to a required check. A non-zero exit is therefore a red PR. Nothing else blocks a
merge — the Codex bot's review is advisory, and `claude-review` no longer runs on PRs at
all. Its `pull_request` trigger is commented out (IMP-104) because it failed on every PR
while not being required, so a permanent red X sat beside checks that mean something. It
is `workflow_dispatch`-only until `CLAUDE_CODE_OAUTH_TOKEN` is rotated; re-enabling is a
two-line edit in `.github/workflows/claude-code-review.yml`.

---

## GitHub Actions Workflows

| Workflow | Schedule | Purpose |
|----------|----------|---------|
| `ci.yml` | Every PR + push to `main` | **The merge gate** — Python Lint; Python Tests aggregate (full Linux suite + MatchBalance Windows Export Tests); Frontend Lint, Format, Typecheck, Tests, and llms.txt Drift Check |
| `scrape-games.yml` | Manual dispatch | Bulk GotSport scrape (bootstrap, recovery) |
| `enqueue-viewed-teams.yml` | Daily 05:47 UTC | Queue teams a signed-in subscriber opened in the last 36h (priority 2) |
| `enqueue-yesterday-games.yml` | Daily 07:13 UTC | Queue one team per unscored game from the last 3 days (priority 2) |
| `enqueue-opponent-frontier.yml` | Daily 08:43 UTC | Queue teams that just appeared as an opponent and that we have never scraped this season, then fill the run's room with the same window's opponents we last scraped 14+ days ago, at most 1,000 of those rows per UTC day (priority 2) |
| `enqueue-active-teams.yml` | Daily 10:28 UTC | Queue teams active in the last 3 days (priority 2) |
| `enqueue-discovery.yml` | Sun 14:41 UTC | Queue teams with no future games (priority 3) |
| `enqueue-safety-net.yml` | Sun 16:56 UTC | Queue never-scraped / 90d+ teams (priority 4) |
| `refresh-team-scrape-activity.yml` | Daily 12:19 UTC | Recompute the six `teams` activity columns the scrape selectors read: four for the eligibility rules, plus our own last GotSport scrape (`own_scraped_at`) and the newest sighting of the team's registration on any page but its own, event schedules included (`sighted_at`), which order the drainers' top-up and let a sighted team into it |
| `process-missing-games.yml` | Every 15 min | Drain the queue, 40 teams per run, and start any of the five daily queue jobs GitHub's scheduler has not started 30 min after its slot (`catch_up_daily_jobs.py`) |
| `investigate-missing-game-requests.yml` | Every 3 hours at :50 UTC | Email the owner a report on each team users clicked "find missing game" on that no earlier email covered (so a run GitHub skips leaves its clicks for the next one), from the 3-hour windows closed at least 50 minutes ago: what its scrape added that was not on record before (games first saved while it ran, scores filled onto stored fixtures), and why a GotSport scrape may not be the fix (a duplicate row, a wrong age board, a provider the scrape never reads). Reads clicks from `missing_game_clicks`, which `/api/scrape-missing-game` writes once per queued click, because the queue reuses a waiting request without marking it; writes only `missing_game_clicks.reported_at`, on the clicks it emailed |
| `clear-queue.yml` | Manual dispatch | "Help Clear Queue" — bulk drain + teams-table top-up |
| `calculate-rankings.yml` | Mon 12:30 PM UTC, and after any successful Modular11 league or events run | Recalculate rankings (Glicko-2 + ML). The `workflow_run` trigger does not distinguish a Modular11 dry run, so a test scrape on Actions starts a full ranking run; scrape locally to test |
| `auto-gotsport-event-scrape.yml` | Manual dispatch | Tournament bracket scraping (cron removed 2026-05-17) |
| `tgs-event-scrape-import.yml` | Mon 6:30 AM UTC | TGS event scraping, run as a chain of event-id links that each dispatch the next; red when the final link finds games, the signal to add a link |
| `tgs-score-reconcile.yml` | Tue + Fri 5:23 AM UTC | Correct stored TGS scores TGS has since changed, or hide a stale row beside its corrected twin (`is_excluded`); see 'TGS edits scores after posting them' |
| `data-hygiene-weekly.yml` | Mon 11:00 AM UTC — **switched off in GitHub since 2026-08-23** | Data cleanup — name normalization, distinction backfill, dupe and queue-match steps (the age step is disabled; see `AGE_DERIVATION_ENABLED`). `gh workflow list --all` shows it `disabled_manually`; the file keeps its cron, so nothing here runs until someone re-enables it, and IMP-258 must be fixed first |
| `unknown-opponent-hygiene-weekly.yml` | Daily 6:17 PM UTC | Resolve "Unknown" opponents; red when the match step could not run its second-squad check for an id, or did not finish |
| `auto-merge-queue.yml` | Dispatch / `workflow_call` | Auto-approve low-risk merges |
| `modular11-weekly-scrape.yml` | Manual dispatch | MLS NEXT league scraping through 2025-26 (2026-27 onward: `mlsnext-kitman-scraper.yml`) |
| `backfill-unknown-team-names.yml` | Every 15 min | Resolve placeholder team names ("Unknown team", or the legacy `unknown_<provider_team_id>`) |
| `wa-scraper.yml` | Mon 6:00 + 7:00 AM UTC | Affinity WA tournament scrape + import |
| `or-scraper.yml` | Mon 6:30 + 7:30 AM UTC | Affinity OR (OYSA) league, State Cup and Founders Cup scrape + import — keeps unplayed fixtures, except the cups' |
| `ut-scraper.yml` | Mon 5:30 + 6:30 AM UTC | Affinity UT (UYSA) league scrape + import — keeps unplayed fixtures |
| `hi-scraper.yml` | Mon 9:30 AM UTC | Affinity HI (HYSA Oahu League) scrape + import — keeps unplayed fixtures |
| `ga-scraper.yml` | Mon 6:15 AM UTC | Affinity GA (Georgia Soccer fall league) scrape + import — keeps unplayed fixtures |
| `demosphere-scraper.yml` | Mon 5:23 AM UTC (Sun 10:23 PM Arizona) | NCSL and North Puget Sound League (Demosphere) scrape, roster pass and import, one league after the other — played games and the next 28 days of fixtures (`--days-forward`); teams whose link matches another squad's team are held, and a division a club lists that has no schedule page is skipped, both reported without turning the run red; red when a page could not be loaded, a link errored, a page or played game could not be read, the walk read no division with a schedule page, the site lists neither the current season nor the one before it, or an in-season run read no scored games |
| `yssl-scraper.yml` | Mon 8:15 AM UTC | YSSL scrape, roster pass and import — scored games only; red when a team has no decided club-map row, a team's link errored or conflicted, a played game could not be read (rainouts excepted), or an in-season run read no scored games |
| `heartland-scraper.yml` | Mon 8:45 AM UTC | Heartland Soccer Premier league scrape, roster pass and import — scored games only; new teams whose club's state is unsettled, and teams whose link matches another squad's team, are held and reported without turning the run red; red when a link errored, a page, team or game could not be read, a game number is listed twice with different results, the pages span two half-seasons, or an in-season run read no scored games |
| `mlsnext-kitman-scraper.yml` | Mon 5:45 AM UTC | MLS NEXT (Homegrown (HD) + Academy (AD), plus the MLS NEXT Fest file) scrape + import from Kitman's public standings files; a Fest file that cannot be read is skipped with a warning in the summary without turning the run red; links exact-club teams, creates teams for clubs with a state in `config/mlsnext_kitman_club_states.json`, holds review squads, new squads whose club has no state, and every unlinked squad of a club in `config/mlsnext_kitman_play_up_clubs.json` (clubs that play a year up, whose teams may sit one board below their squad); after the import, renames teams linked to a league-file squad (not a guest club's Fest-only squad) to that squad's Kitman name where they fit it, at the team's own age for a play-up club (red when a rename does not take). Manual runs write nothing unless `execute` is set |
| `ea-scraper.yml` | Mon 5:00 AM UTC | Modular11 Elite Academy League scrape + import, u11–u17 one after another (u19 manual until its first-import cleanup); links confident teams, creates no-match teams, holds review teams and their games. Manual runs take one age |
| `playmetrics-scrape-import.yml` | Mon 6:30 AM UTC | PlayMetrics league scrape + import (deliberately ungated by `AGE_ROLLOVER_FREEZE`) |
| `update-missing-club-and-state.yml` | Mon 10:00 AM UTC | Backfill missing `club_name` and standardize existing spellings — **every `state_code` step is `if: false`** (see below) |
| `fill-team-states-weekly.yml` | Wed 9:37 AM UTC | Fill missing `state_code` from ranked evidence — fills only, never corrections |
| `contradiction-report-weekly.yml` | Thu 8:17 AM UTC | Count the teams whose state contradicts a provider-confirmed club-mate. Reports only: `--probe-limit 0` spends nothing and no `--execute`, so it writes nothing |
| `double-stored-games-report-weekly.yml` | Thu 9:47 AM UTC | Count GotSport games stored twice (same teams, same day, two active scored rows). Reports only, writes nothing; a pair can be a real rematch, so check each against GotSport before excluding a row |
| `scheduled-jobs-check.yml` | Daily 6:41 AM UTC and Tue 7:00 PM UTC | Reports only, writes nothing. Check from the data and the run history that each scheduled job did its work; email the owner when one did not or a check could not finish, plus a Tuesday all-clear. Red when a source could not be read, the email key is missing, or the email was refused |
| `weekly-prospective-settle-evaluate.yml` | Mon 4:00 PM UTC | Settle and score last week's prospective match predictions |
| `weekly-prospective-refresh.yml` | Daily 4:15 AM UTC, gated | Capture Compare forecasts for stored upcoming fixtures; requires `COMPARE_CAPTURE_ENABLED=true` after the pilot |
| `compare-live-monitoring.yml` | Daily 6:20 AM UTC and Monday 5:30 PM UTC, gated | Save current Compare and SOS alternatives privately, then review eligible results; requires `COMPARE_MONITOR_ENABLED=true` and a pinned `COMPARE_MONITOR_REVISION` after the pilot |
| `compare-score-study.yml` | After successful scheduled Compare monitoring; Monday 6:00 PM UTC, gated | Save registered score candidates before match day and report coverage or released results privately; requires `COMPARE_SCORE_STUDY_SIGNATURE`, with no live promotion |
| `compare-goal-study.yml` | After successful scheduled Compare monitoring and daily at 16:35 UTC, gated | Capture current, age-only and age-and-gender forecasts in private storage using the pinned study revision and monitor signature. |
| `compare-winner-study.yml` | After successful scheduled Compare monitoring; Monday 6:00 PM UTC, gated | Save the fixed weighted winner candidate before match day and report coverage or released results privately; requires `COMPARE_WINNER_STUDY_SIGNATURE`, with no live promotion |
| `compare-forecast-catchup.yml` | Every four hours at :37 UTC | Check upcoming registered score and winner study games, run needed collectors, and verify saved forecast coverage |
| `compare-weekend-tuning.yml` | Daily 5:20 PM UTC, gated | Private November 14–15 Compare diagnostic; requires `COMPARE_WEEKEND_TUNING_ARCHIVE`, reads results after November 16 UTC, and never deploys a model |
| `smoke-infographics.yml` | Daily 1:17 PM UTC | Smoke-test the infographic OG routes |
| `check-stuck-signups.yml` | Every 6 hours | Flag signups stuck mid-flow, and send a fresh set-password link at 24h and 72h to new guest buyers who never signed in |
| `reconcile-stripe-daily.yml` | Every 6 hours | Reconcile Stripe subscriptions against `user_profiles` |
| `reddit-pulse-weekly.yml` | Mon 1:17 PM UTC (6:17 AM Arizona) | Run the `/reddit-pulse` skill's weekly mode in a locked-down headless Claude Code session: email the owner a youth-soccer Reddit readout and record the week in `reddit_pulse_weeks`. Red when the week was not recorded. A manual run is a real run; in a week already recorded it stops before spending |

**A step that exits non-zero skips every later step whose `if:` has no status function**, because
GitHub adds `success()` to it. In a scrape-and-import workflow, a write the import does not need
(renames, tidy-ups) goes in its own step after the import, so its failure turns the run red without
costing the week's games; `mlsnext-kitman-scraper.yml`'s "Apply Kitman names" step is the model.

### Prospective Compare capture and the legacy event scraper

Compare capture uses unscored fixtures already in `games`, with immutable forecasts and
exact-source settlement. It does not scrape event pages or load the offline model.
Keep `COMPARE_CAPTURE_ENABLED` unset until the migrations and 20-fixture pilot in
`docs/compare-validation-rollout.md` pass. Registered experiments are excluded from the
weekly legacy scorecard so their holdout remains sealed.

The legacy event-page path remains blocked for the reasons below; do not restore it as
the source for daily capture.

The event-page workflow was paused on 2026-09-07 after 19 consecutive weekly failures.
Two problems blocked that path:

1. **GotSport serves a reCAPTCHA on event pages.** One sitekey across every event sampled
   2026-09-07, reached *through* ZenRows, so the proxy is not the answer on its own. The
   scrape returns zero games. `.turbo/plans/gotsport-waf-circuit-breaker.md` has the
   background on the WAF and reCAPTCHA rollout that began around 2026-05-01.
2. **The offline model artifact expired** on 2026-04-27 — one day before the first
   failure — and no newer one exists, because `train-point-in-time-match-model.yml` has
   failed or been cancelled on every run since 2026-04-15.

Fixing (2) alone leaves that path without fixtures. `weekly-prospective-settle-evaluate.yml`
settles recorded forecasts independently of fixture intake.

**A green event-scrape step is not evidence that fixtures were found.**
`scrape_games_from_schedule_pages` catches a 403 — and any other unexpected error — logs
one line and returns an empty list, and the workflow step only checks that a JSONL exists,
not that it has rows. That is how a missing `ZENROWS_API_KEY` produced four months of green
scrape steps finding nothing, hidden behind the artifact failure downstream. A CAPTCHA is
the exception rather than an example: `except EventCaptchaGatedError: raise` re-raises it
deliberately, so the event is not marked scraped and its artifact survives. Anyone "fixing"
that by making the CAPTCHA re-raise will find it already does.
`tests/unit/test_gotsport_event_scrape_zenrows_coverage.py` now pins the key onto every
workflow step that runs an event-page script, deriving the script list rather than
listing it.

### No scheduled *guess-based backfill* of `state_code` runs any more

All four state-writing steps of `update-missing-club-and-state.yml` are hard-disabled with
`if: false` — Step 0 (from `team_name`), Step 4 (`match_state_from_club.py`), Step 5 (GotSport
API) and Step 6 (`backfill_state_from_opponents.py`). Only the `club_name` steps (1–3) run, so
read the workflow's name as aspirational. They were switched off deliberately: each derived a
state from a guess or from travel, and together they produced most of the wrong values the
2026-08-30 sweep had to correct.

The supported backfill is now `scripts/assign_team_states.py` plus its review queue, documented
by the `assigning-team-states` skill, and reaching a schedule through `fill-team-states-weekly.yml`
(fills only, never corrections). **Do not re-enable a disabled step to fix a missing state** — a
comment elsewhere in the tree may still point at one of them (the "matched later via club name
script" comment in `scrape_tgs_event.py` does).

**Several provider imports still stamp a state on team creation, on a schedule**, which is a
different thing from a backfill and is not covered by the above: `wa-scraper.yml` runs the
Affinity WA matcher, which hardcodes `"WA"` (`src/models/affinity_wa_matcher.py:26`, written at
`:390`), `or-scraper.yml`, `ut-scraper.yml`, `hi-scraper.yml` and `ga-scraper.yml` run the Affinity OR
matcher and its Utah, Hawaii and Georgia subclasses, and
`playmetrics-scrape-import.yml` runs the PlayMetrics matcher, which writes the CSV row's
`state_code` — a per-league constant the scraper derives from the governing body
(`src/models/playmetrics_matcher.py`, in `_create_new_playmetrics_team`), and `yssl-scraper.yml`
stamps each created team with its club's state from `config/yssl_club_map.csv` (IL unless the row says otherwise), and `heartland-scraper.yml` stamps each created team with its club's
state (see its provider row) and holds a new team whose club has none. None
sets `state_source`.
An audit of "what writes state" has to count these; the backlog entry on constant-state
provenance tracks the fix.

**Affinity OR is no longer a hardcode, and this file used to say it was.** `state_code = "OR"`
(`src/models/affinity_or_matcher.py:107`) is now only a fallback: `_create_new_affinity_or_team`
calls `_state_for_new_team(club_name)` (`:153`) at `:552`, which resolves the state from the club's
existing rows and falls back to OR only when unanimous evidence is absent. Verified 2026-11-05.
`AffinityUTGameMatcher` (`src/models/affinity_ut_matcher.py`, run by `ut-scraper.yml`) subclasses
it with its own rule: a new team takes the state its club's stored teams agree on, counted only within
UT/ID/WY/NV/CO/AZ, NULL when they disagree, and Utah when the club has none there. Asked nationally,
a generic club word such as `Avalanche` (stored only in Virginia) sent Utah teams to Virginia.
`AffinityHIGameMatcher` (`src/models/affinity_hi_matcher.py`, run by `hi-scraper.yml`) and
`AffinityGAGameMatcher` (`src/models/affinity_ga_matcher.py`, run by `ga-scraper.yml`) inherit that rule
through `AffinityStateLeagueMatcher`, with their own state as the only one counted, so every team each
creates is stored HI or GA.

### `AGE_ROLLOVER_FREEZE` (currently LIFTED)

**Status: `'false'` in every workflow listed below, lifted after the Aug 2026 rollover completed.**
Everything it gated is running normally, with one permanent exception: the
`fix_team_age_groups.py` step carries a second, independent flag,
`AGE_DERIVATION_ENABLED: 'false'`, in both `data-hygiene-weekly.yml` and
`fix-age-year-discrepancies.yml`. That step derives a cohort as
`CURRENT_YEAR - birth_year + 1`, which cannot be right now that a birth year
spans two age groups. **It is not part of the rollover cycle — leave it `'false'`
when lifting or re-arming `AGE_ROLLOVER_FREEZE`.**

The rollover flag stays in place because this recurs every Aug 1 — re-arm it
rather than rebuilding it.

The flag holds every step that writes a team's age group, because those
derive a cohort from the wall clock while the stored labels only move when
someone hand-applies a migration. Between the two, a derived cohort and a stored
label differ by one, and writing on that difference merges or duplicates teams
permanently. The game importers count: they create unmatched teams through the
provider matchers using an age `EnhancedETLPipeline` derives at import time, so
the derivation is invisible at the call site.

**To re-arm for the next rollover**, set it to `'true'` in each of:
`data-hygiene-weekly.yml`, `unknown-opponent-hygiene-weekly.yml`,
`auto-merge-queue.yml`, `fix-age-year-discrepancies.yml`,
`tgs-event-scrape-import.yml`, `modular11-weekly-scrape.yml`,
`modular11-events-weekly-scrape.yml`,
`playmetrics-tournament-scrape-import.yml`, `wa-scraper.yml`, `or-scraper.yml`,
`ut-scraper.yml`, `hi-scraper.yml`, `ga-scraper.yml`, `yssl-scraper.yml`, `demosphere-scraper.yml`, `heartland-scraper.yml`,
`ea-scraper.yml`, `mlsnext-kitman-scraper.yml`. Do it
before Aug 1;
lift it again only once the relabel migration is applied and the boards verified.

Scrapers keep running while frozen; only the database write is skipped, and the
scraped CSVs still upload as artifacts, so a freeze costs a backfill rather than
a gap. The one exception is `playmetrics-scrape-import.yml`, where scraping and
importing are a single step: it is deliberately left ungated so collection
continues, accepting that a brand-new PlayMetrics team created mid-rollover may
land one cohort off. The exemption is named in the coverage test.
`yssl-scraper.yml` and `heartland-scraper.yml` are the opposite case: each gates its single step
whole, so a frozen week collects nothing, and its season-to-date window refills the gap on
the first run after the lift.

`tests/unit/test_age_rollover_freeze_coverage.py` fails on any ungated writing
step, or a gate widened by a top-level `||`. It guards the gates themselves, not
the flag's value, so it stays meaningful while lifted. It detects steps by script
name, so a genuinely new writer must be added to its lists — a regression guard,
not a discovery tool.

The relabel is hand-applied, so the migration ledger needs updating by hand too
(`supabase migration repair --status applied <version>`, or `--status reverted`
after a committed rollback). Skipping it leaves the next `supabase db push`
either re-applying the file — aborting on its guard, blocking unrelated
migrations — or skipping a rollover that never happened. The rollback expires at
the first post-roll ranking run, which re-anchors scores that restoring labels
cannot undo.

**The relabel moves `teams.age_group` and nothing else, so Modular11 needs its
own pass.** Its team names (`956 United U16 AD`), `teams.provider_team_id` and
`team_alias_map.provider_team_id` (`{club}_U{age}_{HD|AD}`) all carry a U-age
that the relabel leaves a year behind. The matcher looks aliases up by the age
it scraped, and team creation reuses a team by `provider_team_id` without an
age check. Stale IDs therefore misfile the new season's games and create
duplicates. Roll them before any Modular11 import, following these rules:

- **Which IDs:** move the ID of every rolled team whose ID age equals its
  pre-rollover label, not just the renamed teams. Include deprecated rows, which
  still hold the unique index, and Modular11 aliases on GotSport/TGS teams.
  Rolling a subset collides with neighbours' stale IDs.
- **Order and guards:** write the oldest board first, and guard each write on its
  old value.
- **The u19 board:** park its IDs at `_U18_`. Modular11 lists no U18, so those
  teams receive nothing until someone decides where they belong.
- **Which names:** rename only a name whose single U-age equals the prior label
  and that carries no birth year or season.
- **The first import after the roll:** a pre-rollover game now resolves to the
  younger squad and passes the age check. Scrape only dates after the roll.

The 2026-09-14 pass was a one-off; its rollback data is in gitignored
`data/backups/`, and the backlog tracks keeping a reusable script.

### Weekly Cycle

```
Continuous → Enqueue jobs fill scrape_requests; process_missing_games drains
             it every 15 min (40 teams/run, ~3,840/day)
Monday AM  → Data hygiene jobs (switched off in GitHub since 2026-08-23)
Monday PM  → Calculate rankings (Glicko-2 + ML Layer 13)
Sunday     → Event scraping, discovery + safety-net enqueue
As needed  → "Help Clear Queue" (manual) for bulk catch-up
```

### Scraping is queue-driven, not scheduled

Ongoing scraping runs through a priority queue, not a weekly bulk job. The Sunday-night
`scrape-games.yml` chain was removed in the schedule-driven-scraping migration; that
workflow is now a manual escape hatch for bootstrap and recovery only.

| Producer | Cadence | Priority | Targets |
|----------|---------|----------|---------|
| `frontend/app/api/scrape-missing-game` | User-clicked | 1 | One team |
| `frontend/app/api/create-team` | Admin creates a team | 1 | The new team, GotSport only |
| `frontend/app/api/watchlist/add` | User watchlists a team | 1 | That team — skipped when it has no `provider_id`, and capped at 100 distinct teams per user per hour so a scripted sweep cannot starve the shared priority-1 lane. Fires on the localStorage-watchlist migration too, which is the only signal for a team a user starred before subscribing |
| `enqueue_viewed_teams.py` | Daily | 2 | Teams a signed-in subscriber opened in the last 36h, GotSport-servable only — admin views excluded, and skips any team already holding a pending user click |
| `enqueue_yesterday_games.py` | Daily | 2 | One team per unscored game from the last 3 days — a greedy cover, not both sides — excluding any already scraped today or holding a conflicting queue row |
| `enqueue_opponent_frontier.py` | Daily | 2 | GotSport-servable teams (an own GotSport id or an approved GotSport alias) that appeared as an opponent in a game saved in the last 7 days and have no scrape of their own this season (a success or partial `team_scrape_log` row since Aug 1); ranking-excluded teams are skipped and teams that failed in the last 7 days wait a week. After them, the run's remaining room goes to the same window's opponents that we did scrape this season, last 14+ days ago, that have been sighted again since and hold no active queue row, as `opponent_frontier_rescrape`, at most 1,000 rows of that type per UTC day across all runs (a larger `--limit` does not lift it) |
| `enqueue_active_teams.py` | Daily | 2 | Teams that played in the last 3 days and that we have not scraped ourselves in 6 days (a GotSport success or partial `team_scrape_log` row, merges resolved) |
| `enqueue_discovery_teams.py` | Weekly | 3 | Teams with no future games on record |
| `discover_teams_from_opponents.py` | Daily | 3 | Teams it newly creates while resolving "Unknown" opponents (run by `unknown-opponent-hygiene-weekly.yml`) |
| `enqueue_safety_net.py` | Weekly | 4 | Never scraped, or not in 90+ days |
| `enqueue_stranded_merge_fixtures.py` | Operator-run | 2 | Surviving teams whose unplayed fixtures a merge stranded — dry run unless `--execute`, and no workflow runs it |
| `enqueue_user_interest_teams.py` | Weekly | 1 | Teams a user watchlisted, captured a report card for, or clicked "find missing game" on — skips any team already holding a pending priority-1 row. No workflow runs it; a cloud routine fires the `user-activity-retention-hygiene` skill |

That is every caller of `enqueue_scrape_request`. The two `new_team` paths and the
watchlist route are easy to miss when tracing why a team entered the queue, because none
of them lives in an `enqueue_*.py` script; `enqueue_stranded_merge_fixtures.py` is easy to miss for the
opposite reason — it is shaped like the scheduled enqueue jobs but only an operator runs
it. The RPC keeps at most one active (pending or processing) row per team: it reuses a
compatible one, promoting its priority via `LEAST`, and refuses a conflicting registration
or date. On that refusal the "find missing game" and watchlist routes and
`enqueue_user_interest_teams.py` move the team's waiting row to priority 1 directly, leaving
its `request_type` and date as they were. Consumers:

**A non-GotSport team is not unservable.** `process_missing_games` looks up an approved
GotSport row in `team_alias_map` when the canonical provider has no scraper, and scrapes
that instead. The weekly discovery and safety-net enqueue jobs (`find_discovery_teams`,
`find_stale_teams`) still filter to `teams.provider_id = gotsport`, which reads like the drainer cannot serve anything else — it can, and filtering a
behaviour-driven selector that way silently discards teams. Gate on "has a GotSport row or an
approved GotSport alias", not on the provider column alone.

- `process_missing_games.py` — the automatic drainer, every 15 min, `--limit 40`.
  When the queue is empty it tops up with the same rule as `drain_queue.py` below.
- `drain_queue.py` — **this is the "Help Clear Queue" action** (`clear-queue.yml`).
  Manual only. `--limit` is a total scrape target: it claims queue rows via
  `claim_queue_items` (`FOR UPDATE SKIP LOCKED`), then tops the batch up from the
  `teams` table through `find_topup_teams`. The top-up takes teams not marked scraped
  in the last 14 days. Because the importer stamps `last_scraped_at` on both teams of
  every game it saves, it also takes a team sighted since our own last scrape once we
  have not tried to scrape it ourselves in the last 14 days. It skips merged-away rows,
  and teams with no scored game since this season's Aug 1 or the last 75 days,
  whichever reaches further back. It takes sighted teams first, then teams that played
  in the last 30 days, then the rest. Queue claims are parallel-safe; the top-up is
  not, so run one at a time.

A claimed row is set to `processing` and **nothing ever reclaims it** — there is no
lease, expiry, or reaper, and `claim_queue_items` only selects `pending`. Any path that
claims rows without going on to scrape them must release them explicitly.
`drain_queue.py` now does, on any exception between claiming and finalizing, but it
catches `BaseException` rather than `Exception` for a reason: a workflow cancellation
arrives as SIGINT, and `KeyboardInterrupt` is not an `Exception`. Nothing survives
SIGKILL, and releasing a large claim costs a round trip per 100 rows, so a cancelled
bulk drain may still strand part of its batch.

**An active row blocks duplicate work for its team.** `idx_scrape_requests_active_team`
is unique across `pending` and `processing`. Compatible requests reuse that work;
conflicting source/date requests require review. Retire a stranded processing request
before requeueing it. MatchBalance's durable intent receipt also prevents a browser
restart from repeating a completed request.

Stranding is bursty rather than gradual: a cancelled `clear-queue` run put 5,981 rows
into `processing` in a single second on 2026-08-23. `scripts/retire_stranded_scrape_requests.py`
clears them (report-only by default, `--execute` to write), retiring them to `failed`
rather than `pending` so days-old requests do not jump ahead of current work.

**A producer's cooldown must be shorter than the gap between the runs it is meant to allow,
by more than the drain delay.** A queued team is scraped hours after the run that queued it
(a median 9.4 hours for active-team requests, November 2026). So a 7-day cooldown on a daily
job still covers the same weekday's run a week later: the team is held back a day, and its
scrape slides later every week. `enqueue_active_teams.py` uses 6 days for teams that play
weekly.

#### Scrape volume is capped by limits, not by who is eligible

Every selector on the path is fixed-N: `enqueue_safety_net.py` and
`enqueue_discovery_teams.py` default to 500 and 1000 and their crons pass no `--limit`,
`enqueue_active_teams.py` defaults to 2000, `enqueue_opponent_frontier.py` to 1000,
`process-missing-games.yml` runs `--limit 40`, and `drain_queue._fetch_topup_teams` pages
*until* it has filled its shortfall. Producers therefore enqueue their full quota whenever
the eligible pool exceeds it, which it always does — the never-scraped teams alone number in
the tens of thousands. `enqueue_opponent_frontier.py`'s main rule is the exception: it is
limited by supply (about 110 never-scraped teams first appear as an opponent each day,
November 2026); its re-scrape list is bounded by its own 1,000-rows-per-UTC-day cap, which a
larger `--limit` does not lift. `enqueue_active_teams.py` is
limited by supply too: its own-scrape cooldown leaves it well under its 2,000 cap (599 in a
2026-11-30 dry run of the 7-day version), so its rows displace top-ups rather than adding
scrapes. `process_missing_games` tops a
run up from `teams` only when it finds no pending row, so these rows change a run's count only
through what else is waiting. Beside 40 or more other pending rows they change nothing. Beside
1 to 39 they add scrapes, up to 40, to a run that would have skipped the top-up. With none,
they take the top-up's place, and the run scrapes fewer than 40 only when fewer than 40 of
them wait. `drain_queue` tops up to its total limit, so its count does not move.

So **narrowing a fixed-N selector's eligibility changes which teams get scraped, never how
many**, apart from a `process_missing_games` run that finds, or would have found, 1 to 39
pending rows. A change
that filters the queue buys targeting quality, not ZenRows spend. To actually reduce cost,
change the limits or the cadence. Say which of the two a proposal is doing before writing
it, because the wrong assumption survives a long way into a plan.

#### `team_scrape_log` writers, and the break in its history

`src/scrapers/base.py` `_log_team_scrape` pairs a `team_scrape_log` insert with a
`teams.last_scraped_at` update, and `drain_queue.py`, `scrape_games.py` and `BaseScraper`
subclasses reach it. `process_missing_games.py` — the every-15-minute automatic drainer —
writes both as well, through its own `_flush_scrape_log`, which buffers a run's attempts
and flushes once.

**It did not before, so the table has a seam.** Rows from that drainer begin only when
`_flush_scrape_log` shipped; earlier periods carry the bulk and manual paths alone and
undercount real scraping by roughly 3,840 attempts/day. Any rate, coverage or productivity
metric spanning that boundary compares two different writer sets — restrict the window, or
say which side of it you are on.

The per-outcome mapping is load-bearing, not bookkeeping: a scrape that reached the
provider and found nothing logs `partial` **and advances `last_scraped_at`**, while a WAF
block or an unexpected failure logs `error` and **must not** advance it. `scrape_attempts`
excludes `error` rows, so mapping a transient failure to `partial` would let ten WAF blocks
retire a live team as never-productive; and stamping the timestamp after a scrape that
never reached the provider restarts the six-month re-probe clock for free. The exception is a
GotSport 404 (`TeamNotFoundError`), which logs `error` **and** stamps `last_scraped_at` in both
drainers. A selector that ignores `error` rows will therefore re-pick a dead page on every run; the
top-up's own-scrape guard counts every status for this reason.

---

## Environment Variables

Two templates: backend variables in root `.env.example`, frontend variables in
`frontend/.env.example`. Key groups:

- **Database**: `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_SERVICE_ROLE_KEY`
- **Ranking params**: Glicko engine flags and thresholds (`src/etl/glicko_config.py`), plus the inert legacy v53e layer vars
- **ML config**: `ML_LAYER_ENABLED`, `ML_ALPHA`, `ML_XGB_N_ESTIMATORS`, etc.
- **Scraping**: `ZENROWS_API_KEY`; the `GOTSPORT_DELAY_MIN`/`MAX` throttle knobs are in no template — `src/scrapers/gotsport.py` defaults them and the scrape workflows set them inline
- **Frontend**: `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_SITE_URL`, `CRON_SECRET` — these live in `frontend/.env.example`, not the root one
- **Payments**: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
- **Email**: `RESEND_API_KEY`

Python reads root `.env` — keep backend variables there, since most scripts call bare
`load_dotenv()` and never see the `.env.local` override that `config/settings.py` and the
entry-point scripts prefer. Next.js reads only `frontend/.env.local`, never root `.env`, so
the Frontend group above belongs there; the variables both sides read (`STRIPE_SECRET_KEY`,
`RESEND_API_KEY`, `NEXT_PUBLIC_SITE_URL`) go in both files. Set both Supabase keys: the
documented entry points (`calculate_rankings.py`, `drain_queue.py`, `scrape_games.py`,
`import_games_enhanced.py`) read `SUPABASE_SERVICE_ROLE_KEY`, and `--dry-run` does not
remove the need — the client is built from it at startup; a few scripts build their client
from the anon `SUPABASE_KEY`, which reads what the public site reads and no more: no provider team
ids, so a `*` select on `teams` or `games` fails (the `supabase-pitchrank` skill lists the hidden
columns).

From a session, read the database through `supabase-py` over PostgREST (scripts, through
`config.settings`) or the read-only `mcp__supabase__*` tools from `.mcp.json`. The MCP
server's `SUPABASE_ACCESS_TOKEN` is separate from the keys above and is not read from any
env file — `.env.example` says how to set it. `DATABASE_URL` is set only in CI; no local env
file here carries it (`.env.example` says why).

**Never commit `.env` or `.env.local` files.** This repo is **public** (`dallasheidt14/PitchRank`), so a committed secret is disclosed the moment it is pushed, and stays readable in history after the file is untracked. Removing it from the tip is not a remediation; rotating the credential is.

---

## Frontend Architecture

### Tech Stack

- **Next.js 16** with App Router (file-based routing)
- **React 19** with Server Components
- **TypeScript 5.9** (strict mode)
- **Tailwind CSS v4** with shadcn/ui components (Radix UI primitives)
- **React Query v5** for server state (staleTime: 5min, gcTime: 10–60min)
- **Recharts** for data visualization
- **Supabase Auth** (OAuth + email/password)
- **Stripe** for subscriptions

### Key Routes

- `/` — Home page
- `/rankings` — Main rankings table (top 100, "Show more" adds 100 at a time)
- `/rankings/[region]/[ageGroup]/[gender]` — Filtered rankings
- `/teams/[id]` — Team detail page (premium, ISR)
- `/compare` — Team comparison (premium)
- `/watchlist` — User's tracked teams (premium)
- `/blog/[slug]` — Blog posts
- `/mission-control` — Admin dashboard

### Auth for API Routes

All routes under `/api` are excluded from middleware auth (the negative lookahead in `config.matcher` at the bottom of `middleware.ts`), so each route must self-enforce authentication — a route that forgets is simply public.

> Canonical: `frontend/CLAUDE.md` § API Route Auth. It carries the helper inventory and the
> copy-paste snippets, and it loads whenever you are working under `frontend/`.

### Design System

- **Display font**: Oswald (athletic headlines)
- **Body font**: DM Sans
- **Primary color**: Forest Green (`#0B5345`)
- **Accent**: Electric Yellow (`#F4D03F`)
- **Path alias**: `@/*` → root directory

---

## Coding Conventions

### Python

- Use `async/await` for Supabase operations
- Supabase pagination: page every scan that can grow (see the cap note under Common Pitfalls)
- Team IDs are UUIDs — never use integer IDs
- Game records are **immutable** — never update, only quarantine bad data
- Use `MergeResolver` for any team ID lookup (handles deprecated teams)
- Import a sibling script packaged (`from scripts.x import ...`), never bare (`from x import ...`). `scripts/` is a real package and most scripts also append their own directory to `sys.path`, so both spellings resolve — and a module imported under both ends up in `sys.modules` twice, as two objects. Nothing breaks until the module gains state or a test patches `scripts.x.f` while another caller holds the bare copy. The bare form also hides callers from a search for `scripts.`, which is how an extraction missed one.
- Age groups: the stored form is lowercase `u` + number, so normalize to it and compare on it (`"U14"` → `"u14"`). `teams.age_group` holds `u14`, and `AGE_GROUPS` in `config/settings.py` keys on `f"u{age}"`. The bare integer is engine-internal: `age_group_to_age` in `src/rankings/data_adapter.py` strips the `u` for the `age` column, and the adapter rebuilds the `u` form before writing rankings back.
- Gender: always normalize to `"Male"` or `"Female"`
- PowerScore must be clamped to [0.0, 1.0] after calculation
- Configuration lives in `config/settings.py` — avoid hardcoding values
- Use `rich` console for CLI output/progress bars

### TypeScript/React

- Use App Router conventions (server components by default, `"use client"` when needed)
- Import paths use `@/` alias (e.g., `@/lib/api`, `@/components/ui/button`)
- Supabase client: `createClientSupabase()` from `lib/supabase/client.ts` in client components (a singleton — never construct your own), `createServerSupabase()` from `lib/supabase/server.ts` in API routes and server components
- Data fetching via React Query hooks (`useRankings`, `useTeam`, etc.); `useTeamSearch` is a plain fetch-as-you-type hook
- Styling: Tailwind utility classes, no CSS modules
- UI components: shadcn/ui pattern (Radix + Tailwind)

### Git

- Commit messages: imperative mood, plain descriptions (e.g., "Fix N+1 query in mission-control status endpoint")
- Don't commit large CSV files. For `.env` / `.env.local` the rule under Environment Variables is stronger than a style preference — the repo is public, so a committed key is disclosed, not just untidy
- The `.gitignore` excludes: `venv/`, `__pycache__/`, `*.log`, `logs/`, credentials, large data files
- Branching, staging and pushing: Git Discipline at the top of this file

---

## General Rules

- Before creating new files or configurations, check if they already exist first (e.g., .env, .env.local, Telegram integrations, notification setups). Never create duplicates.

---

## Editing Rules

- After editing a Python file, re-read it when the post-edit hook reports that `ruff check --fix` rewrote it. The pre-commit ruff hook does not run locally (husky owns `core.hooksPath`); CI and the hook are the ruff gates.

---

## Code Quality

- Add a dry-run guard (`--dry-run` / `dry_run` param) to any new data-mutating method or script.
- A dry run is only as good as its weakest writer. `EnhancedETLPipeline` must pass `dry_run` to every provider matcher it constructs, and each matcher subclass must gate its own autocreate writes — a subclass that skips either makes the base class's guards inert and the run writes while reporting "no changes were made". Verify a new provider's dry run against the database, not its summary output.
- A dry run writes nothing, local files included. A guard that reads a file a previous run wrote is switched off by a dry run that rewrites that file: a team-cleanup page build's dry run once rewrote the page's `published` marker, and the next build's "the owner has decided cards" refusal stopped firing. Key a guard on the state that cannot be previewed away (the database rows), and make the dry run print what it would write instead. Two exceptions are owner-approved: the operator-run per-event importers (2026-11-09) (`import_tourneycentral_event.py`, `import_athletes2events_event.py`, `import_soccereventsgroup_event.py`, `import_htgsports_event.py`): their dry run writes new date-stamped games, cross-age and team-report CSVs under `data/raw/<provider>/`, which are the owner's review sheet before `--execute` and which nothing reads back, and the weekly `import_heartland.py` (2026-11-14), whose dry run also writes a held-games CSV.
- A dry run reports the failures it can see (a failed read, a row it could not decide) with the exit status the real run would give; only checks that need the writes, such as reading them back, are skipped. A dry run that returns before its failure check exits 0 on a run that would fail.
- A command a script prints for the owner to run next (a retry after a lost answer, an undo line in a record) is a code path too. Build it from the invocation's own mode, so a dry run never prints `--execute`. Point it at the tool's own guarded command, never at raw SQL; where it offers a lower-level command instead, say which of the tool's checks that command skips.
- A workflow step's output is public, because this repo is. Text a script prints in Actions (stored error messages, team names a user clicked, a library's own log lines quoting a request URL) is published the moment the step runs, and a dispatch input that switches on verbose output publishes everything it prints. Log counts from scheduled runs, and keep secrets out of the URLs a library logs and the error text a script stores: GitHub masks a registered secret in the log itself, never in a row the step stores or a file it writes. Provider team ids count as private here too: the browser roles are refused `teams.provider_team_id` and the games' provider-id columns and `source_url` on purpose (`20261121000100_hide_provider_ids_from_public_reads.sql`). So print counts, never provider ids, from any run in Actions, a dispatched dry run included, and keep a per-team preview that shows them for local runs. Team names are already public on the site, so a step summary may name teams (owner, 2026-12-15); escape a provider-sourced name for Markdown first, because a `|`, `[`, `<` or newline in it adds a link or a table row to the published summary.
- Run `python -m ruff check src/ scripts/ config/ tournament_intake.py dashboard.py` before committing Python changes — that path list is the python-lint CI job, and `ruff` is not on PATH on a stock Windows checkout. A Codex review bot also checks PRs (flags missing dry-run guards, lint, race conditions).
- Do NOT run `ruff format` over a whole file. Repo-wide format enforcement is deliberately deferred (`.pre-commit-config.yaml` is lint-only), so formatting a file rewrites unrelated code and buries the real diff. Check `ruff format --diff` first and keep the reformatting to lines the change already touches.

---

## Debugging

- When debugging failures, diagnose the root cause before re-running. Do not blindly retry failing commands or CI runs.

---

## Common Pitfalls

1. **The row cap is 200,000 hosted, 1,000 locally** — an unbounded `.select()` on `games` against the hosted project returned exactly 200,000 rows on 2026-09-09 (`content-range: 0-199999/*`), and explicit limits below it are honoured. A local `supabase start` differs: `supabase/config.toml` commits `max_rows = 1000`, so the same query truncates there at 1,000. Paginate any scan that can grow either way, and read `content-range` before concluding which cap you hit. This file previously stated a flat 1,000 everywhere, which produced a false review finding about truncation in production
2. **Team merge resolution** — Always apply `MergeResolver` before processing team IDs; deprecated teams must map to canonical. A table that stores team ids of its own (`team_ranking_exclusions` and anything like it) needs resolving in both directions: a stored id can become deprecated after it is written, and the games it names are read under the survivor's id, so matching only raw ids silently stops covering the team
3. **Game immutability** — Never UPDATE a game row; quarantine bad data instead
4. **Age/birth year confusion** — `14B` = birth year 2014 = **U13** in 2026-27, not U14
5. **Division tier merging** — ECNL ≠ ECNL-RL, HD ≠ AD — never merge teams across tiers
6. **PowerScore bounds** — Must always be [0.0, 1.0]; check for NaN/Infinity after calculation
7. **URI length limits** — Batch `.in_()` queries to ≤100 IDs per call
8. **ML leakage** — Layer 13 uses a 30-day time-split; never train on recent data used for prediction
9. **Concurrent scraping** — GitHub Actions uses concurrency locks to prevent overlapping scrape runs
10. **Frontend hydration** — Use `"use client"` directive only when needed; prefer server components

---

## Key Files Quick Reference

| Purpose | File |
|---------|------|
| Ranking engine (Glicko-2, production) | `src/etl/glicko_engine.py` |
| Glicko-2 config (`GlickoConfig`) | `src/etl/glicko_config.py` |
| Ranking engine (v53e, `--engine v53e` only) | `src/etl/v53e.py` |
| Age anchors, gate thresholds, league tier multipliers | `src/rankings/constants.py` |
| Ranking orchestrator | `src/rankings/calculator.py` |
| ML Layer 13 | `src/rankings/layer13_predictive_adjustment.py` |
| Supabase ↔ engine adapter | `src/rankings/data_adapter.py` |
| Merge resolver | `src/utils/merge_resolver.py` |
| Game matcher | `src/models/game_matcher.py` |
| Club normalizer | `src/utils/club_normalizer.py` |
| Centralized config | `config/settings.py` |
| Main scraper script | `scripts/scrape_games.py` |
| Ranking calculation script | `scripts/calculate_rankings.py` |
| Frontend API client | `frontend/lib/api.ts` |
| Shared route utilities | `frontend/lib/api/` — inventory in `frontend/CLAUDE.md` |
| Frontend types | `frontend/lib/types.ts` |
| Supabase migrations | `supabase/migrations/` |
| GH Actions workflows | `.github/workflows/` |
| Admin dashboard | `dashboard.py` (Streamlit) |
