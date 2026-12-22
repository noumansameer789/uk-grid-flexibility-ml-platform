# Public demo availability and look-back change, 22 December 2026

Observed and prepared by Claude (Anthropic) working for Nouman Sameer. Times are UTC. The health check, its failure condition and the published site were not changed. The demo source in `public-demo/` was changed as described under "Change".

## Observations

| Check | Result |
|---|---|
| `GET /api/health` on the public demo, about 16:45 | `status: ok`, `version: 1.0.0` |
| `GET /api/forecast`, about 16:46 | `status: unavailable`: "Live source is unavailable or incomplete. No replay has been substituted." |
| NESO `intensity` history requested at 16:58 for 30 November 00:00 to 22 December 16:30, 1,089 half-hours ([neso-actuals.txt](neso-actuals.txt)) | 927 measured values, the latest for 16:00. `actual` is null for 44 half-hours, from 12 December 08:00 to 13 December 05:30. No row is returned for 118 half-hours, from 19 December 18:00 to 22 December 04:30 |
| Scheduled workflow "Public demo health and issued forecast capture" | failed on every run from 13 December (runs 154 to 174 when this was written); run 153 passed |

## Correction to the 17 December record

The [17 December record](../public-demo-2026-12-17/README.md) expected the forecast to return about 20 December 08:00 unless a new gap appeared. A new gap began on 19 December 18:00, so the forecast did not return.

## Replay of version 1.0.0

[replay.mts](replay.mts) runs `forecastFromRows` from `public-demo/lib/grid.ts` against the history above, giving each half-hourly origin the rows its own request would return. Version 1.0.0 is the file at commit `f4ed9b2`. The replay uses the history as NESO returned it on 22 December. What the API returned while rows were missing is not known.

| Origins 9 December 00:00 to 22 December 17:00 | Count |
|---|---|
| Forecast returned | 215 |
| Unavailable | 444 |

The first unavailable origin is 13 December 08:30. After it the forecast returns only at 08:00 on each of 14 to 19 December. If NESO returns every later half-hour, version 1.0.0 stays unavailable until origin 29 December 06:30 and returns from 29 December 07:00.

## Change

Version 1.1.0 of `forecastFromRows` still averages seven measured values at the same half-hour and still fails when it cannot find seven. It takes the seven most recent from at most 14 days back. Version 1.0.0 took them from the previous eight days. The forecast has three new fields: `lookback_days` (14), `fallback_slots` (the half-hours where an older day replaced a missing one) and `oldest_observation_days` (8 with complete history). The page shows a note when `fallback_slots` is above zero, and `GET /api/health` reports `version: 1.1.0`.

| Check of version 1.1.0 on the same history | Result |
|---|---|
| The 215 origins where 1.0.0 returned a forecast | identical values at all 215 |
| The 419 origins from 14 December 00:00 to 22 December 17:00 | forecast returned at all 419, each with `fallback_slots` above zero; oldest value used 11 days |
| Origin 22 December 17:00 | 48 slots, `fallback_slots` 48, `oldest_observation_days` 11, 84.3 to 155.4 gCO2/kWh |
| Later origins, if NESO returns every later half-hour | forecast returned at every origin; a fallback is used until origin 29 December 06:30; oldest value used 12 days |

The 17 December record suggested ten days. Copies of the function with shorter look-backs were replayed over the same 419 origins: nine days is unavailable at 94 and ten days at 46. Eleven days returns at all 419 but is unavailable at 25 later origins, the last at 23 December 06:30. Twelve days is the shortest look-back that returns at every origin. Fourteen leaves a margin.

At 17:03 the request that version 1.1.0 makes, `/intensity/2026-12-08T17:30Z/2026-12-22T15:30Z`, returned HTTP 200 with 551 rows in 61,913 characters. The same rule, transcribed to JavaScript and run in a browser on that response, gave 48 slots for origin 17:30 with `fallback_slots` 48, `oldest_observation_days` 11 and 84.3 to 156.4 gCO2/kWh. The eight-day rule on the same response was unavailable.

## Checks run

In `public-demo/` with Node 22 and pnpm 11.25.0: `pnpm install --frozen-lockfile`, `pnpm exec tsc --noEmit`, `node --experimental-strip-types --test tests/grid.test.ts` and `pnpm build`. All eight tests passed: the five existing tests unchanged and three new ones for complete history, one replaced day and failure below seven measured days. The page component was rendered under jsdom with a plan computed from the history above. It showed "NESO’s history has gaps: 48 of 48 half-hours use an older measured day in place of a missing one. The oldest value used is 11 days old." It showed no note when `fallback_slots` was zero. The page was not viewed in a browser.

On the pull request, run 51 of "Tests and container" passed `public-demo` and `infrastructure`. In `test`, install, Ruff and pytest passed, and the job stopped at the dependency audit for the reason recorded in [the audit record of the same day](../dependency-audit-2026-12-22/README.md).

## Open

The site has not been republished. It still runs version 1.0.0, and the scheduled health check keeps failing until the site returns a forecast. The 14-day rule has not been scored against outcomes.

## Republication addendum

Added by Claude (Anthropic) later on 22 December 2026. Times are UTC. This supersedes the first two sentences under "Open" above. The health check's requests and assertions were not changed; the address it probes was.

The owner republished the site from his ChatGPT session on a Windows PC. That session reported the following, which Claude did not observe. The source was `public-demo/` at `main` commit `87904ab`. `pnpm install --frozen-lockfile` failed with `ERR_PNPM_EPERM` because Windows refused a dependency symlink. `pnpm install --frozen-lockfile --config.node-linker=hoisted` then passed, and so did the type check, the eight tests, the build and the deployment. No source or lock file was edited. The site's address changed: the former address, `https://nouman-gridflex-gb.nimblepeony1.chatgpt.site`, now redirects to `https://nouman-gridflex-gb.noumansameer987.chatgpt.site`.

Before the owner used the flat layout, Claude ran it on a clean copy of `87904ab` in a Linux sandbox with pnpm 11.25.0 and Node 22. The install left no symlink outside `.bin` folders and changed no tracked file. `pnpm exec tsc --noEmit`, the eight tests and `pnpm build` passed. The built Worker, started with `pnpm start`, answered `GET /api/health` with `version: 1.1.0`.

Observed by Claude after the republication:

| Check | Result |
|---|---|
| The former address opened in a browser at 20:33 | redirected to the new address, path kept |
| `GET /api/health` | `status: ok`, `version: 1.1.0` |
| `GET /api/forecast`, fetched by the site at 20:33:42 | origin 21:00, 48 slots, `model: seven_day_mean`, `lookback_days` 14, `fallback_slots` 48, `oldest_observation_days` 12, 84.3 to 163.0 gCO2/kWh |
| The same forecast recomputed with `forecastFromRows` at `87904ab` from NESO history requested separately at 20:35 | the same timestamp and value in all 48 slots |
| The page in a browser | chart and plan shown: 1.39 kg planned against 1.66 kg immediate, 16.3% lower, 16.00 kWh from the grid. Note shown: "NESO’s history has gaps: 48 of 48 half-hours use an older measured day in place of a missing one. The oldest value used is 12 days old." |
| Health check [run 175](https://github.com/noumansameer789/uk-grid-flexibility-ml-platform/actions/runs/51163323207), started by hand at 20:34 on `main`, which probed the former address | failed. Both `GET` checks passed. The `POST` to `/api/schedule` received HTTP 307, and Python's `urllib` does not resend a `POST` after a 307 |
| The health check's requests and assertions repeated in a browser against the new address at 20:38 | all held: health `ok`; 48 slots issued for 21:00; 14.4 kWh delivered with at most 3.6 kWh per half-hour; 1.386 kg planned against 1.657 kg immediate; HTTP 422 for the infeasible request |
| Health check [run 176](https://github.com/noumansameer789/uk-grid-flexibility-ml-platform/actions/runs/51165312762), started by hand at 20:44 on the branch where `BASE` in `scripts/check_public_demo.py` is the new address | passed |

`README.md` and `docs/PUBLIC_DEMO.md` now give the new address. `reports/public-deployment.json` and the earlier dated entries keep the former address as written.

Still open: the 14-day rule has not been scored against outcomes, and the former address answers with a temporary redirect.
