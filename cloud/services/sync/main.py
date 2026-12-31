"""Sync service: the only cloud service that talks to the fog nodes."""
import hashlib
import logging
import secrets
import uuid
from datetime import datetime
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, Header, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError

from common.web import create_app, pool

app = create_app("sync")
log = logging.getLogger("sync")


def fog_node(x_fog_id: Annotated[str, Header()], authorization: Annotated[str, Header()]) -> dict:
    key_hash = hashlib.sha256(authorization.removeprefix("Bearer ").encode()).hexdigest()
    with pool.connection() as con:
        node = con.execute("SELECT * FROM sync.fog_nodes WHERE fog_id=%s", (x_fog_id,)).fetchone()
    if not node or not secrets.compare_digest(node["key_hash"], key_hash):
        raise HTTPException(401, "Unknown fog node or wrong key")
    return node


FogNode = Annotated[dict, Depends(fog_node)]


class Heartbeat(BaseModel):
    pending: int = Field(ge=0)
    devices: list[dict] = Field(max_length=100)
    acks: list[uuid.UUID] = Field(max_length=500)


@app.post("/fog/v1/heartbeat")
def heartbeat(h: Heartbeat, node: FogNode):
    with pool.connection() as con:
        con.execute("UPDATE sync.fog_nodes SET last_seen=now(), pending=%s, devices=%s WHERE fog_id=%s",
                    (h.pending, Jsonb(h.devices), node["fog_id"]))
        for update_id in h.acks:
            con.execute(
                "INSERT INTO sync.update_progress (update_id, at_hospital) SELECT update_id, now() "
                "FROM clinical.updates WHERE update_id=%s AND hospital_code=%s ON CONFLICT (update_id) "
                "DO UPDATE SET at_hospital=coalesce(sync.update_progress.at_hospital, now())",
                (update_id, node["hospital_code"]))
        updates = con.execute(
            "SELECT u.update_id, u.patient_code, u.kind, u.body, u.created_at FROM clinical.updates u "
            "LEFT JOIN sync.update_progress p USING (update_id) "
            "WHERE u.hospital_code=%s AND p.at_hospital IS NULL ORDER BY u.created_at LIMIT 100",
            (node["hospital_code"],)).fetchall()
    log.info("fog_heartbeat fog=%s pending=%d", node["fog_id"], h.pending)  # CloudWatch counts this line
    return {"updates": updates}


class Patient(BaseModel):
    code: str
    birth_year: int | None
    affected_side: str | None


class Session(BaseModel):
    session_id: uuid.UUID
    patient_code: str
    exercise: str
    arm: Literal["left", "right"]
    started_at: datetime
    finished_at: datetime
    metrics: dict
    flags: list[str]
    reps: list[dict] = Field(max_length=500)
    summary: str = Field(max_length=2000)
    summary_source: str


class Receipt(BaseModel):
    update_id: uuid.UUID
    stage: Literal["delivered", "seen"]
    at: datetime


class Item(BaseModel):
    item_id: uuid.UUID
    kind: Literal["patient", "session", "receipt"]
    payload: dict


class Items(BaseModel):
    items: list[Item] = Field(max_length=50)


def save_patient(con, p: Patient, hospital: str) -> None:
    if not p.code.startswith(f"{hospital}-"):
        raise ValueError("this patient code belongs to another hospital")
    con.execute("INSERT INTO sync.patients (code, hospital_code, birth_year, affected_side) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT (code) DO UPDATE SET birth_year=coalesce(excluded.birth_year, sync.patients.birth_year), "
                "affected_side=coalesce(excluded.affected_side, sync.patients.affected_side)",
                (p.code, hospital, p.birth_year, p.affected_side))


def save_session(con, s: Session, hospital: str) -> None:
    # If the session arrives before the patient record, create the patient now and fill it in later.
    save_patient(con, Patient(code=s.patient_code, birth_year=None, affected_side=None), hospital)
    con.execute(
        "INSERT INTO sync.sessions (session_id, patient_code, hospital_code, exercise, arm, started_at, finished_at, "
        "metrics, flags, reps, summary, summary_source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT (session_id) DO NOTHING",
        (s.session_id, s.patient_code, hospital, s.exercise, s.arm, s.started_at, s.finished_at,
         Jsonb(s.metrics), s.flags, Jsonb(s.reps), s.summary, s.summary_source))


def save_receipt(con, r: Receipt, hospital: str) -> None:
    column = {"delivered": "on_laptop", "seen": "seen_by_patient"}[r.stage]
    con.execute(
        f"INSERT INTO sync.update_progress (update_id, {column}) SELECT update_id, %s FROM clinical.updates "
        f"WHERE update_id=%s AND hospital_code=%s ON CONFLICT (update_id) "
        f"DO UPDATE SET {column}=coalesce(sync.update_progress.{column}, excluded.{column})",
        (r.at, r.update_id, hospital))


SAVE = {"patient": (Patient, save_patient), "session": (Session, save_session), "receipt": (Receipt, save_receipt)}


@app.post("/fog/v1/items")
def receive(batch: Items, node: FogNode):
    results = []
    with pool.connection() as con:
        for item in batch.items:
            status, detail = "accepted", ""
            try:
                with con.transaction():  # a savepoint: one bad item does not cancel the others
                    new = con.execute(
                        "INSERT INTO sync.received_items (item_id, fog_id, kind) VALUES (%s,%s,%s) "
                        "ON CONFLICT DO NOTHING", (item.item_id, node["fog_id"], item.kind)).rowcount
                    if new:
                        model, save = SAVE[item.kind]
                        save(con, model.model_validate(item.payload), node["hospital_code"])
                    else:
                        status = "duplicate"
            except (ValidationError, ValueError, psycopg.DataError) as e:
                # Trying again would never help, so tell the fog node to stop and show it to a person.
                status, detail = "rejected", str(e).splitlines()[0][:300]
                log.error("rejected %s from %s: %s", item.item_id, node["fog_id"], detail)
            results.append({"item_id": item.item_id, "status": status, "detail": detail})
    log.info("items fog=%s %s", node["fog_id"], [r["status"] for r in results])
    return {"results": results}
