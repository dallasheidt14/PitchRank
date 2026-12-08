import { CLUB_SHORT_FORMS, clubInLine, rankingsName, type RankingsName } from '@/lib/rankingsDisplayName';
import { soccerSeasonYear } from '@/lib/teamAge';
import { formatDistinction, formatLeague, formatPowerScore } from '@/lib/utils';
import type { RankingRow } from '@/types/RankingRow';

export type BoardScope = 'state' | 'national';

/** What the gray line under a team's name carries. */
export interface BoardTeamContext {
  club: string | null;
  state: string | null;
}

/**
 * The soccer season a ranking run belongs to (Aug 1 rollover). Read from the run, not the clock: between Aug 1 and
 * the first run after it, the board's age groups still belong to the season that ended.
 */
function seasonOfRun(calculatedAt: string | null | undefined): number {
  const runAt = calculatedAt ? new Date(calculatedAt) : null;
  if (!runAt || Number.isNaN(runAt.getTime())) return soccerSeasonYear();
  return runAt.getUTCMonth() >= 7 ? runAt.getUTCFullYear() : runAt.getUTCFullYear() - 1;
}

function homeState(state: string | null | undefined): string | null {
  const code = state?.trim().toUpperCase();
  return code && /^[A-Z]{2}$/.test(code) ? code : null;
}

// A board names its rows as they are shown, searched or sorted, once per fetched row: a national board holds
// thousands of rows and shows a page of them at a time.
const namesByRow = new WeakMap<RankingRow, RankingsName>();

/**
 * The team's main line. It reads only the team's own fields, never the board it sits on, so a team carries the
 * same name on its state board and on the national board whatever the rank, page, search or screen width.
 */
export function boardTeamName(team: RankingRow): RankingsName {
  let name = namesByRow.get(team);
  if (!name) {
    name = rankingsName(team, {
      state: homeState(team.state),
      age: Number(team.age),
      gender: team.gender === 'F' || team.gender === 'G' ? 'Female' : 'Male',
      season: seasonOfRun(team.last_calculated),
    });
    namesByRow.set(team, name);
  }
  return name;
}

// A missing or placeholder registration shows a name composed from the club, league and distinction instead.
const COMPOSED_NAME = /^(?:unknown_\d+)?$/i;
const isComposedName = (team: RankingRow) => COMPOSED_NAME.test(team.team_name?.trim() ?? '');

/**
 * The club to name beside the team's name. Every rankings surface that names a club beside a name uses this, so they
 * agree: only where the name needs its club and does not already carry it, in full or as the short form a composed
 * name uses.
 */
export function clubBesideName(team: RankingRow): string | null {
  const { label, showClubLine } = boardTeamName(team);
  if (!team.club_name || !showClubLine || isComposedName(team)) return null;
  return clubInLine(label, team.club_name) ? null : team.club_name;
}

/** One normalization for the search box's words and the text they are found in. */
function searchText(text: string): string {
  return text
    .toLowerCase()
    .replace(/[-_./'"]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/** The search box's entry as the words every matching row must contain, each anywhere in a word. */
export function searchTokens(query: string): string[] {
  return searchText(query).split(' ').filter(Boolean);
}

const registeredTextByRow = new WeakMap<RankingRow, string>();

function registeredSearchText(team: RankingRow): string {
  let text = registeredTextByRow.get(team);
  if (text === undefined) {
    text = searchText(
      `${team.team_name ?? ''} ${team.club_name ?? ''} ${formatLeague(team.league) ?? ''} ${(team.distinction ?? '').replace(/\|/g, ' ')} ${formatDistinction(team.distinction) ?? ''}`
    );
    registeredTextByRow.set(team, text);
  }
  return text;
}

// The shown name is built from the registration and the club, and the only text it adds is a club short form (SC,
// SA, FC, YS), an age marker rewritten so a letter meets a digit (12U to U12, U12 G to U12G, 14M to 14B, the one new
// letter) and any character other than an ASCII letter or digit left beside a word. A search word that could not be
// part of one of those is in the shown name only if the registration, club, league or distinction already holds it.
const SHORT_FORMS = CLUB_SHORT_FORMS.map((short) => short.toLowerCase());
const OTHER_CHARACTER_OR_LETTER_BESIDE_DIGIT = /[^a-z0-9]|[0-9][a-z]|[a-z][0-9]/;
const mayComeFromName = (token: string) =>
  token === 'b' ||
  SHORT_FORMS.some((short) => short.includes(token)) ||
  OTHER_CHARACTER_OR_LETTER_BESIDE_DIGIT.test(token);
// Two letters that are not ASCII lower-case to an ASCII letter (the Kelvin sign to k; dotted capital I to i and a
// combining dot), so a word the name glues beside one can read as ASCII letters the registration never held together.
const LOWERS_TO_ASCII = /[\u0130\u212a]/;

/** Whether every search word is in the row's shown name, registration, club, league or distinction. */
export function boardRowMatches(team: RankingRow, tokens: readonly string[]): boolean {
  const registered = registeredSearchText(team);
  const rest = tokens.filter((token) => !registered.includes(token));
  if (rest.length === 0) return true;
  const alwaysName = isComposedName(team) || LOWERS_TO_ASCII.test(`${team.team_name ?? ''} ${team.club_name ?? ''}`);
  if (!alwaysName && !rest.every(mayComeFromName)) return false;
  const shown = searchText(boardTeamName(team).label);
  return rest.every((token) => shown.includes(token));
}

/**
 * Names a board's rows in idle slices after it loads, so the first name sort on a national board does not name
 * thousands of rows at once. Returns a function that stops the remaining slices.
 */
export function nameBoardRowsWhenIdle(rows: readonly RankingRow[]): () => void {
  let next = 0;
  const nameSome = (timeLeft: () => number) => {
    while (next < rows.length && timeLeft() > 1) boardTeamName(rows[next++]);
    return next < rows.length;
  };
  if (typeof requestIdleCallback === 'function') {
    let handle = 0;
    const slice = (deadline: IdleDeadline) => {
      if (nameSome(() => deadline.timeRemaining())) handle = requestIdleCallback(slice);
    };
    handle = requestIdleCallback(slice);
    return () => cancelIdleCallback(handle);
  }
  // Safari has no idle callback: take short turns between tasks instead.
  let handle = 0;
  const slice = () => {
    const end = performance.now() + 8;
    if (nameSome(() => end - performance.now())) handle = window.setTimeout(slice, 0);
  };
  handle = window.setTimeout(slice, 0);
  return () => window.clearTimeout(handle);
}

/**
 * The gray line: the club beside the name, with the team's state; on the national board the state shows on every row
 * that has one, club or not.
 */
export function boardTeamContext(team: RankingRow, scope: BoardScope): BoardTeamContext | null {
  const club = clubBesideName(team);
  const state = homeState(team.state);
  if (scope === 'state') return club ? { club, state } : null;
  return club || state ? { club, state } : null;
}

/** What a board row's movement arrow compares against: the snapshot nearest a week before the run. */
export const RANK_CHANGE_PERIOD = "since last week's rankings";

/**
 * The row's accessible name. Built here rather than with `spokenRankingRow`, which reads its name as a registration and
 * would resolve a shown name again.
 */
export function spokenBoardRow(
  team: RankingRow,
  rank: number | null | undefined,
  rankChange: number | null | undefined
): string {
  const parts = [rank != null ? `Rank ${rank}` : 'Not ranked yet'];
  if (rankChange) parts.push(`${rankChange > 0 ? 'up' : 'down'} ${Math.abs(rankChange)} ${RANK_CHANGE_PERIOD}`);
  parts.push(boardTeamName(team).label);
  const club = clubBesideName(team);
  if (club) parts.push(club);
  const state = homeState(team.state);
  if (state) parts.push(state);
  parts.push(`PowerScore ${formatPowerScore(team.power_score_final)}`);
  return parts.join(', ');
}
