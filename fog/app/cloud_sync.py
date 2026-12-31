"""Connection 2: fog node to cloud. Checks its health, sends pending items, fetches doctor updates."""
import logging
import random
import socket
import time

import httpx
from psycopg.types.json import Jsonb

from .config import settings
from .db import pool

log = logging.getLogger("cloud_sync")
MAX_BATCH = 20
FAILURES_BEFORE_DOWN = 3  # one lost packet on a rural line is not an outage


def explain(e: Exception) -> str:
    """Find out which part is broken, so that staff know whom to call."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return "the cloud does not accept our key" if code in (401, 403) else f"the cloud answered with error {code}"
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=3).close()
    except OSError:
        return "no internet connection at the hospital"
    return f"internet works, but the cloud cannot be reached ({type(e).__name__})"


class CloudSync:
    def __init__(self):
        self.client = httpx.Client(
            base_url=settings.cloud_url, timeout=httpx.Timeout(20, connect=8),
            headers={"X-Fog-Id": settings.cloud_fog_id, "Authorization": f"Bearer {settings.cloud_key}"})
        self.failures = 0
        self.next_try = 0.0
        self.batch = MAX_BATCH

    def step(self) -> None:
        if time.monotonic() < self.next_try:
            return
        try:
            self.heartbeat()
            self.set_state("UP", "")
            self.send_pending()
            self.failures, wait = 0, settings.cloud_poll_seconds
        except (httpx.HTTPError, ValueError, KeyError) as e:
            self.failures += 1
            self.batch = 1  # on a weak line, small messages get through more often
            reason = explain(e)
            log.warning("cloud problem %d: %s", self.failures, reason)
            if self.failures >= FAILURES_BEFORE_DOWN:
                self.set_state("DOWN", reason)
            wait = min(120, settings.cloud_poll_seconds * 2 ** min(self.failures - 1, 6))
        self.next_try = time.monotonic() + wait + random.uniform(0, wait * 0.2)

    def heartbeat(self) -> None:
        with pool.connection() as con:
            acks = [r["update_id"] for r in con.execute("SELECT update_id FROM updates WHERE NOT acked").fetchall()]
            pending = con.execute("SELECT count(*) AS n FROM items WHERE state='pending'").fetchone()["n"]
            devices = con.execute("SELECT device_id, label, state, last_seen, waiting FROM devices").fetchall()
        for d in devices:
            d["last_seen"] = d["last_seen"].isoformat() if d["last_seen"] else None
        r = self.client.post("/fog/v1/heartbeat", json={
            "pending": pending, "devices": devices, "acks": [str(a) for a in acks]})
        r.raise_for_status()
        updates = r.json()["updates"]
        with pool.connection() as con:
            con.execute("UPDATE updates SET acked=true WHERE update_id = ANY(%s)", (acks,))
            for u in updates:
                con.execute(
                    "INSERT INTO updates (update_id, patient_code, kind, body, created_at) VALUES (%s,%s,%s,%s,%s) "
                    "ON CONFLICT (update_id) DO UPDATE SET acked=false",
                    (u["update_id"], u["patient_code"], u["kind"], Jsonb(u["body"]), u["created_at"]))
        if updates:
            log.info("received %d doctor update(s) from the cloud", len(updates))

    def send_pending(self) -> None:
        while True:
            with pool.connection() as con:
                items = con.execute("SELECT item_id, kind, payload FROM items WHERE state='pending' "
                                    "ORDER BY received_at LIMIT %s", (self.batch,)).fetchall()
            if not items:
                return
            r = self.client.post("/fog/v1/items", json={"items": [i | {"item_id": str(i["item_id"])} for i in items]})
            r.raise_for_status()
            results = r.json()["results"]
            if len(results) != len(items):
                raise ValueError("the cloud did not answer for every item")
            with pool.connection() as con:
                for x in results:
                    # "duplicate" is good news: the cloud already has it from an earlier try.
                    state = "sent" if x["status"] in ("accepted", "duplicate") else "rejected"
                    con.execute("UPDATE items SET state=%s, sent_at=now(), last_error=%s WHERE item_id=%s",
                                (state, x["detail"] or None, x["item_id"]))
            log.info("sent %d item(s) to the cloud: %s", len(items), [x["status"] for x in results])
            self.batch = min(MAX_BATCH, self.batch * 2)

    def set_state(self, new: str, reason: str) -> None:
        with pool.connection() as con:
            old = con.execute("SELECT state FROM cloud_link").fetchone()["state"]
            con.execute("UPDATE cloud_link SET state=%s, last_error=%s, "
                        "last_ok=CASE WHEN %s='UP' THEN now() ELSE last_ok END", (new, reason, new))
            if old != new:
                con.execute("INSERT INTO link_events (link, from_state, to_state, reason) VALUES ('cloud',%s,%s,%s)",
                            (old, new, reason))
                log.info("cloud connection: %s -> %s %s", old, new, reason)
