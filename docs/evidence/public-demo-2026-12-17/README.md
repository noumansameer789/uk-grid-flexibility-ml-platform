# Public demo availability, 17 December 2026

Observed by Claude (Anthropic) working for Nouman Sameer. Times are UTC. Nothing in the demo, the health check or its failure condition was changed.

| Check | Result |
|---|---|
| `GET /api/health` on the public demo, 17 December about 16:25 | `status: ok` |
| `GET /api/forecast`, three times between about 16:20 and 16:35 | `status: unavailable`: "Live source is unavailable or incomplete. No replay has been substituted." |
| NESO `intensity` history requested for 8 to 17 December | `actual` is missing for 44 half-hours, from 12 December 08:00 to 13 December 05:30; no other gaps in the 429 rows returned |
| Scheduled workflow "Public demo health and issued forecast capture" | failed on every run from 13 December (runs 154 to 160 when this was written); run 153 passed |

## Cause

`public-demo/lib/grid.ts` needs seven measured values for each of the 48 half-hours, taken from the same clock time on the previous eight days. The last four half-hours have only seven candidate days, so a single day of missing actuals blocks the forecast until that day has left the window. A replay of the rule against the NESO history gives a failure for almost every origin from 13 December 08:30 until about 20 December 08:00. After that the forecast returns unless a new gap appears.

## Open

A longer look-back, for example ten days, would tolerate one missing day. It needs a change to `public-demo/lib/grid.ts`, its tests and a republish of the site. None of that has been done.
