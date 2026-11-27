from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

from .config import SENSORS, Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
 run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, config_json TEXT NOT NULL,
 quality_json TEXT NOT NULL, summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rooms (room_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS sensors (sensor TEXT PRIMARY KEY, unit TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations (
 run_id TEXT NOT NULL REFERENCES runs(run_id), row_id INTEGER NOT NULL,
 room_id INTEGER NOT NULL REFERENCES rooms(room_id), sensor TEXT NOT NULL REFERENCES sensors(sensor),
 timestamp TEXT NOT NULL, raw_value REAL, fault TEXT NOT NULL, PRIMARY KEY(run_id,row_id)
);
CREATE TABLE IF NOT EXISTS measurements (
 run_id TEXT NOT NULL REFERENCES runs(run_id), row_id INTEGER NOT NULL,
 value REAL, status TEXT NOT NULL, reason TEXT NOT NULL,
 PRIMARY KEY(run_id,row_id), FOREIGN KEY(run_id,row_id) REFERENCES observations(run_id,row_id)
);
CREATE TABLE IF NOT EXISTS reference_values (
 run_id TEXT NOT NULL REFERENCES runs(run_id), room_id INTEGER NOT NULL REFERENCES rooms(room_id),
 sensor TEXT NOT NULL REFERENCES sensors(sensor), timestamp TEXT NOT NULL,
 reference REAL NOT NULL, occupancy REAL NOT NULL,
 PRIMARY KEY(run_id,room_id,sensor,timestamp)
);
CREATE TABLE IF NOT EXISTS compression_results (
 run_id TEXT NOT NULL REFERENCES runs(run_id), codec TEXT NOT NULL, result_json TEXT NOT NULL,
 PRIMARY KEY(run_id,codec)
);
CREATE TABLE IF NOT EXISTS transfers (
 run_id TEXT NOT NULL REFERENCES runs(run_id), transfer_id TEXT NOT NULL,
 checked_at TEXT NOT NULL, manifest_json TEXT NOT NULL, PRIMARY KEY(run_id,transfer_id)
);
CREATE INDEX IF NOT EXISTS observations_series ON observations(run_id,room_id,sensor,timestamp);
"""


def stamp(value) -> str:
    return pd.Timestamp(value).isoformat()


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def save(
        self,
        run_id: str,
        config: Config,
        raw: pd.DataFrame,
        processed: pd.DataFrame,
        reference: pd.DataFrame,
        quality: dict,
        summary: dict,
        compression: list[dict],
    ) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?)",
                (
                    run_id,
                    pd.Timestamp.now(tz="UTC").isoformat(),
                    json.dumps(config.to_dict()),
                    json.dumps(quality, allow_nan=False),
                    json.dumps(summary, allow_nan=False),
                ),
            )
            for room in config.rooms:
                db.execute("INSERT OR IGNORE INTO rooms(name) VALUES(?)", (room,))
            db.executemany(
                "INSERT OR IGNORE INTO sensors VALUES(?,?)",
                [(k, v["unit"]) for k, v in SENSORS.items()],
            )
            rooms = dict(db.execute("SELECT name,room_id FROM rooms"))
            db.executemany(
                "INSERT INTO observations VALUES(?,?,?,?,?,?,?)",
                [
                    (
                        run_id,
                        int(r.row_id),
                        rooms[r.room],
                        r.sensor,
                        stamp(r.timestamp),
                        None if pd.isna(r.raw_value) else float(r.raw_value),
                        r.fault,
                    )
                    for r in raw.itertuples()
                ],
            )
            db.executemany(
                "INSERT INTO measurements VALUES(?,?,?,?,?)",
                [
                    (
                        run_id,
                        int(r.row_id),
                        None if pd.isna(r.value) else float(r.value),
                        r.status,
                        r.reason,
                    )
                    for r in processed.itertuples()
                ],
            )
            db.executemany(
                "INSERT INTO reference_values VALUES(?,?,?,?,?,?)",
                [
                    (
                        run_id,
                        rooms[r.room],
                        r.sensor,
                        stamp(r.timestamp),
                        float(r.reference),
                        float(r.occupancy),
                    )
                    for r in reference.itertuples()
                ],
            )
            db.executemany(
                "INSERT INTO compression_results VALUES(?,?,?)",
                [
                    (run_id, item["codec"], json.dumps(item, allow_nan=False))
                    for item in compression
                ],
            )

    def runs(self) -> list[dict]:
        with self.connect() as db:
            return [
                {"run_id": r[0], "created_at": r[1], "config": json.loads(r[2])}
                for r in db.execute(
                    "SELECT run_id,created_at,config_json FROM runs ORDER BY created_at DESC"
                )
            ]

    def metadata(self, run_id: str) -> dict:
        with self.connect() as db:
            row = db.execute(
                "SELECT config_json,quality_json,summary_json FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise ValueError("The selected run does not exist.")
            return dict(zip(("config", "quality", "summary"), map(json.loads, row), strict=True))

    def frame(self, run_id: str, kind: str = "processed") -> pd.DataFrame:
        queries = {
            "processed": "SELECT o.row_id,r.name AS room,o.sensor,o.timestamp,o.raw_value,m.value,m.status,m.reason FROM observations o JOIN measurements m USING(run_id,row_id) JOIN rooms r USING(room_id) WHERE o.run_id=? ORDER BY r.name,o.sensor,o.timestamp",
            "raw": "SELECT o.row_id,r.name AS room,o.sensor,o.timestamp,o.raw_value,o.fault FROM observations o JOIN rooms r USING(room_id) WHERE o.run_id=? ORDER BY o.timestamp,o.row_id",
            "reference": "SELECT r.name AS room,v.sensor,v.timestamp,v.reference,v.occupancy FROM reference_values v JOIN rooms r USING(room_id) WHERE v.run_id=? ORDER BY r.name,v.sensor,v.timestamp",
        }
        if kind not in queries:
            raise ValueError("Unknown dataset.")
        with self.connect() as db:
            frame = pd.read_sql_query(queries[kind], db, params=(run_id,))
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        return frame

    def transfer(self, run_id: str, manifest: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO transfers VALUES(?,?,?,?)",
                (
                    run_id,
                    manifest["transfer_id"],
                    pd.Timestamp.now(tz="UTC").isoformat(),
                    json.dumps(manifest, allow_nan=False),
                ),
            )

    def integrity(self) -> dict:
        with self.connect() as db:
            result = {
                "sqlite": db.execute("PRAGMA integrity_check").fetchone()[0],
                "foreign_keys": db.execute("PRAGMA foreign_key_check").fetchall(),
            }
        if result["sqlite"] != "ok" or result["foreign_keys"]:
            raise ValueError("Database integrity verification failed.")
        return result
