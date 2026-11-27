from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

DATABASE_URL = "https://office-climate-62707-default-rtdb.firebaseio.com"
PROJECT_ID = "office-climate-62707"
SECRET_NAME = "OFFICE_FIREBASE_SERVICE_ACCOUNT"
MAX_EXPORT_BYTES = 128 * 1024 * 1024
SENSORS = {
    "temperature": {"label": "Temperature", "unit": "°C", "limits": (5.0, 45.0), "jump": 0.8},
    "humidity": {"label": "Humidity", "unit": "% RH", "limits": (0.0, 100.0), "jump": 5.0},
    "pressure": {"label": "Pressure", "unit": "hPa", "limits": (850.0, 1100.0), "jump": 0.8},
    "co2": {"label": "CO₂", "unit": "ppm", "limits": (250.0, 10000.0), "jump": 140.0},
}


@dataclass(frozen=True)
class Config:
    start: str = "2026-11-02"
    days: int = 7
    step_minutes: int = 1
    rooms: tuple[str, ...] = ("Open space", "Private office", "Meeting room")
    timezone: str = "Europe/Kyiv"
    seed: int = 42
    scenario: str = "normal"
    missing_rate: float = 0.012
    spike_rate: float = 0.004
    duplicate_rate: float = 0.001
    alpha: float = 0.45
    fill_steps: int = 3
    humidity_min: float = 40.0
    humidity_max: float = 60.0
    co2_limit: float = 1000.0
    repeats: int = 5

    def __post_init__(self) -> None:
        date.fromisoformat(self.start)
        ZoneInfo(self.timezone)
        for field, low, high in (
            ("days", 1, 31),
            ("seed", 0, 2**32 - 1),
            ("fill_steps", 0, 10),
            ("repeats", 1, 15),
        ):
            value = getattr(self, field)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{field} must be an integer from {low} to {high}.")
        if type(self.step_minutes) is not int or self.step_minutes not in (1, 2, 5, 10, 15, 30, 60):
            raise ValueError("The sampling interval must divide one hour.")
        if not isinstance(self.rooms, tuple) or not 1 <= len(self.rooms) <= 8:
            raise ValueError("Provide one to eight room names.")
        if any(
            not isinstance(x, str) or not x.strip() or x != x.strip() or len(x) > 60
            for x in self.rooms
        ) or len(set(self.rooms)) != len(self.rooms):
            raise ValueError("Room names must be unique, nonempty and at most 60 characters.")
        if self.scenario not in ("normal", "busy", "poor_ventilation"):
            raise ValueError("Unknown simulation scenario.")
        for field in (
            "missing_rate",
            "spike_rate",
            "duplicate_rate",
            "alpha",
            "humidity_min",
            "humidity_max",
            "co2_limit",
        ):
            value = getattr(self, field)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"{field} must be a finite number.")
        if any(
            not 0 <= getattr(self, x) <= 0.2
            for x in ("missing_rate", "spike_rate", "duplicate_rate")
        ):
            raise ValueError("Fault rates must be between 0 and 0.2.")
        if (
            not 0 < self.alpha <= 1
            or not 0 <= self.humidity_min < self.humidity_max <= 100
            or not 400 <= self.co2_limit <= 10000
        ):
            raise ValueError("Invalid smoothing factor or analysis thresholds.")
        estimated_bytes = (
            len(self.grid()) * 4 * sum(192 + len(room.encode("utf-8")) for room in self.rooms)
        )
        if estimated_bytes > MAX_EXPORT_BYTES:
            raise ValueError(
                "This scenario exceeds the export size budget. Reduce the duration or number of rooms."
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Config:
        if not isinstance(value.get("rooms", ()), (list, tuple)):
            raise ValueError("Room names must be an array.")
        return cls(**{**value, "rooms": tuple(value.get("rooms", cls().rooms))})

    def grid(self) -> pd.DatetimeIndex:
        start = pd.Timestamp(self.start, tz=self.timezone)
        end = start + pd.DateOffset(days=self.days)
        return pd.date_range(
            start, end, freq=f"{self.step_minutes}min", inclusive="left"
        ).tz_convert("UTC")

    @property
    def expected(self) -> int:
        return len(self.grid()) * len(self.rooms) * len(SENSORS)
