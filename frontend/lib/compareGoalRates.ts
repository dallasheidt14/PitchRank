import asset from './compareGoalCalibration.json';
import type { TeamWithRanking } from './types';

type Team = { age: TeamWithRanking['age']; gender: TeamWithRanking['gender'] | null };
// The production JSON bundler can round stored decimals by one ULP. Integer counts
// survive packaging exactly and reproduce the registered goals-per-team rates.
export function tableFromGoalCounts(source: typeof asset) {
  const table = structuredClone(source);
  for (const cell of [table.overall, ...Object.values(table.ages).flatMap((row) => Object.values(row))]) {
    cell.perTeam = cell.goals / (2 * cell.games);
  }
  return table;
}
export const compareGoalCalibration = tableFromGoalCounts(asset);
type AgeKey = keyof typeof asset.ages;
const boardAge = (age: number | null) => (age === 18 || age === 20 ? 19 : age);
// A small historical cell uses the pooled prior for its age.
export const supportedGenderRate = (cell: { games: number; perTeam: number } | null) =>
  cell && cell.games >= 100 ? cell.perTeam : null;

export function goalBaselines(effectiveAge: number | null, a: Team, b: Team) {
  const age = boardAge(effectiveAge);
  const row = compareGoalCalibration.ages[`u${age}` as AgeKey];
  const pooled = row?.pooled.perTeam ?? compareGoalCalibration.overall.perTeam;
  const gender = a.gender === b.gender && (a.gender === 'M' || a.gender === 'F') ? a.gender : null;
  const singleAge = age !== null && boardAge(a.age ?? null) === age && boardAge(b.age ?? null) === age;
  const group = row && singleAge && gender ? row[gender === 'M' ? 'Male' : 'Female'] : null;
  const stratified = supportedGenderRate(group);
  return {
    age,
    gender,
    pooled,
    stratified: stratified ?? pooled,
    source: stratified !== null ? 'age_gender' : row ? 'pooled_age' : 'pooled_overall',
  };
}

export function releasedGoalRate(age: number | null, a: Team, b: Team) {
  if (!((age === 10 && a.gender === 'M') || age === 11)) return undefined;
  const rate = goalBaselines(age, a, b);
  return rate.source === 'age_gender' ? rate.stratified : undefined;
}
