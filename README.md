# Office Climate Monitor

Python simulation of office climate monitoring with edge data processing, SQLite storage, compression benchmarks, and cloud analytics using Firebase and Google Colab.

![Simulated office CO₂ levels over a working week](assets/office-climate-co2.png)

Model temperature, relative humidity, atmospheric pressure and CO₂ across an office. Inspect sensor faults, compare the edge output with a known reference, and follow the same dataset through local storage, compression and a verified Firebase round trip.

## Run locally

Use **64-bit Python 3.12** on Windows 11. Extract the project and double-click `start.bat`, or run:

```powershell
py -3.12 run.py
```

On first launch, the launcher installs the locked dependencies into a virtual environment. Internet access is required for that installation. The dashboard opens at `http://127.0.0.1:8501`. Stop it with Ctrl+C or the PyCharm Stop button. Use `--port 8502` if the default port is occupied.

In PyCharm, open the project directory, select a Python 3.12 interpreter and run `run.py`. The launcher uses that interpreter and installs missing project dependencies. After installation, select `.venv\Scripts\python.exe` if the launcher created the environment.

Open **Modeling & quality**, keep the default scenario and select **Run simulation**. The complete run is available in the sidebar and can be exported as a ZIP containing CSV, JSON, PNG and a standalone HTML report.

## Workspace

| View | Purpose |
| --- | --- |
| Overview | Room conditions, time series, date filters and data coverage |
| Modeling & quality | Scenario settings, raw versus processed values and reference accuracy |
| Analytics | Daily temperature variation, humidity deviations, CO₂ events, pressure and correlations |
| Compression | Actual gzip, zlib and bzip2 timings, complete package sizes and integrity checks |
| Cloud | Connection, verified upload, latest download and complete verification |

Display filters apply to the Overview charts and metrics. **Export complete run** and cloud operations always use the complete selected dataset.

The default simulation covers **three rooms, seven complete local days, one-minute sampling and four sensor types**: `3 × 7 × 1440 × 4 = 120,960` measurements, plus injected duplicate observations. Dates are interpreted in `Europe/Kyiv` and stored in UTC. Sampling counts follow the actual duration of each local day, including daylight-saving transitions.

## Firebase

Use the Firebase project configured in `office_climate/config.py` and an authorized Admin SDK service account for that project. Open **Cloud**, enter the root Realtime Database URL in **Database URL**, provide the local path to the service account JSON in **Service account file**, and select **Connect**.

Connection preferences store the database URL and credential file path in the local user configuration directory. Keep the credential file outside the repository. `GOOGLE_APPLICATION_CREDENTIALS` and `FIREBASE_DATABASE_URL` provide environment-based configuration.

The application and notebook validate the service account's project. To adapt the code to another Firebase project, update the project configuration and the project validation in `tools/build_notebook.py`, then rebuild the notebook.

**Upload selected run** writes the selected package, reads it back, verifies the compressed and restored hashes, and then marks it complete. **Download latest** fetches and verifies the latest completed upload. **Run complete check** creates a run, verifies SQLite, uploads it, downloads it and compares the restored dataset with the local bytes.

New transfers are isolated under `office_climate_monitor/v2/runs`. The `office_climate_monitor/v2/latest` pointer is updated only after a successful read-back check. Existing data under other roots is untouched. Repeating the same upload is idempotent. The application has no cloud deletion operation.

Client security rules can remain closed when using an appropriately authorized Admin SDK service account. Administrative credentials are privileged; never commit the key, paste it into notebook code or include it in an export. Firebase setup and permissions are documented in the [Admin SDK guide](https://firebase.google.com/docs/admin/setup) and [Realtime Database guide](https://firebase.google.com/docs/database/admin/start).

## Google Colab

Open `notebooks/office-climate-analysis.ipynb` through **File → Upload notebook** in [Google Colab](https://colab.research.google.com/). In **Secrets**, set `OFFICE_FIREBASE_SERVICE_ACCOUNT` to the full service account JSON and enable access for the notebook being executed. If the secret is already configured in your account, enable it for this notebook.

Run the local simulation and upload it first, then choose **Runtime → Run all** in Colab. The notebook automatically resolves the latest verified transfer, downloads it from Firebase, validates its schema and hashes, recomputes the statistics and produces a downloadable analysis archive. No run or transfer ID needs to be copied manually. An unavailable cloud dataset causes a failure; it is never replaced with generated fallback data.

The notebook contains a versioned wheel built from this repository and the locked dependency set. It installs them into an isolated Python environment, so existing Colab imports do not require a kernel restart. The service account is passed to the analysis process through stdin, without a credential file or secret command-line argument. The analysis code is bundled with the notebook and does not require a GitHub checkout.

The analysis worker sets `MPLBACKEND=Agg` before importing the plotting libraries. This allows the isolated process to generate report images even when the surrounding Colab session uses an inline Matplotlib backend.

Use a standard CPU runtime with Python 3.12–3.14. Runtime availability and versions are controlled by Google; see the [Colab FAQ](https://research.google.com/colaboratory/faq.html). A notebook link does not grant access to another user's secrets or runtime.

## Model and analysis

Room capacities, volumes and air-exchange rates determine the CO₂ response. The model assumes an emission rate of 0.018 m³ per person per hour and an outdoor background of 425 ppm. Temperature and humidity respond with separate time constants to occupancy, the daily cycle and ventilation-related conditions. Atmospheric pressure follows a shared weather signal; room noise is independent. Scenarios cover a regular working week, high occupancy and reduced ventilation. These are explicit simulation assumptions, not measurements or a calibrated building model.

The seeded generator adds Gaussian noise, impulses, random missing readings, nine-sample gaps and duplicates. The first three samples retain ordinary noise but exclude injected missing values and impulses. The edge processor keeps the earliest duplicate, checks physical bounds and changes per minute, applies limited forward filling and an exponential moving average. Only current and past readings are used. Long gaps remain missing; the reference is used exclusively for evaluation. MAE and RMSE comparisons use identical valid before/after/reference pairs.

Daily temperature amplitude is `maximum − minimum`. Its mean uses full local calendar days with at least 95% coverage. Statistics use sample standard deviation (`ddof=1`). Humidity bounds are inclusive. CO₂ duration counts valid sample intervals; totals across rooms are expressed in room-minutes. Missing readings break event sequences. Correlation matrices use paired timestamps, include valid-pair counts and leave undefined correlations empty.

The default humidity profile is **40–60% RH**, based on optimal conditions in **DSN 3.3.6.042-99, section 1.1.4 and table 1** ([document](https://zakon.rada.gov.ua/rada/show/va042282-99#Text), [text mirror](https://docs.dtkt.ua/doc/va042282-99)). The CO₂ threshold of **1,000 ppm** is a configurable model threshold. Deviation from the optimal humidity profile is not a determination of unacceptable workplace conditions. The application does not certify regulatory compliance.

SQLite contains eight related tables: `runs`, `rooms`, `sensors`, `observations`, `measurements`, `reference_values`, `compression_results` and `transfers`. Foreign keys are enabled on every connection. Original observations, injected-fault labels and the reference remain available locally; the cloud dataset contains raw and processed measurements with quality flags.

All three compression codecs receive identical canonical UTF-8 JSON, with explicit units, schema version and nulls for missing values. Benchmarks use level 9, one warm-up and repeated measurements; the displayed timing is the median. The selected codec minimizes the **complete JSON/Base64 package size**, with compression time as a tie-breaker. SHA-256 checks both compressed and original bytes. Restoration rejects incomplete, oversized, corrupted or mismatched transfers.

## Automated verification

Run a complete local check:

```powershell
py -3.12 run.py --check
```

Include real Firebase upload and download:

```powershell
py -3.12 run.py --check --cloud --credentials "../private/service-account.json"
```

Replace the example credential path with the path to your own local file outside the repository. Add `--quick` for a small verification dataset. Results are saved to `workspace/last_check.json` and `workspace/verification-results.zip`.

The local complete check verifies SQLite and, when requested, the Firebase round trip. It records `google_colab.status` as `not_run` because Colab executes separately. After running the notebook in Google Colab, use `verification.json` inside `office-climate-analysis.zip` to confirm that stage: it records the execution environment, record counts, integrity result and restored dataset checksum.

The CLI also supports individual operations:

```powershell
python -m office_climate run
python -m office_climate list
python -m office_climate verify --run-id RUN_ID
python -m office_climate upload
python -m office_climate download
```

Use `--workspace` to select a different data directory. Runtime data, database files and reports are generated under `workspace/` and excluded from Git.

## Development

```powershell
python -m pip install -r requirements.lock
python -m pip install -e ".[dev]"
python -m ruff check .
python -m ruff format --check .
python -m pytest --cov=office_climate
python tools/build_notebook.py
python -m build
python -m pip_audit -r requirements.lock
```

Rebuild the notebook after changing application code or dependencies. Tests compare its embedded wheel with the current source files to prevent stale notebook distributions. GitHub Actions runs quality checks, tests and wheel builds on Python 3.12 for Linux and Windows. Cloud unit tests use an explicitly labelled memory transport; real Firebase checks run separately with authorized credentials.

The practical workflow covers sensor simulation, edge preprocessing, relational SQLite storage, analysis, three-codec benchmarking, Firebase storage and retrieval, and a statistical report in Google Colab. A run is reproducible from its saved configuration, random seed and environment metadata.

## Validation

Validation results recorded on **2026-11-28** include native execution on **Windows 11 with Python 3.12**, execution in a **Google-hosted Colab runtime with Python 3.13**, and GitHub Actions checks on **Windows and Ubuntu with Python 3.12**.

| Check | Result |
| --- | --- |
| Automated tests | **64 passed** |
| Ruff analysis and formatting | Passed |
| Streamlit views | All five pages passed AppTest rendering checks |
| Windows application | Launched successfully; simulation, dashboard and cloud exchange were exercised |
| GitHub Actions | Windows and Ubuntu verification jobs completed successfully |
| SQLite | Integrity `ok`; no foreign-key violations |
| Reference scenario | **120,960** records; **120,888** available readings; **72** unresolved gaps; **99.94%** coverage |
| Real Firebase round trip | Upload, read-back and independent download passed; restored SHA-256 matched the SQLite dataset |
| Compression | All three codecs restored identical bytes; **bzip2** produced the smallest complete package in the reference scenario |
| Compression chart | Compressed data and the complete JSON/Base64 package are displayed as separate horizontal bars |
| Google Colab | Downloaded and verified **120,960** Firebase records, generated charts and exported the analysis archive |
| Report consistency | CSV and JSON records matched; statistics, daily amplitudes and correlations were independently recalculated and matched the exported results |
| Report images | All eight reference-scenario PNGs were valid and matched the images saved in the HTML report and executed notebook |

For the reference scenario, the complete bzip2 package was approximately **3.05 MB**, compared with **14.21 MB** of canonical JSON, giving **78.6%** transfer-size savings. MB denotes decimal megabytes. Sizes and timings depend on the dataset, configuration and execution environment.

GitHub Actions records the outcome of each CI run. Local verification archives and the Colab analysis archive contain the corresponding execution metadata and integrity results. Retain those artifacts when reproducing an experiment.

## Repository contents

| Path | Purpose |
| --- | --- |
| `run.py`, `start.bat`, `app.py` | Local launcher and dashboard entry points |
| `office_climate/` | Simulation, processing, SQLite, analytics, compression, cloud exchange and reporting |
| `notebooks/office-climate-analysis.ipynb` | Self-contained Colab analysis notebook |
| `tools/build_notebook.py` | Builds the notebook with the current project package |
| `tests/` | Automated pipeline, cloud transport, dashboard and notebook checks |
| `requirements.lock`, `pyproject.toml` | Dependency lock and package configuration |
| `.github/workflows/ci.yml` | Windows and Linux CI workflow |

Runtime datasets, reports, virtual environments and credentials are kept outside version control. Share the source archive separately from any private credentials or local connection settings.
