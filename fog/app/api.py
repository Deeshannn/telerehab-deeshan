"""The web server of the fog node.

/edge/v1/...  is used by the laptops (each laptop has its own key)
/console      is a small web page for the hospital staff who look after the system
"""
import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from psycopg.types.json import Jsonb
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, Field

from .config import settings
from .db import init, pool, set_device_state, sha256

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("fog_api")
MAX_ITEM_BYTES = 50_000  # the limit from our literature review: under 50 KB per session


@asynccontextmanager
async def lifespan(_: FastAPI):
    init()
    yield


app = FastAPI(title="Fog node", lifespan=lifespan)


@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(PoolTimeout)
def database_down(_: Request, e: Exception):
    log.error("database problem: %s", e)
    return JSONResponse({"detail": "database not available, try again"}, 503)


# ---------- health ----------

@app.get("/healthz")
def healthz():
    """Is this process alive? Kubernetes restarts the container when this fails."""
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    """Can it do useful work? Kubernetes stops sending traffic while this fails."""
    with pool.connection() as con:
        con.execute("SELECT 1")
    return {"status": "ready"}


# ---------- laptops ----------

def device(x_device_id: Annotated[str, Header()], authorization: Annotated[str, Header()]) -> str:
    key = authorization.removeprefix("Bearer ")
    with pool.connection() as con:
        row = con.execute("SELECT key_hash FROM devices WHERE device_id=%s", (x_device_id,)).fetchone()
    if not row or not secrets.compare_digest(row["key_hash"], sha256(key)):
        raise HTTPException(401, "Unknown device or wrong key")
    return x_device_id


Device = Annotated[str, Depends(device)]


class Heartbeat(BaseModel):
    waiting: int = Field(ge=0)
    acks: list[uuid.UUID] = Field(max_length=500)
    device_time: datetime
    patients_version: str
    current_patient: str | None


@app.post("/edge/v1/heartbeat")
def heartbeat(h: Heartbeat, device_id: Device):
    skew = round((h.device_time - datetime.now(timezone.utc)).total_seconds())
    with pool.connection() as con:
        con.execute("UPDATE devices SET last_seen=now(), waiting=%s, current_patient=%s, clock_skew_s=%s "
                    "WHERE device_id=%s", (h.waiting, h.current_patient, skew, device_id))
        set_device_state(con, device_id, "ONLINE", "heartbeat received")
        for update_id in h.acks:
            first = con.execute(
                "INSERT INTO deliveries (update_id, device_id) SELECT update_id, %s FROM updates WHERE update_id=%s "
                "ON CONFLICT DO NOTHING RETURNING 1", (device_id, update_id)).fetchone()
            if first:  # tell the doctor that the update reached the therapy room
                add_item(con, "receipt", {"update_id": str(update_id), "stage": "delivered",
                                          "at": datetime.now(timezone.utc).isoformat()}, device_id)
        updates = con.execute(
            "SELECT update_id, patient_code, kind, body, created_at FROM updates u WHERE NOT EXISTS "
            "(SELECT 1 FROM deliveries d WHERE d.update_id=u.update_id AND d.device_id=%s) "
            "ORDER BY created_at LIMIT 100", (device_id,)).fetchall()
        patients = con.execute("SELECT code, display_name, birth_year, affected_side FROM patients ORDER BY code"
                               ).fetchall()
    version = sha256(str(patients))
    return {"updates": updates, "patients_version": version,
            "patients": patients if version != h.patients_version else None}


def add_item(con, kind: str, payload: dict, device_id: str | None, item_id: uuid.UUID | None = None) -> bool:
    """Store an item and queue it for the cloud. Returns False if we already had it."""
    return con.execute(
        "INSERT INTO items (item_id, kind, device_id, payload) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (item_id) DO NOTHING", (item_id or uuid.uuid4(), kind, device_id, Jsonb(payload))).rowcount == 1


class Item(BaseModel):
    item_id: uuid.UUID
    kind: Literal["session", "receipt"]
    created_at: datetime
    payload: dict


class Items(BaseModel):
    items: list[Item] = Field(max_length=50)


@app.post("/edge/v1/items")
def receive(batch: Items, device_id: Device):
    results = []
    with pool.connection() as con:
        for item in batch.items:
            status, detail = "accepted", ""
            if len(item.model_dump_json()) > MAX_ITEM_BYTES:
                status, detail = "rejected", f"larger than {MAX_ITEM_BYTES} bytes"
            elif item.kind == "session" and not con.execute(
                    "SELECT 1 FROM patients WHERE code=%s", (item.payload.get("patient_code"),)).fetchone():
                status, detail = "rejected", "unknown patient code"
            elif not add_item(con, item.kind, item.payload, device_id, item.item_id):
                status = "duplicate"
            results.append({"item_id": item.item_id, "status": status, "detail": detail})
    # The transaction is committed here. Only now does the laptop hear "accepted".
    log.info("%s sent %d item(s): %s", device_id, len(results), [r["status"] for r in results])
    return {"results": results}


# ---------- staff console ----------

def staff(c: Annotated[HTTPBasicCredentials, Depends(HTTPBasic())]) -> str:
    user_ok = secrets.compare_digest(c.username.encode(), settings.console_user.encode())
    password_ok = secrets.compare_digest(c.password.encode(), settings.console_password.encode())
    if not (user_ok and password_ok):
        raise HTTPException(401, "Wrong user or password", {"WWW-Authenticate": "Basic"})
    return c.username


console = Depends(staff)


@app.get("/console", dependencies=[console])
def console_page():
    return FileResponse(Path(__file__).parent / "static" / "console.html")


@app.get("/console/api/state", dependencies=[console])
def console_state():
    with pool.connection() as con:
        return {
            "hospital": settings.hospital_code,
            "cloud": con.execute("SELECT * FROM cloud_link").fetchone(),
            "queue": con.execute("SELECT state, count(*) AS n FROM items GROUP BY state").fetchall(),
            "devices": con.execute(
                "SELECT device_id, label, state, last_seen, waiting, current_patient, clock_skew_s "
                "FROM devices ORDER BY device_id").fetchall(),
            "patients": con.execute("SELECT * FROM patients ORDER BY code DESC LIMIT 200").fetchall(),
            "events": con.execute("SELECT * FROM link_events ORDER BY id DESC LIMIT 15").fetchall(),
        }


class NewPatient(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    phone: str = Field("", max_length=20)
    birth_year: int = Field(ge=1900, le=2100)
    affected_side: Literal["left", "right", "both"]


@app.post("/console/api/patients", status_code=201, dependencies=[console])
def register_patient(p: NewPatient):
    with pool.connection() as con:
        number = con.execute("SELECT nextval('patient_number') AS n").fetchone()["n"]
        code = f"{settings.hospital_code}-{number:04d}"
        con.execute("INSERT INTO patients (code, display_name, phone, birth_year, affected_side) "
                    "VALUES (%s,%s,%s,%s,%s)", (code, p.display_name, p.phone, p.birth_year, p.affected_side))
        # The cloud gets the code, birth year and side. Name and phone stay in this hospital.
        add_item(con, "patient", {"code": code, "birth_year": p.birth_year, "affected_side": p.affected_side}, None)
    return {"code": code}


class NewDevice(BaseModel):
    device_id: str = Field(pattern=r"^[a-z0-9-]{3,40}$")
    label: str = Field(min_length=1, max_length=80)


@app.post("/console/api/devices", status_code=201, dependencies=[console])
def enrol_device(d: NewDevice):
    """Creates the laptop's key. It is shown once; we store only its hash. Repeat to replace a lost key."""
    key = secrets.token_urlsafe(32)
    with pool.connection() as con:
        con.execute("INSERT INTO devices (device_id, label, key_hash) VALUES (%s,%s,%s) "
                    "ON CONFLICT (device_id) DO UPDATE SET label=excluded.label, key_hash=excluded.key_hash",
                    (d.device_id, d.label, sha256(key)))
    return {"device_id": d.device_id, "key": key}


@app.post("/console/api/retry", dependencies=[console])
def retry_rejected():
    with pool.connection() as con:
        n = con.execute("UPDATE items SET state='pending', last_error=NULL WHERE state='rejected'").rowcount
    return {"queued_again": n}
