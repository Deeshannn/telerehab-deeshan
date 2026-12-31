"""Clinical service: everything the doctor dashboard shows and changes."""
import uuid
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from common.web import CurrentDoctor, Doctor, create_app, pool

app = create_app("clinical")


def audit(con, doctor: Doctor, action: str, subject: str) -> None:
    con.execute("INSERT INTO clinical.audit_log (doctor_id, action, subject) VALUES (%s,%s,%s)",
                (doctor.id, action, subject))


def patient_of(code: str, doctor: CurrentDoctor) -> dict:
    """Doctors only see patients of their own hospitals. Others look as if they do not exist."""
    with pool.connection() as con:
        p = con.execute("SELECT * FROM sync.patients WHERE code=%s AND hospital_code=ANY(%s)",
                        (code, doctor.hospitals)).fetchone()
    if not p:
        raise HTTPException(404, "Patient not found")
    return p


Patient = Annotated[dict, Depends(patient_of)]


def send_update(con, patient: dict, kind: str, body: dict, doctor: Doctor) -> uuid.UUID:
    """Queue something for the hospital. The sync service hands it to the fog node."""
    return con.execute(
        "INSERT INTO clinical.updates (hospital_code, patient_code, kind, body, doctor_name) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING update_id",
        (patient["hospital_code"], patient["code"], kind, Jsonb(body), doctor.name)).fetchone()["update_id"]


@app.get("/api/clinical/hospitals")
def hospitals(doctor: CurrentDoctor):
    with pool.connection() as con:
        return con.execute(
            "SELECT hospital_code, hospital_name, last_seen, pending, devices, "
            "coalesce(last_seen > now() - interval '3 minutes', false) AS online "
            "FROM sync.fog_nodes WHERE hospital_code=ANY(%s) ORDER BY hospital_name", (doctor.hospitals,)).fetchall()


@app.get("/api/clinical/patients")
def patients(doctor: CurrentDoctor):
    with pool.connection() as con:
        return con.execute(
            "SELECT p.*, count(s.session_id) AS sessions, max(s.started_at) AS last_session, "
            "count(s.session_id) FILTER (WHERE r.session_id IS NULL) AS to_review, "
            "count(s.session_id) FILTER (WHERE r.session_id IS NULL AND s.flags <> '{}') AS flagged "
            "FROM sync.patients p LEFT JOIN sync.sessions s ON s.patient_code=p.code "
            "LEFT JOIN clinical.reviews r USING (session_id) WHERE p.hospital_code=ANY(%s) "
            "GROUP BY p.code ORDER BY flagged DESC, to_review DESC, p.code", (doctor.hospitals,)).fetchall()


@app.get("/api/clinical/patients/{code}")
def patient(p: Patient, doctor: CurrentDoctor):
    with pool.connection() as con:
        audit(con, doctor, "view", p["code"])
        return {
            "patient": p,
            "sessions": con.execute(
                "SELECT s.*, r.status AS review_status, r.comment AS review_comment, r.doctor_name AS reviewed_by, "
                "r.reviewed_at FROM sync.sessions s LEFT JOIN clinical.reviews r USING (session_id) "
                "WHERE patient_code=%s ORDER BY started_at DESC LIMIT 200", (p["code"],)).fetchall(),
            "prescriptions": con.execute(
                "SELECT DISTINCT ON (exercise) * FROM clinical.prescriptions WHERE patient_code=%s "
                "ORDER BY exercise, version DESC", (p["code"],)).fetchall(),
            "updates": con.execute(
                "SELECT u.*, g.at_hospital, g.on_laptop, g.seen_by_patient FROM clinical.updates u "
                "LEFT JOIN sync.update_progress g USING (update_id) WHERE patient_code=%s "
                "ORDER BY created_at DESC LIMIT 50", (p["code"],)).fetchall(),
        }


class Review(BaseModel):
    status: Literal["confirmed", "needs_attention"]
    comment: str = Field("", max_length=1000)


@app.put("/api/clinical/sessions/{session_id}/review")
def review(session_id: uuid.UUID, body: Review, doctor: CurrentDoctor):
    with pool.connection() as con:
        s = con.execute("SELECT patient_code AS code, hospital_code FROM sync.sessions "
                        "WHERE session_id=%s AND hospital_code=ANY(%s)", (session_id, doctor.hospitals)).fetchone()
        if not s:
            raise HTTPException(404, "Session not found")
        con.execute(
            "INSERT INTO clinical.reviews (session_id, status, comment, doctor_id, doctor_name) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (session_id) DO UPDATE SET status=excluded.status, "
            "comment=excluded.comment, doctor_id=excluded.doctor_id, "
            "doctor_name=excluded.doctor_name, reviewed_at=now()",
            (session_id, body.status, body.comment, doctor.id, doctor.name))
        audit(con, doctor, f"review:{body.status}", str(session_id))
        update_id = send_update(con, s, "review", {"session_id": str(session_id), **body.model_dump()}, doctor)
    return {"update_id": update_id}


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@app.post("/api/clinical/patients/{code}/messages", status_code=201)
def message(body: Message, p: Patient, doctor: CurrentDoctor):
    with pool.connection() as con:
        audit(con, doctor, "message", p["code"])
        return {"update_id": send_update(con, p, "message", body.model_dump(), doctor)}


class Prescription(BaseModel):
    target_rom_deg: int = Field(ge=10, le=180)
    max_trunk_tilt_deg: int = Field(ge=3, le=45)
    reps: int = Field(ge=1, le=100)
    note: str = Field("", max_length=500)


Exercise = Literal["raise_arm", "elbow_extension", "object_lifting", "wrist_lifting", "hand_opening"]


@app.put("/api/clinical/patients/{code}/prescriptions/{exercise}")
def prescribe(exercise: Exercise, body: Prescription, p: Patient, doctor: CurrentDoctor):
    with pool.connection() as con:
        # Lock the patient row, so two doctors saving together get two different version numbers.
        con.execute("SELECT 1 FROM sync.patients WHERE code=%s FOR UPDATE", (p["code"],))
        version = con.execute("SELECT coalesce(max(version),0)+1 AS v FROM clinical.prescriptions "
                              "WHERE patient_code=%s AND exercise=%s", (p["code"], exercise)).fetchone()["v"]
        con.execute(
            "INSERT INTO clinical.prescriptions (patient_code, exercise, version, target_rom_deg, max_trunk_tilt_deg, "
            "reps, note, doctor_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (p["code"], exercise, version, body.target_rom_deg, body.max_trunk_tilt_deg, body.reps, body.note,
             doctor.name))
        audit(con, doctor, f"prescribe:{exercise}:v{version}", p["code"])
        update_id = send_update(con, p, "prescription",
                                {"exercise": exercise, "version": version, **body.model_dump()}, doctor)
    return {"version": version, "update_id": update_id}
