from __future__ import annotations

import numpy as np
import pandas as pd

from .config import SENSORS, Config


def process(raw: pd.DataFrame, config: Config) -> pd.DataFrame:
    unique = raw.sort_values("row_id").drop_duplicates(["room", "sensor", "timestamp"])
    chunks: list[pd.DataFrame] = []
    for (_, sensor), group in unique.groupby(["room", "sensor"], sort=True):
        frame = group.sort_values("timestamp").copy()
        low, high = SENSORS[sensor]["limits"]
        output: list[float] = []
        statuses: list[str] = []
        reasons: list[str] = []
        previous = None
        previous_time = None
        ema = None
        gap = 0
        for timestamp, raw_value in zip(frame["timestamp"], frame["raw_value"], strict=True):
            reason = "valid"
            if not np.isfinite(raw_value):
                reason = "missing"
            elif not low <= raw_value <= high:
                reason = "physical_limit"
            elif previous is not None:
                delta = max(
                    1,
                    min((timestamp - previous_time).total_seconds() / 60, config.step_minutes * 4),
                )
                if abs(raw_value - previous) > SENSORS[sensor]["jump"] * delta:
                    reason = "rate_limit"
            if reason == "valid":
                previous, previous_time, gap = float(raw_value), timestamp, 0
                ema = (
                    previous if ema is None else config.alpha * previous + (1 - config.alpha) * ema
                )
                output.append(ema)
                statuses.append("filtered")
            else:
                gap += 1
                available = ema is not None and gap <= config.fill_steps
                output.append(ema if available else np.nan)
                statuses.append("imputed" if available else "unresolved")
            reasons.append(reason)
        frame["value"], frame["status"], frame["reason"] = output, statuses, reasons
        chunks.append(frame.drop(columns="fault", errors="ignore"))
    return (
        pd.concat(chunks, ignore_index=True)
        .sort_values(["room", "sensor", "timestamp"])
        .reset_index(drop=True)
    )


def quality(raw: pd.DataFrame, processed: pd.DataFrame, truth: pd.DataFrame) -> dict:
    metrics = []
    joined = processed.merge(truth, on=["room", "sensor", "timestamp"], validate="one_to_one")
    for sensor, frame in joined.groupby("sensor"):
        pairs = frame[["raw_value", "value", "reference"]].dropna()
        before = pairs["raw_value"] - pairs["reference"]
        after = pairs["value"] - pairs["reference"]
        metrics.append(
            {
                "sensor": sensor,
                "pairs": len(pairs),
                "mae_before": float(before.abs().mean()) if len(pairs) else None,
                "mae_after": float(after.abs().mean()) if len(pairs) else None,
                "rmse_before": float(np.sqrt((before**2).mean())) if len(pairs) else None,
                "rmse_after": float(np.sqrt((after**2).mean())) if len(pairs) else None,
            }
        )
    return {
        "raw_records": len(raw),
        "unique_records": len(processed),
        "duplicates": len(raw) - len(processed),
        "missing_before": int(processed["raw_value"].isna().sum()),
        "missing_after": int(processed["value"].isna().sum()),
        "imputed": int(processed["status"].eq("imputed").sum()),
        "rejected": int(processed["reason"].isin(["physical_limit", "rate_limit"]).sum()),
        "coverage_percent": float(processed["value"].notna().mean() * 100),
        "reference_metrics": metrics,
    }
