"""Starts the ML program, waits for its CSV and turns the CSV into a saved result."""
import json
import logging
import os
import queue
import shlex
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from . import db, metrics
from .config import EDGE_DIR, settings
from .csv_reader import BadCsv, read_reps

log = logging.getLogger("sessions")
work: queue.Queue[str] = queue.Queue()
start_lock = threading.Lock()

DEFAULT_PLAN = {"version": 0, "target_rom_deg": 90.0, "max_trunk_tilt_deg": 12.0, "reps": 10, "note": ""}


class Busy(Exception):
    pass


def csv_path(session_id: str) -> Path:
    return settings.data_dir / "sessions" / f"{session_id}.csv"


def command(s: dict, reps: int) -> list[str]:
    parts = shlex.split(settings.ml_command, posix=os.name != "nt")
    parts = [p.strip('"') for p in parts]
    if parts[0] == "python":
        parts[0] = sys.executable  # use the same virtual environment as this app
    return [*parts, "--session-id", s["session_id"], "--exercise", s["exercise"], "--arm", s["arm"],
            "--target-rom", str(s["target_rom_deg"]), "--max-tilt", str(s["max_trunk_tilt_deg"]),
            "--reps", str(reps), "--out", str(csv_path(s["session_id"]))]


def start(patient_code: str, exercise: str, arm: str) -> str:
    with start_lock:  # one camera, so one session at a time
        if db.rows("SELECT 1 FROM sessions WHERE status='running'"):
            raise Busy("A session is already running on this laptop.")
        found = db.rows("SELECT * FROM prescriptions WHERE patient_code=? AND exercise=?", patient_code, exercise)
        plan = found[0] if found else DEFAULT_PLAN
        s = {"session_id": str(uuid.uuid4()), "patient_code": patient_code, "exercise": exercise, "arm": arm,
             "target_rom_deg": plan["target_rom_deg"], "max_trunk_tilt_deg": plan["max_trunk_tilt_deg"]}
        with db.tx() as con:
            con.execute(
                "INSERT INTO sessions (session_id, patient_code, exercise, arm, target_rom_deg, "
                "max_trunk_tilt_deg, started_at, status) VALUES (?,?,?,?,?,?,?,'running')",
                (*s.values(), db.now()))
    threading.Thread(target=_run_ml, args=(s, plan["reps"]), daemon=True).start()
    return s["session_id"]


def _run_ml(s: dict, reps: int) -> None:
    try:
        exit_code = subprocess.run(command(s, reps), cwd=EDGE_DIR).returncode
        log.info("ML program for %s ended with code %s", s["session_id"], exit_code)
    except OSError as e:
        log.error("cannot start the ML program: %s", e)
    _finish_recording(s["session_id"])


def _finish_recording(session_id: str) -> None:
    """Accept the CSV. After a crash, keep the repetitions that were already saved."""
    final, part = csv_path(session_id), Path(f"{csv_path(session_id)}.part")
    if final.exists() or part.exists():
        _set(session_id, status="processing", finished_at=db.now())
        work.put(session_id)
    else:
        _set(session_id, status="failed", finished_at=db.now(), error="The ML program produced no CSV file.")


def _set(session_id: str, **values) -> None:
    columns = ", ".join(f"{k}=?" for k in values)
    with db.tx() as con:
        con.execute(f"UPDATE sessions SET {columns} WHERE session_id=?", (*values.values(), session_id))


def process(session_id: str) -> None:
    s = db.rows("SELECT * FROM sessions WHERE session_id=?", session_id)[0]
    path, complete = csv_path(session_id), True
    if not path.exists():
        path, complete = Path(f"{path}.part"), False
    try:
        reps = read_reps(path)
    except (BadCsv, OSError) as e:
        _set(session_id, status="failed", error=str(e))
        return
    m, flags = metrics.compute(reps, s["target_rom_deg"], s["max_trunk_tilt_deg"], complete)
    summary, source = None, "template"
    if settings.ai_enabled:
        from . import local_ai
        summary = local_ai.summarise(s["exercise"], s["arm"], m, flags)
        source = f"ai:{settings.ollama_model}" if summary else "template"
    summary = summary or metrics.template_summary(s["exercise"], s["arm"], m, flags)

    # This is everything that leaves the laptop: no name, no video, no landmarks.
    result = {k: s[k] for k in ("session_id", "patient_code", "exercise", "arm", "target_rom_deg",
                                "max_trunk_tilt_deg", "started_at", "finished_at")}
    result |= {"device_id": settings.device_id, "metrics": m, "flags": flags, "reps": reps,
               "summary": summary, "summary_source": source}
    with db.tx() as con:  # result and outbox entry are saved together
        con.execute("UPDATE sessions SET status='done', result=? WHERE session_id=?",
                    (json.dumps(result), session_id))
        db.add_to_outbox(con, "session", result, item_id=session_id)
    log.info("session %s processed, summary by %s", session_id, source)


def worker() -> None:
    """Runs in the background. First finishes work a power cut may have interrupted."""
    for s in db.rows("SELECT session_id FROM sessions WHERE status='running'"):
        _finish_recording(s["session_id"])
    for s in db.rows("SELECT session_id FROM sessions WHERE status='processing'"):
        work.put(s["session_id"])
    while True:
        session_id = work.get()
        try:
            process(session_id)
        except Exception as e:
            log.exception("processing %s failed", session_id)
            _set(session_id, status="failed", error=str(e))
