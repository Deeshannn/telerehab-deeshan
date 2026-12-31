import time

import pytest
from fastapi.testclient import TestClient

from app import db, metrics, sessions
from app.csv_reader import BadCsv, read_reps
from app.main import app


def rep(rom=95, tilt=5, label="correct"):
    return {"rep": 1, "start_s": 0.0, "duration_s": 3.0, "max_rom_deg": rom, "min_elbow_deg": 160.0,
            "max_trunk_tilt_deg": tilt, "label": label, "confidence": 0.9}


@pytest.fixture
def client():
    with TestClient(app) as c:
        c.post("/api/patients", json={"code": "PGH-0001", "display_name": "Test Patient"})
        yield c


def run_session(client):
    r = client.post("/api/sessions", json={"patient_code": "PGH-0001", "exercise": "raise_arm", "arm": "right"})
    assert r.status_code == 202
    for _ in range(100):
        s = next(s for s in client.get("/api/patients/PGH-0001").json()["sessions"]
                 if s["session_id"] == r.json()["session_id"])
        if s["status"] in ("done", "failed"):
            return s
        time.sleep(0.1)
    pytest.fail("session did not finish")


def test_metrics_and_flags():
    m, flags = metrics.compute([rep(), rep(rom=60, tilt=20, label="incorrect")], 90, 12)
    assert (m["total_reps"], m["correct_reps"], m["reps_with_too_much_trunk_tilt"]) == (2, 1, 1)
    assert flags == ["trunk_compensation"]


def test_session_from_button_to_outbox(client):
    s = run_session(client)
    assert s["status"] == "done"
    assert s["result"]["metrics"]["total_reps"] == 10
    assert "Test Patient" not in str(s["result"])  # the name never leaves the laptop
    assert db.rows("SELECT kind FROM outbox WHERE item_id=?", s["session_id"]) == [{"kind": "session"}]


def test_crash_keeps_finished_repetitions(client, monkeypatch):
    monkeypatch.setattr(sessions.settings, "ml_command",
                        "python ml/simulate_session.py --rep-seconds 0 --fail-after 4")
    s = run_session(client)
    assert s["result"]["metrics"]["total_reps"] == 4
    assert "incomplete_session" in s["result"]["flags"]


def test_bad_csv_is_explained(tmp_path):
    f = tmp_path / "x.csv"
    f.write_text("rep,label\n1,correct\n")
    with pytest.raises(BadCsv, match="max_rom_deg"):
        read_reps(f)


def test_old_prescription_never_replaces_a_newer_one(client):
    def update(version, target):
        return {"update_id": f"u{version}", "patient_code": "PGH-0001", "kind": "prescription",
                "created_at": "2027-01-01T00:00:00+00:00",
                "body": {"exercise": "raise_arm", "version": version, "target_rom_deg": target,
                         "max_trunk_tilt_deg": 12, "reps": 8}}
    with db.tx() as con:
        for u in (update(2, 120), update(1, 90), update(2, 120)):
            db.apply_update(con, u)
    plan = client.get("/api/patients/PGH-0001").json()["prescriptions"]
    assert [p["target_rom_deg"] for p in plan] == [120]
