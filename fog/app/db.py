"""PostgreSQL access. pool.connection() is one transaction: all of it is saved, or none of it."""
import hashlib
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

pool = ConnectionPool(settings.database_url, min_size=1, max_size=8, open=False, timeout=5,
                      check=ConnectionPool.check_connection, kwargs={"row_factory": dict_row})


def init() -> None:
    pool.open()
    with pool.connection(timeout=60) as con:
        con.execute("SELECT pg_advisory_xact_lock(1)")  # API and worker may start at the same moment
        con.execute((Path(__file__).parent / "schema.sql").read_text())


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def set_device_state(con, device_id: str, new: str, reason: str) -> None:
    """Change the state and record the change, but only if it really changed."""
    old = con.execute("SELECT state FROM devices WHERE device_id=%s FOR UPDATE", (device_id,)).fetchone()["state"]
    if old != new:
        con.execute("UPDATE devices SET state=%s WHERE device_id=%s", (new, device_id))
        con.execute("INSERT INTO link_events (link, from_state, to_state, reason) VALUES (%s,%s,%s,%s)",
                    (device_id, old, new, reason))
