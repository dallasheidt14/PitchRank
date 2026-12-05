import { escapeRegex, teamDisplayName } from './utils';

/**
 * The main line for a team on the rankings boards, state and national alike: the club once, the words that tell the
 * squad apart, and none of the cohort's own markers, birth years or class years. Wording stays whenever the evidence
 * for shortening it is weak. MLS NEXT rows keep today's display exactly.
 *
 * Port of a Python formatter that was validated board by board; every rule, and the order the rules run in, follows it.
 * Python's regex semantics are kept where they differ from JavaScript's: Unicode `\w`, `\d` and `\s`, and a `$` that
 * also matches before a final newline. Case-insensitive matching stays ASCII-only, so look-alikes such as `ſ` or `İ`
 * never stand in for a letter.
 */

export interface RankingsNameRow {
  team_name: string;
  club_name: string | null;
  league: string | null;
  distinction?: string | null;
  has_modular11_alias?: boolean | null;
}

export interface RankingsNameCohort {
  /** The team's home state code, e.g. 'AZ'. Null or '' on a national row with no state. */
  state: string | null;
  /** 14 for u14. */
  age: number;
  gender: 'Male' | 'Female';
  /** Soccer season year (Aug 1 rollover), e.g. 2026. */
  season: number;
}

export interface RankingsName {
  label: string;
  /**
   * The gray club line may show. False on a formatted line (it carries the club, or leaves an umbrella club out on
   * purpose) and on an MLS NEXT line that already holds the whole club; true on the other kept displays, so callers
   * still check the line for the club.
   */
  showClubLine: boolean;
  /** MLS NEXT rows: the label is today's display, character for character. */
  isProtected: boolean;
  /** The rules that fired, then the words added and removed against today's display. */
  reasons: string[];
  /** For a person, never shown: e.g. an age label that differs from the board's age. */
  flags: string[];
}

type Gender = 'Male' | 'Female';
type Span = [number, number];
type Tok = [string, number, number];
type ClubRun = [number, Set<number>, string[], string[]];
type Walk = [number, number[], string[], string[]];

// ---- Python string semantics

// Python's \s and str.isspace(): JS \s adds U+FEFF and lacks U+001C-U+001F and U+0085.
const WS = String.raw`\t-\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000`;
const S = `[${WS}]`;
// Python's Unicode \b, written beside a word character (JS \b is ASCII-only).
const WB = String.raw`(?<![\p{L}\p{N}_])`;
const WE = String.raw`(?![\p{L}\p{N}_])`;
// Python's $ also matches before a final newline.
const END = String.raw`(?=\n?$)`;
const HOLE = '\u0000';

// Regex lookbehind arrived in Safari 16.4 and the boards still support Safari 15.4. There, a pattern that needs it is
// built as one that never matches, and rankingsName keeps today's display rather than the board failing to load. The
// server's names then differ from the browser's, so React redraws a server-rendered board once, with today's names.
const HAS_LOOKBEHIND = (() => {
  try {
    return new RegExp('(?<=a)b').test('ab');
  } catch {
    return false;
  }
})();
const LOOKBEHIND_GROUP = /\(\?<[=!]/;

function pattern(source: string, flags?: string): RegExp {
  return HAS_LOOKBEHIND || !LOOKBEHIND_GROUP.test(source) ? new RegExp(source, flags) : new RegExp('(?!)', flags);
}

const SPACE = pattern(`^${S}$`);
const SPACE_RUN = pattern(`${S}+`, 'g');
const SPACES = pattern(`${S}{2,}`, 'g');
const ALNUM_RUN = /[\p{L}\p{N}]+/gu;
const ENDS_ALNUM = /[\p{L}\p{N}]$/u;
const LETTER = /^\p{L}$/u;
const DIGIT = /\p{Nd}/u;

function strip(s: string): string {
  let a = 0;
  let b = s.length;
  while (a < b && SPACE.test(s[a])) a++;
  while (b > a && SPACE.test(s[b - 1])) b--;
  return s.slice(a, b);
}

function rstrip(s: string): string {
  let b = s.length;
  while (b > 0 && SPACE.test(s[b - 1])) b--;
  return s.slice(0, b);
}

const squash = (s: string) => strip(s.replace(SPACE_RUN, ' '));

function stripChars(s: string, chars: string): string {
  let a = 0;
  let b = s.length;
  while (a < b && chars.includes(s[a])) a++;
  while (b > a && chars.includes(s[b - 1])) b--;
  return s.slice(a, b);
}

function rstripChars(s: string, chars: string): string {
  let b = s.length;
  while (b > 0 && chars.includes(s[b - 1])) b--;
  return s.slice(0, b);
}

/** A literal ASCII word or alternation, matched without case (Python re.I on ASCII letters only). */
const caseless = (s: string) => s.replace(/[A-Za-z]/g, (c) => `[${c.toUpperCase()}${c.toLowerCase()}]`);

// Python's casefold() differs from toLowerCase() in more full folds than these; only the ones below are ported.
const FULL_FOLDS: Record<string, string> = {
  ß: 'ss',
  ς: 'σ',
  ſ: 's',
  µ: 'μ',
  ŉ: 'ʼn',
  ϐ: 'β',
  ϑ: 'θ',
  ϕ: 'φ',
  ϖ: 'π',
  ϰ: 'κ',
  ϱ: 'ρ',
  ϵ: 'ε',
  ẛ: 'ṡ',
  ﬀ: 'ff',
  ﬁ: 'fi',
  ﬂ: 'fl',
  ﬃ: 'ffi',
  ﬄ: 'ffl',
  ﬅ: 'st',
  ﬆ: 'st',
};
const FOLDED = /[ßςſµŉϐϑϕϖϰϱϵẛﬀ-ﬆ]/g;
const casefold = (s: string) => s.toLowerCase().replace(FOLDED, (c) => FULL_FOLDS[c]);

/** Toks are ASCII, so str.isdigit() and str.isupper() reduce to ASCII tests. */
const isDigits = (s: string) => /^[0-9]+$/.test(s);
const isUpper = (s: string) => /[A-Z]/.test(s) && !/[a-z]/.test(s);
const firstChar = (s: string) => String.fromCodePoint(s.codePointAt(0) ?? 0);
const sameList = <T>(a: readonly T[], b: readonly T[]) => a.length === b.length && a.every((x, i) => x === b[i]);
const insideAny = (s: number, e: number, spans: Span[]) => spans.some(([a, b]) => a <= s && e <= b);

/** Python pattern.match(text, pos), for a sticky pattern. */
function matchesAt(re: RegExp, text: string, pos: number): RegExpExecArray | null {
  re.lastIndex = pos;
  return re.exec(text);
}

/** Every match of a global pattern: matchAll, without cloning the pattern on each call. */
function execAll(re: RegExp, text: string): RegExpExecArray[] {
  const out: RegExpExecArray[] = [];
  re.lastIndex = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    out.push(m);
    if (!m[0]) re.lastIndex++;
  }
  return out;
}

function spansOf(re: RegExp, text: string): Span[] {
  return execAll(re, text).map((m): Span => [m.index, m.index + m[0].length]);
}

/** A pure function of one string, cached; the cache is dropped whole once it reaches its limit. */
function memo<T>(fn: (s: string) => T, limit = 20000): (s: string) => T {
  const cache = new Map<string, T>();
  return (s) => {
    let value = cache.get(s);
    if (value === undefined) {
      if (cache.size >= limit) cache.clear();
      value = fn(s);
      cache.set(s, value);
    }
    return value;
  };
}

/** Python int() of a run of Unicode decimal digits: each script's digits are encoded 0-9 in contiguous runs of ten. */
function digitsValue(s: string): number {
  let value = 0;
  for (const ch of s) {
    const cp = ch.codePointAt(0) ?? 0;
    let zero = cp;
    while (DIGIT.test(String.fromCodePoint(zero - 1))) zero--;
    value = value * 10 + ((cp - zero) % 10);
  }
  return value;
}

// ---- word lists

const BASE_CLUB_WORDS = [
  'fc',
  'sc',
  'sa',
  'ac',
  'cf',
  'afc',
  'club',
  'academy',
  'academia',
  'futbol',
  'futebol',
  'soccer',
  'fk',
];
const GENERIC = new Set([
  ...BASE_CLUB_WORDS,
  ...['football', 'united', 'city', 'athletic', 'athletics', 'sports', 'youth', 'association', 'inc', 'the', 'de'],
  ...[
    'del',
    'la',
    'el',
    'of',
    'and',
    'north',
    'south',
    'east',
    'west',
    'central',
    'real',
    'elite',
    'premier',
    'select',
  ],
]);
const ORG_WORDS = new Set([
  ...BASE_CLUB_WORDS,
  ...['youth', 'league', 'association', 'football', 'sports', 'athletic', 'athletics', 'ys', 'ysa', 'ysc', 'ysl', 'yc'],
  ...['inc', 'the', 'of', 'de', 'la'],
]);
const ABBR_WORDS = new Set(['fc', 'sc', 'sa', 'ac', 'ys', 'fa', 'cf', 'afc', 'usa']);
const CONNECTORS = new Set(['and', 'of', 'the', 'de', 'del', 'la', 'el', 'y']);
const CLUB_WORDS = new Set([
  ...['fc', 'sc', 'sa', 'ac', 'cf', 'afc', 'fa', 'club', 'academy', 'academia', 'futbol', 'futebol', 'soccer'],
  ...['united', 'athletic', 'atletico', 'athletico', 'deportivo', 'sporting', 'ysc', 'yfc'],
]);
const COLOURS = new Set([
  ...['red', 'blue', 'white', 'black', 'gold', 'green', 'orange', 'purple', 'yellow', 'navy', 'grey', 'gray'],
  ...['silver', 'maroon', 'teal', 'pink', 'royal', 'lime', 'coral', 'sky', 'carolina', 'crimson', 'kelly', 'neon'],
  ...['azul', 'blanco', 'negro', 'rojo', 'verde'],
]);
const TIER = new Set([
  ...['premier', 'elite', 'select', 'academy', 'classic', 'reserve', 'reserves', 'pre', 'ecnl', 'rl', 'npl', 'ga'],
  ...['dpl', 'team', 'boys', 'girls', 'travel', 'rec', 'a', 'b', 'c', 'i', 'ii', 'iii', 'iv', '1', '2', '3', '4'],
]);
const PROGRAMME_WORDS = new Set([
  ...['premier', 'elite', 'select', 'academy', 'classic', 'reserve', 'reserves', 'pre', 'ecnl', 'rl', 'npl', 'ga'],
  ...['dpl', 'travel', 'rec'],
]);
const ROSTER_WORDS = new Set(
  [
    ...TIER,
    ...COLOURS,
    ...['grade', 'fall', 'spring', 'summer', 'winter', 'hs', 'jv', 'varsity', 'showcase', 'national', 'regional'],
    ...['development', 'dev', 'mls', 'next', 'nal', 'ecrl', 'pre-ecnl'],
  ].filter((w) => w !== 'boys' && w !== 'girls')
);
const BRAND_WORDS = new Set(['united', 'city', 'athletic', 'athletico', 'atletico', 'sporting', 'real', 'inter']);
['fc', 'sc', 'afc', 'cf'].forEach((w) => BRAND_WORDS.add(w));
const COMPOSE_ABBR = new Set(['fc', 'sc', 'sa', 'ys', 'ac', 'cf', 'fa']);
const CLOSING_PHRASES = new Set([
  'youth soccer',
  'soccer club',
  'soccer academy',
  'soccer association',
  'football club',
  'futbol club',
  'futebol club',
]);
const ABBREVIATIONS = new Set(['mount mt', 'saint st', 'fort ft', 'united utd']);
const MLS_LEAGUES = new Set(['MLS_NEXT_HD', 'MLS_NEXT_AD']);
const SEP = ' -–/·:|,_';

const STATE_CODES = new Map<string, string>(
  Object.entries({
    alabama: 'al',
    alaska: 'ak',
    arizona: 'az',
    arkansas: 'ar',
    california: 'ca',
    colorado: 'co',
    connecticut: 'ct',
    delaware: 'de',
    florida: 'fl',
    georgia: 'ga',
    hawaii: 'hi',
    idaho: 'id',
    illinois: 'il',
    indiana: 'in',
    iowa: 'ia',
    kansas: 'ks',
    kentucky: 'ky',
    louisiana: 'la',
    maine: 'me',
    maryland: 'md',
    massachusetts: 'ma',
    michigan: 'mi',
    minnesota: 'mn',
    mississippi: 'ms',
    missouri: 'mo',
    montana: 'mt',
    nebraska: 'ne',
    nevada: 'nv',
    ohio: 'oh',
    oklahoma: 'ok',
    oregon: 'or',
    pennsylvania: 'pa',
    tennessee: 'tn',
    texas: 'tx',
    utah: 'ut',
    vermont: 'vt',
    virginia: 'va',
    washington: 'wa',
    wisconsin: 'wi',
    wyoming: 'wy',
    'new hampshire': 'nh',
    'new jersey': 'nj',
    'new mexico': 'nm',
    'new york': 'ny',
    'north carolina': 'nc',
    'north dakota': 'nd',
    'rhode island': 'ri',
    'south carolina': 'sc',
    'south dakota': 'sd',
    'west virginia': 'wv',
  })
);
const STATE_CODE_SET = new Set(STATE_CODES.values());
const STATE_NAME_OF = new Map(Array.from(STATE_CODES, ([name, code]) => [code, name]));
const TWO_WORD_STATES = Array.from(STATE_CODES.keys()).filter((n) => n.includes(' '));

// ---- static patterns

// A programme name that holds a gender word is never split: "Girls Academy" (the national girls' league).
const NOT_GIRLS_ACADEMY = String.raw`(?![${WS}_-]+[Aa][Cc][Aa][Dd][Ee][Mm][Yy](?![A-Za-z]))`;
const NOT_GIRLS_ACADEMY_ASCII = String.raw`(?![\t-\r _-]+[Aa][Cc][Aa][Dd][Ee][Mm][Yy](?![A-Za-z]))`;
const BOYS_WORD = '[Bb][Oo][Yy][Ss]?';
const GIRLS_WORD = `[Gg][Ii][Rr][Ll][Ss]?${NOT_GIRLS_ACADEMY_ASCII}`;

const UNRESOLVED = pattern(String.raw`^${caseless('unknown')}_\p{Nd}+${END}`, 'u');
const MULTI_AGE = pattern(
  String.raw`(?<![A-Za-z0-9])[BGbg]?[Uu]-?\p{Nd}{1,2}[BGbg]?${S}*[-/]${S}*[BGbg]?[Uu]?-?\p{Nd}{1,2}[BGbg]?(?![A-Za-z0-9])`,
  'gu'
);
const YEARISH_RUN = pattern(String.raw`\p{Nd}{2,4}${S}*[-/]${S}*\p{Nd}{2,4}`, 'gu');
const YEAR_RUNS = pattern(String.raw`\p{Nd}{2,4}(?:${S}*[-/]${S}*\p{Nd}{2,4})+`, 'gu');
const TOKEN = /[A-Za-z0-9]+(?:[.'’][A-Za-z0-9]+)*\.?/g;
const UMBRELLA_WORD = pattern(`${WB}(?:${caseless('league|independent|no club|unattached|selection')})${WE}`, 'u');
const INDEPENDENT = pattern(`^${caseless('independent team')}[Ss]?${WE}`, 'u');
const isUmbrella = memo((club: string) => UMBRELLA_WORD.test(club));
const NO_CLUB_SELECTION = pattern(`^${S}*no club selection${S}*[-–:]?${S}*`, 'i');
const COMPACT: [RegExp, string][] = [
  [pattern(`${WB}${caseless('soccer club')}${WE}`, 'gu'), 'SC'],
  [pattern(`${WB}(?:${caseless('football|futbol|futebol')}) ${caseless('club')}${WE}`, 'gu'), 'FC'],
  [pattern(`${WB}${caseless('soccer')} (?:${caseless('association|academy')})${WE}`, 'gu'), 'SA'],
  [pattern(`${WB}${caseless('youth soccer')}${WE}${END}`, 'gu'), 'YS'],
  [pattern(`${WB}${caseless('youth soccer')}${WE}(?!${S}+(?:${caseless('club|association|academy')}))`, 'gu'), 'YS'],
  [pattern(String.raw`${S}+${caseless('inc')}\.?${END}`, 'gu'), ''],
];
/** The short forms the name writes for a club's long words: Soccer Club as SC, and so on. */
export const CLUB_SHORT_FORMS = [...new Set(COMPACT.map(([, short]) => short).filter(Boolean))];
const SEP_L = String.raw`(?:^|(?<=[${WS}(\[_,–-]))`;
const SEP_R = String.raw`(?=$|[${WS})\]_,–-])`;
const TAG = '[BGF]';
const U_LABEL_BEFORE = pattern(
  String.raw`(?:${WB}[Uu]-?\p{Nd}{1,2}${S}*/${S}*|${WB}[Uu]${S}*|${WB}${caseless('under')}${S}*)$`,
  'u'
);
const BU_BEFORE_HOLE = pattern(String.raw`(?<![A-Za-z])[BG]U${S}*\x00`, 'g');
const DASH_HOLE_DASH = pattern(String.raw`[-_]${S}*\x00${S}*[-_]`, 'g');
const HOLE_THEN_DASHES = pattern(String.raw`(?:(?<=${S})|^)\x00[-_]+`, 'g');
const DASHES_THEN_HOLE = pattern(String.raw`[-_]+\x00(?=${S}|$)`, 'g');
const EMPTY_PARENS = pattern(String.raw`\(${S}*\)`, 'g');
const DOUBLE_DASH = pattern(String.raw`${S}+[-–]${S}+[-–]${S}+`, 'g');
const GLUED_BAND = pattern(String.raw`(?<![A-Za-z0-9])([BGbg]?\p{Nd}{2,4}${S}*/${S}*\p{Nd}{2,4})(?=[A-Z][a-z])`, 'gu');
const SAME_TAG_BAND = pattern(
  String.raw`(?<![A-Za-z0-9])([BGbg])(\p{Nd}{2,4})${S}*([-/])${S}*\1(\p{Nd}{2,4})(?![A-Za-z0-9])`,
  'gu'
);
const TRAILING_G = pattern(String.raw`(?<=[A-Za-z0-9)])${S}+G${S}*$`, 'g');
const COHORT_NEXT = pattern(
  String.raw`${S}*[-–(]?${S}*(?:[BGbg]?[Uu]-?\p{Nd}{1,2}[BGbg]?|[BGbg]?(?:19|20)\p{Nd}\p{Nd}[BGbg]?|[BGbg]\p{Nd}\p{Nd}|\p{Nd}\p{Nd}[BGbg]` +
    String.raw`|\p{Nd}{2,4}${S}*[-/]${S}*\p{Nd}{2,4}|${caseless('under')}${S}*\p{Nd}{1,2})(?![A-Za-z0-9])`,
  'uy'
);
const ORG_LETTERS = /^(?:y|a|s|c|f|sa|sc|fc|ys|ysa|ysc|yfc|afc|cf|fa|ya)?$/;
const CLUB_INITIALS_AFTER = pattern(String.raw`^([A-Za-z]{2,7})(?![A-Za-z0-9])[${WS}\-–|:,]*`);
const LONE_ORG_WORD = pattern(String.raw`^(?:FC|SC|AFC|CF)(?![A-Za-z0-9])${S}+(?=[^${WS}])`);
const PUNCT_AFTER = pattern(`^${S}*[,|:]${S}*`);
const TIDY: [RegExp, string][] = [
  [/,(?=[A-Za-z0-9])/g, ', '],
  [pattern(`${S}+,`, 'g'), ','],
  [pattern(`,(?:${S}*,)+`, 'g'), ','],
  [pattern(`(?<=[^${WS}])-${S}+-(?=[^${WS}])`, 'g'), '-'],
  [DOUBLE_DASH, ' - '],
  [pattern(String.raw`\(${S}*\)|\[${S}*\]`, 'g'), ' '],
];
// letters and digits, Latin-1 and Latin Extended-A letters included
const WORD_CHAR = 'A-Za-z0-9À-ÖØ-öø-ÿĀ-ſ';
const TIDY_LEFTOVERS: [RegExp, string][] = [
  // the "'s" of a removed "2015's"
  [pattern(String.raw`(?:(?<=${S})|^)['’]s(?=${S}|$|[)\]])`, 'g'), ' '],
  // a quote, period or backslash standing alone: what a removed year left of its spelling ("16/17'", "'2016", "‘17’",
  // "2014/2013.", "2012\11")
  [pattern(String.raw`(?:(?<=${S})|^)['‘’.\\]+(?=${S}|$)`, 'g'), ' '],
  // a dash or underscore joined to one word with a space on the other side: left by a removed marker ("BU12-AJ",
  // "Hawks-U12B"; "MCYSA - -Maroon"), or written that way ("Blue- Foxes")
  [pattern(`(?:(?<=${S})|^)[-_]+(?=[${WORD_CHAR}])`, 'g'), ''],
  [pattern(String.raw`(?<=[${WORD_CHAR})\]])[-_]+(?=${S}|$)`, 'g'), ''],
];
// a mark standing at the end: decoration ("Monarchy FC >", "Red ~ ~ ~")
const END_MARK = pattern(String.raw`${S}+[*~>]+${END}`);
const ROSTER_TOKEN = /[A-Za-z0-9][A-Za-z0-9'’.-]*|&|\+|\//g;
const ROSTER_FORM = /^(?:[a-e]|\d+(?:st|nd|rd|th)?|[a-z]{0,2}\d+[a-z]{0,2}\d*|[bg]?u-?\d{1,2}[bg]?)$/;
const PLACE_SPLITS = TWO_WORD_STATES.map((name) => {
  const [a, b] = name.split(' ');
  return [name, pattern(`(?<![A-Za-z0-9])(${a})${S}+(${b})(?![A-Za-z0-9])`, 'i')] as const;
});
const PLACE_FIRST_WORDS = /new|north|rhode|south|west/i;
const AGE_LABEL = pattern(
  String.raw`(?<![A-Za-z0-9])(?:[BGbg]?[Uu]-?(\p{Nd}{1,2})[BGbg]?(?:${S}*/${S}*[BGbg]?[Uu]?-?(\p{Nd}{1,2})[BGbg]?)*` +
    String.raw`|[Uu]nder${S}*(\p{Nd}{1,2})|(\p{Nd}{1,2})[Uu])(?![0-9])`,
  'gu'
);
const AGE_DIGITS = /\p{Nd}{1,2}/gu;
const COACH_PAIR = pattern(String.raw`^${S}*[A-Za-z'’.-]+${S}*[/&]${S}*[A-Za-z'’.-]+${S}*$`);

// ---- patterns that depend on the board's cohort, season or state

const alternation = (from: number, to: number, form: (y: number) => string) =>
  '(?:' + Array.from({ length: to - from }, (_, i) => form(from + i)).join('|') + ')';
const twoDigits = (y: number) => String(y % 100).padStart(2, '0');

interface SeasonRules {
  year: string;
  yy: string;
  gluedYear: RegExp;
  yearMarkers: RegExp[];
}

const seasonCache = new Map<number, SeasonRules>();

/** Birth years a youth player can carry in this season: season-21 .. season-6 (2005-2020 in 2026-27). */
function seasonRules(season: number): SeasonRules {
  let rules = seasonCache.get(season);
  if (rules) return rules;
  const year = alternation(season - 21, season - 5, String);
  const yy = alternation(season - 21, season - 5, twoDigits);
  const markers = [
    // bands of years, with an optional tag or plural, any number of members: 2014/15/16, G2014-2016, 13/14F, 2016/17s
    String.raw`${TAG}?${S}?(?:${year}|${yy})(?:${S}*[-/]${S}*(?:${year}|${yy}))+${S}?(?:${TAG}R?|(?:boys?|girls?${NOT_GIRLS_ACADEMY})|['’]?s)?`,
    // a single tagged or plain birth year: 2016B, B2015, 2012s, 2012's, 2010, G 2015
    String.raw`${TAG}?${S}?${year}(?:${TAG}|['’]?s)?`,
    // a two-digit year carrying a tag: B15, G12, 12G, 13F (never inside a U-label such as U11/12G)
    `${TAG}${yy}|${yy}${TAG}`,
    // a year typed with an extra zero: B20011/12
    String.raw`${TAG}?200${yy}(?:${S}*[-/]${S}*(?:${year}|${yy}))*`,
  ];
  rules = {
    year,
    yy,
    gluedYear: pattern(`(?<![A-Za-z0-9])(${TAG}?${year})(?=[A-Z][a-z])`, 'g'),
    yearMarkers: markers.map((pat) => pattern(`${SEP_L}(?:${pat})${SEP_R}`, 'gi')),
  };
  seasonCache.set(season, rules);
  return rules;
}

interface CohortRules {
  g: 'B' | 'G';
  markerSpans: (name: string) => Span[];
  wholeMarkerSpans: (name: string) => Span[];
  cleanGlued: RegExp;
  cleanYear: RegExp;
  cleanLetterAfter: RegExp;
  genderWord: RegExp;
  genderWordAt: RegExp;
  genderBesideHole: RegExp;
  rosterGender: RegExp;
  classYears: RegExp[];
  forms: [RegExp, string][];
}

const cohortCache = new Map<string, CohortRules>();

function cohortRules(age: number, gender: Gender, season: number): CohortRules {
  const cacheKey = `${age}|${gender}|${season}`;
  let rules = cohortCache.get(cacheKey);
  if (rules) return rules;
  const g = gender === 'Male' ? 'B' : 'G';
  const y = season - age + 1;
  const o = y - 1;
  const [yy, oo] = [String(y).slice(2), String(o).slice(2)];
  const band = String.raw`(?:${o}|${oo})${S}*[-/]${S}*(?:${y}|${yy})|(?:${y}|${yy})${S}*[-/]${S}*(?:${o}|${oo})`;
  const word = g === 'B' ? BOYS_WORD : GIRLS_WORD;
  const { year, yy: twoDigitYears } = seasonRules(season);

  const cy = y + 18;
  const cls = alternation(season - 3, season + 14, String);
  const classPats = [String.raw`[BG]${cls}|${cls}[BG]|${cls}${S}[BG](?=$|[${WS})\]_,–-])`];
  // a bare current season reads as a season first
  if (![season - 1, season, season + 1].includes(cy)) classPats.push(String(cy));

  // the board's two-digit birth years, plus the U18 band folded into U19
  const bandYears = `(?:${[y - 1, y, ...(age === 19 ? [y + 1] : [])].map(twoDigits).join('|')})`;
  const gl = `[${g}${g.toLowerCase()}]`;
  const gtag = String.raw`(?:${S}+${word}|${S}*\(${S}*${g}${S}*\)|${S}+${g})(?![A-Za-z0-9])`;
  const ageMark = String.raw`\(?${S}*(?:[BGbg]?[Uu]-?${age}[BGbg]?|${age}[Uu])${S}*\)?`;
  // "Under 13" / "U 13" is an age, not a year
  const notAge = String.raw`(?<![Uu])(?<![Uu]-)(?<![Uu] )(?<![Uu][Nn][Dd][Ee][Rr] )`;
  const letters = 'ABCDE'.replace(g, '');
  // the girls' letter after a space (U12 G) is read into the age; a two-digit year with M for male reads as B (17M)
  const genderForm: [RegExp, string] =
    g === 'G'
      ? [pattern(`(?<![A-Za-z0-9])([Gg]?[Uu]-?${age})${S}+G(?![A-Za-z0-9])`, 'g'), '$1G']
      : [pattern(`(?<![A-Za-z0-9])(${twoDigitYears})M(?![A-Za-z0-9])`, 'g'), '$1B'];
  const forms: [RegExp, string][] = [
    [GLUED_BAND, '$1 '],
    // the board's age glued to a squad letter or a programme code ("BU10A", "BU17EA"): split, so the age marker can go
    // and the letter or code stays
    [pattern(`(?<![A-Za-z0-9])([BGbg]?[Uu]-?${age})([${letters}])(?![A-Za-z0-9])`, 'g'), '$1 $2'],
    [pattern(`(?<![A-Za-z0-9])([BGbg]?[Uu]-?${age})([A-Z]{2,4})(?![A-Za-z0-9])`, 'g'), '$1 $2'],
    // the board's age written backwards (12U, 12uG, G12U), not inside 11/12UG
    [pattern(`(?<![A-Za-z0-9/-])${gl}?${age}[Uu]${gl}?(?![A-Za-z0-9])`, 'g'), `U${age}`],
    // the board's age written with a space ("U 10"): read whole, as U10
    [pattern(`(?<![A-Za-z0-9])(?<lead>${gl}?[Uu]) +${age}(?![0-9])`, 'g'), `$<lead>${age}`],
    // the board's gender letter before a bracketed band ("G(16/17)", "B (15/16)"): a tagged band, read as G16/17, so the
    // letter goes with the years
    [pattern(String.raw`(?<![A-Za-z0-9])(${gl}) *\( *(${twoDigitYears} *[-/] *${twoDigitYears}) *\)`, 'g'), '$1$2'],
    [SAME_TAG_BAND, '$1$2$3$4'],
    [pattern(`(?<![A-Za-z0-9])([BGbg]?[Uu]-?${age}[BGbg]?)['’]?s(?![A-Za-z0-9])`, 'g'), '$1'],
    genderForm,
    // an apostrophe year or band ('09, '13/'14, '17G, ‘17), with a gender word or tag right after it
    [
      pattern(
        String.raw`(?<![A-Za-z0-9])['‘’]${twoDigitYears}(?:${S}*[-/]${S}*['‘’]?${twoDigitYears})*[BGFMbgfm]?(?![A-Za-z0-9])(?:${gtag})?`,
        'g'
      ),
      ' ',
    ],
    // a four-digit birth year joined to the board's age ("2015/U11"); a two-digit number there is an age
    [
      pattern(
        String.raw`(?<![A-Za-z0-9])${year}${S}*/${S}*[BGbg]?[Uu]-?${age}[BGbg]?(?![A-Za-z0-9])` +
          String.raw`|(?<![A-Za-z0-9])[BGbg]?[Uu]-?${age}[BGbg]?${S}*/${S}*${year}(?![A-Za-z0-9])`,
        'g'
      ),
      ' ',
    ],
    // one of the board's two-digit years beside its age marker ("15 (U11)", "(11U) 15") or its gender word or letter
    [pattern(String.raw`(?<![A-Za-z0-9'’/.-])${notAge}${bandYears}(?=${S}*${ageMark}(?![A-Za-z0-9]))`, 'g'), ' '],
    [pattern(String.raw`(${ageMark})${S}*${bandYears}(?![A-Za-z0-9/.-])`, 'g'), '$1 '],
    [
      pattern(
        String.raw`(?<![A-Za-z0-9'’/.-])${notAge}${bandYears}${gtag}|(?<![A-Za-z0-9])${word}${S}+${bandYears}(?![A-Za-z0-9/.-])`,
        'g'
      ),
      ' ',
    ],
  ];

  const ageMarkers = [
    String.raw`\(${S}*${g}?${S}*U-?${age}${S}*${g}?${S}*\)`,
    String.raw`(?<![A-Za-z0-9/])${g}?${S}?U-?${age}${g}?(?![A-Za-z0-9/])`,
    String.raw`(?<![A-Za-z0-9])${g}?${S}?(?:${band})(?:${S}?${g})?(?![A-Za-z0-9])`,
  ].map((p) => pattern(p, 'gi'));
  const yearMarkers = [
    `(?<![A-Za-z0-9])${g}?(?:${o}|${y})${g}?(?![A-Za-z0-9])`,
    `(?<![A-Za-z0-9])(?:${g}(?:${oo}|${yy})|(?:${oo}|${yy})${g})(?![A-Za-z0-9])`,
  ].map((p) => pattern(p, 'gi'));
  const needles = [String(age), yy, oo];
  const spans = memo((name: string) =>
    needles.some((n) => name.includes(n)) ? markerSpans(name, ageMarkers, yearMarkers) : []
  );
  rules = {
    g,
    markerSpans: spans,
    wholeMarkerSpans: memo((name: string) => wholeMarkerSpans(name, spans(name))),
    cleanGlued: pattern(`${WB}(${g}(?:${y % 100}|${(y - 1) % 100}))(?=[A-Z][a-z])`, 'gu'),
    cleanYear: pattern(`^(?:${y}|${y - 1})$`),
    cleanLetterAfter: pattern(`${S}+(${gl})${WE}`, 'uy'),
    genderWord: pattern(`(?<![A-Za-z0-9])${word}(?![A-Za-z0-9])`, 'g'),
    genderWordAt: pattern(`(?<![A-Za-z0-9])${word}(?![A-Za-z0-9])`),
    genderBesideHole: pattern(String.raw`\x00${S}*${word}(?![A-Za-z])|(?<![A-Za-z])${word}${S}*\x00`, 'g'),
    rosterGender: g === 'B' ? /^boys?$/i : /^girls?$/i,
    // "Class of 2033" goes whole
    classYears: classPats.map((pat) => pattern(`${SEP_L}(?:class${S}+of${S}+)?(?:${pat})${SEP_R}`, 'gi')),
    forms,
  };
  cohortCache.set(cacheKey, rules);
  return rules;
}

interface StateRules {
  parenAtEnd: RegExp;
  parenAtEndSpaced: RegExp;
  parenAfterSpace: RegExp;
  normParen: RegExp;
  normTail: RegExp;
}

const stateCache = new Map<string, StateRules>();

function stateRules(state: string): StateRules | null {
  if (!state) return null;
  let rules = stateCache.get(state);
  if (rules) return rules;
  const name = STATE_NAME_OF.get(state.toLowerCase()) ?? state;
  rules = {
    parenAtEnd: pattern(String.raw`${S}*\(${state}\)${END}`, 'gi'),
    parenAtEndSpaced: pattern(String.raw`${S}*\(${state}\)${S}*$`, 'gi'),
    parenAfterSpace: pattern(String.raw`${S}+\(${state}\)${S}*$`, 'gi'),
    normParen: pattern(String.raw`${S}*\(${S}*${state}${S}*\)${S}*$`, 'gi'),
    normTail: pattern(`${S}*[-–]?${S}*${WB}(?:${caseless(state)}|${caseless(name)})${S}*$`, 'gu'),
  };
  stateCache.set(state, rules);
  return rules;
}

// ---- tokens and keys

const keyWords = memo((s: string): string[] => {
  // NFKC and the full case folds leave printable ASCII as it is
  if (/[^ -~]/.test(s)) return casefold(s.normalize('NFKC')).replace(/['’]/g, '').match(ALNUM_RUN) ?? [];
  return (
    s
      .toLowerCase()
      .replaceAll("'", '')
      .match(/[a-z0-9]+/g) ?? []
  );
});

const key = memo((s: string) => keyWords(s).join(' '));

/** Words with their spans. Dotted abbreviations (F.C., St.) and words with an apostrophe stay one word; '&' and '-' separate. */
const toks = memo((text: string): Tok[] => {
  const out: Tok[] = [];
  for (const m of execAll(TOKEN, text)) {
    const word = /[.'’]/.test(m[0]) ? m[0].replace(/[.'’]/g, '') : m[0];
    out.push([word.toLowerCase(), m.index, m.index + m[0].length]);
  }
  // two-word state names become one token (new jersey -> nj); one-word names -> code
  const merged: Tok[] = [];
  for (let i = 0; i < out.length; ) {
    const two = i + 1 < out.length ? STATE_CODES.get(`${out[i][0]} ${out[i + 1][0]}`) : undefined;
    if (two) {
      merged.push([two, out[i][1], out[i + 1][2]]);
      i += 2;
    } else {
      merged.push([STATE_CODES.get(out[i][0]) ?? out[i][0], out[i][1], out[i][2]]);
      i += 1;
    }
  }
  return merged;
});

const isOrg = (w: string) => ORG_WORDS.has(w) || CONNECTORS.has(w);

function distinctive(w: string): boolean {
  return (!GENERIC.has(w) && !ORG_WORDS.has(w) && !CONNECTORS.has(w) && !isDigits(w)) || STATE_CODE_SET.has(w);
}

/** What a club word can contribute to the club's initials: its first letter, an FC-type word whole, a state code. */
function initialOptions(word: string): string[] {
  const opts = [word[0]];
  if (ABBR_WORDS.has(word) || word === 'fa' || word === 'ys' || STATE_CODE_SET.has(word)) opts.push(word);
  return opts;
}

/** What a word gives the acronym spelling it: its first letter, or a state code whole. */
const acronymOptions = (word: string) => (STATE_CODE_SET.has(word) ? [word[0], word] : [word[0]]);

/** The spellings so far, each extended by one of the next word's options, that still begin target. */
function initialsStep(forms: string[], target: string, options: string[]): string[] {
  const next: string[] = [];
  for (const f of forms) {
    for (const o of options) if (target.startsWith(f + o) && !next.includes(f + o)) next.push(f + o);
  }
  return next;
}

/** token spells the initials of words (two or more), each word giving one of its initial options, in order. */
function isInitials(token: string, words: string[]): boolean {
  if (words.length < 2) return false;
  let forms = [''];
  for (const w of words) {
    forms = initialsStep(forms, token, initialOptions(w));
    if (!forms.length) return false;
  }
  return forms.includes(token);
}

// ---- cohort markers

/** The board's own cohort markers in name: its age, its band, its single birth years. */
function markerSpans(name: string, ageMarkers: RegExp[], yearMarkers: RegExp[]): Span[] {
  const ages = ageMarkers.flatMap((re) => spansOf(re, name));
  const years = yearMarkers.flatMap((re) => spansOf(re, name));
  if (!ages.length && !years.length) return [];
  const multi = spansOf(MULTI_AGE, name);
  const runs = spansOf(YEARISH_RUN, name);
  return [
    ...ages.filter(([s, e]) => !insideAny(s, e, multi)),
    // single birth years: never the half of a year pair (a pair is either the band above or another cohort's)
    ...years.filter(([s, e]) => !insideAny(s, e, multi) && !insideAny(s, e, runs)),
  ];
}

/** Board markers, minus a single-year marker that only partly overlaps a year pair (G15 in G15/16). */
function wholeMarkerSpans(t: string, spans: Span[]): Span[] {
  if (!spans.length) return spans;
  const runs = spansOf(YEAR_RUNS, t);
  return spans.filter(([s0, s1]) => !runs.some(([r0, r1]) => r0 < s1 && s0 < r1 && !(s0 <= r0 && r1 <= s1)));
}

type SpansFn = 'markerSpans' | 'wholeMarkerSpans';

/** Board-gender words beside a cohort marker (blank or punctuation between), unless part of the stored club name. */
function genderWordRemovals(name: string, rawClub: string, c: CohortRules, spansFn: SpansFn, marks: Span[]): Span[] {
  if (!marks.length) return [];
  const club = strip(rawClub);
  let clubSpans: Span[] = [];
  if (club && c.genderWordAt.test(club)) {
    clubSpans = spansOf(pattern(`(?<![A-Za-z0-9])${escapeRegex(club)}(?![A-Za-z0-9])`, 'gi'), name);
    // a club field that copies the registration or carries a cohort marker of its own protects nothing
    if (casefold(club) === casefold(strip(name)) || c[spansFn](club).length) clubSpans = [];
  }
  const gap = (txt: string) => /^[-–/()]*$/.test(strip(txt));
  const out: Span[] = [];
  for (const [s, e] of spansOf(c.genderWord, name)) {
    if (insideAny(s, e, clubSpans)) continue;
    if (marks.some(([a, b]) => (b <= s && gap(name.slice(b, s))) || (a >= e && gap(name.slice(e, a)))))
      out.push([s, e]);
  }
  return out;
}

// ---- club spellings

function normClub(club: string, st: StateRules | null): string {
  const c = club.replaceAll('.', '');
  return st ? strip(c.replace(st.normParen, '').replace(st.normTail, '')) : strip(c);
}

const compact = memo((text: string): string => {
  let out = text;
  for (const [re, short] of COMPACT) out = out.replace(re, short);
  return out;
});

/**
 * The registration without the board's cohort markers, read with the plain markers and with bands kept whole. The
 * second reading is the first whenever both find the same markers, in the registration and in the stored club.
 */
function cleanBoth(text0: string, r: Row): [string, string] {
  const c = r.rules;
  const text = text0.replace(c.cleanGlued, '$1 ');
  const club = strip(r.club);
  const first = cleanText(text, r, 'markerSpans');
  const same =
    c.markerSpans(text).length === c.wholeMarkerSpans(text).length &&
    c.markerSpans(club).length === c.wholeMarkerSpans(club).length;
  return [first, same ? first : cleanText(text, r, 'wholeMarkerSpans')];
}

function cleanText(text: string, r: Row, spansFn: SpansFn): string {
  const c = r.rules;
  const marks = c[spansFn](text);
  const spans = [...marks, ...genderWordRemovals(text, r.club, c, spansFn, marks)];
  const remove = new Uint8Array(text.length);
  for (const [a, b] of spans) {
    if (c.cleanYear.test(text.slice(a, b).toUpperCase())) {
      const adjacent = matchesAt(c.cleanLetterAfter, text, b);
      if (adjacent) remove.fill(1, b, b + adjacent[0].length);
    }
    remove.fill(1, a, b);
  }
  let out = '';
  for (let i = 0; i < text.length; ) {
    let j = i;
    while (j < text.length && !remove[j]) j++;
    out += j > i ? text.slice(i, j) : ' ';
    i = j > i ? j : i + 1;
  }
  if (r.st) out = out.replace(r.st.parenAfterSpace, '');
  out = out.replace(EMPTY_PARENS, ' ').replace(DOUBLE_DASH, ' - ');
  return stripChars(squash(out), ' -–/');
}

const composeCache = new Map<string, string>();

function compose(club: string, team: string): string {
  const cacheKey = `${club.length}:${club}${team}`;
  let out = composeCache.get(cacheKey);
  if (out === undefined) {
    if (composeCache.size >= 20000) composeCache.clear();
    out = composeFresh(club, team);
    composeCache.set(cacheKey, out);
  }
  return out;
}

function composeFresh(club: string, team: string): string {
  if (!club) return team;
  if (!team) return club;
  const c = keyWords(club);
  const tokens = execAll(ALNUM_RUN, team);
  const n = tokens.map((m) => casefold(m[0]));
  if (!n.length || !c.length) return n.length ? team : club;
  const rest = (k: number) => team.slice(tokens[k].index + tokens[k][0].length);
  const after = (k: number) => stripChars(rest(k), ' -–/·');
  // a "+" written onto the last matched word is part of that word ("90+" for 90+ Project SC)
  const join = (k: number) => [club, stripChars(rest(k - 1).replace(/^\++/, ''), ' -–/·')].filter(Boolean).join(' ');
  if (sameList(n.slice(0, c.length), c)) {
    let count = c.length;
    while (sameList(n.slice(count, count + c.length), c)) count += c.length;
    return join(count);
  }
  if (sameList(c.slice(0, n.length), n)) return club;
  const ac = c.map((w) => (COMPOSE_ABBR.has(w) ? w : firstChar(w))).join('');
  if (Array.from(ac).length >= 3 && n[0] === ac) return join(1);
  for (let k = Math.min(c.length, n.length); k > 0; k--) {
    if (sameList(c.slice(-k), n.slice(0, k)) && (k > 1 || !ORG_WORDS.has(n[0]))) return join(k);
  }
  let k = 0;
  while (k < Math.min(c.length, n.length) && c[k] === n[k]) k++;
  if (k && c.slice(0, k).some((w) => !ORG_WORDS.has(w))) {
    if (k < n.length && ['sa', 'sc', 'fc', 'ys'].includes(n[k]) && c.slice(k).every((w) => ORG_WORDS.has(w)))
      return team;
    if (n.length >= c.length && sameList([...c].sort(), n.slice(0, c.length).sort())) return team;
    return join(k);
  }
  for (let j = Math.min(c.length - 1, n.length - 1); j > 1; j--) {
    if (
      sameList(n.slice(1, j + 1), c.slice(-j)) &&
      ['fc', 'sa', 'sc'].includes(c[c.length - 1]) &&
      c.slice(-j).some((w) => !ORG_WORDS.has(w))
    ) {
      return [club, tokens[0][0], after(j)].filter(Boolean).join(' ');
    }
  }
  return `${club} ${team}`;
}

/**
 * Longest run at the start of teamT that spells club words in order: [team tokens used, club word indexes, literal
 * words, acronyms], or null. A team token may equal a club word, or spell the initials of 2+ consecutive club words;
 * organisation words and connectors on either side may be skipped (on the team side, Academy only when the club has
 * one).
 */
function matchClubRun(clubT: Tok[], teamT: Tok[]): ClubRun | null {
  const C = clubT.map((t) => t[0]);
  const T = teamT.map((t) => t[0]);
  const cacheKey = `${C.join(' ')}|${T.join(' ')}`;
  let run = clubRunCache.get(cacheKey);
  if (run === undefined) {
    if (clubRunCache.size >= 20000) clubRunCache.clear();
    const best = walkClubRun(C, T);
    run = best && [best[0], new Set(best[1]), best[2], best[3]];
    clubRunCache.set(cacheKey, run);
  }
  return run;
}

const clubRunCache = new Map<string, ClubRun | null>();

// The search tries every way of lining the registration up with the club, which grows exponentially on a run of
// repeated organisation words ("FC FC FC ..."). Real registrations stay far below the budget; past it the row keeps
// today's display rather than holding up the board.
const CLUB_RUN_STEP_BUDGET = 10000;

function walkClubRun(C: string[], T: string[]): Walk | null {
  let best = null as Walk | null;
  let steps = 0;
  const range = (a: number, b: number) => Array.from({ length: b - a }, (_, i) => a + i);
  // a run only moves forward through the club, so the club words it adds were never used before
  const plus = (used: number[], add: number[]) => [...used, ...add];
  // Academy is a programme word too: skipped only when the club's own name has one ("Chivas Academy LA" for Chivas SA
  // LA), never inside a club without one ("Alabama FC Academy South" for Alabama FC South keeps its Academy)
  const clubHasAcademy = C.some((c) => c === 'academy' || c === 'academia' || c === 'sa');
  const skippable = (w: string) => isOrg(w) && (clubHasAcademy || (w !== 'academy' && w !== 'academia'));

  const walk = (ti: number, ci: number, used: number[], lits: string[], inits: string[], matchedLast: boolean) => {
    if (++steps > CLUB_RUN_STEP_BUDGET) throw new Error('club-run search over budget');
    // a run may only end on a matched word, never on a skipped one
    if (matchedLast && (best === null || ti > best[0] || (ti === best[0] && used.length > best[1].length))) {
      best = [ti, used, lits, inits];
    }
    if (ti >= T.length) return;
    const word = T[ti];
    if (skippable(word)) walk(ti + 1, ci, used, lits, inits, false);
    for (let cj = ci; cj < C.length; cj++) {
      // only organisation words and connectors may be skipped inside a run
      if (cj > ci && used.length && !isOrg(C[cj - 1])) break;
      if (word === C[cj]) walk(ti + 1, cj + 1, plus(used, [cj]), [...lits, C[cj]], inits, true);
      // each loop below tries the club words cj..k-1 (or team words ti..k-1) for growing k, extending the previous
      // attempt by one word, and stops once no longer span can match
      // two or more club words written as one
      let joined = C[cj];
      for (let k = cj + 2; k <= C.length && word.startsWith(joined); k++) {
        joined += C[k - 1];
        if (word === joined) walk(ti + 1, k, plus(used, range(cj, k)), [...lits, ...C.slice(cj, k)], inits, true);
      }
      // a registration word spelling the initials of 2+ club words; never FC, SC, SA, YS or a state code
      if (!ORG_WORDS.has(word) && !STATE_CODE_SET.has(word) && word.length >= 2) {
        let forms = initialsStep([''], word, initialOptions(C[cj]));
        for (let k = cj + 2; k <= C.length && forms.length; k++) {
          forms = initialsStep(forms, word, initialOptions(C[k - 1]));
          if (forms.includes(word)) walk(ti + 1, k, plus(used, range(cj, k)), lits, [...inits, word], true);
        }
      }
      // a club acronym that the registration spells out in 2+ words without digits
      const acronym = C[cj];
      if (acronym.length >= 3 && !ORG_WORDS.has(acronym) && !STATE_CODE_SET.has(acronym)) {
        let forms = isDigits(word) ? [] : initialsStep([''], acronym, acronymOptions(word));
        for (let k = ti + 2; k <= T.length && forms.length && !isDigits(T[k - 1]); k++) {
          forms = initialsStep(forms, acronym, acronymOptions(T[k - 1]));
          if (forms.includes(acronym)) walk(k, cj + 1, plus(used, [cj]), lits, [...inits, acronym], true);
        }
      }
    }
  };
  walk(0, 0, [], [], [], false);
  return best;
}

/**
 * Remove from the start of team a run that spells the club, while the evidence holds: every identity word of the
 * club, or its first 2+, with a distinctive word or an acronym; its last identity word(s) with a distinctive word; an
 * acronym of 3+ letters for 2+ club words; or the whole squad part in distinctive, non-colour words. A single shared
 * word in the middle of the club is never enough.
 */
function stripLeadingClub(club: string, team0: string): [string, string] {
  let team = team0;
  const notes: string[] = [];
  for (;;) {
    const ct = toks(club);
    const tt = toks(team);
    if (!ct.length || !tt.length) break;
    const m = matchClubRun(ct, tt);
    if (!m) break;
    const [n, used, lits, inits] = m;
    const ident = ct.flatMap((c, i) => (isOrg(c[0]) ? [] : [i]));
    const covered = ident.filter((i) => used.has(i));
    const litDistinct = lits.some(distinctive);
    const acronym = inits.some((i) => i.length >= 3);
    const whole = ident.length > 0 && ident.every((i) => used.has(i));
    const prefix = covered.length > 0 && sameList(covered, ident.slice(0, covered.length));
    const suffix = covered.length > 0 && sameList(covered, ident.slice(-covered.length));
    const entire = n === tt.length && lits.length > 0 && lits.every((w) => distinctive(w) && !COLOURS.has(w));
    // an upper-case acronym of 3+ letters that is itself a word of the club
    const first = team.slice(tt[0][1], tt[0][2]);
    const acroWord =
      n === 1 &&
      lits.length === 1 &&
      first.length >= 3 &&
      isUpper(first) &&
      pattern(`(?<![A-Za-z0-9])${escapeRegex(first)}(?![A-Za-z0-9])`).test(club);
    const ok =
      (whole && (litDistinct || acronym)) ||
      (prefix && covered.length >= 2 && (litDistinct || acronym)) ||
      (suffix && litDistinct) ||
      (acronym && covered.length >= 2) ||
      entire ||
      acroWord;
    if (!ok) break;
    notes.push(`squad part began with the club spelled '${team.slice(0, tt[n - 1][2])}'`);
    team = stripChars(team.slice(tt[n - 1][2]), SEP + ' ');
  }
  // later in the squad part: a lone acronym of the whole club, 3+ letters
  const words = toks(club).map((t) => t[0]);
  for (const t of toks(team)) {
    if (t[0].length >= 3 && !ORG_WORDS.has(t[0]) && isUpper(team.slice(t[1], t[2])) && isInitials(t[0], words)) {
      team = stripChars(team.slice(0, t[1]) + team.slice(t[2]), SEP + ' ').replace(SPACES, ' ');
      notes.push(`the club's acronym '${t[0].toUpperCase()}' repeated the club`);
      break;
    }
  }
  return [team, notes.join('; ')];
}

/** The registration already names the whole club later on, after a separator or a club-type word, or 2+ words of it. */
function teamCarriesClub(club: string, team: string): boolean {
  const ct = toks(club);
  const tt = toks(team);
  const ident = new Set(ct.flatMap((c) => (isOrg(c[0]) ? [] : [c[0]])));
  if (!ident.size) return false;
  const identCount = ct.filter((c) => !isOrg(c[0])).length;
  for (let s = 1; s < tt.length; s++) {
    const m = matchClubRun(ct, tt.slice(s));
    if (!m) continue;
    const [, used, lits, inits] = m;
    // the club's own words, not an acronym
    if (ct.every((c, i) => !ident.has(c[0]) || used.has(i)) && lits.length && !inits.length) {
      const before = rstrip(team.slice(0, tt[s][1]));
      if (identCount >= 2 || /[-–:]$/.test(before) || CLUB_WORDS.has(tt[s - 1][0])) return true;
    }
  }
  return false;
}

// an age or birth-year marker as a registration writes it: U11, BU11G, 2015, B2015, '15, 2015/16, 2016/U11 (the board's
// 11U is read as U11 by cohortForms). ASCII letters and digits only
const COHORT_WORD =
  String.raw`(?:[BGbg]?[Uu]-?[0-9]{1,2}[BGbg]?|['‘’]?[BGbg]?[0-9]{2,4}` +
  String.raw`(?:${S}*[-/]${S}*(?:['‘’]?[BGbg]?[0-9]{2,4}|[BGbg]?[Uu]-?[0-9]{1,2}[BGbg]?))*[BGbg]?)`;

/**
 * The registration writes the club as its initials, then a cohort marker, then word ("GSA U11 Academy I Green" for
 * Global Sports Academy): the initials already spell the club's own word, so this copy is the squad's programme.
 */
function programmeAfterInitials(registration: string, word: string, club: string): boolean {
  const words = toks(club).map((t) => t[0]);
  const rx = pattern(
    String.raw`(?<![A-Za-z0-9])([A-Za-z]{2,})${S}[${WS}\-–_(]*${COHORT_WORD}[${WS}\-–_/)]+${caseless(word)}(?![A-Za-z0-9])`,
    'g'
  );
  return execAll(rx, registration).some((m) => isInitials(casefold(m[1]), words));
}

/**
 * Adjacent duplicate words (Blue Blue, Blue / Blue) and a repeated run of 2+ words with a distinctive word lose the
 * second copy. A word the stored club itself doubles is the club's name, never a duplicate. Nor is a programme word
 * that the club shown at the start ends with, when the registration wrote it after the club's initials and a cohort
 * marker (see programmeAfterInitials), as written or as cohortForms left it.
 */
function dedupe(label0: string, club = '', shownClub = '', registrations: string[] = []): [string, string[]] {
  let label = label0;
  const notes: string[] = [];
  const cw = keyWords(club);
  const doubledInClub = new Set(cw.filter((w, i) => i + 1 < cw.length && w === cw[i + 1]));
  let changed = true;
  while (changed) {
    changed = false;
    const tt = toks(label);
    for (let i = 1; i < tt.length; i++) {
      const w = tt[i][0];
      if (
        w === tt[i - 1][0] &&
        !isDigits(w) &&
        w.length > 1 &&
        !doubledInClub.has(w) &&
        !(
          PROGRAMME_WORDS.has(w) &&
          label.slice(0, tt[i - 1][2]) === shownClub &&
          registrations.some((x) => programmeAfterInitials(x, w, shownClub))
        ) &&
        !stripChars(label.slice(tt[i - 1][2], tt[i][1]), ' /-–')
      ) {
        label = strip(label.slice(0, tt[i - 1][2]) + label.slice(tt[i][2]));
        notes.push(`doubled word '${w}'`);
        changed = true;
        break;
      }
    }
    if (changed) continue;
    const repeat = repeatedRun(tt);
    if (repeat) {
      const [run, b, n] = repeat;
      let cutFrom = tt[b][1];
      const prev = rstrip(label.slice(0, cutFrom));
      if ((prev.endsWith('-') || prev.endsWith('–')) && ENDS_ALNUM.test(rstrip(prev.slice(0, -1)))) {
        cutFrom = rstrip(prev.slice(0, -1)).length;
      }
      label = strip(label.slice(0, cutFrom) + ' ' + label.slice(tt[b + n - 1][2]));
      label = stripChars(label.replace(SPACE_RUN, ' '), SEP + ' ');
      notes.push(`repeated '${run.join(' ')}'`);
      changed = true;
    }
  }
  return [label, notes];
}

/** The first repeated run of 2-6 words holding a distinctive word, longest first: [run, start of the copy, length]. */
function repeatedRun(tt: Tok[]): [string[], number, number] | null {
  const w = tt.map((t) => t[0]);
  const marked = w.map(distinctive);
  for (let n = Math.min(6, Math.floor(w.length / 2)); n > 1; n--) {
    for (let a = 0; a + 2 * n <= w.length; a++) {
      if (!marked.slice(a, a + n).includes(true)) continue;
      for (let b = a + n; b + n <= w.length; b++) {
        let same = true;
        for (let i = 0; i < n && same; i++) same = w[a + i] === w[b + i];
        if (same) return [w.slice(a, a + n), b, n];
      }
    }
  }
  return null;
}

/** A trailing board-state code when the line already names that state. */
function dropRepeatedState(label: string, state: string): [string, boolean] {
  if (!state) return [label, false];
  const st = state.toLowerCase();
  const tt = toks(label);
  const last = tt[tt.length - 1];
  if (
    tt.length >= 2 &&
    last[0] === st &&
    label.slice(last[1], last[2]).toUpperCase() === state &&
    tt.slice(0, -1).some((t) => t[0] === st)
  ) {
    return [rstripChars(label.slice(0, last[1]), SEP + ' ('), true];
  }
  return [label, false];
}

function umbrellaInitials(club: string): Set<string> {
  const words = toks(club).map((t) => t[0]);
  const keep = (w: string) => !CONNECTORS.has(w);
  const inits = words.filter(keep).map((w) => w[0]);
  const initsYs = words.flatMap((w, i) => {
    if (!keep(w)) return [];
    if (w === 'youth' && i + 1 < words.length && words[i + 1] === 'soccer') return ['ys'];
    if (w === 'soccer' && i && words[i - 1] === 'youth') return [''];
    return [w[0]];
  });
  return new Set([inits.join(''), initsYs.join('')]);
}

/** Drop a leading umbrella name (a league's, say) or its initials from the registration. */
function stripUmbrellaLead(team: string, club: string): [string, string] {
  for (const name of [club, compact(club)]) {
    const [kt, kn] = [key(team), key(name)];
    if (kt.startsWith(kn + ' ') || kt === kn) {
      const tt = toks(team);
      const n = toks(name).length;
      const cut = tt.at(n - 1);
      const rest = tt.length >= n && cut ? stripChars(team.slice(cut[2]), SEP + ' ') : '';
      return [rest, `registration began with the umbrella '${name}'`];
    }
  }
  const tt = toks(team);
  if (tt.length && umbrellaInitials(club).has(tt[0][0])) {
    return [
      stripChars(team.slice(tt[0][2]), SEP + ' '),
      `registration began with the umbrella's initials '${team.slice(tt[0][1], tt[0][2])}'`,
    ];
  }
  return [team, ''];
}

/** Does the registered wording identify a team on its own: a club-type word, the umbrella's place, or two real words? */
function informative(team0: string, club: string): '' | 'club' | 'place' | 'name' {
  const team = team0.replace(/\[[^\]]*\]/g, ' ').replaceAll('_', ' ');
  const words = toks(team).map((t) => t[0]);
  if (words.some((w) => CLUB_WORDS.has(w))) return 'club';
  if (COACH_PAIR.test(team)) return '';
  const notPlace = ['league', 'youth', 'community', 'area', 'independent', 'association', 'team', 'teams', 'selection'];
  const place = new Set(
    toks(club)
      .map((t) => t[0])
      .filter(
        (w) => !ORG_WORDS.has(w) && !GENERIC.has(w) && !TIER.has(w) && !CONNECTORS.has(w) && !notPlace.includes(w)
      )
  );
  if (words.some((w) => place.has(w))) return 'place';
  const rest = words.filter((w) => !COLOURS.has(w) && !TIER.has(w) && !GENERIC.has(w) && !isDigits(w) && w.length > 1);
  return rest.length >= 2 ? 'name' : '';
}

const UMBRELLA_NOTES = {
  club: "umbrella dropped: the registration names the team's club",
  place: "umbrella dropped: the registration names the team with the umbrella's place",
  name: 'umbrella dropped: registered team name, no club named (flag)',
};

// ---- the label, step by step

interface Row {
  today: string;
  /** The registration as written, before cohortForms read its markers. */
  registration?: string;
  club: string;
  /** The stored club without a trailing "(ST)". */
  clubNoState: string;
  /** Its compact form: the club as the line opens with it. */
  clubPrefix: string;
  state: string;
  st: StateRules | null;
  age: number;
  season: number;
  isProtected: boolean;
  rules: CohortRules;
}

/** The stored club once, then the words of the registration that tell the squad apart. */
function clubAndSquad(r: Row): [string, string[]] {
  const { today, club } = r;
  const [team1, team2] = cleanBoth(today, r);
  let team = team1;
  let displayclub = r.clubPrefix;
  if (key(club) === key(today)) displayclub = compact(team);
  if (INDEPENDENT.test(club)) displayclub = '';
  let v1 = compose(displayclub, compact(team)) || today;
  const notes: string[] = [];
  if (team2 !== team) {
    notes.push("band kept whole (no '/16'-style fragment)");
    team = team2;
    if (key(club) === key(today)) displayclub = compact(team);
    v1 = compose(displayclub, compact(team)) || today;
  }

  // an umbrella club field (a league, "Independent", "No Club")
  if (isUmbrella(club) && !INDEPENDENT.test(club)) {
    const [led, n] = stripUmbrellaLead(team, club);
    if (n) notes.push(n);
    const t2 = led.replace(NO_CLUB_SELECTION, '');
    const kind = informative(t2, club);
    if (t2 && kind) {
      notes.push(UMBRELLA_NOTES[kind]);
      const [out, dn] = dedupe(compact(t2), club);
      return [out, [...notes, ...dn]];
    }
    notes.push('umbrella kept: the registration alone is not enough to name the team (flag)');
    const [out, dn] = dedupe(v1, club);
    return [out, [...notes, ...dn]];
  }

  team = team.replace(NO_CLUB_SELECTION, '');
  const t = compact(team);
  let out: string;
  if (displayclub && t && compose(displayclub, t) === t) {
    // the registration names the club in its own words: keep that wording, but not a second copy of the club inside it
    out = t;
    const m = matchClubRun(toks(displayclub), toks(t));
    if (m) {
      const end = toks(t)[m[0] - 1][2];
      const [rest, n] = stripLeadingClub(displayclub, stripChars(t.slice(end), SEP + ' '));
      if (n) {
        out = strip(t.slice(0, end) + ' ' + rest);
        notes.push(n);
      }
    }
  } else if (displayclub && t) {
    const [rest, n] = stripLeadingClub(displayclub, t);
    if (n) {
      notes.push(n);
      out = rest ? strip(`${displayclub} ${rest}`) : displayclub;
    } else if (teamCarriesClub(displayclub, t)) {
      notes.push('club prefix dropped: the registration already names the whole club');
      out = t;
    } else {
      out = compose(displayclub, t) || today;
      // the part after the club may itself open with a spelling of the club
      if (out.startsWith(displayclub + ' ')) {
        const [rest2, n2] = stripLeadingClub(displayclub, out.slice(displayclub.length + 1));
        if (n2) {
          notes.push(n2);
          out = strip(`${displayclub} ${rest2}`);
        }
      }
    }
  } else {
    out = compose(displayclub, t) || today;
  }
  const [deduped, dn] = dedupe(out, club, displayclub, [today, r.registration ?? today]);
  notes.push(...dn);
  const [final, stateDropped] = dropRepeatedState(deduped, r.state);
  if (stateDropped) notes.push(`trailing ${r.state} repeated the state already in the line`);
  return [final, notes];
}

/** Remove explicit birth-year markers. A protected prefix (the club) is never touched. */
function stripYears(label: string, r: Row, protectPrefix = ''): [string, string[]] {
  if (!DIGIT.test(label)) return [label, []];
  const { gluedYear, yearMarkers } = seasonRules(r.season);
  const protect = Boolean(protectPrefix) && label.startsWith(protectPrefix);
  const head = protect ? label.slice(0, protectPrefix.length) : '';
  let body = protect ? label.slice(protectPrefix.length) : label;
  const removed: string[] = [];
  // a year glued to a name: B2015Gold -> B2015 Gold
  body = body.replace(gluedYear, '$1 ');
  for (const re of yearMarkers) {
    let out = '';
    let last = 0;
    for (const m of execAll(re, body)) {
      // leave U-labels alone (U11/12G, U13/14B, Under 12/13): the marker follows "U" or "Under"
      if (U_LABEL_BEFORE.test(body.slice(0, m.index))) continue;
      out += body.slice(last, m.index) + HOLE;
      removed.push(strip(m[0]));
      last = m.index + m[0].length;
    }
    body = out + body.slice(last);
  }
  if (!removed.length) return [label, []];
  body = body
    .replace(r.rules.genderBesideHole, HOLE)
    .replace(BU_BEFORE_HOLE, HOLE)
    .replace(DASH_HOLE_DASH, '-')
    .replace(HOLE_THEN_DASHES, HOLE)
    .replace(DASHES_THEN_HOLE, HOLE)
    .replaceAll(HOLE, ' ')
    .replace(EMPTY_PARENS, ' ')
    .replace(DOUBLE_DASH, ' - ');
  body = stripChars(body.replace(SPACE_RUN, ' '), ' -–/_,');
  return [head ? strip(head + (body ? ' ' : '') + body) : body, removed];
}

/** A club named only with organisation words, followed in the line by its own initials, loses the initials. */
function stripOrgOnlyClub(lab: string, r: Row): [string, string] {
  const words = toks(normClub(r.club, r.st))
    .map((t) => t[0])
    .filter((w) => !CONNECTORS.has(w));
  if (!words.length || words.some((w) => !ORG_WORDS.has(w))) return [lab, ''];
  const prefix = r.clubPrefix;
  if (!lab.startsWith(prefix + ' ')) return [lab, ''];
  const rest = lab.slice(prefix.length + 1);
  const tt = toks(rest);
  const i = tt.length && tt[0][0] === 'the' ? 1 : 0;
  if (i < tt.length && tt[i][0].length >= 2 && isInitials(tt[i][0], words)) {
    const after = stripChars(rest.slice(tt[i][2]), SEP + ' ');
    return [strip(`${prefix} ${after}`), `the club's initials '${rest.slice(0, tt[i][2])}' repeated the club`];
  }
  return [lab, ''];
}

/** When the registration opens with a short form of the club, its own wording cleaned. */
function registrationShortForm(r: Row): string | null {
  const team = cleanBoth(r.today, r)[1];
  const ct = toks(r.clubPrefix);
  const tt = toks(team);
  if (!ct.length || !tt.length) return null;
  const m = matchClubRun(ct, tt);
  if (!m || !m[3].length) return null;
  return dedupe(compact(team), r.club)[0];
}

/** Birth years off the squad part; a line too long for a phone falls back to the registration's own short form. */
function withoutBirthYears(r: Row): [string, string[]] {
  const notes: string[] = [];
  const [v2a, n2] = clubAndSquad(r);
  notes.push(...n2);
  const [v2, nAlias] = stripOrgOnlyClub(v2a, r);
  if (nAlias) notes.push(nAlias);
  const [stripped, removed] = stripYears(v2, r, v2.startsWith(r.clubPrefix) ? r.clubPrefix : '');
  if (removed.length) notes.push(`birth year removed: ${removed.join(', ')}`);
  let out = strip(stripped) ? stripped : v2;
  if (tooLongForPhone(out)) {
    const short = registrationShortForm(r);
    if (short) {
      const [s2] = stripYears(short, r);
      if (s2 && !tooLongForPhone(s2)) {
        notes.push(`line too long for a 360 px phone: the registration's own short form '${s2}' used`);
        out = s2;
      }
    }
  }
  return [out, notes];
}

function stripClassYears(label: string, r: Row, protectPrefix: string): [string, string[]] {
  if (!DIGIT.test(label)) return [label, []];
  const protect = Boolean(protectPrefix) && label.startsWith(protectPrefix);
  const head = protect ? label.slice(0, protectPrefix.length) : '';
  let body = protect ? label.slice(protectPrefix.length) : label;
  const removed: string[] = [];
  for (const re of r.rules.classYears) {
    body = body.replace(re, (m) => {
      removed.push(strip(m));
      return HOLE;
    });
  }
  if (!removed.length) return [label, []];
  body = body
    .replace(r.rules.genderBesideHole, HOLE)
    .replaceAll(HOLE, ' ')
    .replace(EMPTY_PARENS, ' ')
    .replace(DOUBLE_DASH, ' - ');
  body = stripChars(body.replace(SPACE_RUN, ' '), ' -–/_,');
  return [head ? strip(head + (body ? ' ' : '') + body) : body, removed];
}

/** Class-of years off the squad part. MLS NEXT rows keep today's display and their gray line. */
function withoutClassYears(r: Row): [string, boolean, string[]] {
  if (r.isProtected) return [r.today, true, ["MLS NEXT row: today's display kept exactly (name and gray club line)"]];
  const [v3, notes] = withoutBirthYears(r);
  const [out, removed] = stripClassYears(v3, r, v3.startsWith(r.clubPrefix) ? r.clubPrefix : '');
  if (removed.length) notes.push(`class-of year removed: ${removed.join(', ')}`);
  return [out || v3, false, notes];
}

const lowerWords = (s: string | null) => (s ?? '').toLowerCase().match(ALNUM_RUN) ?? [];

/** The full club name, as a run of whole words, inside the line. */
export function clubInLine(line: string, club: string | null): boolean {
  const m = lowerWords(line);
  const c = lowerWords(club);
  return c.length > 0 && m.some((_, i) => i + c.length <= m.length && sameList(m.slice(i, i + c.length), c));
}

/** An MLS NEXT row's gray line shows only when the line does not already carry the whole stored club. */
function withClubLine(r: Row): [string, boolean, string[]] {
  const [text, keepGray, notes] = withoutClassYears(r);
  if (keepGray && (!lowerWords(r.club).length || clubInLine(text, r.club))) {
    return [text, false, [...notes, 'state board: the club is already in the line, gray line hidden']];
  }
  return [text, keepGray, notes];
}

/** 'u48' and '48': the same number, one side carrying a single leading letter. */
function numberVariant(a: string, b: string): boolean {
  const lettered = (x: string, digits: string) => /^[a-z]$/.test(x[0] ?? '') && x.slice(1) === digits;
  return (isDigits(b) && lettered(a, b)) || (isDigits(a) && lettered(b, a));
}

/** [registration with its opening read as the stored club, note] or [null, '']. */
function clubLead(r: Row): [string | null, string] {
  const club = strip(r.st ? r.club.replace(r.st.parenAtEndSpaced, '') : r.club);
  const reg = r.today;
  const ct = toks(club);
  if (ct.length < 2 || isUmbrella(r.club) || key(club) === key(reg)) return [null, ''];
  const tt = toks(reg);
  const C = ct.map((t) => t[0]);
  const T = tt.map((t) => t[0]);
  if (T.length <= 1) return [null, ''];
  // the club spelled differently word for word: one number with a letter (U48 for 48), or a common abbreviation
  for (const spelled of new Set([club, compact(club)])) {
    const C2 = toks(spelled).map((t) => t[0]);
    if (T.length > C2.length && C2.length >= 2) {
      const diff = C2.flatMap((w, i) => (T[i] !== w ? [i] : []));
      const numbers = diff.filter((i) => numberVariant(T[i], C2[i])).length;
      if (
        diff.length &&
        numbers <= 1 &&
        diff.every(
          (i) =>
            numberVariant(T[i], C2[i]) || ABBREVIATIONS.has(`${T[i]} ${C2[i]}`) || ABBREVIATIONS.has(`${C2[i]} ${T[i]}`)
        ) &&
        C2.some((w, i) => T[i] === w && distinctive(w))
      ) {
        const end = tt[C2.length - 1][2];
        return [
          club + reg.slice(end),
          `registration opened with the club spelled '${reg.slice(0, end)}': read as '${club}'`,
        ];
      }
    }
  }
  // the club stopped inside its closing phrase ("... Youth" for "... Youth Soccer") with an age or birth year straight after
  let k = 0;
  while (k < Math.min(C.length, T.length) && T[k] === C[k]) k++;
  if (
    k >= 2 &&
    k < C.length &&
    k < T.length &&
    C.slice(0, k - 1).some(distinctive) &&
    C.length - (k - 1) === 2 &&
    CLOSING_PHRASES.has(C.slice(k - 1).join(' ')) &&
    matchesAt(COHORT_NEXT, reg, tt[k - 1][2])
  ) {
    const end = tt[k - 1][2];
    const rest = club.slice(ct[k][1], ct[ct.length - 1][2]);
    const note = `registration stopped inside the club's '${club.slice(ct[k - 1][1])}': read as the whole phrase`;
    return [reg.slice(0, end) + ' ' + rest + reg.slice(end), note];
  }
  return [null, ''];
}

/** The registration's opening read as the stored club when it spells the club another way. */
function withClubLead(r: Row): [string, boolean, string[]] {
  if (r.isProtected) return withClubLine(r);
  const [lead, note] = clubLead(r);
  if (!lead) return withClubLine(r);
  const [text, show, notes] = withClubLine({ ...r, today: lead });
  return [text, show, [note, ...notes]];
}

/** Cohort markers written in forms the board rules do not read, rewritten or removed before formatting. */
function cohortForms(before: string, r: Row): [string, string[]] {
  let reg = before;
  // every form but the trailing G needs a digit
  if (DIGIT.test(reg)) for (const [re, to] of r.rules.forms) reg = reg.replace(re, to);
  if (r.rules.g === 'G') reg = reg.replace(TRAILING_G, '');
  reg = squash(reg);
  if (reg === squash(before)) return [before, []];
  return [reg, [`cohort marker in another form read: '${strip(before)}' -> '${reg}'`]];
}

/**
 * A capitalised word that spells the club: the initials of all its identity words, or its one identity word, followed
 * only by letters of organisation words (Y, A, SA, FC ...).
 */
function clubInitialsWord(word: string, ident: string[]): boolean {
  const w = word.toLowerCase();
  if (!isUpper(word) || w.length < 2 || ident.includes(w)) return false;
  if (ident.length === 1) {
    return w.startsWith(ident[0]) && w.length > ident[0].length && ORG_LETTERS.test(w.slice(ident[0].length));
  }
  let forms = [''];
  for (const x of ident) {
    forms = initialsStep(forms, w, initialOptions(x));
    if (!forms.length) return false;
  }
  return forms.some((f) => ORG_LETTERS.test(w.slice(f.length)));
}

/**
 * A ")" or "]" that closes nothing: most often left when the club's opening bracket was cut off with the club
 * ("LSDSC Vipers (Baker) )", "Carolina United SA ) Lightning"). It becomes a space, so the words it stood between stay
 * apart ("U9)Black").
 */
function dropUnmatchedClosers(text: string): string {
  const depth = { ')': 0, ']': 0 };
  let out = '';
  for (const ch of text) {
    if (ch === '(' || ch === '[') depth[ch === '(' ? ')' : ']']++;
    else if (ch === ')' || ch === ']') {
      if (!depth[ch]) {
        out += ' ';
        continue;
      }
      depth[ch]--;
    }
    out += ch;
  }
  return out;
}

/** ", ,", "- -" and empty brackets. */
function mergePunctuation(text: string): string {
  let t = text;
  for (const [re, to] of TIDY) t = t.replace(re, to);
  return t;
}

/**
 * Punctuation left behind by removals, and decoration marks at the end. The merges run again at the end: a leftover
 * that goes can leave a new pair ("Hawks - [ ] - Blue", "( 's)").
 */
function tidyPunctuation(text: string): string {
  let t = dropUnmatchedClosers(mergePunctuation(text));
  for (const [re, to] of TIDY_LEFTOVERS) t = t.replace(re, to);
  t = mergePunctuation(t).replace(SPACE_RUN, ' ');
  // then the ends are stripped, and an end mark goes, one at a time until neither changes anything: a strip can expose
  // a mark ("Premier ~ |") and a mark's removal an end to strip
  const endsOff = (s: string) => stripChars(s.replace(END_MARK, ''), ' ,-–/|');
  for (let end = endsOff(t); end !== t; end = endsOff(t)) t = end;
  return t;
}

/** After the club: a capitalised word spelling the club again goes, and punctuation left by removals is tidied. */
function tidy(label0: string, r: Row): [string, string[]] {
  let label = label0;
  const notes: string[] = [];
  const club = r.clubNoState;
  const prefix = r.clubPrefix;
  if (prefix && label.startsWith(prefix + ' ')) {
    let rest = label.slice(prefix.length + 1);
    const ident = toks(club)
      .map((t) => t[0])
      .filter((w) => !isOrg(w));
    const m = CLUB_INITIALS_AFTER.exec(rest);
    const after = m ? (toks(rest.slice(m[0].length))[0]?.[0] ?? '') : '';
    // kept when the next word makes the initials a club-like name, or repeats the club's last word
    if (
      ident.length &&
      m &&
      clubInitialsWord(m[1], ident) &&
      after &&
      !BRAND_WORDS.has(after) &&
      after !== toks(prefix).at(-1)?.[0]
    ) {
      notes.push(`the club spelled again as '${m[1]}' after it`);
      label = `${prefix} ${rest.slice(m[0].length)}`;
      rest = label.slice(prefix.length + 1);
    }
    // a lone organisation word straight after the club is left from the registration's own spelling of the club
    const lone = LONE_ORG_WORD.exec(rest);
    if (lone && toks(rest.slice(lone[0].length)).length) {
      notes.push(`'${strip(lone[0])}' left from the registration's spelling of the club`);
      label = `${prefix} ${rest.slice(lone[0].length)}`;
    }
    const punct = PUNCT_AFTER.exec(label.slice(prefix.length));
    if (punct) label = `${prefix} ${label.slice(prefix.length + punct[0].length)}`;
  }
  const t = tidyPunctuation(label);
  if (t !== label) notes.push('punctuation left by removals tidied');
  return [t || label, notes];
}

/** The board's gender word goes when a roster word (tier, colour, grade, age, squad code) stands right beside it. */
function dropRosterGenderWord(label: string, r: Row): [string, string[]] {
  if (!/boy|girl/i.test(label)) return [label, []];
  const words = execAll(ROSTER_TOKEN, label).map((m) => [m[0], m.index, m.index + m[0].length] as const);
  const rosterWord = (w: string) => ROSTER_WORDS.has(w) || ROSTER_FORM.test(w);
  let shields: Span[] | null = null;
  for (let i = 0; i < words.length; i++) {
    const [w, s, e] = words[i];
    if (!r.rules.rosterGender.test(w)) continue;
    // the club as tidy left it too ("Blue- Boys Club" reads "Blue Boys Club" on the line)
    shields ??= Array.from(
      new Set([r.club, compact(r.club), tidyPunctuation(r.club), tidyPunctuation(compact(r.club))])
    )
      .filter((c) => strip(c))
      .flatMap((c) => spansOf(pattern(`(?<![A-Za-z0-9])${escapeRegex(strip(c))}(?![A-Za-z0-9])`, 'gi'), label));
    if (insideAny(s, e, shields)) continue;
    const prev = i && !strip(label.slice(words[i - 1][2], s)) ? words[i - 1] : null;
    const nxt = i + 1 < words.length && !strip(label.slice(e, words[i + 1][1])) ? words[i + 1] : null;
    const near = [prev, nxt].flatMap((x) => (x ? [x[0].toLowerCase()] : []));
    if (near.some((x) => ['&', '+', '/', 'and', 'boys', 'boy', 'girls', 'girl'].includes(x))) continue;
    if (nxt && nxt[0].toLowerCase() === 'academy' && w.toLowerCase().startsWith('girl')) continue;
    if (near.some(rosterWord)) {
      const out = tidyPunctuation(label.slice(0, s) + ' ' + label.slice(e));
      return [out, [`'${w}' described the roster (beside '${near.filter(rosterWord).join(' / ')}')`]];
    }
  }
  return [label, []];
}

/** Two words joined into a state's name by a removal ("North 2015 Carolina") are kept apart with a dash. */
function keepPlacesApart(label: string, r: Row): [string, string[]] {
  if (!PLACE_FIRST_WORDS.test(label)) return [label, []];
  for (const [name, re] of PLACE_SPLITS) {
    const m = re.exec(label);
    if (m && !` ${key(r.today)} `.includes(` ${name} `) && !` ${key(r.club)} `.includes(` ${name} `)) {
      const [end1, start2] = [m.index + m[1].length, m.index + m[0].length - m[2].length];
      return [
        `${label.slice(0, end1)} - ${label.slice(start2)}`,
        [`'${m[0]}' was not in the registration: kept apart`],
      ];
    }
  }
  return [label, []];
}

/** Every step in order: [label, show the gray line, the rules that fired]. */
function formatLabel(r: Row): [string, boolean, string[]] {
  if (r.isProtected) return withClubLead(r);
  const [reg, n1] = cohortForms(r.today, r);
  const [label, show, notes] = withClubLead({ ...r, today: reg, registration: r.today });
  const [l2, n2] = tidy(label, r);
  const [l3, n3] = dropRosterGenderWord(l2, r);
  const [l4, n4] = keepPlacesApart(l3, r);
  return [l4, show, [...n1, ...notes, ...n2, ...n3, ...n4]];
}

/** An age label left on the line that does not name the board's age: kept, and flagged for a person. */
function ageFlags(label: string, r: Row): string[] {
  if (!DIGIT.test(label)) return [];
  const own = r.age === 19 ? [19, 18] : [r.age];
  const out: string[] = [];
  for (const m of execAll(AGE_LABEL, label)) {
    const ages = execAll(AGE_DIGITS, m[0]).map((d) => digitsValue(d[0]));
    if (ages.length && !ages.some((a) => own.includes(a))) {
      out.push(
        `age label '${strip(m[0])}' differs from the board's U${r.age}: a squad playing up, or filed on the wrong board`
      );
    }
  }
  return out;
}

// ---- fit on a phone

// DM Sans 500 at 12px, advance widths in px measured in Chromium: U+0020-U+007E, U+00A0-U+00FF, then the extras.
const ASCII_WIDTHS = [
  3.072, 3.216, 3.768, 9.852, 7.044, 9.864, 8.976, 2.052, 4.596, 4.596, 5.88, 6.708, 2.424, 6.624, 2.58, 4.836, 8.28,
  3.936, 6.924, 7.128, 7.452, 7.368, 7.56, 6.42, 7.392, 7.56, 2.616, 2.916, 6.708, 6.708, 6.708, 6.336, 12.216, 8.136,
  7.368, 8.688, 8.328, 6.852, 6.504, 9.168, 8.292, 2.952, 6.168, 7.272, 6.444, 10.26, 8.436, 9.324, 7.092, 9.324, 7.272,
  7.044, 6.864, 7.98, 8.16, 11.808, 7.488, 7.164, 6.624, 3.996, 4.836, 3.996, 7.668, 8.172, 2.64, 6.684, 7.62, 6.996,
  7.632, 6.948, 4.2, 6.84, 7.056, 3, 3.024, 6.324, 2.844, 10.884, 7.044, 7.188, 7.62, 7.632, 4.584, 6.132, 4.86, 7.044,
  6.468, 9.372, 6.24, 6.852, 5.616, 5.292, 2.952, 5.292, 6.708,
];
const LATIN1_WIDTHS = [
  3.072, 3.216, 6.996, 7.308, 6.492, 7.404, 2.952, 7.152, 3.792, 9.492, 5.844, 5.652, 6.708, 0, 6.072, 4.644, 4.188,
  6.708, 4.08, 4.056, 2.64, 7.164, 7.296, 2.58, 2.88, 2.568, 5.604, 5.652, 8.964, 9.42, 10.164, 6.336, 8.136, 8.136,
  8.136, 8.136, 8.136, 8.136, 11.064, 8.688, 6.852, 6.852, 6.852, 6.852, 2.952, 2.952, 2.952, 2.952, 8.544, 8.436,
  9.324, 9.324, 9.324, 9.324, 9.324, 6.708, 9.324, 7.98, 7.98, 7.98, 7.98, 7.164, 7.092, 8.112, 6.684, 6.684, 6.684,
  6.684, 6.684, 6.684, 11.088, 6.996, 6.948, 6.948, 6.948, 6.948, 2.844, 2.844, 2.844, 2.844, 7.5, 7.044, 7.188, 7.188,
  7.188, 7.188, 7.188, 6.708, 7.152, 7.044, 7.044, 7.044, 7.044, 6.852, 7.62, 6.852,
];
const EXTRA_GLYPHS = '–—’‘“”•…';
const EXTRA_WIDTHS = [8.124, 10.644, 2.688, 2.688, 4.728, 4.728, 4.428, 7.248];
const GLYPH_WIDTHS = new Map<string, number>([
  ...ASCII_WIDTHS.map((w, i) => [String.fromCharCode(0x20 + i), w] as const),
  ...LATIN1_WIDTHS.map((w, i) => [String.fromCharCode(0xa0 + i), w] as const),
  ...Array.from(EXTRA_GLYPHS, (c, i) => [c, EXTRA_WIDTHS[i]] as const),
]);
const DEFAULT_WIDTH = GLYPH_WIDTHS.get('n') ?? 0;
// the text width of the board's name cell on a 360 px phone
const PHONE_NAME_WIDTH = 196;

/** Lines the text wraps to in the phone's name column: breaks after a space, or after a hyphen a letter follows. */
export function lineCount(text: string, width = PHONE_NAME_WIDTH): number {
  const chars = Array.from(squash(text));
  const widths = chars.map((c) => GLYPH_WIDTHS.get(c) ?? DEFAULT_WIDTH);
  // widths are summed left to right from the start of each line, as a fresh measurement of that line would
  const addWidths = (from: number, a: number, b: number) => {
    let w = from;
    for (let i = a; i < b; i++) w += widths[i];
    return w;
  };
  let n = 1;
  let lineWidth = 0;
  let start = 0;
  let dashesOnly = true;
  for (let i = 0; i < chars.length; i++) {
    const c = chars[i];
    const nxt = chars[i + 1] ?? '';
    dashesOnly &&= c === '-';
    const breaks = (c === ' ' && nxt !== ' ') || (c === '-' && !dashesOnly && LETTER.test(nxt));
    if (!breaks && i + 1 < chars.length) continue;
    // the segment chars[start..i] holds a non-space character, so the line's trailing spaces are the segment's
    let end = i + 1;
    while (chars[end - 1] === ' ') end--;
    if (start > 0 && addWidths(lineWidth, start, end) > width + 0.01) {
      n += 1;
      lineWidth = addWidths(0, start, i + 1);
    } else {
      lineWidth = addWidths(lineWidth, start, i + 1);
    }
    start = i + 1;
    dashesOnly = true;
  }
  return n;
}

const tooLongForPhone = (label: string) => lineCount(label) > 2;

// ---- public entry point

// Every rule takes time that grows with the name, some of it faster than linear. This length is far above any real
// registration or club, so a longer one keeps today's display rather than holding up the board.
const MAX_NAME_LENGTH = 200;

const GENDERS: Record<string, Gender> = {
  m: 'Male',
  male: 'Male',
  boys: 'Male',
  f: 'Female',
  female: 'Female',
  girls: 'Female',
};

/** 'added: ...; removed: ...' between today's display and the label, word by word, ignoring case. */
function wordDiff(before: string, after: string): string {
  const bw = before.match(ALNUM_RUN) ?? [];
  const aw = after.match(ALNUM_RUN) ?? [];
  const bf = bw.map(casefold);
  const af = aw.map(casefold);
  const added = aw.filter((_, i) => !bf.includes(af[i]));
  const removed = bw.filter((_, i) => !af.includes(bf[i]));
  if (!added.length && !removed.length) {
    return before === after ? 'kept as registered' : 'same words, spacing or punctuation tidied';
  }
  return [added.length ? `added: ${added.join(' ')}` : '', removed.length ? `removed: ${removed.join(' ')}` : '']
    .filter(Boolean)
    .join('; ');
}

/** The main line for one row on a rankings board, state or national, and whether the gray club line shows beneath it. */
export function rankingsName(row: RankingsNameRow, cohort: RankingsNameCohort): RankingsName {
  const isProtected = Boolean(row.has_modular11_alias) || MLS_LEAGUES.has(row.league ?? '');
  const name = row.team_name ?? '';
  const club = row.club_name ?? '';
  const display = teamDisplayName(row) || strip(name);
  const kept = (reason: string, showClubLine = true): RankingsName => ({
    label: display,
    showClubLine,
    isProtected,
    reasons: [reason],
    flags: [],
  });

  if (!HAS_LOOKBEHIND) return kept("this browser cannot run the naming patterns: today's display kept");
  if (name.length > MAX_NAME_LENGTH || club.length > MAX_NAME_LENGTH) {
    return kept("name longer than any registration: today's display kept");
  }
  const { age, season } = cohort;
  const gender = GENDERS[strip(String(cohort.gender ?? '')).toLowerCase()];
  const validAge = Number.isInteger(age) && age >= 0 && age <= 99;
  const validSeason = Number.isInteger(season) && season >= 1000 && season <= 9999;
  if (!gender || !validAge || !validSeason) {
    return kept("board age, gender or season not recognised: today's display kept");
  }
  const stateCode = strip(cohort.state ?? '').toUpperCase();
  const state = /^[A-Z]{2}$/.test(stateCode) ? stateCode : '';
  if (!strip(name) || UNRESOLVED.test(strip(name))) {
    return kept("placeholder name: today's display kept", Boolean(club) || Boolean(state));
  }

  try {
    const st = stateRules(state);
    const clubNoState = st ? club.replace(st.parenAtEnd, '') : club;
    const r: Row = {
      today: display,
      club,
      clubNoState,
      clubPrefix: compact(clubNoState),
      state,
      st,
      age,
      season,
      isProtected,
      rules: cohortRules(age, gender, season),
    };
    const [label, show, notes] = formatLabel(r);
    return {
      label,
      showClubLine: show,
      isProtected,
      reasons: [...notes, wordDiff(display, label)],
      flags: isProtected ? [] : ageFlags(label, r),
    };
  } catch {
    return kept("formatter error: today's display kept");
  }
}
