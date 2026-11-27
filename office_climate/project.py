from __future__ import annotations

import json
import platform
import shutil
import uuid
from importlib.metadata import version
from pathlib import Path

import pandas as pd

from . import __version__
from .analytics import analyze
from .cloud import Cloud, identifier
from .compression import benchmark, canonical, decode, digest, payload, restore
from .config import Config
from .edge import process, quality
from .reports import archive_report, write_report
from .simulation import simulate
from .storage import Database


def environment() -> dict:
    return {
        "app_version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "dependencies": {
            name: version(name)
            for name in ("numpy", "pandas", "matplotlib", "seaborn", "streamlit", "firebase-admin")
        },
    }


class Project:
    def __init__(self, workspace: Path | str = "workspace") -> None:
        self.root = Path(workspace).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = Database(self.root / "office_climate.sqlite3")

    def folder(self, run_id: str) -> Path:
        return self.root / "runs" / identifier(run_id)

    def create(self, config: Config | None = None) -> str:
        config = config or Config()
        run_id = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
        raw, reference = simulate(config)
        processed = process(raw, config)
        metrics = quality(raw, processed, reference)
        summary = analyze(processed, config)
        data = payload(run_id, processed, config)
        results, bundle = benchmark(data, config.repeats)
        decode(restore(bundle))
        folder = self.folder(run_id)
        folder.mkdir(parents=True)
        try:
            (folder / "package.json").write_bytes(canonical(bundle))
            (folder / "compression.json").write_bytes(canonical(results))
            (folder / "environment.json").write_bytes(canonical(environment()))
            write_report(data, folder / "report", "Local edge pipeline", quality=metrics)
            self.database.save(run_id, config, raw, processed, reference, metrics, summary, results)
        except Exception:
            shutil.rmtree(folder)
            raise
        return run_id

    def package(self, run_id: str) -> dict:
        return json.loads((self.folder(run_id) / "package.json").read_bytes())

    def verify(self, run_id: str) -> dict:
        integrity = self.database.integrity()
        frame = self.database.frame(run_id)
        config = Config.from_dict(self.database.metadata(run_id)["config"])
        regenerated = payload(run_id, frame, config)
        restored = restore(self.package(run_id))
        decode(restored)
        if restored != regenerated:
            raise ValueError("The archived package differs from the SQLite dataset.")
        return {
            **integrity,
            "run_id": run_id,
            "records": len(frame),
            "expected": config.expected,
            "raw_sha256": digest(restored),
            "package_verified": True,
        }

    def upload(self, run_id: str, cloud: Cloud) -> dict:
        self.verify(run_id)
        receipt = cloud.upload(self.package(run_id))
        self.database.transfer(run_id, {**self.package(run_id)["manifest"], **receipt})
        (self.folder(run_id) / "upload_receipt.json").write_bytes(canonical(receipt))
        return receipt

    def download(
        self, cloud: Cloud, run_id: str | None = None, transfer_id: str | None = None
    ) -> dict:
        data, receipt = cloud.download(run_id, transfer_id)
        folder = (
            self.root
            / "downloads"
            / identifier(receipt["run_id"])
            / identifier(receipt["transfer_id"])
        )
        write_report(data, folder, cloud.origin, manifest=receipt)
        return {**receipt, "report_folder": str(folder)}

    def check(self, config: Config, cloud: Cloud | None = None) -> dict:
        run_id = self.create(config)
        local = self.verify(run_id)
        result = {
            "local": local,
            "firebase": {"status": "not_run"},
            "google_colab": {"status": "not_run"},
            "environment": environment(),
        }
        if cloud is not None:
            try:
                uploaded = self.upload(run_id, cloud)
                downloaded = self.download(cloud, uploaded["run_id"], uploaded["transfer_id"])
                data = (Path(downloaded["report_folder"]) / "payload.json").read_bytes()
                if digest(data) != local["raw_sha256"]:
                    raise ValueError("The downloaded dataset does not match the local data.")
                result["firebase"] = {"status": "passed", **uploaded}
            except Exception as error:
                result["firebase"] = {
                    "status": "failed",
                    "error_type": type(error).__name__,
                    "message": "Check the connection, service account permissions and availability of the uploaded data.",
                }
        folder = self.folder(run_id) / "report"
        (folder / "verification.json").write_bytes(canonical(result))
        (self.root / "verification-results.zip").write_bytes(archive_report(folder))
        (self.root / "last_check.json").write_bytes(canonical(result))
        return result
