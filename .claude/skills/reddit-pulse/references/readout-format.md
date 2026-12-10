# Readout format

The weekly email the owner reads, and the `readout.json` that carries it to `finish`. Aim for about
15 minutes of reading and acting: plain English, short lines, dates in Arizona time.

## `readout.json`

```json
{
  "week": "2026-W50",
  "subject": "Reddit Pulse, week of Dec 7: 2 replies, 3 blog ideas",
  "html": "<h2>Reply opportunities</h2> ...",
  "topics": [
    {"label": "Is MLS NEXT worth leaving ECNL for at U13", "threads": 4, "comments": 61, "score": 21.3}
  ]
}
```

- `week`: ISO week of the run in Arizona time, `YYYY-Www`. `finish` refuses anything else.
- `subject`: the week (Arizona date of its Monday) and what is inside.
- `html`: the four sections below, then the footer. Simple tags only (`h2`, `h3`, `p`, `ul`, `li`,
  `a`, `pre`, `small`), no styles beyond what is needed. Leave out the "collection incomplete"
  banner and the calls-and-spend line: `finish` adds both.
- `topics`: every theme you saw this week, not only the ones that made the email, so later weeks
  can score recurrence; `finish` refuses a list of 12,000 bytes of JSON or more (about 85 topics),
  so merge minor themes if it gets that long. Exactly four keys each:
  - `label`: a paraphrase of the theme, at most 80 characters, with no username, subreddit name
    or link (`finish` refuses u/, r/ before a name, `reddit.com`, `redd.it`, /comments/, `http`,
    `www.` and control characters such as tabs and line breaks). Reuse last week's label word for
    word when it is the same theme, so recurrence matches.
  - `threads`, `comments`: whole numbers for the relevant threads on that theme.
  - `score`: demand this week, `threads * 5 + comments + upvotes / 10`, rounded to one decimal.
    Keep the formula fixed so weeks compare.

## Email sections

In this order. Sections 3 and 4 appear only when they have something.

### 1. Reply opportunities (up to 3)

For each thread:

- **Thread**: link, subreddit, and how old it is and how active (e.g. "2 days old, 34 comments,
  still getting answers").
- **Why it matters**: one or two lines: what the parent asked, why our data answers it, how many
  people will see a reply. Note here if the thread asks for a ranking site.
- **Subreddit rules**: one line: what the rules say about self-promotion and links, and that the
  draft fits them.
- **Ready-to-post reply**: the draft, as the owner would write it. No PitchRank name or link.
- **Evidence**: below the draft, never inside it. For each number in the draft:
  - the number as it appears in the draft;
  - the teams or age group it covers;
  - the date range;
  - the game count behind it;
  - data limits (missing leagues, small samples, a guessed league label, merged teams);
  - the query, in small type, so it can be re-run.

Fewer than three is fine. If none passed the checks, say so in one line and say why (e.g. "5
threads looked promising; none asked something our game data answers").

### 2. Blog ideas (up to 3)

For each idea:

- **Working title**.
- **The question in parents' words**: a short paraphrase close to how they asked it.
- **Data angle**: what our data shows or could show, and the query that would show it.
- **Source threads**: links.
- **Score** out of 10, with its parts:
  - demand now, 0-3: threads, comments and upvotes this week;
  - recurrence, 0-2: how many of the last 8 weeks in `reddit_pulse_weeks` carry the same theme;
  - answerability, 0-3: how completely our data answers it;
  - search demand, 0-2: Search Console impressions or keyword data for the question; 0 and
    "not checked" when no tool for it was available.
  Drop an idea already covered by a published post or a `brand/blog-topics.json` entry; mention
  the overlap in one line instead, since it may be a reason to update that post.

### 3. Mentions (only when present)

- Every PitchRank mention, whatever its tone: link, one-line paraphrase, tone (praise, question,
  complaint, wrong fact).
- Notable criticism of other ranking sites: link, one-line paraphrase of the complaint.

### 4. Site ideas (only when present)

For each recurring confusion: what parents are confused about (paraphrased), how many threads,
the short explanation that would settle it, and where on the site it belongs.

## Footer

- **Proposed new search terms**: terms that keep coming up and are not in
  `scripts/reddit_pulse/terms.py`, and terms whose results were mostly irrelevant this week
  (match search posts to the term in their title or text), each with a one-line reason. The owner
  approves or rejects them; nothing changes until he does.
- **Blog backlog proposals**: `brand/blog-topics.json` entries parents asked about this week (in
  the first week, every match; later, recurring ones), with the questions that would go into their
  `parent_questions`. Proposals only.
- **Collection**: posts read, and posts kept after the relevance filter. Leave out calls, failures
  and spend: `finish` appends them.
