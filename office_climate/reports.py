from __future__ import annotations

import base64
import html
import io
import json
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

from . import __version__
from .analytics import analyze
from .compression import decode
from .config import SENSORS, Config

COLORS = ("#087f8c", "#e0a23e", "#6785c0", "#b85f80", "#64a491", "#9d81c0", "#b67f55", "#7c929d")


def style() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#d6dfe7",
            "axes.labelcolor": "#42566b",
            "xtick.color": "#53677a",
            "ytick.color": "#53677a",
            "text.color": "#20364a",
            "axes.titleweight": 700,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "grid.color": "#e9eef3",
            "grid.linewidth": 0.7,
        }
    )


def sensor_chart(frame: pd.DataFrame, config: Config, sensor: str, compare: bool = False):
    style()
    fig, ax = plt.subplots(figsize=(11, 3.6), layout="constrained")
    for i, (room, group) in enumerate(frame[frame.sensor.eq(sensor)].groupby("room", sort=True)):
        group = group.sort_values("timestamp")
        if compare:
            ax.plot(
                group.timestamp,
                group.raw_value,
                color="#c46958",
                alpha=0.4,
                linewidth=0.8,
                label="Raw readings",
            )
        ax.plot(
            group.timestamp,
            group.value,
            color=COLORS[i % len(COLORS)],
            linewidth=1.1,
            label=room if not compare else "Edge output",
        )
    if sensor == "humidity":
        ax.axhspan(
            config.humidity_min,
            config.humidity_max,
            color="#087f8c",
            alpha=0.07,
            label=f"Optimal profile · {config.humidity_min:g}–{config.humidity_max:g}% RH",
        )
    if sensor == "co2":
        ax.axhline(
            config.co2_limit,
            color="#c17c27",
            linestyle="--",
            linewidth=1,
            label=f"Model threshold · {config.co2_limit:g} ppm",
        )
    ax.set_ylabel(f"{SENSORS[sensor]['label']} · {SENSORS[sensor]['unit']}")
    ax.set_xlabel(f"Local time · {config.timezone}")
    locator = mdates.AutoDateLocator(minticks=4, maxticks=7, tz=ZoneInfo(config.timezone))
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, tz=ZoneInfo(config.timezone)))
    ax.grid(axis="y")
    ax.legend(loc="upper left", frameon=False, ncols=2, fontsize=8)
    return fig


def correlation_chart(summary: dict, room: str):
    style()
    matrix = np.array(summary["correlations"][room], dtype=float)
    labels = [v["label"] for v in SENSORS.values()]
    fig, ax = plt.subplots(figsize=(6.2, 4.6), layout="constrained")
    sns.heatmap(
        matrix,
        mask=np.isnan(matrix),
        vmin=-1,
        vmax=1,
        center=0,
        cmap=sns.diverging_palette(32, 180, as_cmap=True),
        annot=True,
        fmt=".2f",
        square=True,
        linewidths=0.8,
        xticklabels=labels,
        yticklabels=labels,
        cbar_kws={"label": "Pearson r", "shrink": 0.8},
        ax=ax,
    )
    ax.set_title(room, loc="left", pad=15)
    ax.set_xlabel("")
    ax.set_ylabel("")
    ax.tick_params(axis="x", rotation=0)
    return fig


def amplitude_chart(summary: dict):
    style()
    daily = pd.DataFrame(summary["daily_temperature"])
    fig, ax = plt.subplots(figsize=(11, 3.6), layout="constrained")
    days = sorted(daily.day.unique())
    rooms = sorted(daily.room.unique())
    width = 0.8 / len(rooms)
    for i, room in enumerate(rooms):
        indexed = daily[daily.room.eq(room)].set_index("day").reindex(days)
        ax.bar(
            np.arange(len(days)) + (i - (len(rooms) - 1) / 2) * width,
            indexed.amplitude,
            width=width,
            color=COLORS[i % len(COLORS)],
            label=room,
        )
    ax.set_xticks(range(len(days)), days, rotation=20, ha="right")
    ax.set_ylabel("Daily temperature amplitude · °C")
    ax.set_xlabel("Local calendar day")
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    ax.legend(frameon=False, ncols=3, fontsize=8)
    return fig


def png(figure) -> bytes:
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=140, bbox_inches="tight")
    plt.close(figure)
    return buffer.getvalue()


def write_report(
    raw: bytes,
    folder: Path | str,
    origin: str,
    manifest: dict | None = None,
    quality: dict | None = None,
) -> dict:
    document, frame, config = decode(raw)
    summary = analyze(frame, config)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "payload.json").write_bytes(raw)
    frame.to_csv(folder / "measurements.csv", index=False)
    pd.DataFrame(
        summary["events"], columns=["room", "sensor", "kind", "start", "end", "minutes"]
    ).to_csv(folder / "events.csv", index=False)
    pd.DataFrame(summary["daily_temperature"]).to_csv(folder / "daily_temperature.csv", index=False)
    source = {
        "origin": origin,
        "data_type": "simulation",
        "run_id": document["run_id"],
        "app_version": __version__,
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "transfer": manifest,
    }
    result = {"source": source, "config": config.to_dict(), "summary": summary}
    if quality is not None:
        result["quality"] = quality
    (folder / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    images = []
    for sensor, specification in SENSORS.items():
        data = png(sensor_chart(frame, config, sensor))
        filename = sensor + ".png"
        (folder / filename).write_bytes(data)
        images.append((specification["label"], data))
    data = png(amplitude_chart(summary))
    (folder / "daily_amplitude.png").write_bytes(data)
    images.append(("Daily temperature amplitude", data))
    for i, room in enumerate(config.rooms, 1):
        data = png(correlation_chart(summary, room))
        (folder / f"correlation_{i}.png").write_bytes(data)
        images.append((f"Correlations · {room}", data))
    table = (
        pd.DataFrame(summary["statistics"])
        .round(3)
        .to_html(index=False, border=0, classes="statistics")
    )
    amplitudes = " · ".join(
        f"{html.escape(room)}: {value:.2f} °C"
        if value is not None
        else f"{html.escape(room)}: unavailable"
        for room, value in summary["mean_daily_amplitude"].items()
    )
    sections = "".join(
        f'<section><h2>{html.escape(title)}</h2><img alt="{html.escape(title)}" src="data:image/png;base64,{base64.b64encode(data).decode()}" /></section>'
        for title, data in images
    )
    coverage = summary["coverage_percent"]
    within = summary["humidity"]["within_percent"]
    within_text = f"{within:.2f}%" if within is not None else "Unavailable"
    report = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Office Climate Monitor · Analysis</title><style>body{{margin:0;background:#f4f7fa;color:#193047;font:15px/1.65 system-ui,sans-serif}}main{{max-width:1160px;margin:auto;padding:40px 24px}}header{{background:#102338;color:white;padding:30px;border-radius:14px}}h1{{margin:8px 0;font-size:32px}}h2{{font-size:20px}}.eyebrow{{color:#86ded1;letter-spacing:2px;font-size:12px}}section{{background:white;padding:24px;margin:20px 0;border-radius:12px;overflow-x:auto}}img{{width:100%;height:auto}}table{{border-collapse:collapse;width:100%;font-size:12px}}th,td{{padding:9px;text-align:left;border-bottom:1px solid #e4ebf1}}th{{background:#f2f6f9}}.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin:20px 0}}.metric{{background:white;padding:20px;border-radius:10px}}.value{{display:block;font-size:26px;font-weight:650;color:#087f8c}}footer{{color:#52687b;font-size:12px}}</style></head><body><main><header><div class="eyebrow">OFFICE CLIMATE MONITOR</div><h1>Climate analysis</h1><div>{html.escape(origin)} · Simulated sensor data</div><div>{html.escape(document["run_id"])}</div></header><div class="metrics"><div class="metric">Measurements<span class="value">{len(frame):,}</span></div><div class="metric">Data coverage<span class="value">{coverage:.2f}%</span></div><div class="metric">Humidity within profile<span class="value">{within_text}</span></div></div><section><h2>Measurement statistics</h2>{table}</section><section><h2>Daily variation</h2><p>{amplitudes}</p><p>Mean amplitudes use full local days with at least 95% data coverage.</p></section>{sections}<footer>Humidity profile: {config.humidity_min:g}–{config.humidity_max:g}% RH · {html.escape(summary["humidity"]["reference"])}; model CO₂ threshold: {config.co2_limit:g} ppm. These comparisons are not a workplace compliance assessment. Version {__version__}.</footer></main></body></html>"""
    (folder / "report.html").write_text(report, encoding="utf-8")
    return result


def archive_report(folder: Path | str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(Path(folder).iterdir()):
            if path.is_file():
                archive.write(path, path.name)
    return buffer.getvalue()
