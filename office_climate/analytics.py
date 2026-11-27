from __future__ import annotations

import numpy as np
import pandas as pd

from .config import SENSORS, Config


def analyze(frame: pd.DataFrame, config: Config) -> dict:
    expected = len(config.grid())
    stats = []
    for (room, sensor), group in frame.groupby(["room", "sensor"], sort=True):
        values = group["value"].dropna()
        stats.append(
            {
                "room": room,
                "sensor": sensor,
                "unit": SENSORS[sensor]["unit"],
                "expected": expected,
                "available": len(values),
                "coverage_percent": len(values) / expected * 100,
                **{
                    name: None if len(values) == 0 else float(getattr(values, name)())
                    for name in ("mean", "median", "min", "max")
                },
                "std": float(values.std(ddof=1)) if len(values) > 1 else None,
            }
        )
    temperature = frame[frame.sensor.eq("temperature")].copy()
    temperature["day"] = temperature.timestamp.dt.tz_convert(config.timezone).dt.date
    daily = []
    grid = config.grid().tz_convert(config.timezone)
    for (room, day), group in temperature.groupby(["room", "day"]):
        start = pd.Timestamp(day, tz=config.timezone)
        end = start + pd.DateOffset(days=1)
        count = int(
            (end.tz_convert("UTC") - start.tz_convert("UTC")).total_seconds()
            / (config.step_minutes * 60)
        )
        complete = int((grid.date == day).sum()) == count
        values = group["value"].dropna()
        daily.append(
            {
                "room": room,
                "day": str(day),
                "expected": count,
                "available": len(values),
                "full_day": complete,
                "coverage_percent": len(values) / count * 100,
                "amplitude": float(values.max() - values.min()) if len(values) > 1 else None,
            }
        )
    amplitudes = {}
    for room in config.rooms:
        eligible = [
            x["amplitude"]
            for x in daily
            if x["room"] == room
            and x["full_day"]
            and x["coverage_percent"] >= 95
            and x["amplitude"] is not None
        ]
        amplitudes[room] = float(np.mean(eligible)) if eligible else None
    correlations = {}
    pair_counts = {}
    for room in config.rooms:
        wide = (
            frame[frame.room.eq(room)]
            .pivot(index="timestamp", columns="sensor", values="value")
            .reindex(columns=list(SENSORS))
        )
        corr = wide.corr(min_periods=3)
        present = wide.notna().astype(int)
        correlations[room] = [
            [None if pd.isna(x) else float(x) for x in row] for row in corr.to_numpy()
        ]
        pair_counts[room] = (present.T @ present).to_numpy().tolist()
    events = []
    humidity_total = humidity_within = co2_total = co2_above = 0
    for (room, sensor), group in frame[frame.sensor.isin(["humidity", "co2"])].groupby(
        ["room", "sensor"]
    ):
        ordered = group.sort_values("timestamp")
        series = ordered["value"]
        if sensor == "humidity":
            humidity_total += int(series.notna().sum())
            humidity_within += int(series.between(config.humidity_min, config.humidity_max).sum())
        else:
            co2_total += int(series.notna().sum())
            co2_above += int(series.gt(config.co2_limit).sum())
        begin = None
        current = None
        previous_time = None
        for timestamp, value in zip(ordered.timestamp, series, strict=True):
            kind = None
            if pd.notna(value):
                if sensor == "co2" and value > config.co2_limit:
                    kind = "co2_above_threshold"
                elif sensor == "humidity" and value < config.humidity_min:
                    kind = "humidity_below_profile"
                elif sensor == "humidity" and value > config.humidity_max:
                    kind = "humidity_above_profile"
            if kind != current:
                if current is not None:
                    end = previous_time + pd.Timedelta(minutes=config.step_minutes)
                    events.append(
                        {
                            "room": room,
                            "sensor": sensor,
                            "kind": current,
                            "start": begin.isoformat(),
                            "end": end.isoformat(),
                            "minutes": (end - begin).total_seconds() / 60,
                        }
                    )
                begin = timestamp if kind else None
                current = kind
            previous_time = timestamp
        if current is not None:
            end = previous_time + pd.Timedelta(minutes=config.step_minutes)
            events.append(
                {
                    "room": room,
                    "sensor": sensor,
                    "kind": current,
                    "start": begin.isoformat(),
                    "end": end.isoformat(),
                    "minutes": (end - begin).total_seconds() / 60,
                }
            )
    return {
        "records": len(frame),
        "available": int(frame.value.notna().sum()),
        "coverage_percent": float(frame.value.notna().mean() * 100),
        "statistics": stats,
        "daily_temperature": daily,
        "mean_daily_amplitude": amplitudes,
        "humidity": {
            "minimum": config.humidity_min,
            "maximum": config.humidity_max,
            "reference": "DSN 3.3.6.042-99, section 1.1.4: optimal relative humidity profile"
            if (config.humidity_min, config.humidity_max) == (40, 60)
            else "Custom humidity analysis profile",
            "valid_samples": humidity_total,
            "within_samples": humidity_within,
            "within_percent": humidity_within / humidity_total * 100 if humidity_total else None,
        },
        "co2": {
            "threshold_ppm": config.co2_limit,
            "valid_samples": co2_total,
            "above_samples": co2_above,
            "above_minutes": co2_above * config.step_minutes,
            "above_percent": co2_above / co2_total * 100 if co2_total else None,
        },
        "correlations": correlations,
        "pair_counts": pair_counts,
        "events": events,
    }
