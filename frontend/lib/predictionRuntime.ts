/** Public configuration only: no teams, histories, users or credentials. */
import { MATCH_PREDICTION_VERSION } from './matchPredictionService';
import { matchCalibrationSnapshot, predictMatch, warmMatchPredictorCalibration } from './matchPredictor';
import * as live from './compareLivePredictor.generated';
import { RELEASE_VERSION, youngGoalsEnabled } from './compareReleaseVersion';
import { compareGoalCalibration as table } from './compareGoalRates';
import { createHash } from 'node:crypto';
import { stableJson } from './canonicalJson';
import type { TeamWithRanking } from './types';

export async function predictionRuntime(profile: 'live' | 'registered-v8') {
  const enabled = profile === 'live' && youngGoalsEnabled();
  const model = enabled ? live : { predictMatch, matchCalibrationSnapshot, warmMatchPredictorCalibration };
  await model.warmMatchPredictorCalibration();
  const calibration = model.matchCalibrationSnapshot();
  const cohorts = enabled
    ? ([
        [10, 'M'],
        [11, 'M'],
        [11, 'F'],
        [10, 'F'],
        [12, 'M'],
        [12, 'F'],
        [19, 'M'],
      ] as const)
    : ([
        [10, 'M'],
        [12, 'M'],
        [19, 'M'],
      ] as const);
  const probes = cohorts.flatMap(([age, gender]) =>
    [0, 0.02, 0.3].map((gap) => {
      const teamA = {
        team_id_master: '11111111-1111-4111-8111-111111111111',
        team_name: 'Runtime probe A',
        age,
        gender,
        power_score_final: 0.5 + gap,
        sos_norm: 0.6,
        offense_norm: 0.6,
        defense_norm: 0.5,
        glicko_rating: 1500 + gap * 500,
        glicko_rd: 100,
        wins: 8,
        losses: 4,
        draws: 2,
        games_played: 14,
      } as TeamWithRanking;
      const teamB = {
        ...teamA,
        team_id_master: '22222222-2222-4222-8222-222222222222',
        team_name: 'Runtime probe B',
        power_score_final: 0.5,
        glicko_rating: 1500,
      };
      return { teamA, teamB, prediction: model.predictMatch(teamA, teamB, []) };
    })
  );
  return {
    schema_version: 1 as const,
    predictor_version: enabled ? RELEASE_VERSION : MATCH_PREDICTION_VERSION,
    ...(enabled ? { goal_calibration_sha256: createHash('sha256').update(stableJson(table)).digest('hex') } : {}),
    deployment_revision: process.env.VERCEL_GIT_COMMIT_SHA ?? null,
    observed_at: new Date().toISOString(),
    calibration,
    probes,
  };
}
export type PredictionRuntime = Awaited<ReturnType<typeof predictionRuntime>>;
