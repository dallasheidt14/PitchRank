import table from './compareGoalCalibration.json';
import { createFormulaRuntime, formulaDigest } from './compareFormulaResearch';
import type { MatchPredictionShadowContext } from './matchPredictionService';
import type { MatchPrediction } from './matchPredictor';

import { goalBaselines } from './compareGoalRates';
export { goalBaselines, supportedGenderRate } from './compareGoalRates';

type Calibration = NonNullable<MatchPredictionShadowContext['calibration']>;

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
