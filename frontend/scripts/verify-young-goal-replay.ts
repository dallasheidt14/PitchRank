/** Exercise the same statically bundled predictor as the Compare API on pregame inputs. */
import assert from 'node:assert/strict';
import { createReadStream } from 'node:fs';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createInterface } from 'node:readline';
import { createHash } from 'node:crypto';
import table from '../lib/compareGoalCalibration.json';
import { mock } from 'node:test';
import { releasedGoalRate } from '../lib/compareGoalRates';
import { PREDICTOR_CALIBRATION_FILES } from '../lib/predictionSourceInventory';
import { RELEASE_VERSION } from '../lib/compareReleaseVersion';
import { stableJson } from '../lib/canonicalJson';

// Frozen JSON crosses JS and PostgreSQL runtimes. Keep the study's 1e-12 numeric tolerance.
function verifyPrediction(actual: unknown, expected: unknown, field = 'prediction'): void {
  if (typeof actual === 'number' && typeof expected === 'number') {
    assert.ok(Math.abs(actual - expected) <= 1e-12, field + ' differs by ' + (actual - expected));
  } else if (actual && expected && typeof actual === 'object' && typeof expected === 'object') {
    assert.deepEqual(Object.keys(actual).sort(), Object.keys(expected).sort(), field);
    for (const key of Object.keys(actual))
      verifyPrediction(Reflect.get(actual, key), Reflect.get(expected, key), field + '.' + key);
  } else {
    assert.equal(actual, expected, field);
  }
}

async function main() {
  process.env.TZ = 'UTC';
  const capture = process.argv[2] === '--capture';
  const [input, expected, runtimeFile] = process.argv.slice(capture ? 3 : 2).map((file) => path.resolve(file));
  const pairs = new Map();
  if (!capture) {
    for await (const line of createInterface({ input: createReadStream(expected), crlfDelay: Infinity })) {
      const row = JSON.parse(line);
      assert.ok(!pairs.has(row.id));
      pairs.set(row.id, row);
    }
    assert.ok(pairs.size > 0);
  }
  const profile = runtimeFile ? JSON.parse(await readFile(runtimeFile, 'utf8')) : null;
  if (capture) assert.ok(profile);
  const receipts = [];
  const ids = new Set<string>();
  const original = process.cwd();
  const temp = await mkdtemp(path.join(tmpdir(), 'compare-release-replay-'));
  let active!: typeof import('../lib/compareLivePredictor.generated');
  let baseline!: typeof import('../lib/matchPredictor');
  let calibration: string | undefined;
  let eligible = 0;

  try {
    process.chdir(temp);
    mock.timers.enable({ apis: ['Date'], now: 0 });
    for await (const line of createInterface({ input: createReadStream(input), crlfDelay: Infinity })) {
      const r = JSON.parse(line);
      const saved = pairs.get(r.id);
      assert.ok(!ids.has(r.id) && r.time.slice(0, 10) < r.day);
      ids.add(r.id);
      if (!capture) assert.ok(saved && r.day === saved.day && r.time === saved.time);
      pairs.delete(r.id);
      const c = r.context;
      if (calibration === undefined) {
        calibration = stableJson(c.calibration);
        const dir = path.join(temp, 'public/data/calibration');
        await mkdir(dir, { recursive: true });
        for (const [key, filename] of Object.entries(PREDICTOR_CALIBRATION_FILES))
          await writeFile(path.join(dir, filename), JSON.stringify(c.calibration[key]));
        [active, baseline] = await Promise.all([
          import('../lib/compareLivePredictor.generated'),
          import('../lib/matchPredictor'),
        ]);
        await Promise.all([active.warmMatchPredictorCalibration(), baseline.warmMatchPredictorCalibration()]);
        assert.equal(stableJson(active.matchCalibrationSnapshot()), calibration);
        if (profile) {
          assert.equal(profile.predictor_version, RELEASE_VERSION);
          assert.equal(stableJson(profile.calibration), calibration);
          assert.equal(profile.goal_calibration_sha256, createHash('sha256').update(stableJson(table)).digest('hex'));
          mock.timers.setTime(Date.parse(profile.observed_at));
          assert.equal(profile.probes.length, 21);
          for (const probe of profile.probes)
            verifyPrediction(active.predictMatch(probe.teamA, probe.teamB, []), probe.prediction);
        }
      }
      assert.equal(stableJson(c.calibration), calibration);
      mock.timers.setTime(Date.parse(r.time));
      const a = c.teamAInput,
        b = c.teamBInput,
        history = c.frozenEvidence.games;
      const applies = releasedGoalRate(a.age, a, b) !== undefined;
      const originalPrediction = baseline.predictMatch(a, b, history);
      verifyPrediction(originalPrediction, r.prediction);
      const prediction = active.predictMatch(a, b, history);
      if (capture) {
        if (!applies) verifyPrediction(prediction, originalPrediction);
        receipts.push({
          id: r.id,
          source: r.source,
          day: r.day,
          inputTime: r.time,
          age: a.age,
          gender: a.gender,
          adjusted: applies,
          previous: originalPrediction,
          released: prediction,
        });
      } else {
        verifyPrediction(originalPrediction, saved.arms.current);
        verifyPrediction(prediction, applies ? saved.arms.ageGender : originalPrediction);
      }
      if (applies) eligible++;
    }
    assert.equal(pairs.size, 0);
    if (capture) await writeFile(expected, JSON.stringify(receipts), { flag: 'wx' });
    const games = ids.size;
    console.log(JSON.stringify({ games, eligible, baseline: games - eligible, rollbackVerified: games }));
  } finally {
    mock.timers.reset();
    process.chdir(original);
    await rm(temp, { recursive: true, force: true });
  }
}
main().catch((err) => {
  console.error('Compare release replay failed:', err.message?.slice(0, 240));
  process.exitCode = 1;
});
