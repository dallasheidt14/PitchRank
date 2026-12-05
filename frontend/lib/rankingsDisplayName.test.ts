import { afterEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'fs';
import path from 'path';
import ts from 'typescript';
import { makeRankingRow } from '@/test/fixtures';
import { stubRegExpWithoutLookbehind } from '@/test/noLookbehind';

import { CLUB_SHORT_FORMS, clubInLine, lineCount, rankingsName } from './rankingsDisplayName';
import { shortFormReadings } from './teamSearchQuery';
import { teamDisplayName } from './utils';

type Gender = 'Male' | 'Female';
type Board = [state: string, age: number, gender: Gender];
type Case = [name: string, club: string, board: Board, want: string];

interface Options {
  season?: number;
  league?: string | null;
  flag?: boolean;
}

const row = (name: string, club: string | null, { league = null, flag = false }: Options = {}) => ({
  team_name: name,
  club_name: club,
  league,
  has_modular11_alias: flag,
});

function fmt(name: string, club: string | null, [state, age, gender]: Board, options: Options = {}) {
  return rankingsName(row(name, club, options), { state, age, gender, season: options.season ?? 2026 });
}

// ---- fixes found on the development boards, class years among them
const DEVELOPMENT_FIXES: Case[] = [
  ['State U48 FC 12 Elite', 'State 48 FC', ['AZ', 14, 'Male'], 'State 48 FC 12 Elite'],
  ['FC Tucson Youth B2013 NAZ2', 'FC Tucson Youth Soccer', ['AZ', 14, 'Male'], 'FC Tucson YS NAZ2'],
  ['State U48 FC Avondale 12 Black', 'State 48 FC', ['AZ', 14, 'Male'], 'State 48 FC Avondale 12 Black'],
  ['Nona Soccer U15 (2011/2012) Boys Orange', 'NONA Soccer Academy', ['FL', 15, 'Male'], 'NONA SA Orange'],
  ['Loudoun Soccer 2015B White', 'Loudoun Soccer Club', ['VA', 12, 'Male'], 'Loudoun SC White'],
  ['Loudoun Soccer U12B Saka', 'Loudoun Soccer Club', ['VA', 12, 'Male'], 'Loudoun SC Saka'],
  ['Loudoun Soccer U12G Fox', 'Loudoun Soccer Club', ['VA', 12, 'Female'], 'Loudoun SC Fox'],
  ['2033B Blue', 'AYSO United Davis', ['CA', 12, 'Male'], 'AYSO United Davis Blue'],
  ['2034B Blue', 'Davis United', ['CA', 12, 'Male'], 'Davis United Blue'],
  ['TRUFC 2033 Boys - U12B', 'Truckee River United FC', ['CA', 12, 'Male'], 'Truckee River United FC'],
  ['TRUFC 2033 Girls - U12G', 'Truckee River United FC', ['CA', 12, 'Female'], 'Truckee River United FC'],
  ['2033G Blue', 'AYSO United Davis', ['CA', 12, 'Female'], 'AYSO United Davis Blue'],
  ['1776 United FC Orange 2032 G', '1776 United FC', ['PA', 13, 'Female'], '1776 United FC Orange'],
  ['SOCA Pre-ECNL B2014/15 Blue', 'Soccer Organization Charlottesville Area', ['VA', 12, 'Male'], 'SOCA Pre-ECNL Blue'],
];

// ---- the same structures on clubs the development boards never had
const STRUCTURES_GENERALISE: Case[] = [
  // the club stops inside the phrase the display shortens, and an age or birth year follows: the phrase is the club's
  ['Desert Youth B2013 Gold', 'Desert Youth Soccer', ['AZ', 14, 'Male'], 'Desert YS Gold'],
  ['Lakeside Soccer U12B Navy', 'Lakeside Soccer Club', ['OH', 12, 'Male'], 'Lakeside SC Navy'],
  ['Riverbend Soccer 2014G Red', 'Riverbend Soccer Academy', ['GA', 12, 'Female'], 'Riverbend SA Red'],
  // one club number written with a letter in front
  ['Phoenix U21 FC Gold', 'Phoenix 21 FC', ['AZ', 14, 'Male'], 'Phoenix 21 FC Gold'],
];

const YOUTH_KEPT: Case[] = [
  // Youth followed by another word may be the squad's ("Youth Academy"): kept
  ['Desert Youth Academy B2013', 'Desert Youth Soccer', ['AZ', 14, 'Male'], 'Desert YS Youth Academy'],
  ['Desert Youth Academy', 'Desert Youth Soccer', ['AZ', 14, 'Male'], 'Desert YS Youth Academy'],
  // the stored club has no Youth Soccer phrase, so Youth is the squad's
  ['FC Tucson Youth B2013 Blue', 'FC Tucson', ['AZ', 14, 'Male'], 'FC Tucson Youth Blue'],
];

// ---- wording left alone because the evidence for shortening it is weak
const WEAK_EVIDENCE: Case[] = [
  ['Cape Coral SA - ECNL RL G2011/12', 'Cape Coral Soccer', ['FL', 15, 'Female'], 'Cape Coral SA - ECNL RL'],
  [
    'Prince William Courage Pre-ECNL I B2014/15',
    'Prince William Soccer Inc',
    ['VA', 12, 'Male'],
    'Prince William Soccer Courage Pre-ECNL I',
  ],
  ['New Brunswick SC- JSA U15 Black', 'New Brunswick Soccer Club', ['NJ', 15, 'Male'], 'New Brunswick SC JSA Black'],
  ['Fury FC U12B Red', 'Fury FC (Powhatan SA)', ['VA', 12, 'Male'], 'Fury FC (Powhatan SA) Red'],
  // not every club word is there (no FC), so U48 is not proven to be the club: kept, and left for a person
  ['State U48 Elite', 'State 48 FC', ['AZ', 14, 'Male'], 'State 48 FC U48 Elite'],
  // a different number is not a spelling of the club
  ['State U49 FC Elite', 'State 48 FC', ['AZ', 14, 'Male'], 'State 48 FC U49 FC Elite'],
];

// ---- forms first seen on fresh boards; each rule needs the board's own age, years or gender, or the club
const FRESH_FORMS: Case[] = [
  ['15 (U11) TUSA Elite G', 'Triangle United', ['NC', 11, 'Female'], 'Triangle United Elite'],
  ['15 (U11) CSA Charlotte Blue G', 'Charlotte Soccer Academy', ['NC', 11, 'Female'], 'Charlotte SA Blue'],
  ['(11U) 15 NCFCY Courage FC G', 'NCFC', ['NC', 11, 'Female'], 'NCFC Courage FC'],
  ['CF U17B South Elite', 'Concorde Fire', ['GA', 17, 'Male'], 'Concorde Fire South Elite'],
  ['U16G CC Breakaways', 'Crestmoor Cranmer', ['CO', 16, 'Female'], 'Crestmoor Cranmer Breakaways'],
  [
    'Walla Walla United Soccer Club - WWUSC 2016',
    'Walla Walla United Soccer Club',
    ['WA', 10, 'Male'],
    'Walla Walla United SC',
  ],
  ['MidGA SCCL B09/10Gold', 'AFC Lightning', ['GA', 17, 'Male'], 'AFC Lightning MidGA SCCL Gold'],
  ['NSC - BU10A - Isaman', 'Northshore Select Club', ['WA', 10, 'Male'], 'Northshore Select Club A - Isaman'],
  ['Surrey FC SELECTS 17M', 'Surrey FC Pegasus', ['WA', 10, 'Male'], 'Surrey FC Pegasus SELECTS'],
  ["Juventus '09", 'New Paltz Travel Soccer', ['NY', 19, 'Male'], 'New Paltz Travel Soccer Juventus'],
  ["Black Conshy '13/'14 (G) *", 'FC Delco', ['PA', 13, 'Female'], 'FC Delco Black Conshy'],
  ['WSC Crush 15 Boys Black', 'Woodside SC', ['CA', 12, 'Male'], 'Woodside SC Crush Black'],
  ['Mount Rainier FC - B16/17 Red', 'Mt. Rainier Futbol Club', ['WA', 10, 'Male'], 'Mt. Rainier FC Red'],
  ['NFA 5280 Red Team', 'NFA FK 5280', ['CO', 16, 'Female'], 'NFA FK 5280 Red Team'],
  [', EA B16/17, Samuel', 'United Sports FC', ['WA', 10, 'Male'], 'United Sports FC EA, Samuel'],
  ['BVBIA WA-EASTSIDE-B2016/17-BLACK', 'BVB IA WA', ['WA', 10, 'Male'], 'BVB IA WA EASTSIDE-BLACK'],
  ['Valor Premier Black, BU10, Taylor - Boys', '', ['WA', 10, 'Male'], 'Valor Premier Black, Taylor - Boys'],
];

const FRESH_RULES_LEAVE_ALONE: Case[] = [
  [
    'Century United Under 13 Girls Gold',
    'Century United Soccer',
    ['PA', 13, 'Female'],
    'Century United Soccer Under 13 Gold',
  ],
  ['CVFA 2015 Academy', 'CV Futbol Academy', ['CA', 12, 'Male'], 'CV Futbol Academy CVFA Academy'], // not "Academy Academy"
  ['PV United 14/15G', 'Pajaro Valley Youth SC', ['CA', 12, 'Female'], 'Pajaro Valley Youth SC PV United'], // a brand
  ['Lakeside U12 Blue B', 'Lakeside SC', ['OH', 12, 'Male'], 'Lakeside SC Blue B'], // B can be the B team
  ['Flames 09', 'Town of Poughkeepsie', ['NY', 19, 'Male'], 'Town of Poughkeepsie Flames 09'], // a bare 09 proves nothing
];

const KNOWN_LIMITATIONS: Case[] = [
  ['NTH NASA ECNL B2009/10', 'NASA Tophat', ['GA', 17, 'Male'], 'NASA Tophat NTH NASA ECNL'], // NTH is unproven
  ['Two Bridges FC 2009 NAL', 'Brooklyn FC', ['NY', 19, 'Male'], 'Brooklyn FC Two Bridges FC NAL'], // two clubs named
  ['SAC Girls U10 - Pre-GA', 'Soccer Association of Columbia', ['MD', 10, 'Female'], 'SA of Columbia SAC - Pre-GA'], // accepted
];

// ---- the board's gender word goes when it describes the roster, stays in names
const ROSTER_GENDER_WORD_GOES: Case[] = [
  ['TSC U17 Williamson Boys Premier', 'Tennessee SC', ['TN', 17, 'Male'], 'Tennessee SC Williamson Premier'],
  ['TSC 2009/2010 Williamson Elite Boys', 'Tennessee SC', ['TN', 17, 'Male'], 'Tennessee SC Williamson Elite'],
  ['SPIRE FC 2011 BLACK BOYS', 'Spire FC', ['OH', 16, 'Male'], 'Spire FC BLACK'],
  ['2007 RSA Girls Blue', 'Richfield Soccer Association', ['MN', 19, 'Female'], 'Richfield SA Blue'],
  ['Natick 5th Grade Boys C2', '', ['MA', 11, 'Male'], 'Natick 5th Grade C2'],
];

const GENDER_WORD_KEPT_IN_NAMES: Case[] = [
  ['Girls Unite 2014 Blue', 'Girls Unite', ['VA', 12, 'Female'], 'Girls Unite Blue'], // the club's name
  [
    'Annandale Boys & Girls Club 2015 Red',
    'Annandale Boys & Girls Club',
    ['VA', 12, 'Male'],
    'Annandale Boys & Girls Club Red',
  ],
  ['Bowie FC 2016/17G Red', 'Bowie Boys and Girls Club', ['MD', 10, 'Female'], 'Bowie Boys and Girls Club Red'],
  ['Galaxy Girls', 'Rancho Cordova SC', ['CA', 12, 'Female'], 'Rancho Cordova SC Galaxy Girls'], // a nickname
  ['U16 Girls Academy', 'Soccer Chance Academy', ['OR', 17, 'Female'], 'Soccer Chance Academy U16 Girls Academy'], // GA league
  ['Natick Boys - 5B1', '', ['MA', 11, 'Male'], 'Natick Boys - 5B1'], // unclear: kept
  ['Rec Blue Boys & Girls', 'Annandale SC', ['VA', 12, 'Male'], 'Annandale SC Rec Blue Boys & Girls'], // Boys & Girls
  ['Elite Girls Soccer Club Blue', 'Elite Girls Soccer Club', ['VA', 12, 'Female'], 'Elite Girls SC Blue'], // in the club
];

// ---- a programme name is never split by any cleanup step
const GIRLS_ACADEMY: [name: string, want: string][] = [
  ['12U Girls Academy Inspire', 'Elmbrook United Girls Academy Inspire'], // beside the board's age
  ['U12 Girls Academy', 'Elmbrook United Girls Academy'],
  ['Girls Academy Blue', 'Elmbrook United Girls Academy Blue'], // on its own
  ['2014 Girls Academy', 'Elmbrook United Girls Academy'], // beside a birth year
  ["'14 Girls Academy", 'Elmbrook United Girls Academy'], // beside an apostrophe year
  ['2014/15 Girls Academy', 'Elmbrook United Girls Academy'], // after the board's band
  ['2013/14 Girls Academy', 'Elmbrook United Girls Academy'], // after another cohort's band
  ['2013 Girls Academy', 'Elmbrook United Girls Academy'], // after another cohort's year
  ['2033 Girls Academy', 'Elmbrook United Girls Academy'], // after the board's class year
  ['G2014 Girls-Academy Aspire', 'Elmbrook United Girls-Academy Aspire'],
  ['2014 Girls Blue', 'Elmbrook United Blue'], // a roster-only Girls still goes
];
const GIRLS_ACADEMY_BOARD: Board = ['WI', 12, 'Female'];

// ---- markers read whole, so their removal leaves no punctuation or stray letter
const MARKERS_READ_WHOLE: [...Case, flagged: boolean][] = [
  ["Danbury Youth Soccer Club Boys U11's", 'Danbury Youth SC', ['CT', 11, 'Male'], 'Danbury Youth SC', false],
  ['Croatian Eagles 12uG White', 'Croatian Eagles SC', ['WI', 12, 'Female'], 'Croatian Eagles SC White', false],
  ['12UG Azzurre', 'Regent Soccer Club', ['WI', 12, 'Female'], 'Regent SC Azzurre', false],
  ['Athletic SC B10/B11 JG', 'AYSO United', ['UT', 16, 'Male'], 'AYSO United Athletic SC JG', false],
  ['Rapids G2013/G2014 Blue', 'Rapids SC', ['PA', 13, 'Female'], 'Rapids SC Blue', false],
  ['PCYS U12 G Roberts', '', ['WI', 12, 'Female'], 'PCYS Roberts', false],
  ['PCYS U12 B Roberts', '', ['OH', 12, 'Male'], 'PCYS B Roberts', false], // B can be the B team
  ['Leones Soccer Club 11U', 'Leones Soccer Club', ['MA', 11, 'Male'], 'Leones SC', false],
  ['Leones Soccer Club 10U', 'Leones Soccer Club', ['MA', 11, 'Male'], 'Leones SC 10U', true], // another age stays
  ['Eau Claire United 11/12UG', 'Eau Claire United SC', ['WI', 12, 'Female'], 'Eau Claire United SC 11/12UG', false],
];

// ---- other ages stay on the line and are flagged for a person
const OTHER_AGE_FLAGGED: [...Case, flagged: boolean][] = [
  ['Knights Futbol Club U10', 'Knights Futbol Club', ['MA', 11, 'Male'], 'Knights FC U10', true],
  [
    'Marshfield United U8/U9 Boys',
    'Marshfield United Soccer Club (MUSC)',
    ['MA', 11, 'Male'],
    'Marshfield United SC (MUSC) U8/U9',
    true,
  ],
  [
    'NOSC Blast South U17/U18/19 Girls - Saha',
    'North Oaks Soccer Club',
    ['MN', 19, 'Female'],
    'North Oaks SC Blast South U17/U18/19 - Saha',
    false,
  ],
  ['Redbirds U18 Girls', 'Alexandria Area SA', ['MN', 19, 'Female'], 'Alexandria Area SA Redbirds U18', false], // U18 is on the U19 board
  ['Leones Soccer Club', 'Leones Soccer Club', ['MA', 11, 'Male'], 'Leones SC', false],
];

// ---- general parsing gaps found on fresh boards
const PARSING_GAPS: Case[] = [
  ['Lady MarksMen Elite 2016/17s', 'DMV MarksMen Elite', ['MD', 10, 'Female'], 'DMV MarksMen Elite Lady'],
  ["Gallos Revolution FC 2010/11's", 'Gallos Revolution FC', ['TN', 17, 'Male'], 'Gallos Revolution FC'],
  ["Hawks 2012's Gold", 'Rush SC', ['TN', 17, 'Male'], 'Rush SC Hawks Gold'],
  ["BUSA '17G Green", 'Brazilian United Soccer Academy', ['MD', 10, 'Female'], 'Brazilian United SA Green'],
  ['BU17EA', 'Albion SC Nashville', ['TN', 17, 'Male'], 'Albion SC Nashville EA'],
  ['2015/U11 : Boston', 'Seacoast United Massachusetts', ['MA', 11, 'Male'], 'Seacoast United Massachusetts Boston'],
  [
    'North 2015 Carolina Blue',
    'Seacoast United Massachusetts',
    ['MA', 11, 'Male'],
    'Seacoast United Massachusetts North - Carolina Blue',
  ],
  [
    'Charlotte North Carolina Blue 2015',
    'Seacoast United Massachusetts',
    ['MA', 11, 'Male'],
    'Seacoast United Massachusetts Charlotte North Carolina Blue',
  ],
  ['U11BCB,SEEKONK,702,ALFANO', 'Seekonk Youth Soccer', ['MA', 11, 'Male'], 'Seekonk YS BCB, SEEKONK, 702, ALFANO'],
];

const SECOND_PASS_LEAVE_ALONE: Case[] = [
  ['HJR SC U14/15 ELITE Boys', 'Holt SC', ['MI', 14, 'Male'], 'Holt SC HJR SC U14/15 ELITE'], // U14/15: two ages, not a year
  ['Blue 11/U12', 'Lakeside SC', ['CA', 12, 'Male'], 'Lakeside SC Blue 11/U12'], // 11/U12: two ages
  ['2015/U12 Blue', 'Lakeside SC', ['CA', 12, 'Male'], 'Lakeside SC Blue'], // a four-digit year goes
  ['WNY Tigers U15B', 'West New York SC', ['NJ', 15, 'Male'], 'West New York SC Tigers'], // New York is the club's
  ['SA Athenians 15/16 Girls', 'AC River', ['TX', 12, 'Female'], 'AC River SA Athenians'], // SA is San Antonio here
];

// ---- punctuation a removal leaves behind, and the "Class of" before a class year
const REMOVALS_LEAVE_NO_PUNCTUATION: Case[] = [
  ['LSDSC Vipers BU12 (Baker)', 'LSDSC Vipers BU12 (Baker)', ['WA', 12, 'Male'], 'LSDSC Vipers (Baker)'],
  [
    'Carolina United (CUSA) Lightning - U12 B (Gomez)',
    'Carolina United SA',
    ['NC', 12, 'Male'],
    'Carolina United SA Lightning - B (Gomez)',
  ],
  ['Hawks BU12 [Smith]', 'Hawks BU12 [Smith]', ['WA', 12, 'Male'], 'Hawks [Smith]'],
  [
    'Golden Ball Soccer Academy 2016 U9)Black TASL',
    'Golden Ball Soccer Academy',
    ['VA', 10, 'Male'],
    'Golden Ball SA U9 Black TASL', // the words stay apart
  ],
  ['Newmarket (NYSA) U12 Boys', 'Newmarket Youth Soccer Assoc', ['NH', 12, 'Male'], 'Newmarket YS Assoc Newmarket'],
  ['Hawks [U12] Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['MCYSA - B2014/15-Maroon', 'MC Posse', ['MT', 12, 'Male'], 'MC Posse MCYSA - Maroon'],
  ["Manhattan Kickers FC - 2015's", 'Manhattan Kickers FC', ['NY', 12, 'Male'], 'Manhattan Kickers FC'],
  ['(OREM) BU12-AJ', 'Utah Athletic Club South (Orem)', ['UT', 12, 'Male'], 'Utah Athletic Club South (Orem) AJ'],
  ['Hawks U12 _Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['Hawks-U12B Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  [
    'NVYSL[Ramirez]_U12B_F26',
    'North Valley Youth Soccer League',
    ['CA', 12, 'Male'],
    'North Valley YS League [Ramirez] F26',
  ],
  ['Riverside FC Class of 2033', 'Riverside FC', ['CA', 12, 'Male'], 'Riverside FC'],
  ['Riverside FC Class Of 2033 Boys Blue', 'Riverside FC', ['CA', 12, 'Male'], 'Riverside FC Blue'],
  // a leftover whose removal leaves a new pair: the merges run again
  ["Sacramento Republic FC U16 (2011's)", 'Sacramento Republic FC', ['CA', 16, 'Male'], 'Sacramento Republic FC'],
  ["Hawks ( 2015's ) Blue", 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['Hawks - [U12] - Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks - Blue'],
  ['Hawks, [U12], Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks, Blue'],
  ['Hawks ([U12]) Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  // each position the leftover rules read, and their order: the closer goes before the dash beside it
  ['Hawks )-Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['Hawks Blue_U12B', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['Hawks (Smith)-U12B Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks (Smith) Blue'],
  ['_Blue U12B', '', ['TN', 12, 'Male'], 'Blue'],
  ["2015's Blue", '', ['TN', 12, 'Male'], 'Blue'],
  ['Hawks[U12]Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['Manhattan Kickers FC - 2015’s', 'Manhattan Kickers FC', ['NY', 12, 'Male'], 'Manhattan Kickers FC'],
  // a dash glued to the roster word is tidied first, so the roster's Boys goes
  ['PVSC U13 Boys- Lopez', 'PVSC United (GCYSL)', ['ID', 14, 'Male'], 'PVSC United (GCYSL) U13 Lopez'],
];

const ROUND5_RULES_LEAVE_ALONE: Case[] = [
  [
    'Carolina United (CUSA) Lightning - U12 Coed EAST (Kahn - EAST)',
    'Carolina United SA',
    ['NC', 12, 'Male'],
    'Carolina United SA Lightning - Coed EAST (Kahn - EAST)', // spaced dashes and brackets it wrote
  ],
  [
    'Chicago Soccer Academy (CSA) Pre-ECNL G2014/15',
    'Chicago Soccer Academy (CSA)',
    ['IL', 12, 'Female'],
    'Chicago SA (CSA) Pre-ECNL',
  ],
  ['Blue (Smith', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Blue (Smith'], // an opening bracket is the registration's
  ['Riverside FC Class of 2032', 'Riverside FC', ['CA', 12, 'Male'], 'Riverside FC Class of 2032'], // another board's year
  ['Riverside FC Claſs of 2033', 'Riverside FC', ['CA', 12, 'Male'], 'Riverside FC Claſs of'], // a look-alike is no "s"
  ["St. Mary's Blue", 'Rush SC', ['TN', 12, 'Male'], "Rush SC St. Mary's Blue"], // a name's own possessive
  ["Hawks Boy's Club Blue", 'Rush SC', ['TN', 12, 'Male'], "Rush SC Hawks Boy's Club Blue"],
  ['Blue- Boys Club Hawks', 'Blue- Boys Club', ['TX', 12, 'Male'], 'Blue Boys Club Hawks'], // the club, dash tidied
];

// ---- leftover year punctuation, end marks, and a programme word after the club's initials
const ROUND6_LEFTOVERS_GO: Case[] = [
  ['TSC U13 Boys_Johnson (24-25)', 'Topton Soccer Club', ['PA', 15, 'Male'], 'Topton SC U13 Johnson (24-25)'],
  ['Hawks U12 _Águilas', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Águilas'],
  ['Café- Hawks U12', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Café Hawks'],
  // an apostrophe, period or backslash a removed year leaves standing alone
  ["PSC Spurs 11/12'", 'Pittsgrove Soccer Club', ['NJ', 15, 'Male'], 'Pittsgrove SC Spurs'],
  ['Real FC Diablitos Elite N1 B2014/2013.', 'Real Futbol Club', ['PA', 13, 'Male'], 'Real FC Diablitos Elite N1'],
  ['Wolfpack FC 2012\\11 Boys', 'Alliance FC', ['PA', 15, 'Male'], 'Alliance FC Wolfpack FC'],
  // a year written with a left curly quote, alone or in a band
  ['Las Vegas Alliance FC ‘17', 'Las Vegas Alliance FC', ['NV', 10, 'Male'], 'Las Vegas Alliance FC'],
  ['Hawks ‘15/‘16 Blue', 'Rush SC', ['TN', 11, 'Male'], 'Rush SC Hawks Blue'],
  // a "+" written onto the club's own word ("90+" for 90+ Project SC)
  ['90+ G16-17 Carper', '90+ Project SC', ['WA', 10, 'Female'], '90+ Project SC Carper'],
  // marks standing at the end of the name: decoration
  ["Black Conshy '16/'17 (G) *", 'FC Delco', ['PA', 10, 'Female'], 'FC Delco Black Conshy'],
  ['MONARCHY FC 2016-2017B >', 'Monarchy FC', ['TX', 10, 'Male'], 'Monarchy FC'],
  ['Torpedoes GU10 Red 1 ~ ~ ~', 'Torpedoes SC', ['NJ', 10, 'Female'], 'Torpedoes SC Red 1'],
  ['GR SPURS 12U*', 'GREEN RIVER SPURS', ['WY', 12, 'Male'], 'GREEN RIVER SPURS'],
  // the club written as its initials, then the age, then the squad's programme: the programme word stays
  ['GSA U11 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  // ways a registration writes the cohort marker between the initials and the programme, as written (‘16, 2016/U11)
  // or as cohortForms reads it
  ['GSA ‘16 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  [
    'GSA 2016/U11 Academy I Green',
    'Global Sports Academy',
    ['ID', 11, 'Female'],
    'Global Sports Academy Academy I Green',
  ],
  ['GSA G2015 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  [
    'GSA 2015/16 Academy I Green',
    'Global Sports Academy',
    ['ID', 11, 'Female'],
    'Global Sports Academy Academy I Green',
  ],
  ['GSA U11G Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  ['GSA U-11 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  ['GSA (U11) Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  [
    'GSA - U11 - Academy I Green',
    'Global Sports Academy',
    ['ID', 11, 'Female'],
    'Global Sports Academy Academy I Green',
  ],
  ['GSA U11_Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  ['GSA GU11 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  ['GSA 11U Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy Academy I Green'],
  ['PSP U12 Premier Blue', 'Pacific Soccer Premier', ['WA', 12, 'Male'], 'Pacific Soccer Premier Premier Blue'],
  ['NSS U12 Select Blue', 'North Sound Select', ['WA', 12, 'Male'], 'North Sound Select Select Blue'],
  // Academy is not skipped as an organisation word inside a club that has no Academy
  [
    'Alabama FC U11B Academy South White',
    'Alabama FC South',
    ['AL', 11, 'Male'],
    'Alabama FC South Academy South White',
  ],
  [
    'Alabama FC U11B Academia South White',
    'Alabama FC South',
    ['AL', 11, 'Male'],
    'Alabama FC South Academia South White',
  ],
  // accented letters across the range; a curly quote standing alone; an end mark the final strip exposes
  ['Hawks U12 _Łódź', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Łódź'],
  ['Müllerø- Hawks U12', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Müllerø Hawks'],
  ['PSC Spurs ‘2011', 'Pittsgrove Soccer Club', ['NJ', 15, 'Male'], 'Pittsgrove SC Spurs'],
  ['Hawks 16/17’ Blue', 'Rush SC', ['TN', 10, 'Male'], 'Rush SC Hawks Blue'],
  ['Hawks ~ U11.', 'Rush SC', ['ID', 11, 'Female'], 'Rush SC Hawks'],
  ['Hawks Premier ~ |', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Premier'],
  ['Hawks ~ , ~', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks'],
];

const ROUND6_RULES_LEAVE_ALONE: Case[] = [
  ['Spirit FC + Bowling', 'Broken Arrow Soccer Club', ['OK', 11, 'Male'], 'Broken Arrow SC Spirit FC + Bowling'],
  ['Claremore SC - Raptors +', 'Claremore SC', ['OK', 11, 'Male'], 'Claremore SC Raptors +'], // only * ~ > end marks go
  ['Cupertino FC Flames Blue**', 'Cupertino FC', ['CA', 12, 'Male'], 'Cupertino FC Flames Blue**'], // glued to the word: part of the name
  ['JUSA Select ~ Oftellie B-2014', 'JUSA', ['TX', 13, 'Male'], 'JUSA Select ~ Oftellie B'], // mid-name
  ['Teton FC U11 Girls • Lund', 'Teton FC', ['ID', 11, 'Female'], 'Teton FC • Lund'], // separators stay
  [
    'Sting CC Academy GU10 | Houliston',
    'Sting Corpus Christi',
    ['TX', 10, 'Female'],
    'Sting Corpus Christi Academy | Houliston',
  ],
  ["Hawks 'N' Roll", 'Rush SC', ['TN', 12, 'Male'], "Rush SC Hawks 'N' Roll"],
  // the second Academy only spells the club again
  ['UFA Academy B2016/17 Premier', 'United Futbol Academy', ['GA', 10, 'Male'], 'United Futbol Academy Premier'],
  ['G2016/2017 Academy', 'Brooklyn United Academy', ['NY', 10, 'Female'], 'Brooklyn United Academy'],
  ['Boys U13 Academy', 'FC-1 Academy', ['NJ', 13, 'Male'], 'FC-1 Academy'], // Boys: not initials
  ['TBU U11 United Blue', 'Tampa Bay United', ['FL', 11, 'Male'], 'Tampa Bay United Blue'], // not a programme
  [
    'GSA U11 Academy Academy Blue',
    'Global Sports Academy',
    ['ID', 11, 'Female'],
    'Global Sports Academy Academy Blue', // only the copy right after the club
  ],
  // Academy is skipped where it is the club's own word (whole, or inside SA)
  ['Chivas Academy LA B2016', 'Chivas Soccer Academy LA', ['CA', 11, 'Male'], 'Chivas SA LA'],
  ['Academy Hawks U12 Blue', 'Hawks Academy', ['TN', 12, 'Male'], 'Hawks Academy Blue'],
  ['Academia Hawks U12 Blue', 'Hawks Academia', ['TN', 12, 'Male'], 'Hawks Academia Blue'],
  // the initials, the marker and the programme word are ASCII letters and digits; the initials are followed by a space
  ['GSA-U11 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy I Green'],
  ['GſA U11 Academy I Green', 'Global Sports Academy', ['ID', 11, 'Female'], 'Global Sports Academy I Green'],
  ['Elite GSE U11 Elİte Green', 'Global Sports Elite', ['ID', 11, 'Female'], 'Global Sports Elite Elİte Green'],
  ['Elite GSE ١١ Elite Green', 'Global Sports Elite', ['ID', 11, 'Female'], 'Global Sports Elite ١١ Elite Green'],
  [
    'GSA Academy I Green 9İGSA U11 Academy',
    'Global Sports Academy',
    ['ID', 11, 'Female'],
    'Global Sports Academy Academy I Green 9İ Academy',
  ],
  [
    'GSA Academy I Green 1GSA U11 Academy',
    'Global Sports Academy',
    ['ID', 11, 'Female'],
    'Global Sports Academy I Green 1GSA Academy', // initials glued to a digit
  ],
];

// ---- the board's age written with a space, and the board's gender letter before a bracketed band
const ROUND7_LEFTOVERS_GO: Case[] = [
  ['Radnor Soccer Club U 10 Girls Premier', 'Radnor Soccer Club', ['PA', 10, 'Female'], 'Radnor SC Premier'],
  ['Whatcom FC Rangers GU 12 Gold', 'Whatcom FC Rangers', ['WA', 12, 'Female'], 'Whatcom FC Rangers Gold'],
  ['Hawks U  12 Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Blue'],
  ['Monroe United - G(16/17)', 'Monroe Township SC', ['NJ', 10, 'Female'], 'Monroe Township SC United'],
  ['Monroe United - B (15/16)', 'Monroe Township SC', ['NJ', 11, 'Male'], 'Monroe Township SC United'],
];

const ROUND7_RULES_LEAVE_ALONE: Case[] = [
  ['Hawks U 11 Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks U 11 Blue'], // another board's age
  ['Hawks Under 12 Blue', 'Rush SC', ['TN', 12, 'Male'], 'Rush SC Hawks Under 12 Blue'],
  ['Hawks - G(16/17)', 'Rush SC', ['TN', 10, 'Male'], 'Rush SC Hawks - G'], // the other gender's letter
  // the multi-age check reads ASCII letters only: a look-alike after a digit is no letter
  ['Hawks U11 / 9ıBlue', 'Rush SC', ['TN', 11, 'Male'], 'Rush SC Hawks U11 / 9ıBlue'],
  ['Hawks U11 / 9ſBlue', 'Rush SC', ['TN', 11, 'Male'], 'Rush SC Hawks U11 / 9ſBlue'],
];

// ---- years: birth years and class years off; club numbers, seasons and other boards' class years stay
const YEARS: [name: string, club: string, board: Board, season: number, want: string][] = [
  ['Chesapeake United SC 2016B Black', 'Chesapeake United SC', ['VA', 12, 'Male'], 2026, 'Chesapeake United SC Black'],
  ['1974 Newark FC White', '1974 Newark FC', ['NJ', 12, 'Male'], 2026, '1974 Newark FC White'],
  [
    'RANGERS Fall 2026',
    'Palo Cedro Youth Soccer Organization',
    ['CA', 12, 'Male'],
    2026,
    'Palo Cedro YS Organization RANGERS Fall 2026',
  ],
  ['Truckee River United FC 2033', 'Truckee River United FC', ['CA', 12, 'Male'], 2026, 'Truckee River United FC'],
  // a season later the U12 class year is 2034, so a bare 2033 is another board's and stays
  ['TRUFC 2033 Boys - U12B', 'Truckee River United FC', ['CA', 12, 'Male'], 2027, 'Truckee River United FC 2033'],
];

// ---- MLS NEXT rows: the main line is today's, character for character; the gray line only when it adds the club
const SYNTHETIC_KITMAN: [name: string, club: string, league: string, flag: boolean][] = [
  ['U15 HD', 'Inter Miami CF', 'MLS_NEXT_HD', false],
  ['U15 HD', 'Inter Miami CF', 'MLS_NEXT_HD', true],
  ['2012 Academy AD', 'Weston FC', 'MLS_NEXT_AD', false],
  ['  Orlando City SC   U15 HD  ', 'Orlando City Soccer Club', 'MLS_NEXT_HD', false],
  ['U15 Boys B2011/12 MLS NEXT AD', 'FC Prime', 'MLS_NEXT_AD', false],
  ['SF Glens SF Glens U15 HD', 'San Francisco Glens', 'MLS_NEXT_HD', false],
  ['Academy U15 AD (Kitman squad 4471)', 'Players Development Academy', 'MLS_NEXT_AD', true],
];
const KITMAN_BOARD: Board = ['FL', 15, 'Male'];

const MLS_NEXT_GRAY_LINE: [name: string, club: string, showClubLine: boolean][] = [
  ['Phoenix Rising FC U14 AD', 'Phoenix Rising FC', false],
  ['RSL Arizona Mesa U14 AD', 'RSL Arizona Mesa', false],
  ['U14 (2013) MLSN', 'FC Tucson Youth Soccer', true],
  ['Plantation FC Rush U14 AD', 'Plantation F.C.', true], // F.C. is not guessed to be FC
];

const LABEL_CASES: [string, Case[]][] = [
  ['development fixes', DEVELOPMENT_FIXES],
  ['structures generalise', STRUCTURES_GENERALISE],
  ['youth kept when it belongs to the squad', YOUTH_KEPT],
  ['weak evidence keeps wording', WEAK_EVIDENCE],
  ['fresh forms', FRESH_FORMS],
  ['fresh rules leave these alone', FRESH_RULES_LEAVE_ALONE],
  ['known limitations left for a person', KNOWN_LIMITATIONS],
  ['roster gender word goes', ROSTER_GENDER_WORD_GOES],
  ['gender word kept in names', GENDER_WORD_KEPT_IN_NAMES],
  ['parsing gaps', PARSING_GAPS],
  ['second pass rules leave these alone', SECOND_PASS_LEAVE_ALONE],
  ['removals leave no punctuation', REMOVALS_LEAVE_NO_PUNCTUATION],
  ['round 5 rules leave these alone', ROUND5_RULES_LEAVE_ALONE],
  ['round 6 leftovers go', ROUND6_LEFTOVERS_GO],
  ['round 6 rules leave these alone', ROUND6_RULES_LEAVE_ALONE],
  ['round 7 leftovers go', ROUND7_LEFTOVERS_GO],
  ['round 7 rules leave these alone', ROUND7_RULES_LEAVE_ALONE],
];

for (const [title, cases] of LABEL_CASES) {
  describe(title, () => {
    it.each(cases)('%s', (name, club, board, want) => {
      expect(fmt(name, club, board).label).toBe(want);
    });
  });
}

describe('girls academy is kept whole', () => {
  it.each(GIRLS_ACADEMY)('%s', (name, want) => {
    expect(fmt(name, 'Elmbrook United', GIRLS_ACADEMY_BOARD).label).toBe(want);
  });
});

describe('markers read whole', () => {
  it.each(MARKERS_READ_WHOLE)('%s', (name, club, board, want, flagged) => {
    const res = fmt(name, club, board);
    expect(res.label).toBe(want);
    expect(res.flags.length > 0).toBe(flagged);
  });
});

describe('other age kept and flagged', () => {
  it.each(OTHER_AGE_FLAGGED)('%s', (name, club, board, want, flagged) => {
    const res = fmt(name, club, board);
    expect(res.label).toBe(want);
    expect(res.flags.length > 0).toBe(flagged);
  });
});

describe('years', () => {
  it.each(YEARS)('%s (season %s)', (name, club, board, season, want) => {
    expect(fmt(name, club, board, { season }).label).toBe(want);
  });
});

describe('kitman main line is todays', () => {
  it.each(SYNTHETIC_KITMAN)('%s', (name, club, league, flag) => {
    const want = name === '  Orlando City SC   U15 HD  ' ? 'Orlando City SC   U15 HD' : name;
    expect(fmt(name, club, KITMAN_BOARD, { league, flag }).label).toBe(want);
  });
});

describe('kitman gray line shown when the name lacks the club', () => {
  it.each(SYNTHETIC_KITMAN)('%s', (name, club, league, flag) => {
    expect(fmt(name, club, KITMAN_BOARD, { league, flag }).showClubLine).toBe(true);
  });
});

describe('mls next gray line rule', () => {
  it.each(MLS_NEXT_GRAY_LINE)('%s', (name, club, showClubLine) => {
    const res = fmt(name, club, ['AZ', 14, 'Male'], { league: 'MLS_NEXT_AD' });
    expect(res.label).toBe(name);
    expect(res.showClubLine).toBe(showClubLine);
  });
});

describe('board context', () => {
  it('shows no gray line for an ordinary row', () => {
    expect(fmt('State U48 FC 12 Elite', 'State 48 FC', ['AZ', 14, 'Male']).showClubLine).toBe(false);
  });

  it('formats a club that writes its number differently in the registration', () => {
    const res = fmt('State U48 FC 12 Elite', 'State 48 FC', ['AZ', 14, 'Male']);
    expect([res.label, res.showClubLine]).toEqual(['State 48 FC 12 Elite', false]);
  });

  it("keeps today's display for a placeholder name, composed from the club", () => {
    const res = fmt('unknown_12345', 'Some FC', ['AZ', 14, 'Male']);
    expect([res.label, res.showClubLine]).toEqual(['Some FC', true]);
    expect(res.label).toBe(teamDisplayName(row('unknown_12345', 'Some FC')));
  });

  it('never throws for a bad board context', () => {
    const bad = [
      { state: 'Arizona', age: 14, gender: 'Male' },
      { state: 'AZ', age: 'U-14', gender: 'Male' },
      { state: 'AZ', age: 14, gender: 'coed' },
    ];
    const results = bad.map((board) => rankingsName(row('X', 'Y'), { ...board, season: 2026 } as never));
    // a state that is not a two-letter code is read as no state; a bad age or gender keeps today's display
    expect(results.map((r) => [r.label, r.showClubLine])).toEqual([
      ['Y X', false],
      ['X', true],
      ['X', true],
    ]);
    expect(results[1].reasons).toEqual(["board age, gender or season not recognised: today's display kept"]);
  });

  it('takes the season as an input: a season later, the board class year moves on', () => {
    const board: Board = ['CA', 12, 'Male'];
    expect(fmt('Truckee River United FC 2033', 'Truckee River United FC', board, { season: 2026 }).label).toBe(
      'Truckee River United FC'
    );
    expect(fmt('Truckee River United FC 2033', 'Truckee River United FC', board, { season: 2027 }).label).toBe(
      'Truckee River United FC 2033'
    );
  });
});

describe('the phone fit estimate behind the short-form rule', () => {
  it('counts lines at 360 px', () => {
    expect(lineCount('Soccer Organization Charlottesville Area Pre-ECNL Blue')).toBe(3);
    expect(lineCount('SOCA Pre-ECNL Blue')).toBe(1);
    expect(lineCount('Escuela Oficial Richmond-Rayados Academy BLANCO')).toBe(2); // breaks after the hyphen
  });
});

describe('reasons', () => {
  it('ends with the words added and removed against today', () => {
    expect(fmt('Chesapeake United SC 2016B Black', 'Chesapeake United SC', ['VA', 12, 'Male']).reasons.at(-1)).toBe(
      'removed: 2016B'
    );
    expect(fmt('1974 Newark FC White', '1974 Newark FC', ['NJ', 12, 'Male']).reasons.at(-1)).toBe('kept as registered');
  });
});

// ---- beyond the Python suite

describe('synthetic MLS NEXT rows', () => {
  it.each(SYNTHETIC_KITMAN)('%s keeps the name exactly', (name, club, league, flag) => {
    const res = fmt(name, club, KITMAN_BOARD, { league, flag });
    expect(res.label).toBe(teamDisplayName(row(name, club, { league, flag })));
    expect(res.isProtected).toBe(true);
    expect(res.flags).toEqual([]);
  });

  it.each(SYNTHETIC_KITMAN)('%s shows the club line', (name, club, league, flag) => {
    expect(fmt(name, club, KITMAN_BOARD, { league, flag }).showClubLine).toBe(true);
  });
});

describe('a row with no state', () => {
  const cohort = (state: string | null) => ({ state, age: 12, gender: 'Male' as const, season: 2026 });

  it.each([null, ''])('formats without throwing, as with the own state where the state plays no role (%j)', (state) => {
    const r = row('Loudoun Soccer 2015B White', 'Loudoun Soccer Club');
    expect(rankingsName(r, cohort(state)).label).toBe('Loudoun SC White');
    expect(rankingsName(r, cohort(state))).toEqual(rankingsName(r, cohort('VA')));
  });

  it.each([null, ''])('builds no pattern from the empty state, so "()" is not read as one (%j)', (state) => {
    // the "()" reaches the line, where it goes as punctuation rather than as a state code
    const falcons = rankingsName(row('2014 Red', 'Falcons ()'), cohort(state));
    expect(falcons.label).toBe('Falcons Red');
    expect(falcons.reasons).toContain('punctuation left by removals tidied');
    expect(rankingsName(row('Falcons () 2014 Red', 'Falcons -'), cohort(state)).label).toBe('Falcons - Red');
  });

  it('keeps a stored "(ST)" that only the state would remove', () => {
    const r = row('Southeast 2013 Black', 'Next Level Soccer (AZ)');
    const az = { state: 'AZ', age: 14, gender: 'Male' as const, season: 2026 };
    expect(rankingsName(r, az).label).toBe('Next Level Soccer Southeast Black');
    expect(rankingsName(r, { ...az, state: null }).label).toBe('Next Level Soccer (AZ) Southeast Black');
  });
});

describe('invalid board age or gender', () => {
  it.each([
    [Number.NaN, 'Male'],
    [14.5, 'Male'],
    [14, ''],
  ])("keeps today's display with the club line (age %s, gender %j)", (age, gender) => {
    const res = rankingsName(row('  Rockets 2013 Blue ', 'Rockets FC'), {
      state: 'AZ',
      age,
      gender: gender as never,
      season: 2026,
    });
    expect(res).toEqual({
      label: 'Rockets 2013 Blue',
      showClubLine: true,
      isProtected: false,
      reasons: ["board age, gender or season not recognised: today's display kept"],
      flags: [],
    });
  });
});

describe('clubInLine', () => {
  it('finds the whole club as a run of words, ignoring case', () => {
    expect(clubInLine('Phoenix Rising FC U14 AD', 'Phoenix Rising FC')).toBe(true);
    expect(clubInLine('ATLÉTICO Madrid U12', 'Atlético Madrid')).toBe(true);
  });

  it('needs whole words and every word of the club', () => {
    expect(clubInLine('Phoenix Rising FC2', 'Phoenix Rising FC')).toBe(false);
    expect(clubInLine('Plantation FC Rush U14 AD', 'Plantation F.C.')).toBe(false);
    expect(clubInLine('Rising Phoenix FC', 'Phoenix Rising FC')).toBe(false);
  });

  it('is false without a club', () => {
    expect(clubInLine('Any Team', null)).toBe(false);
    expect(clubInLine('Any Team', '')).toBe(false);
  });
});

// ---- programme words: the Python programme check's detector, applied to every regression case above that has one.
// Python also ignores the words of compact(club); compact only adds FC, SC, SA and YS, none of them a programme word.
const PROGRAMME = new Set(
  (
    'ecnl rl npl dpl ga edp nal n1 n2 nl nl1 nl2 mls next ea da aspire academy premier elite select classic copa ' +
    'showcase national regional pre dev development reserve reserves super usys ysl pdl scdsl sccl tsl pl cl hd ad ' +
    'rec travel challenge championship platinum gold silver bronze'
  ).split(' ')
);
const GIRLS_ACADEMY_PHRASE = /girls?[\s_-]+academy/i;
const lowerWords = (s: string) => s.toLowerCase().match(/[a-z0-9]+/g) ?? [];

function programmeWordsLost(registration: string, label: string, club: string): string[] {
  const kept = new Set([...lowerWords(label), ...lowerWords(club)]);
  const lost = [...new Set(lowerWords(registration).filter((w) => PROGRAMME.has(w) && !kept.has(w)))].sort();
  if (GIRLS_ACADEMY_PHRASE.test(registration) && !GIRLS_ACADEMY_PHRASE.test(label)) lost.push('GIRLS ACADEMY');
  return lost;
}

const hasProgramme = (name: string) =>
  lowerWords(name).some((w) => PROGRAMME.has(w)) || GIRLS_ACADEMY_PHRASE.test(name);

const ALL_ORDINARY: [string, string, Board][] = [
  ...LABEL_CASES.flatMap(([, cases]) =>
    cases.map(([name, club, board]) => [name, club, board] as [string, string, Board])
  ),
  ...GIRLS_ACADEMY.map(([name]) => [name, 'Elmbrook United', GIRLS_ACADEMY_BOARD] as [string, string, Board]),
  ...MARKERS_READ_WHOLE.map(([name, club, board]) => [name, club, board] as [string, string, Board]),
  ...OTHER_AGE_FLAGGED.map(([name, club, board]) => [name, club, board] as [string, string, Board]),
  ...YEARS.map(([name, club, board]) => [name, club, board] as [string, string, Board]),
];

describe('programme words survive formatting', () => {
  const withProgramme = ALL_ORDINARY.filter(([name]) => hasProgramme(name));

  it('covers every ordinary case, and every one with a programme word', () => {
    expect(ALL_ORDINARY.length).toBe(212);
    expect(withProgramme.length).toBe(73);
  });

  it.each(withProgramme)('%s', (name, club, board) => {
    expect(programmeWordsLost(name, fmt(name, club, board).label, club)).toEqual([]);
  });

  it('catches a lost programme word', () => {
    expect(programmeWordsLost('Rapids ECNL RL Blue', 'Rapids Blue', 'Rapids SC')).toEqual(['ecnl', 'rl']);
    expect(programmeWordsLost('U12 Girls Academy', 'Elmbrook United Girls', '')).toEqual(['academy', 'GIRLS ACADEMY']);
  });
});

describe('names that would hold up the board', () => {
  const board: Board = ['AZ', 12, 'Male'];

  it("keeps today's display for a run of repeated organisation words instead of trying every alignment", () => {
    const fcs = Array(10).fill('FC').join(' ');

    const name = fmt(`${fcs} Red`, fcs, board);

    expect(name.label).toBe(`${fcs} Red`);
    expect(name.reasons).toEqual(["formatter error: today's display kept"]);
  });

  it('leaves the club search room for a real club spelled out over several words', () => {
    expect(fmt('FC Tucson Youth Soccer 2014 Blue', 'FC Tucson Youth Soccer Club', board).label).toBe(
      'FC Tucson Youth SC Blue'
    );
  });

  it('checks a club of many state-code words for its initials without spelling out every combination', () => {
    const club = 'AL AK AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO';
    const started = performance.now();

    const name = fmt(`${club} XY Blue`, club, board);

    expect(performance.now() - started).toBeLessThan(300);
    expect(name.label).toBe(`${club} XY Blue`);
    expect(name.reasons).toEqual(['kept as registered']);
  });

  it("keeps today's display for a registration or club longer than any real one", () => {
    const longClub = `Zeta${String.fromCharCode(0xa0).repeat(3000)}X`;
    const longTeam = Array(1000).fill('Blue').join(' ');
    const tooLong = ["name longer than any registration: today's display kept"];

    expect(fmt('Zeta Blue', longClub, board)).toMatchObject({ label: 'Zeta Blue', reasons: tooLong });
    expect(fmt(longTeam, 'Mesa Storm', board)).toMatchObject({ label: longTeam, reasons: tooLong });
  });
});

describe('a browser without regex lookbehind', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("loads, and keeps today's display for every call the board makes", async () => {
    stubRegExpWithoutLookbehind();
    vi.resetModules();
    const formatter = await import('./rankingsDisplayName');
    const boardName = await import('./rankingsBoardName');
    const team = makeRankingRow({ team_name: 'Mesa Storm 2014 Blue', club_name: 'Mesa Storm', age: 12 });

    const name = formatter.rankingsName(row('Mesa Storm 2014 Blue', 'Mesa Storm'), {
      state: 'AZ',
      age: 12,
      gender: 'Male',
      season: 2026,
    });
    const inLine = formatter.clubInLine('Mesa Storm 2014 Blue', 'Mesa Storm');
    const shown = boardName.boardTeamName(team).label;
    const beside = boardName.clubBesideName(team);
    const found = boardName.boardRowMatches(team, boardName.searchTokens('mesa storm 2014'));
    vi.unstubAllGlobals();

    expect(name).toEqual({
      label: 'Mesa Storm 2014 Blue',
      showClubLine: true,
      isProtected: false,
      reasons: ["this browser cannot run the naming patterns: today's display kept"],
      flags: [],
    });
    expect([inLine, shown, beside, found]).toEqual([true, 'Mesa Storm 2014 Blue', null, true]);
  });

  it('writes no lookbehind into a regex literal, which Safari before 16.4 cannot parse at all', () => {
    for (const file of ['rankingsDisplayName.ts', 'rankingsBoardName.ts']) {
      const source = ts.createSourceFile(
        file,
        readFileSync(path.join(__dirname, file), 'utf8'),
        ts.ScriptTarget.Latest
      );
      const literals: string[] = [];
      const visit = (node: ts.Node) => {
        if (node.kind === ts.SyntaxKind.RegularExpressionLiteral) literals.push(node.getText(source));
        ts.forEachChild(node, visit);
      };
      visit(source);

      expect(literals.length).toBeGreaterThan(0);
      expect(literals.filter((literal) => /\(\?<[=!]/.test(literal))).toEqual([]);
    }
  });
});

describe('club short forms', () => {
  it('writes only short forms the site search can spell out again', () => {
    expect(CLUB_SHORT_FORMS.length).toBeGreaterThan(0);
    for (const short of CLUB_SHORT_FORMS) {
      expect(shortFormReadings([short.toLowerCase()]), short).not.toEqual([]);
    }
  });
});
