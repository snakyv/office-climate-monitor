from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from .compression import canonical, decode, restore
from .config import DATABASE_URL, PROJECT_ID

ROOT = "office_climate_monitor/v2"


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise ValueError("Invalid run or transfer identifier.")
    return value


class FirebaseGateway:
    def __init__(
        self, url: str = DATABASE_URL, key_path: str = "", service_account: dict | None = None
    ) -> None:
        from firebase_admin import credentials, db, get_app, initialize_app

        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not parsed.hostname.endswith((".firebaseio.com", ".firebasedatabase.app"))
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.port
        ):
            raise ValueError("Enter the HTTPS root URL of a Firebase Realtime Database.")
        key_path = key_path.strip().strip('"') or os.environ.get(
            "GOOGLE_APPLICATION_CREDENTIALS", ""
        )
        if service_account is None and key_path:
            path = Path(key_path).expanduser()
            if not path.is_file():
                raise ValueError("The service account file could not be found.")
            service_account = json.loads(path.read_text(encoding="utf-8-sig"))
        if service_account is not None:
            if (
                service_account.get("type") != "service_account"
                or service_account.get("project_id") != PROJECT_ID
            ):
                raise ValueError("Use a service account for the office-climate-62707 project.")
            credential = credentials.Certificate(service_account)
            identity = service_account.get("private_key_id", "") + service_account.get(
                "client_email", ""
            )
        else:
            credential = credentials.ApplicationDefault()
            identity = "adc"
        name = "ocm-" + hashlib.sha256((url + identity).encode()).hexdigest()[:20]
        try:
            self.app = get_app(name)
        except ValueError:
            self.app = initialize_app(
                credential, {"databaseURL": url, "httpTimeout": 25}, name=name
            )
        self.db = db

    def get(self, path: str, shallow: bool = False):
        return self.db.reference(path, app=self.app).get(shallow=shallow)

    def set(self, path: str, value) -> None:
        if len(canonical(value)) > 1024 * 1024:
            raise ValueError("The request exceeds the application transfer limit.")
        self.db.reference(path, app=self.app).set(value)


class Cloud:
    def __init__(self, gateway) -> None:
        self.gateway = gateway
        self.origin = (
            "Firebase Realtime Database"
            if isinstance(gateway, FirebaseGateway)
            else "Test transport"
        )

    def _request(self, action: str, *args, **kwargs):
        from firebase_admin.exceptions import FirebaseError
        from requests.exceptions import RequestException

        for attempt in range(3):
            try:
                return getattr(self.gateway, action)(*args, **kwargs)
            except (TimeoutError, ConnectionError, RequestException, FirebaseError) as error:
                code = getattr(error, "code", "")
                if (
                    code in {"PERMISSION_DENIED", "UNAUTHENTICATED", "INVALID_ARGUMENT"}
                    or attempt == 2
                ):
                    raise
                time.sleep(0.3 * 2**attempt)
        raise RuntimeError("The cloud operation could not be completed.")

    def check(self) -> dict:
        runs = self._request("get", ROOT + "/runs", shallow=True) or {}
        return {"connected": True, "runs": len(runs), "origin": self.origin}

    def upload(self, bundle: dict) -> dict:
        raw = restore(bundle)
        decode(raw)
        meta = bundle["manifest"]
        run_id, transfer_id = identifier(meta["run_id"]), identifier(meta["transfer_id"])
        path = f"{ROOT}/runs/{run_id}/transfers/{transfer_id}"
        existing = self._request("get", path + "/manifest")
        if existing and existing.get("state") == "complete":
            if restore(self._bundle(run_id, transfer_id)) != raw:
                raise ValueError("The transfer identifier is already in use.")
        else:
            self._request("set", path + "/manifest", {**meta, "state": "uploading"})
            for key, part in bundle["parts"].items():
                self._request("set", path + "/parts/" + key, part)
            parts = self._request("get", path + "/parts")
            if restore({"manifest": meta, "parts": parts}) != raw:
                raise ValueError("Cloud read-back verification failed.")
            self._request("set", path + "/manifest", meta)
        pointer = {"run_id": run_id, "transfer_id": transfer_id, "raw_sha256": meta["raw_sha256"]}
        self._request("set", ROOT + "/latest", pointer)
        return {**pointer, "origin": self.origin, "verified": True}

    def _bundle(self, run_id: str, transfer_id: str) -> dict:
        path = f"{ROOT}/runs/{identifier(run_id)}/transfers/{identifier(transfer_id)}"
        bundle = self._request("get", path)
        if not bundle:
            raise ValueError("The cloud transfer does not exist.")
        return bundle

    def download(
        self, run_id: str | None = None, transfer_id: str | None = None
    ) -> tuple[bytes, dict]:
        pointer = None
        if run_id is None and transfer_id is None:
            pointer = self._request("get", ROOT + "/latest")
            if not pointer:
                raise ValueError("No verified upload is available.")
            run_id, transfer_id = pointer["run_id"], pointer["transfer_id"]
        if not run_id or not transfer_id:
            raise ValueError("Both run and transfer identifiers are required.")
        bundle = self._bundle(run_id, transfer_id)
        raw = restore(bundle)
        decode(raw)
        if pointer and pointer["raw_sha256"] != bundle["manifest"]["raw_sha256"]:
            raise ValueError("The latest-upload pointer does not match the transfer.")
        return raw, {**bundle["manifest"], "origin": self.origin, "verified": True}
