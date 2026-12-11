import { createReadStream, createWriteStream } from 'node:fs';
import { rename, unlink } from 'node:fs/promises';
import { once } from 'node:events';
import { finished } from 'node:stream/promises';
import { randomUUID } from 'node:crypto';
import { createInterface } from 'node:readline';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createGoalStudy } from '../lib/compareGoalStudy';
import { formulaDigest } from '../lib/compareFormulaResearch';

async function main() {
  const [input, output] = process.argv.slice(2);
  if (!input || !output || path.resolve(input) === path.resolve(output))
    throw new Error('Specify distinct input and output NDJSON files');
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
  const runtimes = new Map<string, Awaited<ReturnType<typeof createGoalStudy>>>();
  const seen = new Set<string>();
  const temporary = output + '.' + randomUUID() + '.tmp';
  const writer = createWriteStream(temporary, { flags: 'wx', mode: 0o600 });
  try {
    for await (const line of createInterface({ input: createReadStream(input), crlfDelay: Infinity })) {
      const row = JSON.parse(line);
      if (!row.id || seen.has(row.id) || !row.prediction || !(new Date(row.time).toISOString().slice(0, 10) < row.day))
        throw new Error('Invalid, duplicate or late forecast');
      seen.add(row.id);
      const key = formulaDigest(row.context.calibration);
      let runtime = runtimes.get(key);
      if (!runtime) {
        runtime = await createGoalStudy(row.context.calibration, root);
        runtimes.set(key, runtime);
      }
      const result = runtime(row.context, row.time, row.prediction);
      const item = { id: row.id, day: row.day, group: row.group, time: row.time, ...result };
      if (!writer.write(JSON.stringify(item) + '\n')) await once(writer, 'drain');
    }
    writer.end();
    await finished(writer);
    await rename(temporary, output);
    console.log('Verified input and wrote paired forecasts for', seen.size, 'games');
  } catch (error) {
    writer.destroy();
    await finished(writer).catch(() => {});
    await unlink(temporary).catch(() => {});
    throw error;
  }
}

main().catch((error: Error) => {
  console.error(error.message);
  process.exitCode = 1;
});
