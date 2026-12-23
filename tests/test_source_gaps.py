"""The scheduled collector's source-gap option. Synthetic fixtures only; never observed GB data."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pandas as pd
import pytest

from gridflex import cli
from gridflex.config import LOCATIONS, WEATHER_VARIABLES, Settings
from gridflex.data import DataQualityError, Sources, api_time, interval_gaps
from gridflex.monitoring import maintenance_exit_code, maintenance_summary, source_completeness
from gridflex.service import ForecastService

STEP = pd.Timedelta(minutes=30)
HTTPX_CLIENT = httpx.Client  # Kept before any test replaces the client that the sources build.


def stamp(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz="UTC")


def half_hours(first: str, last: str) -> set:
    """Half-hour starts from first up to, but not including, last."""
    return set(pd.date_range(stamp(first), stamp(last), freq="30min", inclusive="left"))


def carbon_row(start: pd.Timestamp, last_actual_end: pd.Timestamp | None) -> dict:
    n = int(start.timestamp() // 1800)
    value = int(round(float(130 + 35 * np.sin(n / 48 * 2 * np.pi) + 18 * np.cos(n / 336 * 2 * np.pi))))
    measured = last_actual_end is None or start + STEP <= last_actual_end
    return {
        "from": api_time(start),
        "to": api_time(start + STEP),
        "intensity": {"forecast": value + 5, "actual": value if measured else None, "index": "moderate"},
    }


def carbon_payload_for(request: httpx.Request, absent=(), last_actual_end=None) -> dict:
    """Answer a range request as the NESO endpoint does: every half hour that ends inside the range."""
    _, _, first, last = request.url.path.split("/")
    starts = pd.date_range(pd.Timestamp(first) - STEP, pd.Timestamp(last) - STEP, freq="30min")
    return {"data": [carbon_row(t, last_actual_end) for t in starts if t not in absent]}


def recording_source(tmp_path, respond):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=respond(request, len(calls)))

    source = Sources(Settings(data_dir=tmp_path), httpx.Client(transport=httpx.MockTransport(handler)))
    return source, calls


def test_default_request_still_fails_on_a_gap_and_asks_only_once(tmp_path):
    absent = half_hours("2026-01-02T00:00Z", "2026-01-02T03:00Z")
    source, calls = recording_source(tmp_path, lambda request, n: carbon_payload_for(request, absent))
    with pytest.raises(DataQualityError, match="incomplete requested carbon interval range"):
        source.carbon("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    assert len(calls) == 1
    source.close()


def test_gap_absent_from_two_requests_is_returned_with_both_responses_saved(tmp_path):
    absent = half_hours("2026-01-02T00:00Z", "2026-01-02T03:00Z")
    source, calls = recording_source(tmp_path, lambda request, n: carbon_payload_for(request, absent))
    frame, gaps = source.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    assert gaps == [
        {"start": "2026-01-02T00:00:00+00:00", "end": "2026-01-02T03:00:00+00:00", "intervals": 6}
    ]
    assert len(frame) == 96 - 6 and not set(frame.timestamp) & absent
    assert calls == [
        "/intensity/2026-01-01T00:00Z/2026-01-03T00:00Z",
        "/intensity/2026-01-02T00:00Z/2026-01-02T03:00Z",
    ]
    saved = [json.loads(path.read_text()) for path in (tmp_path / "raw" / "neso").glob("*.json")]
    assert sorted(entry["request"]["url"].rsplit("/intensity/")[1] for entry in saved) == [
        "2026-01-01T00:00Z/2026-01-03T00:00Z",
        "2026-01-02T00:00Z/2026-01-02T03:00Z",
    ]
    source.close()


def test_complete_range_needs_no_second_request(tmp_path):
    source, calls = recording_source(tmp_path, lambda request, n: carbon_payload_for(request))
    frame, gaps = source.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    assert gaps == [] and len(frame) == 96 and len(calls) == 1
    pd.testing.assert_frame_equal(frame, source.carbon("2026-01-01T00:00Z", "2026-01-03T00:00Z"))
    source.close()


def test_truncated_first_response_is_repaired_not_recorded_as_a_gap(tmp_path):
    tail = half_hours("2026-01-02T12:00Z", "2026-01-03T00:00Z")

    def respond(request, n):
        # Only the first, wide response loses its tail. The narrower repeat returns those rows.
        return carbon_payload_for(request, tail if n == 1 else ())

    source, calls = recording_source(tmp_path, respond)
    frame, gaps = source.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    assert gaps == [] and len(frame) == 96 and len(calls) == 2
    assert frame.timestamp.is_monotonic_increasing and frame.timestamp.is_unique
    source.close()


def test_repeat_inside_a_gap_may_be_empty_but_the_first_response_may_not(tmp_path):
    absent = half_hours("2026-01-01T12:00Z", "2026-01-02T12:00Z")

    def respond(request, n):
        return carbon_payload_for(request, absent) if n == 1 else {"data": []}

    source, calls = recording_source(tmp_path, respond)
    frame, gaps = source.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    assert [gap["intervals"] for gap in gaps] == [48] and len(frame) == 48 and len(calls) == 2
    source.close()
    empty, _ = recording_source(tmp_path, lambda request, n: {"data": []})
    with pytest.raises(DataQualityError, match="nonempty data list"):
        empty.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    empty.close()


@pytest.mark.parametrize("fault", ["duplicate", "not_a_list", "out_of_range"])
def test_gap_option_keeps_schema_checks_on_the_repeat(tmp_path, fault):
    absent = half_hours("2026-01-02T00:00Z", "2026-01-02T03:00Z")

    def respond(request, n):
        payload = carbon_payload_for(request, absent)
        if n == 2 and fault == "duplicate":
            payload["data"].append(payload["data"][0])
        if n == 2 and fault == "not_a_list":
            payload["data"] = None
        if n == 2 and fault == "out_of_range":
            payload["data"][0]["intensity"]["actual"] = -999
        return payload

    source, _ = recording_source(tmp_path, respond)
    with pytest.raises(DataQualityError):
        source.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-03T00:00Z")
    source.close()


def test_gaps_at_the_window_edge_and_across_fourteen_day_requests(tmp_path):
    absent = (
        half_hours("2026-01-01T00:00Z", "2026-01-01T02:00Z")
        | half_hours("2026-01-14T22:00Z", "2026-01-15T03:00Z")
        | half_hours("2026-01-20T10:00Z", "2026-01-20T10:30Z")
    )
    source, calls = recording_source(tmp_path, lambda request, n: carbon_payload_for(request, absent))
    frame, gaps = source.carbon_with_gaps("2026-01-01T00:00Z", "2026-01-21T00:00Z")
    # The span that crosses the 14-day request boundary is reported once.
    assert gaps == [
        {"start": "2026-01-01T00:00:00+00:00", "end": "2026-01-01T02:00:00+00:00", "intervals": 4},
        {"start": "2026-01-14T22:00:00+00:00", "end": "2026-01-15T03:00:00+00:00", "intervals": 10},
        {"start": "2026-01-20T10:00:00+00:00", "end": "2026-01-20T10:30:00+00:00", "intervals": 1},
    ]
    assert len(frame) == 20 * 48 - 15
    # One narrower repeat per 14-day request, from its first absent half hour to its last.
    assert calls == [
        "/intensity/2026-01-01T00:00Z/2026-01-15T00:00Z",
        "/intensity/2026-01-01T00:00Z/2026-01-15T00:00Z",
        "/intensity/2026-01-15T00:00Z/2026-01-21T00:00Z",
        "/intensity/2026-01-15T00:00Z/2026-01-20T10:30Z",
    ]
    assert interval_gaps(pd.DatetimeIndex([])) == []
    source.close()


@pytest.fixture
def gap_report():
    # Synthetic report in the shape the collector writes, not a measured result.
    gaps = [{"start": "2026-01-02T00:00:00+00:00", "end": "2026-01-02T03:00:00+00:00", "intervals": 6}]
    return {
        "status": "alert",
        "execution_status": "completed_with_source_gaps",
        "data_freshness": {"status": "ok"},
        "forecast_issuance": {"status": "ok", "error": None},
        "weather_ingestion": {"status": "ok", "error_type": None},
        "drift": {"status": "ok"},
        "performance": {"status": "insufficient_data"},
        "source_completeness": source_completeness(
            gaps, stamp("2026-01-01T00:00Z"), stamp("2026-01-31T00:00Z")
        ),
    }


def test_completeness_block_counts_half_hours():
    block = source_completeness([], stamp("2026-01-01T00:00Z"), stamp("2026-01-31T00:00Z"))
    assert (
        block["status"] == "ok" and block["requested_intervals"] == 1440 and block["missing_intervals"] == 0
    )
    assert block["window_start"] == "2026-01-01T00:00:00+00:00" and block["gaps"] == []


def test_source_gap_is_advisory_only_when_requested(gap_report):
    before = copy.deepcopy(gap_report)
    assert gap_report["source_completeness"]["status"] == "alert"
    assert gap_report["source_completeness"]["missing_intervals"] == 6
    assert maintenance_exit_code(gap_report) == 2
    assert maintenance_exit_code(gap_report, advisory_model_alerts=True) == 2
    assert maintenance_exit_code(gap_report, advisory_source_gaps=True) == 0
    assert gap_report == before  # Nothing in the report is rewritten.


@pytest.mark.parametrize("signal", ["data_freshness", "forecast_issuance", "weather_ingestion"])
def test_operational_failures_stay_fatal_with_both_advisory_options(gap_report, signal):
    gap_report[signal]["status"] = "degraded"
    assert maintenance_exit_code(gap_report, advisory_model_alerts=True, advisory_source_gaps=True) == 2


def test_each_advisory_option_covers_only_its_own_alert(gap_report):
    gap_report["drift"]["status"] = "alert"
    assert maintenance_exit_code(gap_report, advisory_source_gaps=True) == 2
    assert maintenance_exit_code(gap_report, advisory_model_alerts=True) == 2
    assert maintenance_exit_code(gap_report, advisory_model_alerts=True, advisory_source_gaps=True) == 0


def test_unknown_completeness_status_fails_closed(gap_report):
    gap_report["source_completeness"]["status"] = "unexpected"
    assert maintenance_exit_code(gap_report, advisory_model_alerts=True, advisory_source_gaps=True) == 2


def test_complete_source_changes_no_exit_code(gap_report):
    gap_report["source_completeness"] = source_completeness(
        [], stamp("2026-01-01T00:00Z"), stamp("2026-01-31T00:00Z")
    )
    assert maintenance_exit_code(gap_report, advisory_source_gaps=True) == 2  # Unexplained aggregate alert.
    gap_report["status"] = "insufficient_data"
    assert maintenance_exit_code(gap_report) == 0
    assert maintenance_exit_code(gap_report, advisory_source_gaps=True) == 0


def test_run_summary_lists_the_gaps_and_the_reason_no_forecast_was_issued(gap_report):
    text = maintenance_summary(gap_report)
    assert "| source completeness | alert |" in text
    assert "**6 of 1440 half hours**" in text
    assert "- 2026-01-02T00:00:00+00:00 to 2026-01-02T03:00:00+00:00 (6 half hours)" in text
    assert "No forecast was issued" not in text
    gap_report["forecast_issuance"] = {
        "status": "degraded",
        "error": {"error_type": "DataQualityError", "detail": "Missing weekly seasonal history"},
    }
    assert "No forecast was issued: DataQualityError: Missing weekly seasonal history" in maintenance_summary(
        gap_report
    )
    del gap_report["source_completeness"]
    assert "source completeness" not in maintenance_summary(gap_report)


def clock():
    return pd.Timestamp("2025-04-01T23:55Z")


def test_service_issues_through_a_gap_it_does_not_need_and_records_it(carbon, tmp_path):
    settings = Settings(data_dir=tmp_path)
    absent = half_hours("2025-03-24T02:00Z", "2025-03-24T12:00Z")
    gaps = interval_gaps(pd.DatetimeIndex(sorted(absent)))
    calls = []

    def fetch(start, end):
        calls.append((start, end))
        return carbon[~carbon.timestamp.isin(absent)].copy(), gaps

    def strict(*args):
        raise AssertionError("The strict request must not be used when gaps are allowed")

    source = SimpleNamespace(carbon=strict, carbon_with_gaps=fetch)
    issued = ForecastService(settings, source, clock, allow_source_gaps=True).forecast("live")
    assert len(issued["slots"]) == 48 and issued["source_gaps"] == gaps
    assert calls == [(stamp("2025-03-24T00:00Z"), stamp("2025-04-03T00:00Z"))]
    saved = json.loads(next((tmp_path / "issued").glob("*.json")).read_text())
    assert saved["source_gaps"] == gaps
    # The saved forecast still passes its integrity check after a restart.
    assert ForecastService(settings, source, clock, allow_source_gaps=True).forecast("live") == issued
    assert len(calls) == 1


def test_service_refuses_when_the_gap_covers_history_the_model_needs(carbon, tmp_path):
    absent = half_hours("2025-03-26T05:00Z", "2025-03-26T07:00Z")  # Same clock times one week earlier.
    gaps = interval_gaps(pd.DatetimeIndex(sorted(absent)))
    source = SimpleNamespace(
        carbon_with_gaps=lambda start, end: (carbon[~carbon.timestamp.isin(absent)].copy(), gaps)
    )
    service = ForecastService(Settings(data_dir=tmp_path), source, clock, allow_source_gaps=True)
    with pytest.raises(DataQualityError, match="Missing weekly seasonal history"):
        service.forecast("live")
    assert not list((tmp_path / "issued").glob("*.json"))


def test_default_service_never_uses_the_gap_request_and_adds_no_field(carbon, tmp_path):
    def forbidden(*args):
        raise AssertionError("The gap request is for the collector option only")

    source = SimpleNamespace(carbon=lambda *args: carbon.copy(), carbon_with_gaps=forbidden)
    issued = ForecastService(Settings(data_dir=tmp_path), source, clock).forecast("live")
    assert "source_gaps" not in issued and len(issued["slots"]) == 48


def weather_payload(now: pd.Timestamp) -> dict:
    hours = pd.date_range(now.floor("D") - pd.Timedelta(days=1), periods=72, freq="h")
    values = {"temperature_2m": 8, "wind_speed_10m": 20, "cloud_cover": 60, "shortwave_radiation": 0}
    return {
        "utc_offset_seconds": 0,
        "hourly_units": {
            "temperature_2m": "°C",
            "wind_speed_10m": "km/h",
            "cloud_cover": "%",
            "shortwave_radiation": "W/m²",
        },
        "hourly": {
            "time": [hour.strftime("%Y-%m-%dT%H:%M") for hour in hours],
            **{name: [values[name]] * len(hours) for name in WEATHER_VARIABLES},
        },
    }


def run_collector(tmp_path, monkeypatch, capsys, absent, arguments):
    """Run the real maintenance command against mocked HTTP sources and the committed model."""
    started = pd.Timestamp.now(tz="UTC")
    last_actual_end = started.floor("30min")
    requests = []

    def handler(request):
        requests.append(str(request.url))
        if request.url.host == "api.carbonintensity.org.uk":
            return httpx.Response(200, json=carbon_payload_for(request, absent, last_actual_end))
        return httpx.Response(200, json=weather_payload(started))

    monkeypatch.setattr(
        "gridflex.data.httpx.Client",
        lambda **options: HTTPX_CLIENT(transport=httpx.MockTransport(handler), **options),
    )
    settings = Settings(data_dir=tmp_path, model_dir=Path("models/production"))
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    service = ForecastService

    def fixed_clock_service(settings, allow_source_gaps=False):
        # A fixed issue time keeps the run clear of the half-hour boundary.
        return service(settings, clock=lambda: started, allow_source_gaps=allow_source_gaps)

    monkeypatch.setattr(cli, "ForecastService", fixed_clock_service)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr("sys.argv", ["gridflex", "maintenance", *arguments])
    code = 0
    try:
        cli.main()
    except SystemExit as stop:
        code = stop.code
    captured = capsys.readouterr()
    return SimpleNamespace(
        code=code,
        report=json.loads(captured.out),
        warnings=captured.err,
        summary=summary.read_text(),
        requests=requests,
        origin=(started + pd.Timedelta(seconds=1)).ceil("30min"),
    )


def gap_before_origin(first_hours: int, last_hours: int) -> set:
    """Half hours from first_hours to last_hours before the next forecast origin."""
    origin = (pd.Timestamp.now(tz="UTC") + pd.Timedelta(seconds=1)).ceil("30min")
    return set(
        pd.date_range(
            origin - pd.Timedelta(hours=first_hours),
            origin - pd.Timedelta(hours=last_hours),
            freq="30min",
            inclusive="left",
        )
    )


BOTH = ["--advisory-model-alerts", "--advisory-source-gaps"]


def test_collector_keeps_collecting_through_a_gap_the_model_does_not_need(tmp_path, monkeypatch, capsys):
    # Inside the forecast request's nine days, but older than the eight days the model and baselines read.
    absent = gap_before_origin(214, 204)
    run = run_collector(tmp_path, monkeypatch, capsys, absent, BOTH)
    report = run.report
    assert run.code == 0
    assert report["source_completeness"]["status"] == "alert"
    assert report["source_completeness"]["missing_intervals"] == len(absent)
    assert report["source_completeness"]["requested_intervals"] == 1440
    assert report["data_quality"]["missing_intervals"] == len(absent)
    assert report["forecast_issuance"] == {"status": "ok", "error": None}
    assert report["data_freshness"]["status"] == "ok" and report["weather_ingestion"]["status"] == "ok"
    assert report["status"] == "alert"
    assert report["execution_status"] in (
        "completed_with_source_gaps",
        "completed_with_model_alerts_and_source_gaps",
    )
    assert "::warning title=Source data gap recorded::" in run.warnings
    assert f"**{len(absent)} of 1440 half hours**" in run.summary
    assert report == json.loads((tmp_path / "processed" / "monitoring.json").read_text())
    issued = json.loads(next((tmp_path / "issued").glob("*.json")).read_text())
    assert len(issued["slots"]) == 48
    assert sum(gap["intervals"] for gap in issued["source_gaps"]) == len(absent)
    stored = pd.read_csv(tmp_path / "processed" / "carbon.csv")
    assert len(stored) == 1440 - len(absent)


def test_collector_still_fails_when_the_gap_covers_history_the_model_needs(tmp_path, monkeypatch, capsys):
    absent = gap_before_origin(168, 156)  # The same clock times one week before the first targets.
    run = run_collector(tmp_path, monkeypatch, capsys, absent, BOTH)
    assert run.code == 2
    assert run.report["execution_status"] == "failed"
    assert run.report["forecast_issuance"]["status"] == "degraded"
    assert run.report["forecast_issuance"]["error"]["detail"] == "Missing weekly seasonal history"
    assert run.report["source_completeness"]["missing_intervals"] == len(absent)
    assert "No forecast was issued: DataQualityError: Missing weekly seasonal history" in run.summary
    assert "::warning" not in run.warnings
    assert not list((tmp_path / "issued").glob("*.json"))
    # Collection itself completed: the silver table and the report were written.
    assert (tmp_path / "processed" / "carbon.csv").exists()


def test_collector_without_the_option_stops_at_the_gap_as_before(tmp_path, monkeypatch, capsys):
    absent = gap_before_origin(214, 204)
    with pytest.raises(DataQualityError, match="incomplete requested carbon interval range"):
        run_collector(tmp_path, monkeypatch, capsys, absent, ["--advisory-model-alerts"])
    assert not (tmp_path / "processed" / "monitoring.json").exists()


def test_complete_source_reports_ok_with_or_without_the_option(tmp_path, monkeypatch, capsys):
    for arguments in (["--advisory-model-alerts"], BOTH):
        run = run_collector(tmp_path / "-".join(arguments), monkeypatch, capsys, set(), arguments)
        completeness = run.report["source_completeness"]
        assert run.code == 0
        assert completeness["status"] == "ok" and completeness["gaps"] == []
        assert run.report["execution_status"] in ("completed", "completed_with_model_alerts")
        assert "Source data gap recorded" not in run.warnings
        assert sum("api.carbonintensity.org.uk" in url for url in run.requests) == 4
        assert sum("open-meteo" in url for url in run.requests) == len(LOCATIONS)
