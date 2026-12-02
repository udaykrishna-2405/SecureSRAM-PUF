"""Local persistence: raw dumps as .bin files plus a SQLite database.

Layout under a root directory::

    <root>/dumps/<device_id>/dump_001.bin
    <root>/puf.db          tables: dumps, devices, auth_log

SQLite only, by design: no network services, nothing leaves the machine.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_DUMP_RE = re.compile(r"^dump_(\d+)\.bin$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dumps (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT NOT NULL,
    device_id   TEXT NOT NULL,
    file        TEXT NOT NULL UNIQUE,
    fhw         REAL NOT NULL,
    source      TEXT NOT NULL DEFAULT 'hardware'
);
CREATE TABLE IF NOT EXISTS devices (
    id          TEXT PRIMARY KEY,
    ref         BLOB NOT NULL,
    mask        BLOB NOT NULL,
    n_enroll    INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    n_bits      INTEGER NOT NULL,
    skip_top    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    device_id   TEXT NOT NULL,
    attempt     TEXT NOT NULL,
    source      TEXT NOT NULL,
    hd_pct      REAL NOT NULL,
    n_diff      INTEGER NOT NULL,
    n_compared  INTEGER NOT NULL,
    threshold   REAL NOT NULL,
    result      TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def valid_device_id(device_id: str) -> bool:
    return bool(DEVICE_ID_RE.match(device_id))


@dataclass(frozen=True)
class Enrollment:
    device_id: str
    ref: bytes
    mask: bytes
    n_enroll: int
    created_at: str
    n_bits: int
    skip_top: int


class Storage:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.dumps_dir = self.root / "dumps"
        self.db_path = self.root / "puf.db"
        self.dumps_dir.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> closing[sqlite3.Connection]:
        # closing() guarantees the file handle is released (matters on Windows).
        return closing(sqlite3.connect(self.db_path))

    def _exec(self, sql: str, params: tuple = ()) -> None:
        with self._conn() as c:
            c.execute(sql, params)
            c.commit()

    def _query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            return c.execute(sql, params).fetchall()

    # ------------------------------------------------------------- dumps
    def device_dir(self, device_id: str) -> Path:
        if not valid_device_id(device_id):
            raise ValueError(f"invalid device id {device_id!r}")
        return self.dumps_dir / device_id

    def dump_files(self, device_id: str) -> list[Path]:
        d = self.device_dir(device_id)
        if not d.is_dir():
            return []
        files = [p for p in d.iterdir() if _DUMP_RE.match(p.name)]
        return sorted(files, key=lambda p: int(_DUMP_RE.match(p.name).group(1)))

    def signature(self, device_id: str) -> tuple:
        """Cheap fingerprint of a device's dump folder, used as a cache key."""
        return tuple((p.name, p.stat().st_size, p.stat().st_mtime_ns)
                     for p in self.dump_files(device_id))

    def list_devices(self) -> list[str]:
        """Device IDs that have at least one dump on disk."""
        return sorted(p.name for p in self.dumps_dir.iterdir()
                      if p.is_dir() and valid_device_id(p.name) and self.dump_files(p.name))

    def load_dumps(self, device_id: str) -> list[bytes]:
        return [p.read_bytes() for p in self.dump_files(device_id)]

    def last_dump(self, device_id: str) -> bytes | None:
        files = self.dump_files(device_id)
        return files[-1].read_bytes() if files else None

    def save_dump(self, device_id: str, raw: bytes, fhw: float,
                  source: str = "hardware") -> Path:
        d = self.device_dir(device_id)
        d.mkdir(parents=True, exist_ok=True)
        files = self.dump_files(device_id)
        n = int(_DUMP_RE.match(files[-1].name).group(1)) + 1 if files else 1
        path = d / f"dump_{n:03d}.bin"
        path.write_bytes(raw)
        self._exec("INSERT INTO dumps (captured_at, device_id, file, fhw, source) "
                   "VALUES (?, ?, ?, ?, ?)",
                   (now_iso(), device_id, path.relative_to(self.root).as_posix(),
                    float(fhw), source))
        return path

    def dump_records(self, device_id: str) -> dict[str, str]:
        """file name -> captured_at, for the report."""
        rows = self._query("SELECT file, captured_at FROM dumps WHERE device_id = ?",
                           (device_id,))
        return {Path(r["file"]).name: r["captured_at"] for r in rows}

    # ----------------------------------------------------------- devices
    def save_enrollment(self, e: Enrollment) -> None:
        self._exec("INSERT OR REPLACE INTO devices "
                   "(id, ref, mask, n_enroll, created_at, n_bits, skip_top) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (e.device_id, e.ref, e.mask, e.n_enroll, e.created_at,
                    e.n_bits, e.skip_top))

    def get_enrollment(self, device_id: str) -> Enrollment | None:
        rows = self._query("SELECT * FROM devices WHERE id = ?", (device_id,))
        if not rows:
            return None
        r = rows[0]
        return Enrollment(r["id"], r["ref"], r["mask"], r["n_enroll"],
                          r["created_at"], r["n_bits"], r["skip_top"])

    # ---------------------------------------------------------- auth log
    def log_auth(self, device_id: str, attempt: str, source: str, hd_pct: float,
                 n_diff: int, n_compared: int, threshold: float, result: str) -> None:
        self._exec("INSERT INTO auth_log (ts, device_id, attempt, source, hd_pct, "
                   "n_diff, n_compared, threshold, result) VALUES (?,?,?,?,?,?,?,?,?)",
                   (now_iso(), device_id, attempt, source, float(hd_pct),
                    int(n_diff), int(n_compared), float(threshold), result))

    def auth_log(self, device_id: str | None = None, limit: int | None = None) -> list[dict]:
        sql = "SELECT * FROM auth_log"
        params: tuple = ()
        if device_id is not None:
            sql += " WHERE device_id = ?"
            params = (device_id,)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [dict(r) for r in self._query(sql, params)]
