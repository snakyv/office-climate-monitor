from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ANALYSIS = """import os

os.environ["MPLBACKEND"] = "Agg"

import json
import sys
from pathlib import Path
from office_climate.cloud import Cloud, FirebaseGateway
from office_climate.compression import canonical, decode, digest
from office_climate.project import environment
from office_climate.reports import archive_report, write_report

try:
    request = json.load(sys.stdin)
    cloud = Cloud(FirebaseGateway(service_account=request["account"]))
    raw, receipt = cloud.download()
    document, frame, config = decode(raw)
    folder = Path(request["output"]) / receipt["run_id"] / receipt["transfer_id"]
    report = write_report(raw, folder, cloud.origin, manifest=receipt)
    checks = {
        "execution": request["execution"],
        "firebase": "passed",
        "run_id": receipt["run_id"],
        "transfer_id": receipt["transfer_id"],
        "records": len(frame),
        "expected": config.expected,
        "raw_sha256": digest(raw),
        "package_verified": True,
        "environment": environment(),
    }
    (folder / "verification.json").write_bytes(canonical(checks))
    archive = Path(request["output"]) / "office-climate-analysis.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(archive_report(folder))
    print(json.dumps({**checks, "report_folder": str(folder), "archive": str(archive)}))
except Exception as error:
    print(json.dumps({"status": "failed", "error_type": type(error).__name__, "message": "Cloud verification failed. Check the secret, Firebase permissions and availability of a completed upload."}))
    sys.exit(1)
"""


def cell(kind: str, text: str) -> dict:
    value = {"cell_type": kind, "metadata": {}, "source": text.strip().splitlines(keepends=True)}
    if kind == "code":
        value.update(execution_count=None, outputs=[])
    return value


def main() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run(
            [sys.executable, "-m", "build", "--wheel", "--outdir", temporary, str(ROOT)], check=True
        )
        wheel = next(Path(temporary).glob("*.whl"))
        data = wheel.read_bytes()
        encoded = base64.b64encode(data).decode("ascii")
        sha = hashlib.sha256(data).hexdigest()
        lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
        setup = f"""import base64
import hashlib
import subprocess
import sys
import venv
from pathlib import Path

if not (3, 12) <= sys.version_info[:2] < (3, 15):
    raise RuntimeError("Use a Colab runtime with Python 3.12, 3.13 or 3.14.")

runtime = Path("/content/.office-climate-runtime")
output = Path("/content/office-climate-results")
wheel_name = {wheel.name!r}
wheel_sha256 = {sha!r}
wheel_base64 = {encoded!r}
wheel_bytes = base64.b64decode(wheel_base64)
if hashlib.sha256(wheel_bytes).hexdigest() != wheel_sha256:
    raise RuntimeError("Notebook package integrity verification failed.")

runtime.mkdir(parents=True, exist_ok=True)
wheel_path = runtime / wheel_name
wheel_path.write_bytes(wheel_bytes)
lock_path = runtime / "requirements.lock"
lock_path.write_text({lock!r}, encoding="utf-8")
interpreter = runtime / "bin/python"
if not interpreter.exists():
    venv.EnvBuilder(with_pip=False).create(runtime)
subprocess.run([sys.executable, "-m", "pip", "--python", str(interpreter), "install", "--quiet", "-r", str(lock_path)], check=True)
subprocess.run([sys.executable, "-m", "pip", "--python", str(interpreter), "install", "--quiet", "--no-deps", "--force-reinstall", str(wheel_path)], check=True)
print("Analysis environment ready.")
"""
        analyze = f"""import json
from google.colab import userdata

account = json.loads(userdata.get("OFFICE_FIREBASE_SERVICE_ACCOUNT"))
if account.get("type") != "service_account" or account.get("project_id") != "office-climate-62707":
    raise ValueError("Use the service account for office-climate-62707.")
analysis_program = {ANALYSIS!r}
request = {{"account": account, "output": str(output), "execution": "Google Colab"}}
completed = subprocess.run([str(interpreter), "-c", analysis_program], input=json.dumps(request), text=True, capture_output=True)
del account, request
if completed.returncode:
    raise RuntimeError("Cloud analysis failed. Check Firebase permissions, network access and the latest completed upload.")
result = json.loads(completed.stdout)
print(f"Verified {{result['records']:,}} measurements from Firebase.")
print(f"Run: {{result['run_id']}}")
print(f"SHA-256: {{result['raw_sha256']}}")
"""
        show = """from IPython.display import Image, display

report_folder = Path(result["report_folder"])
for filename in ["temperature.png", "humidity.png", "co2.png", "pressure.png", "daily_amplitude.png"]:
    display(Image(filename=str(report_folder / filename)))
for image in sorted(report_folder.glob("correlation_*.png")):
    display(Image(filename=str(image)))
"""
        download = """from google.colab import files

files.download(result["archive"])
"""
        document = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "colab": {"name": "office-climate-analysis.ipynb"},
                "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                "language_info": {"name": "python", "version": "3.12"},
            },
            "cells": [
                cell(
                    "markdown",
                    "# Office Climate Monitor\n\nCloud analysis of the latest verified Firebase upload.\n\n1. Upload a simulation from the desktop project.\n2. Set `OFFICE_FIREBASE_SERVICE_ACCOUNT` in Colab Secrets to the service account JSON and enable notebook access.\n3. Use **Runtime → Run all**.\n\nThe notebook installs the bundled project in an isolated environment, validates the downloaded dataset and exports CSV, JSON, PNG and HTML. Sensor data is simulated. Credentials are read from Secrets and passed through stdin; they are not included in the outputs. A failed cloud request stops the run.\n\n## Environment",
                ),
                cell("code", setup),
                cell(
                    "markdown",
                    "## Download and verify\n\nThe most recent completed transfer is selected automatically. Both compressed and restored SHA-256 values and the complete timestamp grid are checked before analysis.",
                ),
                cell("code", analyze),
                cell("markdown", "## Results"),
                cell("code", show),
                cell(
                    "markdown",
                    "## Export\n\nThe archive contains the analysis, original downloaded payload and verification record.",
                ),
                cell("code", download),
            ],
        }
        for index, item in enumerate(document["cells"]):
            item["id"] = f"office-climate-{index:02d}"
        destination = ROOT / "notebooks/office-climate-analysis.ipynb"
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        subprocess.run(
            [sys.executable, "-m", "ruff", "check", "--fix", str(destination)], check=True
        )
        subprocess.run([sys.executable, "-m", "ruff", "format", str(destination)], check=True)
        print(f"Built {destination.name}: embedded wheel SHA-256 {sha}")


if __name__ == "__main__":
    main()
