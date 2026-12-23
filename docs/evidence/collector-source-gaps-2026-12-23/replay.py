"""Replay `gridflex maintenance` against the NESO history captured on 23 December 2026.

Run from the repository root in the development environment:

    python docs/evidence/collector-source-gaps-2026-12-23/replay.py

The carbon rows are the ones NESO returned at 00:27:13 UTC (neso-capture.txt). The clock is fixed at
that time. Requests are answered the way the endpoint was observed to answer: every half hour that
ends inside the requested range, and an empty list inside a gap. The weather response is a stand-in
with valid values, because the sandbox cannot reach Open-Meteo. Nothing is written to the repository.
"""

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

import httpx
import pandas as pd

from gridflex import cli
from gridflex.config import WEATHER_VARIABLES, Settings
from gridflex.data import DataQualityError, api_time
from gridflex.features import forecast_features

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STEP = pd.Timedelta(minutes=30)
FIRST = pd.Timestamp("2026-11-23T00:00Z")
CAPTURED = pd.Timestamp("2026-12-23T00:27:13Z")


def capture() -> dict:
    blocks = [[], []]
    block = -1
    for line in (HERE / "neso-capture.txt").read_text().splitlines():
        if line.startswith("# intensity."):
            block += 1
        elif not line.startswith("#"):
            blocks[block].extend(line.split(","))
    actual, forecast = blocks
    assert len(actual) == len(forecast) == 1536
    return {
        FIRST + index * STEP: (None if a == "n" else int(a), int(f))
        for index, (a, f) in enumerate(zip(actual, forecast, strict=True))
        if a != "x"
    }


ROWS = capture()


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.host != "api.carbonintensity.org.uk":
        hours = pd.date_range(CAPTURED.floor("D") - pd.Timedelta(days=1), periods=72, freq="h")
        values = {"temperature_2m": 8, "wind_speed_10m": 20, "cloud_cover": 60, "shortwave_radiation": 0}
        units = {
            "temperature_2m": "°C",
            "wind_speed_10m": "km/h",
            "cloud_cover": "%",
            "shortwave_radiation": "W/m²",
        }
        hourly = {"time": [hour.strftime("%Y-%m-%dT%H:%M") for hour in hours]}
        hourly.update({name: [values[name]] * len(hours) for name in WEATHER_VARIABLES})
        return httpx.Response(200, json={"utc_offset_seconds": 0, "hourly_units": units, "hourly": hourly})
    _, _, first, last = request.url.path.split("/")
    starts = pd.date_range(pd.Timestamp(first) - STEP, pd.Timestamp(last) - STEP, freq="30min")
    data = [
        {
            "from": api_time(start),
            "to": api_time(start + STEP),
            "intensity": {"forecast": ROWS[start][1], "actual": ROWS[start][0]},
        }
        for start in starts
        if start in ROWS
    ]
    REQUESTS.append(f"{request.url.path} -> {len(data)} rows")
    return httpx.Response(200, json={"data": data})


REQUESTS: list[str] = []
CLIENT = httpx.Client


def maintenance(arguments: list[str]) -> None:
    REQUESTS.clear()
    print(f"\n$ gridflex maintenance {' '.join(arguments)}    # clock fixed at {CAPTURED.isoformat()}")
    with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
        settings = Settings(data_dir=Path(folder), model_dir=ROOT / "models" / "production")
        stack.enter_context(mock.patch.object(cli, "Settings", lambda: settings))
        stack.enter_context(
            mock.patch.object(
                pd.Timestamp,
                "now",
                classmethod(lambda cls, tz=None: CAPTURED if tz else CAPTURED.tz_localize(None)),
            )
        )
        stack.enter_context(
            mock.patch(
                "gridflex.data.httpx.Client",
                lambda **options: CLIENT(transport=httpx.MockTransport(handler), **options),
            )
        )
        stack.enter_context(mock.patch.object(sys, "argv", ["gridflex", "maintenance", *arguments]))
        output = io.StringIO()
        code = 0
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                cli.main()
        except SystemExit as stop:
            code = stop.code
        except DataQualityError as error:
            print(f"stopped at ingestion: DataQualityError: {error}")
            print("requests:", *REQUESTS, sep="\n  ")
            return
        report = json.loads(output.getvalue())
        stored = pd.read_csv(Path(folder) / "processed" / "carbon.csv")
        issued = list((Path(folder) / "issued").glob("*.json")) if (Path(folder) / "issued").exists() else []
    print("requests:", *REQUESTS, sep="\n  ")
    print("exit code:", code)
    print("execution_status:", report["execution_status"], "| status:", report["status"])
    for name in ("data_freshness", "forecast_issuance", "weather_ingestion", "drift", "performance"):
        print(f"{name}: {report[name]['status']}")
    print("forecast_issuance.error:", report["forecast_issuance"]["error"])
    completeness = report["source_completeness"]
    print(
        "source_completeness:",
        completeness["status"],
        f"{completeness['missing_intervals']} of {completeness['requested_intervals']}",
        completeness["gaps"],
    )
    print("data_quality:", report["data_quality"])
    print("feature_quality:", report["feature_quality"])
    print("rows stored:", len(stored), "| forecasts issued:", len(issued))


def issuance_windows() -> None:
    """Which later origins have the history the model needs, if NESO returns every later half hour
    and does not fill the gaps. Later actuals are placeholders: only their presence matters here."""
    print("\nOrigins from 2026-12-23T00:30Z to 2026-12-31T23:30Z, features built by forecast_features:")
    known = {start: values[0] for start, values in ROWS.items() if values[0] is not None}
    later = pd.date_range(CAPTURED.floor("30min"), "2026-12-31T23:30Z", freq="30min")
    series = pd.Series({**known, **{start: 100 for start in later}}, dtype=float).sort_index()
    state, since = None, None
    for origin in pd.date_range("2026-12-23T00:30Z", "2026-12-31T23:30Z", freq="30min"):
        try:
            forecast_features(series, origin)
            outcome = "can issue"
        except DataQualityError as error:
            outcome = f"cannot issue ({error})"
        if outcome != state:
            if state:
                print(f"  {since.isoformat()} to {(origin - STEP).isoformat()}: {state}")
            state, since = outcome, origin
    print(f"  {since.isoformat()} to 2026-12-31T23:30:00+00:00: {state}")


def earlier_runs() -> None:
    """What forecast_features raises at the origins of the earlier failed runs that exited 2,
    on the history as NESO returned it at the capture time."""
    print("\nOrigins of the scheduled runs that exited 2 (run, listed start, next two origins):")
    series = pd.Series({start: values[0] for start, values in ROWS.items()}, dtype=float).sort_index()
    runs = {
        153: "2026-12-12T10:09Z",
        154: "2026-12-13T05:15Z",
        155: "2026-12-13T22:55Z",
        164: "2026-12-18T13:59Z",
        165: "2026-12-18T22:51Z",
        166: "2026-12-19T06:25Z",
        167: "2026-12-19T13:21Z",
        168: "2026-12-19T17:42Z",
    }
    for run, started in runs.items():
        first = (pd.Timestamp(started) + pd.Timedelta(seconds=1)).ceil("30min")
        outcomes = []
        for origin in (first, first + STEP):
            try:
                forecast_features(series, origin)
                outcomes.append(f"{origin.strftime('%H:%M')} can issue")
            except DataQualityError as error:
                outcomes.append(f"{origin.strftime('%H:%M')} {error}")
        print(f"  {run}: {started} -> {'; '.join(outcomes)}")


if __name__ == "__main__":
    measured = sum(1 for values in ROWS.values() if values[0] is not None)
    print(f"capture: {len(ROWS)} rows returned of 1536 half hours; {measured} with a measured actual")
    maintenance(["--advisory-model-alerts"])
    maintenance(["--advisory-model-alerts", "--advisory-source-gaps"])
    issuance_windows()
    earlier_runs()
