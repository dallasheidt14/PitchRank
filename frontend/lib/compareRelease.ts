import { buildMatchPredictionWithShadowContext as baseline } from './matchPredictionService';
import { buildMatchPredictionWithShadowContext as calibrated } from './compareLiveService.generated';
import { youngGoalsEnabled } from './compareReleaseVersion';

export const buildLiveCompare: typeof baseline = (...args) => (youngGoalsEnabled() ? calibrated : baseline)(...args);
