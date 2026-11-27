from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from .cloud import Cloud, FirebaseGateway
from .compression import canonical
from .config import DATABASE_URL, SENSORS, Config
from .project import Project
from .reports import amplitude_chart, archive_report, correlation_chart, sensor_chart

PAGES = ["Overview", "Modeling & quality", "Analytics", "Compression", "Cloud"]


def settings_path() -> Path:
    if os.environ.get("OFFICE_CLIMATE_SETTINGS"):
        return Path(os.environ["OFFICE_CLIMATE_SETTINGS"])
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
    return root / "OfficeClimateMonitor" / "connection.json"


def settings() -> dict:
    try:
        saved = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {
        "url": os.environ.get("FIREBASE_DATABASE_URL", saved.get("url", DATABASE_URL)),
        "key_path": os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", saved.get("key_path", "")),
    }


def error_message(error: Exception) -> None:
    if isinstance(error, (ValueError, FileNotFoundError)):
        st.error(str(error))
    else:
        st.error(
            "The operation could not be completed. Check your network, service account permissions and local file access."
        )


def plot(figure) -> None:
    st.pyplot(figure, width="stretch")
    plt.close(figure)


def metrics(items: list[tuple[str, str]]) -> None:
    for col, (label, value) in zip(st.columns(len(items)), items, strict=True):
        with col.container(border=True):
            st.metric(label, value)


def overview(project: Project, run_id: str | None) -> None:
    st.title("Office climate")
    st.caption("Indoor conditions across your workspace")
    if not run_id:
        with st.container(border=True):
            st.subheader("Your workspace is ready")
            if st.button("Create simulation", type="primary"):
                st.session_state["pending_page"] = "Modeling & quality"
                st.rerun()
        return
    data = project.database.metadata(run_id)
    config = Config.from_dict(data["config"])
    frame = project.database.frame(run_id)
    a, b = st.columns([1, 2])
    selected = a.selectbox("Room", ["All rooms", *config.rooms])
    period = b.date_input(
        "Display range",
        value=(
            date.fromisoformat(config.start),
            date.fromisoformat(config.start) + timedelta(days=config.days - 1),
        ),
        min_value=date.fromisoformat(config.start),
        max_value=date.fromisoformat(config.start) + timedelta(days=config.days - 1),
    )
    if selected != "All rooms":
        frame = frame[frame.room.eq(selected)]
    if isinstance(period, tuple) and len(period) == 2:
        start = pd.Timestamp(period[0], tz=config.timezone).tz_convert("UTC")
        end = (pd.Timestamp(period[1], tz=config.timezone) + pd.DateOffset(days=1)).tz_convert(
            "UTC"
        )
        frame = frame[frame.timestamp.between(start, end, inclusive="left")]
    means = frame.groupby("sensor").value.mean()
    metrics(
        [
            (
                spec["label"],
                f"{means.get(sensor, float('nan')):.1f} {spec['unit']}"
                if pd.notna(means.get(sensor))
                else "—",
            )
            for sensor, spec in SENSORS.items()
        ]
    )
    with st.container(border=True):
        st.subheader("Climate trends")
        sensor = st.radio(
            "Parameter",
            list(SENSORS),
            format_func=lambda x: SENSORS[x]["label"],
            horizontal=True,
            label_visibility="collapsed",
        )
        plot(sensor_chart(frame, config, sensor))
    left, right = st.columns([2, 1])
    with left.container(border=True):
        st.subheader("Room summary")
        table = (
            frame.pivot_table(index="room", columns="sensor", values="value", aggfunc="mean")
            .reindex(columns=list(SENSORS))
            .rename(columns={k: f"{v['label']} · {v['unit']}" for k, v in SENSORS.items()})
        )
        st.dataframe(table.round(1), width="stretch")
    with right.container(border=True):
        st.subheader("Data coverage")
        coverage = float(frame.value.notna().mean()) if len(frame) else 0
        st.metric("Available measurements", f"{coverage:.2%}")
        st.progress(coverage)
        st.caption(f"{frame.value.notna().sum():,} of {len(frame):,} measurements")


def modeling(project: Project, run_id: str | None) -> None:
    st.title("Modeling & quality")
    st.caption("Reproducible office scenarios and sensor data quality")
    create, inspect = st.tabs(["New simulation", "Data quality"])
    with create, st.form("simulation"):
        left, right = st.columns(2)
        names = left.text_area(
            "Rooms · one per line", "Open space\nPrivate office\nMeeting room", height=120
        )
        start = left.date_input("Start date · Europe/Kyiv", date(2026, 11, 2))
        days = left.number_input("Duration · days", 1, 31, 7)
        step = left.selectbox("Sampling interval · minutes", [1, 2, 5, 10, 15, 30, 60])
        seed = left.number_input("Random seed", 0, 2**32 - 1, 42)
        scenarios = {
            "normal": "Regular working week",
            "busy": "High occupancy",
            "poor_ventilation": "Reduced ventilation",
        }
        scenario = right.selectbox("Scenario", list(scenarios), format_func=scenarios.get)
        missing = right.slider("Missing readings · %", 0.0, 20.0, 1.2, 0.1)
        spikes = right.slider("Impulse errors · %", 0.0, 20.0, 0.4, 0.1)
        alpha = right.slider("Smoothing factor", 0.1, 1.0, 0.45, 0.05)
        humidity = right.slider("Humidity profile · % RH", 0, 100, (40, 60))
        co2 = right.number_input("CO₂ model threshold · ppm", 400, 10000, 1000, 50)
        submit = st.form_submit_button(
            "Run simulation", type="primary", icon=":material/play_arrow:"
        )
    if submit:
        try:
            config = Config(
                start=str(start),
                days=int(days),
                step_minutes=int(step),
                seed=int(seed),
                rooms=tuple(x.strip() for x in names.splitlines() if x.strip()),
                scenario=scenario,
                missing_rate=missing / 100,
                spike_rate=spikes / 100,
                alpha=alpha,
                humidity_min=humidity[0],
                humidity_max=humidity[1],
                co2_limit=float(co2),
            )
            with st.spinner("Processing sensor data…"):
                result = project.create(config)
            st.session_state["pending_run"] = result
            st.session_state["pending_page"] = "Overview"
            st.rerun()
        except Exception as error:
            error_message(error)
    with inspect:
        if run_id:
            data = project.database.metadata(run_id)
            quality = data["quality"]
            metrics(
                [
                    ("Coverage", f"{quality['coverage_percent']:.2f}%"),
                    ("Duplicates removed", f"{quality['duplicates']:,}"),
                    ("Imputed readings", f"{quality['imputed']:,}"),
                    ("Unresolved gaps", f"{quality['missing_after']:,}"),
                ]
            )
            a, b = st.columns(2)
            room = a.selectbox("Room", data["config"]["rooms"], key="quality_room")
            sensor = b.selectbox(
                "Sensor",
                list(SENSORS),
                format_func=lambda x: SENSORS[x]["label"],
                key="quality_sensor",
            )
            frame = project.database.frame(run_id)
            with st.container(border=True):
                st.subheader("Before and after edge processing")
                plot(
                    sensor_chart(
                        frame[frame.room.eq(room)],
                        Config.from_dict(data["config"]),
                        sensor,
                        compare=True,
                    )
                )
            st.subheader("Reference accuracy")
            st.dataframe(
                pd.DataFrame(quality["reference_metrics"]).round(3),
                hide_index=True,
                width="stretch",
            )
            st.subheader("Processed observations")
            filtered = frame[frame.room.eq(room) & frame.sensor.eq(sensor)]
            st.dataframe(filtered.tail(2000), hide_index=True, width="stretch")
        else:
            st.caption("No simulation selected")


def analytics(project: Project, run_id: str) -> None:
    data = project.database.metadata(run_id)
    config = Config.from_dict(data["config"])
    summary = data["summary"]
    st.title("Climate analytics")
    st.caption("Complete local days, threshold events and parameter relationships")
    within = summary["humidity"]["within_percent"]
    metrics(
        [
            ("Humidity within profile", f"{within:.1f}%" if within is not None else "—"),
            ("CO₂ above threshold", f"{summary['co2']['above_minutes']:,} room-min"),
            ("Recorded events", f"{len(summary['events']):,}"),
        ]
    )
    tabs = st.tabs(["Temperature", "Humidity", "CO₂", "Pressure", "Correlations"])
    frame = project.database.frame(run_id)
    with tabs[0]:
        with st.container(border=True):
            st.subheader("Daily temperature amplitude")
            plot(amplitude_chart(summary))
        st.dataframe(
            pd.DataFrame(
                [
                    {"room": k, "Mean daily amplitude · °C": v}
                    for k, v in summary["mean_daily_amplitude"].items()
                ]
            ).round(3),
            hide_index=True,
            width="stretch",
        )
        st.dataframe(
            pd.DataFrame(summary["daily_temperature"]).round(2), hide_index=True, width="stretch"
        )
    for tab, sensor in zip(tabs[1:4], ["humidity", "co2", "pressure"], strict=True):
        with tab, st.container(border=True):
            plot(sensor_chart(frame, config, sensor))
            if sensor != "pressure":
                st.dataframe(
                    pd.DataFrame([x for x in summary["events"] if x["sensor"] == sensor]),
                    hide_index=True,
                    width="stretch",
                )
    with tabs[4]:
        room = st.selectbox("Room", config.rooms, key="correlation_room")
        with st.container(border=True):
            plot(correlation_chart(summary, room))
        with st.expander("Valid observation pairs"):
            st.dataframe(
                pd.DataFrame(
                    summary["pair_counts"][room], columns=list(SENSORS), index=list(SENSORS)
                ),
                width="stretch",
            )


def compression(project: Project, run_id: str) -> None:
    st.title("Compression")
    st.caption("Lossless codecs measured on the same canonical dataset")
    folder = project.folder(run_id)
    results = json.loads((folder / "compression.json").read_bytes())
    manifest = project.package(run_id)["manifest"]
    selected = next(x for x in results if x["codec"] == manifest["codec"])
    metrics(
        [
            ("Selected codec", selected["codec"].upper()),
            ("Raw JSON", f"{selected['raw_bytes'] / 1e6:.2f} MB"),
            ("Cloud package", f"{selected['package_bytes'] / 1e6:.2f} MB"),
            ("Transfer saving", f"{selected['package_saving_percent']:.1f}%"),
        ]
    )
    with st.container(border=True):
        st.subheader("Package size")
        table = pd.DataFrame(results).set_index("codec")
        st.bar_chart(
            table[["compressed_bytes", "package_bytes"]].rename(
                columns={
                    "compressed_bytes": "Compressed data",
                    "package_bytes": "JSON + Base64 package",
                }
            ),
            color=["#087f8c", "#9abac3"],
            horizontal=True,
            stack=False,
            y_label="Size · bytes",
        )
    st.dataframe(
        pd.DataFrame(results).drop(columns="verified").round(3), hide_index=True, width="stretch"
    )
    st.caption(
        f"Level 9 · one warm-up · median of {selected['repeats']} runs · selection by complete package size"
    )
    if st.button("Verify package", type="primary", icon=":material/verified:"):
        try:
            result = project.verify(run_id)
            st.success(f"Integrity verified · {result['records']:,} measurements")
        except Exception as error:
            error_message(error)
    st.code(manifest["raw_sha256"], language=None)


def cloud_page(project: Project, run_id: str | None) -> None:
    st.title("Cloud exchange")
    st.caption("Firebase Realtime Database · verified uploads and downloads")
    saved = settings()
    with st.container(border=True):
        st.subheader("Connection")
        url = st.text_input("Database URL", saved["url"])
        key = st.text_input("Service account file", saved["key_path"])
        if st.button("Connect", type="primary", icon=":material/cloud_sync:"):
            try:
                result = Cloud(FirebaseGateway(url, key)).check()
                path = settings_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(canonical({"url": url, "key_path": key.strip().strip('"')}))
                st.session_state["connected_url"] = url
                st.success(f"Connected · {result['runs']} cloud runs")
            except Exception as error:
                error_message(error)
    left, middle, right = st.columns(3)
    upload = left.button(
        "Upload selected run", disabled=run_id is None, icon=":material/upload:", width="stretch"
    )
    download = middle.button("Download latest", icon=":material/download:", width="stretch")
    verify = right.button("Run complete check", icon=":material/fact_check:", width="stretch")
    if upload or download or verify:
        try:
            cloud = Cloud(FirebaseGateway(url, key))
            with st.spinner("Verifying cloud data…"):
                if upload:
                    receipt = project.upload(run_id, cloud)
                    st.success("Upload verified")
                    st.json(receipt, expanded=False)
                elif download:
                    receipt = project.download(cloud)
                    st.session_state["cloud_report"] = receipt["report_folder"]
                    st.success("Downloaded and verified from Firebase")
                else:
                    config = (
                        Config.from_dict(project.database.metadata(run_id)["config"])
                        if run_id
                        else Config()
                    )
                    result = project.check(config, cloud)
                    st.session_state["check_result"] = result
                    st.session_state["pending_run"] = result["local"]["run_id"]
                    if result["firebase"]["status"] == "passed":
                        st.success("Local pipeline and Firebase round trip passed")
                    else:
                        st.error(
                            "Cloud verification failed. Download the verification results for details."
                        )
        except Exception as error:
            error_message(error)
    if st.session_state.get("check_result"):
        st.json(st.session_state["check_result"], expanded=False)
        st.download_button(
            "Download verification results",
            (project.root / "verification-results.zip").read_bytes(),
            file_name="verification-results.zip",
            mime="application/zip",
        )
    if st.session_state.get("cloud_report"):
        st.download_button(
            "Download cloud report",
            archive_report(st.session_state["cloud_report"]),
            file_name="cloud-analysis.zip",
            mime="application/zip",
        )


def main() -> None:
    st.set_page_config(
        page_title="Office Climate Monitor", page_icon=":material/thermostat:", layout="wide"
    )
    st.html(
        "<style>.block-container{padding-top:2rem;padding-bottom:2rem;max-width:1480px}section[data-testid='stSidebar'] h2{letter-spacing:-.03em}div[data-testid='stMetric']{min-height:90px}div[data-testid='stVerticalBlockBorderWrapper']{background:white}button{font-weight:550!important}</style>"
    )
    project = Project(
        os.environ.get(
            "OFFICE_CLIMATE_WORKSPACE", str(Path(__file__).resolve().parents[1] / "workspace")
        )
    )
    runs = project.database.runs()
    ids = [x["run_id"] for x in runs]
    pending = st.session_state.pop("pending_run", None)
    if pending in ids:
        st.session_state["run_choice"] = pending
    pending_page = st.session_state.pop("pending_page", None)
    if pending_page:
        st.session_state["page_choice"] = pending_page
    with st.sidebar:
        st.markdown("## Office Climate\nMonitor")
        st.caption("WORKSPACE ANALYTICS")
        st.divider()
        page = st.radio("Navigation", PAGES, key="page_choice", label_visibility="collapsed")
        st.divider()
        run_id = st.selectbox("Simulation", ids, key="run_choice") if ids else None
        if run_id:
            config = Config.from_dict(project.database.metadata(run_id)["config"])
            st.caption(
                f"{config.start} · {config.days} days\n\n{len(config.rooms)} rooms · {config.expected:,} readings"
            )
            st.badge("Simulated data", icon=":material/sensors:")
            st.download_button(
                "Export complete run",
                archive_report(project.folder(run_id) / "report"),
                file_name="office-climate-analysis.zip",
                mime="application/zip",
                width="stretch",
            )
    try:
        if page == "Overview":
            overview(project, run_id)
        elif page == "Modeling & quality":
            modeling(project, run_id)
        elif page == "Cloud":
            cloud_page(project, run_id)
        elif run_id and page == "Analytics":
            analytics(project, run_id)
        elif run_id:
            compression(project, run_id)
        else:
            st.title(page)
            if st.button("Create simulation", type="primary"):
                st.session_state["pending_page"] = "Modeling & quality"
                st.rerun()
    except Exception as error:
        error_message(error)
