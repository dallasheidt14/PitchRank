// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { goalBaselines, createGoalStudy, supportedGenderRate } from './compareGoalStudy';
import { formulaSyntheticCases, SYNTHETIC_CLOCK } from './compareFormulaCases';
import { createFormulaRuntime } from './compareFormulaResearch';

describe('age and gender goal study', () => {
  it('uses goals per team, pools mixed matchups and handles the oldest board', () => {
    const a = { age: 10, gender: 'M' } as const;
    const b = { age: 10, gender: 'F' } as const;
    expect(goalBaselines(10, a, a).stratified).toBeCloseTo(476105 / (2 * 72469), 10);
    expect(goalBaselines(10, b, b).stratified).toBeCloseTo(208220 / (2 * 39026), 10);
    expect(goalBaselines(10, a, b)).toEqual(goalBaselines(10, b, a));
    expect(goalBaselines(11, a, { ...a, age: 11 }).source).toBe('pooled_age');
    expect(supportedGenderRate({ games: 99, perTeam: 3 })).toBeNull();
    expect(supportedGenderRate({ games: 100, perTeam: 3 })).toBe(3);
    expect(goalBaselines(null, { ...a, age: null }, b).source).toBe('pooled_overall');
    expect(goalBaselines(18, { ...a, age: 19 }, { ...a, age: 19 }).source).toBe('age_gender');
  });

  it('replays the frozen default when the deployed asset is empty and rejects a changed baseline', async () => {
    const calibration = { ageGroups: {}, outcome: null, probability: null, margin: null, confidence: null };
    const ctx = formulaSyntheticCases(calibration)[0];
    const baseline = (await createFormulaRuntime(calibration, process.cwd())).run(ctx, SYNTHETIC_CLOCK).prediction;
    const predict = await createGoalStudy(calibration, process.cwd());
    const result = predict(ctx, SYNTHETIC_CLOCK, baseline);
    expect(result.baselineSource).toBe('default');
    expect(result.arms.current).toEqual(baseline);
    expect(result.arms.ageGender.expectedGoals).not.toEqual(baseline.expectedGoals);
    expect(() => predict(ctx, SYNTHETIC_CLOCK, { ...baseline, expectedMargin: 999 })).toThrow(
      'Frozen baseline replay failed'
    );
  });
});
