import io
import json
import sqlite3
import subprocess
import sys
import tokenize
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from office_climate.analytics import analyze
from office_climate.compression import (
    CODECS,
    benchmark,
    canonical,
    decode,
    package,
    payload,
    restore,
)
from office_climate.config import SENSORS, Config
from office_climate.edge import process, quality
from office_climate.project import Project
from office_climate.simulation import simulate
from office_climate.storage import Database


@pytest.mark.parametrize(
    "kwargs",
    [
        {"days": 0},
        {"days": True},
        {"step_minutes": 7},
        {"seed": -1},
        {"alpha": 0},
        {"alpha": float("nan")},
        {"rooms": ("Office", "Office")},
        {"rooms": "Office"},
        {"missing_rate": -1},
        {"humidity_min": 70, "humidity_max": 40},
        {"co2_limit": float("inf")},
        {"scenario": "unknown"},
    ],
)
def test_configuration_rejects_invalid_input(kwargs):
    with pytest.raises(ValueError):
        Config(**kwargs)


def test_oversized_scenario_is_rejected_before_generation():
    with pytest.raises(ValueError, match="budget"):
        Config(days=31, rooms=tuple(f"Room {i}" for i in range(8)))


@pytest.mark.parametrize(
    "start,minutes", [("2026-03-29", 1380), ("2026-10-25", 1500), ("2026-11-02", 1440)]
)
def test_local_days_follow_dst(start, minutes):
    config = Config(start=start, days=1, rooms=("Office",))
    assert len(config.grid()) == minutes
    assert config.expected == minutes * 4
    assert config.grid()[0].tz_convert(config.timezone).hour == 0


def test_simulation_is_reproducible(dataset):
    config, raw, reference, processed = dataset
    second, second_reference = simulate(config)
    pd.testing.assert_frame_equal(raw, second)
    pd.testing.assert_frame_equal(reference, second_reference)
    assert len(processed) == config.expected
    assert len(raw) > len(processed)
    assert set(raw.sensor) == set(SENSORS)
    assert raw.raw_value.isna().any()
    assert raw.fault.eq("spike").any()


def test_scenarios_change_co2_and_preserve_working_schedule():
    config = Config(days=2, step_minutes=5, rooms=("Office",), missing_rate=0, spike_rate=0)
    _, normal = simulate(config)
    _, poor = simulate(replace(config, scenario="poor_ventilation"))
    normal = normal[normal.sensor.eq("co2")]
    poor = poor[poor.sensor.eq("co2")]
    local = normal.timestamp.dt.tz_convert(config.timezone)
    assert normal.loc[local.dt.hour.eq(6), "reference"].max() < 450
    assert normal.reference.max() > 1000
    assert poor.reference.max() > normal.reference.max()


def test_processing_is_causal(dataset):
    config, raw, _, complete = dataset
    cutoff = raw.timestamp.sort_values().iloc[len(raw) // 2]
    prefix = process(raw[raw.timestamp.lt(cutoff)], config)
    expected = complete[complete.timestamp.lt(cutoff)].reset_index(drop=True)
    pd.testing.assert_frame_equal(prefix, expected)


def test_spikes_and_long_gaps():
    config = Config(days=1, rooms=("Office",), alpha=1, fill_steps=2)
    raw = pd.DataFrame(
        {
            "row_id": range(9),
            "room": "Office",
            "sensor": "temperature",
            "timestamp": pd.date_range("2026-11-01T22:00Z", periods=9, freq="min"),
            "raw_value": [22, 22.1, 80, np.nan, np.nan, np.nan, 22.2, 22.3, 22.4],
        }
    )
    cleaned = process(raw, config)
    assert cleaned.loc[2, "reason"] == "physical_limit"
    assert cleaned.loc[2:3, "status"].eq("imputed").all()
    assert cleaned.loc[4:5, "status"].eq("unresolved").all()
    assert cleaned.loc[6, "value"] == 22.2


def test_default_reference_accuracy_improves():
    config = Config(days=1, rooms=("Office",))
    raw, reference = simulate(config)
    result = quality(raw, process(raw, config), reference)
    for item in result["reference_metrics"]:
        assert item["mae_after"] < item["mae_before"], item
        assert item["rmse_after"] < item["rmse_before"], item
    assert result["missing_after"] > 0


def test_daily_statistics_and_boundaries(dataset):
    config, _, _, frame = dataset
    summary = analyze(frame, config)
    assert all(x["full_day"] for x in summary["daily_temperature"])
    for row in summary["statistics"]:
        values = frame[frame.room.eq(row["room"]) & frame.sensor.eq(row["sensor"])].value
        assert row["mean"] == pytest.approx(values.mean())
        assert row["std"] == pytest.approx(values.std(ddof=1))
    humidity = frame[frame.sensor.eq("humidity")].value
    assert summary["humidity"]["within_samples"] == humidity.between(40, 60).sum()
    assert summary["co2"]["above_minutes"] == sum(
        e["minutes"] for e in summary["events"] if e["sensor"] == "co2"
    )
    for room in config.rooms:
        data = [x for x in summary["daily_temperature"] if x["room"] == room][0]
        assert summary["mean_daily_amplitude"][room] == data["amplitude"]


def test_constant_series_does_not_invent_correlations(dataset):
    config, _, _, frame = dataset
    frame = frame.copy()
    frame["value"] = 1.0
    summary = analyze(frame, config)
    assert all(
        value is None for room in summary["correlations"].values() for row in room for value in row
    )
    canonical(summary)


def test_custom_humidity_profile_is_not_labelled_as_a_standard(dataset):
    config, _, _, frame = dataset
    summary = analyze(frame, replace(config, humidity_min=35, humidity_max=65))
    assert summary["humidity"]["reference"] == "Custom humidity analysis profile"


@pytest.mark.parametrize("codec", list(CODECS))
def test_lossless_package_round_trip(dataset, codec):
    config, _, _, frame = dataset
    data = payload("test_run", frame, config)
    bundle = package(data, codec)
    assert restore(bundle) == data
    document, restored, loaded = decode(data)
    assert loaded == config
    assert document["origin"] == "simulation"
    assert restored.value.isna().sum() == frame.value.isna().sum()
    assert data == payload("test_run", frame, config)


@pytest.mark.parametrize(
    "change", ["checksum", "missing_part", "state", "limit", "trailing", "identity"]
)
def test_corrupted_package_is_rejected(dataset, change):
    config, _, _, frame = dataset
    bundle = package(payload("run", frame, config), "gzip")
    if change == "checksum":
        bundle["manifest"]["raw_sha256"] = "wrong"
    elif change == "missing_part":
        bundle["parts"].pop(next(iter(bundle["parts"])))
    elif change == "state":
        bundle["manifest"]["state"] = "uploading"
    elif change == "limit":
        bundle["manifest"]["raw_bytes"] = 2**40
    elif change == "trailing":
        bundle["parts"][next(iter(bundle["parts"]))] += "garbage"
    else:
        bundle["manifest"]["run_id"] = "another_run"
    with pytest.raises((ValueError, EOFError)):
        restore(bundle)


def test_invalid_dataset_is_rejected(dataset):
    config, _, _, frame = dataset
    document = json.loads(payload("run", frame, config))
    document["records"][0][3] = "2025-01-01T00:00:00+00:00"
    with pytest.raises(ValueError, match="grid"):
        decode(canonical(document))


def test_nonstandard_json_is_rejected():
    with pytest.raises(ValueError, match="Nonstandard"):
        decode(b'{"records":NaN}')


def test_failed_report_does_not_commit_run(tmp_path, monkeypatch):
    import office_climate.project as module

    project = Project(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("Injected report failure")

    monkeypatch.setattr(module, "write_report", fail)
    with pytest.raises(OSError):
        project.create(Config(days=1, step_minutes=60, repeats=1))
    assert project.database.runs() == []
    assert not list((tmp_path / "runs").iterdir())


def test_compression_compares_same_bytes(dataset):
    config, _, _, frame = dataset
    data = payload("run", frame, config)
    results, bundle = benchmark(data, repeats=2)
    assert len(results) == 3
    assert all(x["raw_bytes"] == len(data) and x["verified"] for x in results)
    assert (
        bundle["manifest"]["codec"]
        == min(results, key=lambda x: (x["package_bytes"], x["compress_ms"]))["codec"]
    )
    assert all(x["package_bytes"] > x["compressed_bytes"] for x in results)


def test_foreign_keys_are_enabled(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as connection:
        connection.execute("INSERT INTO measurements VALUES('missing',1,22,'filtered','valid')")
    assert db.integrity()["sqlite"] == "ok"


def test_integrity_check_detects_existing_orphans(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    with sqlite3.connect(db.path) as connection:
        connection.execute("INSERT INTO measurements VALUES('missing',1,22,'filtered','valid')")
    with pytest.raises(ValueError, match="integrity"):
        db.integrity()


def test_project_check_and_artifacts(tmp_path):
    project = Project(tmp_path / "Дані проєкту")
    result = project.check(Config(days=1, step_minutes=15, repeats=1))
    assert result["local"]["package_verified"]
    assert result["firebase"]["status"] == "not_run"
    assert result["google_colab"]["status"] == "not_run"
    run_id = result["local"]["run_id"]
    assert (project.root / "verification-results.zip").is_file()
    assert (project.folder(run_id) / "report/report.html").is_file()
    assert len(project.database.frame(run_id, "reference")) == result["local"]["records"]
    assert len(project.database.runs()) == 1
    project.verify(run_id)


def test_cli_from_path_with_spaces_and_unicode(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "office_climate",
            "run",
            "--quick",
            "--workspace",
            str(tmp_path / "Офіс test"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["package_verified"]


def test_python_files_have_no_comments():
    root = Path(__file__).resolve().parents[1]
    files = [
        *root.glob("*.py"),
        *(root / "office_climate").rglob("*.py"),
        *(root / "tests").rglob("*.py"),
        *(root / "tools").rglob("*.py"),
    ]
    for path in files:
        assert not [
            x
            for x in tokenize.tokenize(io.BytesIO(path.read_bytes()).readline)
            if x.type == tokenize.COMMENT
        ], path
