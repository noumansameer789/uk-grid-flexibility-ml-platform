# Scheduled collector and gaps in NESO's history, 23 December 2026

Prepared by Claude (Anthropic) working for Nouman Sameer, in a Linux sandbox with Python 3.12.3. Times are UTC. The change relaxes one failure condition of the scheduled collector. That is the owner's decision: he asked for it to be prepared on 23 December 2026, and it takes effect only if he merges it.

## Findings

"Scheduled ingestion and monitoring" runs `gridflex maintenance` four times a day. It failed on 17 of the 25 runs from 12 to 22 December.

| Runs | Started | Exit code | What the run shows |
|---|---|---|---|
| 153 to 155 | 12 December 10:09 to 13 December 22:55 | 2 | Summary: forecast issuance degraded. Data freshness ok on 153, alert on 154 and 155 |
| 156 to 163 | 14 December 15:47 to 18 December 06:43 | 0 | Passed |
| 164 to 168 | 18 December 13:59 to 19 December 17:42 | 2 | Summary: data freshness ok, forecast issuance degraded, weather ingestion ok |
| 169 to 177 | 19 December 22:16 to 22 December 23:52 | 1 | Run 177 has no summary. The log of run 176 shows `DataQualityError: Source returned an incomplete requested carbon interval range` |

NESO's `intensity` history was requested at 00:27:13 on 23 December for 23 November 00:00 to 24 December 23:30, 1,536 half hours ([neso-capture.txt](neso-capture.txt)). It returned a row for 1,418 of them and no row for 118, from 19 December 18:00 to 22 December 04:30. `actual` was null for 44 half hours, from 12 December 08:00 to 13 December 05:30, and for the 96 half hours from 23 December 00:00, which had not been measured yet. At 00:26:55 a request for a range inside the gap returned HTTP 200 with an empty list. The request for 19 December 18:00 to 22 December 05:00 returned one row, the half hour that ends at 18:00.

Two different things stopped the collector.

The model reads the latest eligible actual, the 24 hours before it, the value one day earlier and the values one week earlier. While any of those is null or absent it issues no forecast, the run records `forecast issuance: degraded` and exits 2. [replay.py](replay.py) runs `forecast_features` on the captured history at the origins of runs 153 to 155 and 164 to 168. It raises at all eight: the null actuals of 12 and 13 December are in the model's latest day for the first three and one week earlier for the other five.

From run 169 the 30-day request itself failed. `Sources.carbon` requires a row for every half hour it asks for, so one absent half hour stops the run before the silver table, a forecast or a report is written. With the gap above that continues until the window no longer reaches 22 December 05:00, which is 21 January 2027 at 05:00.

## Change

`gridflex maintenance` has a new option, `--advisory-source-gaps`, and the collector workflow passes it. With the option:

- The collector uses a new request, `Sources.carbon_with_gaps`. When a 14-day request comes back without some half hours, it asks once more for the span from the first absent half hour to the last. Rows that the second response adds are kept, so a truncated response is repaired. A half hour that both responses omit is a source gap.
- The gaps are listed in the report under `source_completeness`, in the job summary and in a warning annotation. The report's `status` is `alert`. `execution_status` is `completed_with_source_gaps` or `completed_with_model_alerts_and_source_gaps`. Both responses are saved as raw snapshots.
- The forecast request treats an absent half hour as a missing observation, as it already treats a null actual. A forecast issued this way lists the gaps under `source_gaps`.
- The job summary now gives the reason when no forecast was issued.

Unchanged:

- A run that issues no forecast still exits 2. So does stale data or failed weather ingestion.
- A malformed or duplicated response and an empty first response still fail. So does a failed request.
- Without the option, `Sources.carbon` behaves as before, and nothing asks twice. The `maintenance` default, the API, the Azure job and the compose profile do not use the option.
- No test was changed or removed. The partial-response regression in `tests/test_audit_regressions.py` still passes.

The option has no size limit of its own. Each 14-day request must still return at least one row, and the freshness check still fails a run whose latest actual is more than 2.5 hours old.

## Replay on the captured history

[replay.py](replay.py) runs the real command with the clock fixed at 00:27:13 on 23 December, answering its requests from the capture the way the endpoint was observed to answer. The weather response is a stand-in with valid values, because the sandbox cannot reach Open-Meteo.

| Command | Result |
|---|---|
| `gridflex maintenance --advisory-model-alerts` | Stopped at ingestion with the incomplete-range error, after three requests. No silver table, forecast or report |
| `gridflex maintenance --advisory-model-alerts --advisory-source-gaps` | 1,322 rows stored. `source_completeness`: alert, 118 of 1,440 half hours, one gap from 19 December 18:00 to 22 December 05:00, end exclusive. Data freshness ok. Forecast issuance degraded: "Insufficient recent history for an as-of forecast". Drift alert, performance insufficient data. Exit code 2 |

The second run made seven requests: three for the 30 days, one narrower repeat for each of the two that had absent half hours (1 row and 0 rows), one for the forecast and its repeat (1 row). The gap crosses two 14-day requests and is reported once.

So at that time the run still fails, for the first reason above: the value one day before the latest eligible actual is inside the gap. The same script builds the model's inputs at every later origin to 31 December, assuming NESO returns every later half hour and does not fill the gap:

| Origins | Model |
|---|---|
| 23 December 00:30 to 07:00 | cannot issue |
| 23 December 07:30 to 25 December 18:00 | can issue |
| 25 December 18:30 to 29 December 07:00 | cannot issue: the values one week earlier are inside the gap |
| 29 December 07:30 onwards | can issue |

## Checks

Run in an environment installed with `pip install -r requirements-dev.lock && pip install --no-deps -e .`:

| Check | Result |
|---|---|
| `ruff check src tests scripts` | All checks passed |
| `ruff format --check src tests scripts` | 28 files already formatted |
| `pytest --cov=gridflex` | 87 passed, 90% coverage: the 62 existing tests unchanged and 25 new ones in `tests/test_source_gaps.py` |
| `npm ci --ignore-scripts` and `npm audit --audit-level=high` | found 0 vulnerabilities |
| `npm run test:ui` against the service started from that environment | UI integration passed |

Four of the new tests run the real command against mocked HTTP sources and the committed model: a gap the model does not need (exit 0, gap recorded, forecast issued), a gap that covers the values one week earlier (exit 2, no forecast), the first gap without the option (stops at ingestion) and a complete source (same requests and result with and without the option). Their carbon values are synthetic.

Not run locally: the Docker build and Terraform validation. CI runs them on the pull request.

## Run on the pull request branch

Run 178 of the collector was started by hand on the branch at commit `cd3da93`, at 01:09 on 23 December. It is the first run with the option. Its summary shows data freshness ok, forecast issuance degraded, weather ingestion ok, source completeness alert, drift alert and performance insufficient data. It lists the gap as 118 of 1440 half hours, from 2026-12-19T18:00 to 2026-12-22T05:00, and gives the reason for the missing forecast: "Insufficient recent history for an as-of forecast". It exited 2, as the replay did. Run 177, the last scheduled run without the option, exited 1 and wrote no summary.

## Open

No run with the option has issued a forecast yet. The first origin at which the model can is 07:30 on 23 December. Runs with origins from 25 December 18:30 to 29 December 07:00 are expected to fail because no forecast can be issued. If NESO fills the gap, the alert clears by itself: gaps are worked out afresh on every run and nothing about them is stored between runs. The model's dependence on values exactly one day and one week earlier is unchanged.
