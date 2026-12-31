"""The edge app: patient dashboard, session control, and (from Phase 5) the link to the fog node."""
import json
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import db, sessions
from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

# The five exercises of the project. Set ready=True when a model for it exists.
EXERCISES = [
    {"id": "raise_arm", "name": "Raise arm", "ready": True},
    {"id": "elbow_extension", "name": "Extend the elbow", "ready": False},
    {"id": "object_lifting", "name": "Lift an object", "ready": False},
    {"id": "wrist_lifting", "name": "Lift the wrist", "ready": False},
    {"id": "hand_opening", "name": "Open the hand", "ready": False},
]
link = {"state": "not configured", "detail": ""}


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    threading.Thread(target=sessions.worker, daemon=True).start()
    if settings.fog_url:
        from . import fog_client
        threading.Thread(target=fog_client.loop, args=(link,), daemon=True).start()
    yield


app = FastAPI(title="Edge app", lifespan=lifespan)


class NewPatient(BaseModel):
    code: str = Field(pattern=r"^[A-Z]{2,6}-\d{4}$")
    display_name: str = Field(min_length=1, max_length=80)


class StartSession(BaseModel):
    patient_code: str
    exercise: str
    arm: Literal["left", "right"]


@app.get("/")
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/healthz")
def healthz():
    db.rows("SELECT 1")
    return {"status": "ok"}


@app.get("/api/state")
def state():
    ai = "off"
    if settings.ai_enabled:
        from . import local_ai
        ai = "ready" if local_ai.is_ready() else "not ready"
    waiting = db.rows("SELECT count(*) AS n FROM outbox WHERE sent_at IS NULL AND rejected=0")[0]["n"]
    return {"device_id": settings.device_id, "fog": link, "ai": ai, "waiting_to_send": waiting,
            "exercises": EXERCISES, "patients": db.rows("SELECT * FROM patients ORDER BY code"),
            "running": db.rows("SELECT session_id FROM sessions WHERE status='running'")}


@app.post("/api/patients", status_code=201)
def add_patient(p: NewPatient):
    """Only for stand-alone testing. With a fog node, patients are registered there."""
    if settings.fog_url:
        raise HTTPException(409, "Register patients on the fog node console.")
    with db.tx() as con:
        con.execute("INSERT OR REPLACE INTO patients (code, display_name) VALUES (?,?)", (p.code, p.display_name))
    return p


@app.get("/api/patients/{code}")
def patient(code: str):
    done = db.rows("SELECT * FROM sessions WHERE patient_code=? ORDER BY started_at DESC LIMIT 20", code)
    for s in done:
        s["result"] = json.loads(s["result"]) if s["result"] else None
    updates = db.rows("SELECT * FROM updates WHERE patient_code=? ORDER BY created_at DESC LIMIT 20", code)
    for u in updates:
        u["body"] = json.loads(u["body"])
    return {"prescriptions": db.rows("SELECT * FROM prescriptions WHERE patient_code=?", code),
            "sessions": done, "updates": updates}


@app.post("/api/sessions", status_code=202)
def start_session(s: StartSession):
    if not db.rows("SELECT 1 FROM patients WHERE code=?", s.patient_code):
        raise HTTPException(404, "Unknown patient")
    if s.exercise not in [e["id"] for e in EXERCISES if e["ready"]]:
        raise HTTPException(422, "There is no model for this exercise yet")
    try:
        return {"session_id": sessions.start(s.patient_code, s.exercise, s.arm)}
    except sessions.Busy as e:
        raise HTTPException(409, str(e)) from None


@app.post("/api/updates/{update_id}/seen")
def seen(update_id: str):
    """The patient pressed "I have read this". The doctor will see that it was read."""
    with db.tx() as con:
        changed = con.execute("UPDATE updates SET seen_at=? WHERE update_id=? AND seen_at IS NULL",
                              (db.now(), update_id)).rowcount
        if changed:
            db.add_to_outbox(con, "receipt", {"update_id": update_id, "stage": "seen", "at": db.now()})
    return {"ok": True}


@app.post("/api/replay")
def replay():
    """Send everything again. Use it after a fog node was rebuilt; duplicates are ignored there."""
    with db.tx() as con:
        n = con.execute("UPDATE outbox SET sent_at=NULL WHERE rejected=0").rowcount
    return {"queued_again": n}
