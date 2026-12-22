// Replays two versions of public-demo/lib/grid.ts against neso-actuals.txt.
// Usage, from the repository root with Node 22:
//   git show f4ed9b2:public-demo/lib/grid.ts > /tmp/grid_1_0_0.mts
//   node --experimental-strip-types docs/evidence/public-demo-2026-12-22/replay.mts /tmp/grid_1_0_0.mts public-demo/lib/grid.ts
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {isDeepStrictEqual} from 'node:util';

type Row = {from: string; to: string; intensity: {actual: number | null}};
type Result = {slots: unknown; fallback_slots?: number; oldest_observation_days?: number} | null;
type Rule = (rows: Row[], origin: number, fetched: number) => NonNullable<Result>;
const load = async (file: string) => (await import(pathToFileURL(resolve(file)).href)).forecastFromRows as Rule;
const published = await load(process.argv[2]), revised = await load(process.argv[3]);

const HALF = 1_800_000, DAY = 86_400_000, START = Date.parse('2026-11-30T00:00:00Z');
const at = (text: string) => Date.parse(text + ':00Z');
const label = (time: number) => new Date(time).toISOString().slice(0, 16) + 'Z';
const series = readFileSync(resolve(import.meta.dirname, 'neso-actuals.txt'), 'utf8')
  .split('\n').filter(line => line && !line.startsWith('#')).join(',').split(',');
const measured = series.length;
// For the look-ahead only: assume NESO returns every half-hour after the last measured one.
for (let time = START + measured * HALF; time < at('2027-01-08T00:00'); time += HALF) series.push('100');
const byEnd = new Map<number, Row>();
series.forEach((value, i) => {
  if (value === 'x') return;
  const from = START + i * HALF;
  byEnd.set(from + HALF, {from: new Date(from).toISOString(), to: new Date(from + HALF).toISOString(),
    intensity: {actual: value === 'n' ? null : Number(value)}});
});
// A request for [origin - days, origin - 2 h] returns the half-hours that end inside that range.
const run = (rule: Rule, origin: number, days: number): Result => {
  const rows: Row[] = [];
  for (let end = origin - days * DAY; end <= origin - 2 * 3_600_000; end += HALF) if (byEnd.has(end)) rows.push(byEnd.get(end)!);
  try { return rule(rows, origin, origin); } catch { return null; }
};
const now = at('2026-12-22T17:00');

let returned = 0, unavailable = 0, identical = 0, firstUnavailable = 0;
const returnedLater: string[] = [];
for (let origin = at('2026-12-09T00:00'); origin <= now; origin += HALF) {
  const old = run(published, origin, 9);
  if (!old) { unavailable++; firstUnavailable ||= origin; continue; }
  returned++;
  if (firstUnavailable) returnedLater.push(label(origin));
  if (isDeepStrictEqual(run(revised, origin, 14)?.slots, old.slots)) identical++;
}
console.log(`published, origins 2026-12-09T00:00Z to ${label(now)}: returned ${returned}, unavailable ${unavailable}`);
console.log(`published, first unavailable origin ${label(firstUnavailable)}; returned afterwards only at ${returnedLater.join(' ')}`);
console.log(`revised, identical slots at ${identical} of the ${returned} origins where the published version returned`);

let served = 0, failed = 0, withFallback = 0, oldest = 0;
for (let origin = at('2026-12-14T00:00'); origin <= now; origin += HALF) {
  const result = run(revised, origin, 14);
  if (!result) { failed++; continue; }
  served++;
  if (result.fallback_slots! > 0) withFallback++;
  oldest = Math.max(oldest, result.oldest_observation_days!);
}
console.log(`revised, origins 2026-12-14T00:00Z to ${label(now)}: returned ${served}, unavailable ${failed}, with fallback ${withFallback}, oldest value ${oldest} days`);

const current = run(revised, now, 14)!;
const carbon = (current.slots as {carbon: number}[]).map(slot => slot.carbon);
console.log(`revised at ${label(now)}: ${carbon.length} slots, fallback_slots ${current.fallback_slots}, oldest_observation_days ${current.oldest_observation_days}, ` +
  `${Math.min(...carbon).toFixed(1)} to ${Math.max(...carbon).toFixed(1)} gCO2/kWh`);

let lastUnavailable = 0, lastFallback = 0, oldestLater = 0, revisedFailures = 0;
for (let origin = now + HALF; origin < at('2027-01-07T00:00'); origin += HALF) {
  if (!run(published, origin, 9)) lastUnavailable = origin;
  const result = run(revised, origin, 14);
  if (!result) { revisedFailures++; continue; }
  if (result.fallback_slots! > 0) lastFallback = origin;
  oldestLater = Math.max(oldestLater, result.oldest_observation_days!);
}
console.log(`if no further gap: published unavailable until origin ${label(lastUnavailable)}, returns from ${label(lastUnavailable + HALF)}`);
console.log(`if no further gap: revised unavailable at ${revisedFailures} later origins, uses a fallback until origin ${label(lastFallback)}, oldest value ${oldestLater} days`);
