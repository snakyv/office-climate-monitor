from __future__ import annotations

import numpy as np
import pandas as pd

from .config import SENSORS, Config


def simulate(config: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(config.seed)
    times = config.grid()
    local = times.tz_convert(config.timezone)
    minute = local.hour.to_numpy() * 60 + local.minute.to_numpy()
    working = (local.day_of_week.to_numpy() < 5) & (minute >= 9 * 60) & (minute < 18 * 60)
    lunch = (minute >= 13 * 60) & (minute < 14 * 60)
    elapsed = np.arange(len(times)) * config.step_minutes
    pressure = (
        1014
        + 3 * np.sin(2 * np.pi * elapsed / (3.7 * 1440))
        + 1.2 * np.sin(2 * np.pi * elapsed / 1440)
    )
    records: list[pd.DataFrame] = []
    truth: list[pd.DataFrame] = []
    row_id = 0
    for room_index, room in enumerate(config.rooms):
        maximum = (18, 5, 12)[room_index % 3]
        activity = (0.70 + 0.2 * np.sin(minute / 85 + room_index)) * working
        if room_index % 3 == 2:
            activity *= np.where((minute // 75) % 2 == 0, 0.9, 0.3)
        occupancy = maximum * activity * np.where(lunch, 0.45, 1.0)
        if config.scenario == "busy":
            occupancy *= 1.5
        volume = (150, 48, 65)[room_index % 3]
        airflow = np.where(working, (1.55, 1.7, 2.0)[room_index % 3], 0.45)
        if config.scenario == "poor_ventilation":
            airflow *= 0.38
        co2 = np.empty(len(times))
        temperature = np.empty(len(times))
        humidity = np.empty(len(times))
        co2[0], temperature[0], humidity[0] = 425.0, 21.0 + room_index * 0.15, 49.0
        room_drift = np.cumsum(rng.normal(0, 0.025 * np.sqrt(config.step_minutes), len(times)))
        for i in range(1, len(times)):
            exchange = airflow[i] / 60
            equilibrium = 425 + (occupancy[i] * 0.018 * 1e6 / volume) / airflow[i]
            co2[i] = equilibrium + (co2[i - 1] - equilibrium) * np.exp(
                -exchange * config.step_minutes
            )
            target = (
                21.1
                + 0.4 * np.sin(2 * np.pi * minute[i] / 1440)
                + occupancy[i] * 0.14 * 1.55 / airflow[i]
                + room_index * 0.1
            )
            temperature[i] = target + (temperature[i - 1] - target) * np.exp(
                -config.step_minutes / 25
            )
            humidity_target = (
                48
                + 11 * np.sin(2 * np.pi * elapsed[i] / (2.1 * 1440) + room_index * 1.8)
                + occupancy[i] * 0.22 * 1.55 / airflow[i]
                - (temperature[i] - 21) * 0.7
                + room_drift[i]
            )
            humidity[i] = np.clip(
                humidity_target
                + (humidity[i - 1] - humidity_target) * np.exp(-config.step_minutes / 35),
                15,
                90,
            )
        values = {
            "temperature": temperature,
            "humidity": humidity,
            "pressure": pressure,
            "co2": co2,
        }
        noise = {"temperature": 0.16, "humidity": 0.7, "pressure": 0.08, "co2": 15.0}
        impulses = {"temperature": 13, "humidity": 34, "pressure": 24, "co2": 1800}
        for sensor in SENSORS:
            n = len(times)
            clean = values[sensor]
            measured = clean + rng.normal(0, noise[sensor], n)
            fault = np.full(n, "noise", dtype=object)
            spikes = rng.random(n) < config.spike_rate
            missing = rng.random(n) < config.missing_rate
            spikes[:3] = False
            missing[:3] = False
            measured[spikes] += rng.choice((-1, 1), spikes.sum()) * impulses[sensor]
            fault[spikes] = "spike"
            if n > 30 and config.missing_rate > 0:
                position = int(rng.integers(10, n - 15))
                missing[position : position + 9] = True
            measured[missing] = np.nan
            fault[missing] = "missing"
            part = pd.DataFrame(
                {
                    "row_id": np.arange(row_id, row_id + n),
                    "room": room,
                    "sensor": sensor,
                    "timestamp": times,
                    "raw_value": measured,
                    "fault": fault,
                }
            )
            row_id += n
            truth.append(
                pd.DataFrame(
                    {
                        "room": room,
                        "sensor": sensor,
                        "timestamp": times,
                        "reference": clean,
                        "occupancy": occupancy,
                    }
                )
            )
            count = int(n * config.duplicate_rate)
            if count:
                copies = part.iloc[rng.choice(n, count, replace=False)].copy()
                copies["row_id"] = np.arange(row_id, row_id + count)
                copies["fault"] = "duplicate"
                row_id += count
                part = pd.concat([part, copies], ignore_index=True)
            records.append(part)
    raw = (
        pd.concat(records, ignore_index=True)
        .sort_values(["timestamp", "row_id"])
        .reset_index(drop=True)
    )
    return raw, pd.concat(truth, ignore_index=True)
