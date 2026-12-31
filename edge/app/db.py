"""Local SQLite database of the edge laptop.

Everything the laptop must not lose is written here first. The "outbox" table
holds data that still has to reach the fog node.
"""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (
    code TEXT PRIMARY KEY, display_name TEXT NOT NULL,
    birth_year INTEGER, affected_side TEXT);
CREATE TABLE IF NOT EXISTS prescriptions (
    patient_code TEXT, exercise TEXT, version INTEGER NOT NULL,
    target_rom_deg REAL NOT NULL, max_trunk_tilt_deg REAL NOT NULL,
    reps INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (patient_code, exercise));
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, patient_code TEXT NOT NULL,
    exercise TEXT NOT NULL, arm TEXT NOT NULL,
    target_rom_deg REAL NOT NULL, max_trunk_tilt_deg REAL NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT,
    status TEXT NOT NULL,            -- running, processing, done, failed
    result TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS outbox (
    item_id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
    created_at TEXT NOT NULL, sent_at TEXT, rejected INTEGER NOT NULL DEFAULT 0,
    last_error TEXT);
CREATE TABLE IF NOT EXISTS updates (
    update_id TEXT PRIMARY KEY, patient_code TEXT NOT NULL, kind TEXT NOT NULL,
    body TEXT NOT NULL, created_at TEXT NOT NULL,
    seen_at TEXT, acked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def tx():
    """One transaction: everything inside is saved together, or not at all."""
    con = sqlite3.connect(settings.data_dir / "edge.db", timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")  # survive a sudden power cut
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def rows(sql: str, *args) -> list[dict]:
    with tx() as con:
        return [dict(r) for r in con.execute(sql, args)]


def init() -> None:
    con = sqlite3.connect(settings.data_dir / "edge.db")
    con.executescript(SCHEMA)
    con.close()


def add_to_outbox(con, kind: str, payload: dict, item_id: str | None = None) -> None:
    """Queue something for the fog node, in the caller's transaction."""
    con.execute(
        "INSERT OR IGNORE INTO outbox (item_id, kind, payload, created_at) VALUES (?,?,?,?)",
        (item_id or str(uuid.uuid4()), kind, json.dumps(payload), now()),
    )


def apply_update(con, u: dict) -> None:
    """Store one doctor update. Receiving the same update twice changes nothing."""
    con.execute(
        "INSERT INTO updates (update_id, patient_code, kind, body, created_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT (update_id) DO UPDATE SET acked = 0",
        (u["update_id"], u["patient_code"], u["kind"], json.dumps(u["body"]), u["created_at"]),
    )
    if u["kind"] == "prescription":
        b = u["body"]
        # The version check stops an old prescription from replacing a newer one.
        con.execute(
            """INSERT INTO prescriptions VALUES (?,?,?,?,?,?,?)
               ON CONFLICT (patient_code, exercise) DO UPDATE SET
                 version=excluded.version, target_rom_deg=excluded.target_rom_deg,
                 max_trunk_tilt_deg=excluded.max_trunk_tilt_deg,
                 reps=excluded.reps, note=excluded.note
               WHERE excluded.version > prescriptions.version""",
            (u["patient_code"], b["exercise"], b["version"], b["target_rom_deg"],
             b["max_trunk_tilt_deg"], b["reps"], b.get("note", "")),
        )
