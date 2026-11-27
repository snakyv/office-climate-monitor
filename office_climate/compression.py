from __future__ import annotations

import base64
import bz2
import gzip
import hashlib
import json
import time
import zlib
from statistics import median

import numpy as np
import pandas as pd

from . import __version__
from .config import MAX_EXPORT_BYTES, SENSORS, Config

MAX_BYTES = MAX_EXPORT_BYTES
CHUNK_BYTES = 256 * 1024
COLUMNS = ["row_id", "room", "sensor", "timestamp", "raw_value", "value", "status", "reason"]
CODECS = {
    "gzip": lambda b: gzip.compress(b, compresslevel=9, mtime=0),
    "zlib": lambda b: zlib.compress(b, level=9),
    "bzip2": lambda b: bz2.compress(b, compresslevel=9),
}


def canonical(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def payload(run_id: str, frame: pd.DataFrame, config: Config) -> bytes:
    export = frame[COLUMNS].copy()
    export["timestamp"] = export.timestamp.map(lambda x: x.isoformat())
    records = export.astype(object).where(pd.notna(export), None).values.tolist()
    return canonical(
        {
            "schema_version": 2,
            "app_version": __version__,
            "run_id": run_id,
            "origin": "simulation",
            "config": config.to_dict(),
            "units": {k: v["unit"] for k, v in SENSORS.items()},
            "columns": COLUMNS,
            "records": records,
        }
    )


def reject_constant(value: str):
    raise ValueError(f"Nonstandard JSON constant: {value}.")


def decode(raw: bytes) -> tuple[dict, pd.DataFrame, Config]:
    if len(raw) > MAX_BYTES:
        raise ValueError("The dataset exceeds the supported size.")
    document = json.loads(raw, parse_constant=reject_constant)
    if (
        document.get("schema_version") != 2
        or document.get("origin") != "simulation"
        or document.get("columns") != COLUMNS
    ):
        raise ValueError("Unsupported dataset schema.")
    config = Config.from_dict(document["config"])
    frame = pd.DataFrame(document["records"], columns=COLUMNS)
    if (
        document.get("units") != {k: v["unit"] for k, v in SENSORS.items()}
        or len(frame) != config.expected
    ):
        raise ValueError("Dataset units or record count do not match the configuration.")
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    if frame.duplicated(["room", "sensor", "timestamp"]).any() or frame.row_id.duplicated().any():
        raise ValueError("Duplicate dataset keys.")
    if set(frame.room) != set(config.rooms) or set(frame.sensor) != set(SENSORS):
        raise ValueError("Unexpected rooms or sensor types.")
    for (_, sensor), group in frame.groupby(["room", "sensor"]):
        if not pd.DatetimeIndex(group.sort_values("timestamp").timestamp).equals(config.grid()):
            raise ValueError("The timestamp grid does not match the configuration.")
        for field in ("raw_value", "value"):
            numeric = pd.to_numeric(group[field], errors="raise")
            if np.isinf(numeric.dropna()).any():
                raise ValueError("Nonfinite values are not supported.")
        low, high = SENSORS[sensor]["limits"]
        valid = group.value.dropna()
        if not valid.between(low, high).all():
            raise ValueError("Processed measurements violate physical bounds.")
    if not set(frame.status).issubset({"filtered", "imputed", "unresolved"}) or not set(
        frame.reason
    ).issubset({"valid", "missing", "physical_limit", "rate_limit"}):
        raise ValueError("Unknown quality flags.")
    if not frame.status.eq("unresolved").equals(frame.value.isna()):
        raise ValueError("Quality flags do not match the data.")
    return document, frame, config


def package(raw: bytes, codec: str) -> dict:
    compressed = CODECS[codec](raw)
    run_id = json.loads(raw)["run_id"]
    transfer_id = digest(raw + codec.encode())[:24]
    parts = {
        f"{i // CHUNK_BYTES:06d}": base64.b64encode(compressed[i : i + CHUNK_BYTES]).decode("ascii")
        for i in range(0, len(compressed), CHUNK_BYTES)
    }
    return {
        "manifest": {
            "schema_version": 2,
            "run_id": run_id,
            "transfer_id": transfer_id,
            "codec": codec,
            "raw_bytes": len(raw),
            "compressed_bytes": len(compressed),
            "raw_sha256": digest(raw),
            "compressed_sha256": digest(compressed),
            "parts": len(parts),
            "state": "complete",
        },
        "parts": parts,
    }


def restore(bundle: dict) -> bytes:
    meta, parts = bundle["manifest"], bundle["parts"]
    if (
        meta.get("schema_version") != 2
        or meta.get("state") != "complete"
        or meta.get("codec") not in CODECS
    ):
        raise ValueError("The transfer is incomplete or unsupported.")
    if (
        type(meta.get("raw_bytes")) is not int
        or not 0 < meta["raw_bytes"] <= MAX_BYTES
        or type(meta.get("compressed_bytes")) is not int
        or not 0 < meta["compressed_bytes"] <= MAX_BYTES
    ):
        raise ValueError("Invalid package size.")
    expected = (
        [f"{i:06d}" for i in range(meta["parts"])]
        if type(meta.get("parts")) is int and 1 <= meta["parts"] <= 600
        else []
    )
    if not expected or set(parts) != set(expected):
        raise ValueError("The package is missing data parts.")
    if any(not isinstance(parts[k], str) or len(parts[k]) > CHUNK_BYTES * 2 for k in expected):
        raise ValueError("Invalid data part.")
    compressed = b"".join(base64.b64decode(parts[k], validate=True) for k in expected)
    if (
        len(compressed) != meta["compressed_bytes"]
        or digest(compressed) != meta["compressed_sha256"]
    ):
        raise ValueError("Compressed checksum verification failed.")
    try:
        if meta["codec"] == "bzip2":
            decompressor = bz2.BZ2Decompressor()
            raw = decompressor.decompress(compressed, max_length=meta["raw_bytes"] + 1)
            complete = decompressor.eof and not decompressor.unused_data
        else:
            decompressor = zlib.decompressobj(31 if meta["codec"] == "gzip" else zlib.MAX_WBITS)
            raw = decompressor.decompress(compressed, meta["raw_bytes"] + 1)
            complete = (
                decompressor.eof
                and not decompressor.unused_data
                and not decompressor.unconsumed_tail
            )
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError("Invalid compressed stream.") from error
    if not complete or len(raw) != meta["raw_bytes"] or digest(raw) != meta["raw_sha256"]:
        raise ValueError("Restored checksum verification failed.")
    if (
        json.loads(raw)["run_id"] != meta["run_id"]
        or digest(raw + meta["codec"].encode())[:24] != meta["transfer_id"]
    ):
        raise ValueError("Transfer identity verification failed.")
    return raw


def benchmark(raw: bytes, repeats: int = 5) -> tuple[list[dict], dict]:
    results, packages = [], {}
    for codec in CODECS:
        CODECS[codec](raw)
        encode_times, decode_times = [], []
        bundle = package(raw, codec)
        for _ in range(repeats):
            begin = time.perf_counter_ns()
            packed = CODECS[codec](raw)
            encode_times.append((time.perf_counter_ns() - begin) / 1e6)
            begin = time.perf_counter_ns()
            restored = {"gzip": gzip.decompress, "zlib": zlib.decompress, "bzip2": bz2.decompress}[
                codec
            ](packed)
            decode_times.append((time.perf_counter_ns() - begin) / 1e6)
            if restored != raw:
                raise ValueError("Codec round-trip verification failed.")
        size = len(canonical(bundle))
        results.append(
            {
                "codec": codec,
                "level": 9,
                "repeats": repeats,
                "raw_bytes": len(raw),
                "compressed_bytes": bundle["manifest"]["compressed_bytes"],
                "package_bytes": size,
                "saving_percent": (1 - bundle["manifest"]["compressed_bytes"] / len(raw)) * 100,
                "package_saving_percent": (1 - size / len(raw)) * 100,
                "compress_ms": median(encode_times),
                "decompress_ms": median(decode_times),
                "verified": restore(bundle) == raw,
            }
        )
        packages[codec] = bundle
    selected = min(results, key=lambda x: (x["package_bytes"], x["compress_ms"]))["codec"]
    return results, packages[selected]
