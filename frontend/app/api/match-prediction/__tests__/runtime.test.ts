// @vitest-environment node
import { expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { GET } from '../route';
vi.mock('@/lib/calibrationLoader.ts', () => ({ loadCalibrationJson: async () => null }));

it('reports effective fallback settings with synthetic probes and no private data', async () => {
  vi.stubEnv('VERCEL_GIT_COMMIT_SHA', 'a'.repeat(40));
  const response = await GET(new NextRequest('https://example.org/api/match-prediction'));
  expect(response.headers.get('cache-control')).toBe('no-store');
  const body = await response.json();
  expect(body.calibration).toEqual({ ageGroups: {}, probability: null, margin: null, outcome: null, confidence: null });
  expect(body.probes).toHaveLength(21);
  expect(body.probes[0].prediction.winProbabilityA).toBeGreaterThan(0);
  expect(new Set(body.probes.map((p: { teamA: { team_id_master: string } }) => p.teamA.team_id_master)).size).toBe(1);
  expect(Object.keys(body).sort()).toEqual([
    'calibration',
    'deployment_revision',
    'goal_calibration_sha256',
    'observed_at',
    'predictor_version',
    'probes',
    'schema_version',
  ]);
  vi.unstubAllEnvs();
});

it('serves the registered baseline independently of the live release and restores it on rollback', async () => {
  const request = (suffix = '') => new NextRequest('https://example.org/api/match-prediction' + suffix);
  const baseline = await (await GET(request('?model=registered-v8'))).json();
  const live = await (await GET(request())).json();
  expect(baseline.probes).toHaveLength(9);
  expect(live.predictor_version).toBe('compare_young_goals_v1');
  expect(live.probes[0].prediction.expectedGoals).not.toEqual(baseline.probes[0].prediction.expectedGoals);
  vi.stubEnv('COMPARE_YOUNG_GOALS_ENABLED', 'false');
  try {
    const rollback = await (await GET(request())).json();
    expect(rollback.predictor_version).toBe(baseline.predictor_version);
    expect(rollback.probes).toEqual(baseline.probes);
  } finally {
    vi.unstubAllEnvs();
  }
});
