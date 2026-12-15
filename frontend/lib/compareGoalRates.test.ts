import { describe, expect, it } from 'vitest';
import table from './compareGoalCalibration.json';
import { releasedGoalRate, tableFromGoalCounts } from './compareGoalRates';

describe('released Compare goal rates', () => {
  it('restores the exact registered table from bundled integer counts', () => {
    const bundled = structuredClone(table);
    bundled.ages.u11.pooled.perTeam -= 2 * Number.EPSILON;
    bundled.ages.u14.Male.perTeam += 2 * Number.EPSILON;
    expect(bundled).not.toEqual(table);
    expect(tableFromGoalCounts(bundled)).toEqual(table);
  });
  it.each([
    [10, 'M', table.ages.u10.Male.perTeam],
    [11, 'M', table.ages.u11.Male.perTeam],
    [11, 'F', table.ages.u11.Female.perTeam],
    [10, 'F', undefined],
    [12, 'M', undefined],
    [12, 'F', undefined],
    [14, 'M', undefined],
  ] as const)('selects U%i %s', (age, gender, expected) => {
    const team = { age, gender };
    expect(releasedGoalRate(age, team, team)).toBe(expected);
  });
  it('requires known matching ages and genders for both teams', () => {
    const a = { age: 11, gender: 'F' } as const;
    for (const b of [
      { age: null, gender: 'F' },
      { age: 10, gender: 'F' },
      { age: 11, gender: 'M' },
      { age: 11, gender: null },
    ] as const) {
      expect(releasedGoalRate(11, a, b)).toBeUndefined();
      expect(releasedGoalRate(11, b, a)).toBeUndefined();
    }
  });
});
