import table from './compareGoalCalibration.json';
import { createFormulaRuntime, formulaDigest } from './compareFormulaResearch';
import type { MatchPredictionShadowContext } from './matchPredictionService';
import type { MatchPrediction } from './matchPredictor';

type Team = Pick<MatchPredictionShadowContext['teamAInput'], 'age' | 'gender'>;
type Calibration = NonNullable<MatchPredictionShadowContext['calibration']>;
type AgeKey = keyof typeof table.ages;
const boardAge = (age: number | null) => (age === 18 || age === 20 ? 19 : age);
// A small historical cell uses the pooled prior for its age.
export const supportedGenderRate = (cell: { games: number; perTeam: number } | null) =>
  cell && cell.games >= 100 ? cell.perTeam : null;

export function goalBaselines(effectiveAge: number | null, a: Team, b: Team) {
  const age = boardAge(effectiveAge);
  const row = table.ages[`u${age}` as AgeKey];
  const pooled = row?.pooled.perTeam ?? table.overall.perTeam;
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

export async function createGoalStudy(calibration: Calibration, root: string) {
  const runtime = await createFormulaRuntime(calibration, root, { traceGoalBaseline: true });
  return (context: MatchPredictionShadowContext, time: string, frozen: MatchPrediction) => {
    const original = runtime.run(context, time, {}, frozen);
    const lookup = goalBaselines(original.trace.effectiveAge ?? null, context.teamAInput, context.teamBInput);
    const pooled = runtime.run(context, time, { goalsPerTeam: lookup.pooled }, frozen);
    const byGender =
      lookup.pooled === lookup.stratified
        ? pooled
        : runtime.run(context, time, { goalsPerTeam: lookup.stratified }, frozen);
    return {
      lookup,
      baselineGoalsPerTeam: original.trace.goalsPerTeam,
      baselineSource: !original.trace.effectiveAge
        ? 'unknown_age'
        : calibration.ageGroups?.[`u${original.trace.effectiveAge}`]?.avg_goals
          ? 'asset'
          : 'default',
      calibrationHash: formulaDigest(table),
      receipt: original.receipt,
      arms: { current: original.prediction, pooled: pooled.prediction, ageGender: byGender.prediction },
    };
  };
}
