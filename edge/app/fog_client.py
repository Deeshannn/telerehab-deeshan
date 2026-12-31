"""Talks to the fog node. The laptop always opens the connection, never the fog node.

Every heartbeat says "I am alive" and brings back new patients and doctor updates.
Then waiting items are sent. An item leaves the outbox only after the fog node
has confirmed that it is stored there.
"""
import json
import logging
import random
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import db
from .config import EDGE_DIR, settings

log = logging.getLogger("fog_client")
BATCH = 20


def make_client() -> httpx.Client:
    ca = Path(settings.fog_ca_file)
    ca = ca if ca.is_absolute() else EDGE_DIR / ca
    return httpx.Client(
        base_url=settings.fog_url, timeout=10,
        verify=ssl.create_default_context(cafile=str(ca)),  # trust only our own hospital CA
        headers={"X-Device-Id": settings.device_id, "Authorization": f"Bearer {settings.fog_device_key}"})


def heartbeat(client: httpx.Client) -> None:
    acks = [r["update_id"] for r in db.rows("SELECT update_id FROM updates WHERE acked=0")]
    waiting = db.rows("SELECT count(*) AS n FROM outbox WHERE sent_at IS NULL AND rejected=0")[0]["n"]
    version = db.rows("SELECT value FROM meta WHERE key='patients_version'")
    current = db.rows("SELECT patient_code FROM sessions WHERE status='running'")
    r = client.post("/edge/v1/heartbeat", json={
        "waiting": waiting, "acks": acks, "device_time": db.now(),
        "patients_version": version[0]["value"] if version else "",
        "current_patient": current[0]["patient_code"] if current else None})
    r.raise_for_status()
    answer = r.json()
    with db.tx() as con:
        con.executemany("UPDATE updates SET acked=1 WHERE update_id=?", [(a,) for a in acks])
        if answer["patients"] is not None:
            con.execute("DELETE FROM patients")
            con.executemany("INSERT INTO patients VALUES (:code,:display_name,:birth_year,:affected_side)",
                            answer["patients"])
            con.execute("INSERT OR REPLACE INTO meta VALUES ('patients_version',?)", (answer["patients_version"],))
        for u in answer["updates"]:
            db.apply_update(con, u)
    if answer["updates"]:
        log.info("received %d doctor update(s)", len(answer["updates"]))


def send_waiting(client: httpx.Client) -> None:
    while items := db.rows("SELECT * FROM outbox WHERE sent_at IS NULL AND rejected=0 "
                           "ORDER BY created_at LIMIT ?", BATCH):
        r = client.post("/edge/v1/items", json={"items": [
            {"item_id": i["item_id"], "kind": i["kind"], "created_at": i["created_at"],
             "payload": json.loads(i["payload"])} for i in items]})
        r.raise_for_status()
        with db.tx() as con:
            for result in r.json()["results"]:
                if result["status"] in ("accepted", "duplicate"):
                    con.execute("UPDATE outbox SET sent_at=? WHERE item_id=?", (db.now(), result["item_id"]))
                else:
                    con.execute("UPDATE outbox SET rejected=1, last_error=? WHERE item_id=?",
                                (result["detail"], result["item_id"]))
                    log.error("fog node rejected %s: %s", result["item_id"], result["detail"])
        log.info("sent %d item(s) to the fog node", len(items))


def clean_up() -> None:
    """Delete old CSV files and sent outbox entries. Anything unsent is always kept."""
    limit = (datetime.now(timezone.utc) - timedelta(days=settings.keep_days)).isoformat()
    with db.tx() as con:
        old = con.execute("SELECT item_id FROM outbox WHERE sent_at < ?", (limit,)).fetchall()
        con.execute("DELETE FROM outbox WHERE sent_at < ?", (limit,))
    for row in old:
        (settings.data_dir / "sessions" / f"{row['item_id']}.csv").unlink(missing_ok=True)


def loop(link: dict) -> None:
    failures, stop = 0, threading.Event()
    client = None
    while True:
        try:
            client = client or make_client()
            heartbeat(client)
            send_waiting(client)
            clean_up()
            if failures or link["state"] != "online":
                log.info("connected to the fog node")
            failures = 0
            link.update(state="online", detail="")
        except Exception as e:  # keep trying whatever happens; therapy must not depend on this
            failures += 1
            detail = f"{type(e).__name__}: {e}".splitlines()[0]
            link.update(state="offline", detail=detail)
            log.warning("fog node not reachable (try %d): %s", failures, detail)
        # 10 s normally; 20, 40, then 60 s after failures. The random part stops all
        # laptops from reconnecting in the same second when the power returns.
        wait = min(60, settings.heartbeat_seconds * 2 ** min(failures, 5))
        stop.wait(wait + random.uniform(0, wait * 0.2))
