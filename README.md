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

The configured project is `office-climate-62707`; its Realtime Database URL is:

```text
https://office-climate-62707-default-rtdb.firebaseio.com
```

Open **Cloud**, enter the path to your service account JSON in **Service account file**, and select **Connect**. The application saves only the URL and file path in the user configuration directory: `%LOCALAPPDATA%\OfficeClimateMonitor\connection.json` on Windows. Keep the key outside the repository. `GOOGLE_APPLICATION_CREDENTIALS` and `FIREBASE_DATABASE_URL` can override these settings.

**Upload selected run** writes the selected package, reads it back, verifies the compressed and restored hashes, and then marks it complete. **Download latest** fetches and verifies the latest completed upload. **Run complete check** creates a run, verifies SQLite, uploads it, downloads it and compares the restored dataset with the local bytes.

New transfers are isolated under `office_climate_monitor/v2/runs`. The `office_climate_monitor/v2/latest` pointer is updated only after a successful read-back check. Existing data under other roots is untouched. Repeating the same upload is idempotent. The application has no cloud deletion operation.

Client security rules can remain closed when using an appropriately authorized Admin SDK service account. Administrative credentials are privileged; never commit the key, paste it into notebook code or include it in an export. Firebase setup and permissions are documented in the [Admin SDK guide](https://firebase.google.com/docs/admin/setup) and [Realtime Database guide](https://firebase.google.com/docs/database/admin/start).

## Google Colab

Open `notebooks/office-climate-analysis.ipynb` through **File → Upload notebook** in [Google Colab](https://colab.research.google.com/). In **Secrets**, set `OFFICE_FIREBASE_SERVICE_ACCOUNT` to the full service account JSON and enable access for the notebook being executed. If the secret is already configured in your account, enable it for this notebook.

Run the local simulation and upload it first, then choose **Runtime → Run all** in Colab. The notebook automatically resolves the latest verified transfer, downloads it from Firebase, validates its schema and hashes, recomputes the statistics and produces a downloadable analysis archive. No run or transfer ID needs to be copied manually. An unavailable cloud dataset causes a failure; it is never replaced with generated fallback data.

The notebook contains a versioned wheel built from this repository and the locked dependency set. It installs them into an isolated Python environment, so existing Colab imports do not require a kernel restart. The service account is passed to the analysis process through stdin, without a credential file or secret command-line argument. The notebook is usable before the GitHub repository has been populated.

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
py -3.12 run.py --check --cloud --credentials "C:\path\to\service-account.json"
```

Add `--quick` for a small verification dataset. Results are saved to `workspace/last_check.json` and `workspace/verification-results.zip`. Each service has its own status; a local success does not imply Firebase or Google Colab success.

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

Validated on **2026-11-27** with CPython **3.12.14** on Linux x86_64, including a clean environment installed from `requirements.lock` and an extracted project path containing spaces and Cyrillic characters.

| Check | Result |
| --- | --- |
| Automated tests | **64 passed** |
| Package statement coverage | **83.9%** (889 of 1059); subprocess CLI execution is outside this measurement |
| Ruff analysis and formatting | Passed |
| Streamlit views | All five pages passed AppTest rendering checks |
| Launcher | Clean-environment check passed; server health endpoint returned HTTP 200 |
| SQLite | Integrity `ok`; no foreign-key violations |
| Complete local scenario | **120,960** measurements; **99.9405%** data coverage |
| Real Firebase round trip | Upload, read-back and independent download passed; restored SHA-256 matched the SQLite dataset |
| Compression | All three codecs restored identical bytes; selected **bzip2**, with **78.57%** saving for the complete JSON/Base64 package |
| Notebook environment | Isolated installation and the actual analysis worker were replayed locally; the worker downloaded and verified all 120,960 Firebase measurements |
| Runtime dependency audit | No known vulnerabilities reported by pip-audit on the validation date |
| Windows dependency compatibility | Binary dependency resolution succeeded for Windows x64 / Python 3.12 |

The verified cloud run is `20261127T211852_e5d63ad6`, transfer `1078e2b80732f430a426920b`. Its restored dataset SHA-256 is:

```text
00caa9a9492ea9a43b4c7eb20e5e22799f80472a33e79791828752eb1d52f222
```

The final native Windows/PyCharm launch and execution in Google's managed Colab runtime remain to be performed on those systems. The browser preview was unavailable in the build environment; UI verification used Streamlit's application testing API rather than a claimed visual screenshot review. GitHub Actions is prepared and runs after publication. The test suite reports ten nonfatal seaborn/Matplotlib deprecation warnings.

## Publish to GitHub

For the empty repository prepared for this project:

```powershell
git init -b main
git add .
git commit -m "Build office climate simulation and cloud analytics"
git remote add origin https://github.com/snakyv/office-climate-monitor.git
git push -u origin main
```

Keep generated data and credentials outside the commit. This source archive contains one README, one Colab notebook, the application, its tests and required configuration.
