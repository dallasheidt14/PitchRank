---
name: pitchrank-domain
description: Youth soccer domain knowledge for PitchRank - age groups, providers, team structure, ranking concepts
---

# PitchRank Domain Knowledge

You are working on PitchRank, a youth soccer ranking platform. This skill teaches you the domain.

## Age Groups

### U-Age Format
- U10, U11, U12, U13, U14, U15, U16, U17, U18, U19
- "U" = "Under" (U14 = Under 14 years old)
- Boards run U10–U19, with U18 filed into U19; the ranking run drops games outside that
  range. U8 and U9 teams can still be stored, and whether an importer skips them, or a
  division spanning two ages, differs by importer.

### Birth Year to Age

> Canonical: CLAUDE.md "### Age Groups (2026-27 Season)". The birth-year table, the
> two-year label key (every spelling of a band names one table row), the `14B` / `U14B` /
> `G2016` shorthands and the U18-into-U19 rule all live there, and
> `tests/unit/test_agent_doc_references.py` pins the table to
> `calculate_age_group_from_birth_year` and the label key to the name parsers. CLAUDE.md is
> always loaded, so it is in context whenever this skill is.

Do not re-add a copy here. The last one drifted — still reading "26,442 `u19`" after
CLAUDE.md's count was corrected — and it made every Aug 1 rollover a two-file edit. This
skill adds only the season-arithmetic trap below.

### Season-year vs calendar-year trap

Cohorts roll on Aug 1; the calendar rolls on Jan 1. Year-offset cohort arithmetic computed
from the *calendar* year (`date.today().year - 9`) names the wrong cohort from Aug 1 to
Dec 31 — inside that window it points at real U10 (2017-born) teams while labelled "U9",
silently excluding them from scraping.

Derive from the season instead. `scrape_excluded_birth_years` in `src/utils/team_utils.py`
does it, off `_soccer_season_year()`, and is already what both Python callers use
(`scripts/drain_queue.py`, `scripts/scrape_games.py`); the scrape-eligibility RPCs mirror
the same offsets in SQL via `now() - interval '7 months'` (migration
`supabase/migrations/20260824120000_scrape_eligibility_uses_season_year.sql`). Call the
helper rather than recomputing an offset, and change the SQL with it if the range moves.

## Gender

### Normalization
| Input | Normalized |
|-------|------------|
| B, Boys, Boy, Male, M | Male |
| G, Girls, Girl, Female, F | Female |

## Data Providers

### Primary: GotSport
- Largest dataset (25K+ teams)
- Provider code: `gotsport`
- Rate limit: env-overridable, and the two scraper classes default differently — read `GOTSPORT_DELAY_MIN` / `GOTSPORT_DELAY_MAX` in `src/scrapers/gotsport.py`
- Primary source of team schedules

### Secondary: TGS (Total Global Sports)
- Provider code: `tgs`
- Event IDs: 4050-4150 range
- Tournament-focused

### Tertiary: Modular11
- Provider code: `modular11`
- Tournament data
- Divisions: HD (Homegrown Division), AD (Academy Division)

### Other: SincSports
- Provider code: `sincsports`
- Supplementary source

## Division Tiers (CRITICAL)

### ECNL vs ECNL-RL
- **ECNL** = Elite Clubs National League (TOP tier)
- **ECNL-RL** = ECNL Regional League (SECOND tier)
- **These are DIFFERENT tiers - never merge teams across them!**

### MLS NEXT Divisions
- **HD** = Homegrown Division (top): every MLS academy plus non-MLS "Elite Academies"
- **AD** = Academy Division (second tier since 2025-26), run by league operators including NAL and EA; clubs can advance from AD to HD
- **These are DIFFERENT - never merge across divisions!**
- NAL (National Academy League) and EA (Elite Academy League) also run their own separate leagues, so an NAL or EA label alone does not mean MLS NEXT

### Other Leagues
- DPL = Development Player League, a girls league that feeds Girls Academy and GA Aspire. Never a boys league, never "Discovery Premier League"
- GA Aspire = Girls Academy's second tier (launched 2025), below GA and above DPL
- NPL = National Premier Leagues; its last season was 2025-26. From 2026-27 the National 1 League replaces it together with US Youth Soccer's National League (NL)
- GA = Girls Academy, a girls-only league. On a boys team "GA" is the state of Georgia, never this tier
- Premier, Elite, Select, Classic = club-specific tiers

## Team Structure

### Team Name Components
```
[Club Name] [Age/Year] [Gender] [Squad Identifier]
Example: "Phoenix Premier FC 14B Black"
         └─ Club ─┘    └Age┘└G┘ └Squad┘
```

### Squad Identifiers
- **Colors**: Black, Blue, Red, White, Gold, Navy
- **Numbers**: I, II, III (Roman numerals)
- **Regions**: North, South, East, West
- **Coaches**: Sometimes "- C. Smith" suffix

## Ranking Algorithm

### Glicko-2 Engine (production; v53e is legacy, reachable only via `--engine v53e`)
1. Two-pass Glicko-2 convergence per (age, gender) cohort; log-margin outcomes, goal
   difference capped at 6, recency-weighted inside the convergence loop
2. Strength of Schedule from opponent mu (repeat cap, trim) with SCF dampening for regional bubbles
3. Within-cohort sigmoid normalization → PowerScore, then age anchors for cross-age scale

### ML Layer 13
- XGBoost model for predictive adjustment
- Trained on historical outcomes
- Adjusts the Glicko-2 PowerScore (`powerscore_adj` → `powerscore_ml`)

### PowerScore
- Final ranking metric
- Range: **0.0 to 1.0** (always!)
- Higher = better team
- Calculated weekly

## Key Database Tables

| Table | Purpose |
|-------|---------|
| `games` | Individual game records (immutable) |
| `teams` | Master team registry |
| `rankings_full` | Current rankings with all metrics |
| `current_rankings` | Legacy rankings table the ranking run writes (a table, not a view over `rankings_full`) |
| `team_alias_map` | Provider ID → Master ID mapping |
| `quarantine_games` / `quarantine_teams` | Rows rejected at import (games are quarantined, never edited) |
| `team_match_review_queue` | Uncertain team matches awaiting review (0.75–0.90 confidence) |
| `team_merge_map` | Deprecated → Canonical team mapping |

## Game Identification

### game_uid
- Prevents duplicate imports: the ids are sorted, so either team's copy of a game builds the same uid
- Format: `{provider}:{date}:{team_id}:{team_id}`, no score. Set once at import: master ids if both teams matched, provider ids if not
- A provider in `SCHEDULE_ID_SUFFIX_PROVIDERS` appends `:{schedule_id}` when the row has one. Modular11's partial rows keep `:{age}:{division}`

### Immutability
- Games are NEVER updated after import
- Wrong data → quarantine, not edit
- Preserves audit trail

## State Codes
- Standard 2-letter US state codes
- All 50 states + DC supported
- Teams belong to one state (by club location)

## Seasons
- Soccer season: August → May
- Rankings use 365-day lookback window
- Weekly recalculation every Monday
