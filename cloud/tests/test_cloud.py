"""Needs an empty PostgreSQL (see Phase 7, step 4). GitHub Actions starts one automatically."""
import uuid

import pytest
from fastapi.testclient import TestClient

from conftest import manage
from services.auth.main import app as auth_app
from services.clinical.main import app as clinical_app
from services.sync.main import app as sync_app


@pytest.fixture(scope="module")
def apps():
    # The three services share one connection pool in this test, so start it once.
    with TestClient(sync_app) as sync:
        yield {"sync": sync, "auth": TestClient(auth_app), "clinical": TestClient(clinical_app)}


def fog(hospital):
    out = manage("create-fog", "--id", f"fog-{hospital.lower()}", "--hospital", hospital, "--name", hospital)
    key = out.strip().split("CLOUD_KEY=")[1]
    return {"X-Fog-Id": f"fog-{hospital.lower()}", "Authorization": f"Bearer {key}"}


def doctor(apps, email, hospitals):
    password = manage("create-doctor", "--email", email, "--name", "Dr. Test", "--hospitals", hospitals).split()[-1]
    r = apps["auth"].post("/api/auth/login", json={"email": email, "password": password})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def session(code):
    sid = str(uuid.uuid4())
    return {"item_id": sid, "kind": "session", "payload": {
        "session_id": sid, "patient_code": code, "exercise": "raise_arm", "arm": "left",
        "started_at": "2027-01-04T04:00:00+00:00", "finished_at": "2027-01-04T04:05:00+00:00",
        "metrics": {"total_reps": 10}, "flags": ["below_target_rom"], "reps": [], "summary": "ok",
        "summary_source": "template"}}


def test_same_item_twice_is_stored_once(apps):
    h, item = fog("AAA"), session("AAA-0001")
    send = lambda: apps["sync"].post("/fog/v1/items", json={"items": [item]}, headers=h).json()["results"][0]  # noqa: E731
    assert send()["status"] == "accepted"
    assert send()["status"] == "duplicate"
    d = doctor(apps, "a@test.lk", "AAA")
    assert len(apps["clinical"].get("/api/clinical/patients/AAA-0001", headers=d).json()["sessions"]) == 1


def test_one_bad_item_does_not_block_the_others(apps):
    bad = session("ZZZ-0001")  # a patient code of another hospital
    r = apps["sync"].post("/fog/v1/items", json={"items": [bad, session("AAA-0002")]}, headers=fog("AAA"))
    assert [x["status"] for x in r.json()["results"]] == ["rejected", "accepted"]


def test_wrong_keys_and_tokens_are_refused(apps):
    bad = {"X-Fog-Id": "fog-aaa", "Authorization": "Bearer wrong"}
    assert apps["sync"].post("/fog/v1/items", json={"items": []}, headers=bad).status_code == 401
    assert apps["clinical"].get("/api/clinical/patients").status_code == 401
    assert apps["clinical"].get("/api/clinical/patients", headers={"Authorization": "Bearer x"}).status_code == 401


def test_doctor_sees_only_own_hospital(apps):
    apps["sync"].post("/fog/v1/items", json={"items": [session("AAA-0003")]}, headers=fog("AAA"))
    other = doctor(apps, "b@test.lk", "BBB")
    assert apps["clinical"].get("/api/clinical/patients/AAA-0003", headers=other).status_code == 404
    assert apps["clinical"].get("/api/clinical/patients", headers=other).json() == []


def test_doctor_update_travels_until_it_is_acknowledged(apps):
    h, d = fog("CCC"), doctor(apps, "c@test.lk", "CCC")
    apps["sync"].post("/fog/v1/items", json={"items": [session("CCC-0001")]}, headers=h)
    plan = {"target_rom_deg": 120, "max_trunk_tilt_deg": 12, "reps": 8}
    path = "/api/clinical/patients/CCC-0001/prescriptions/raise_arm"
    assert [apps["clinical"].put(path, json=plan, headers=d).json()["version"] for _ in range(2)] == [1, 2]

    def beat(acks):
        return apps["sync"].post("/fog/v1/heartbeat", json={"pending": 0, "devices": [], "acks": acks},
                                 headers=h).json()["updates"]
    first = beat([])
    assert len(first) == 2 and beat([]) == first  # not acknowledged, so it is offered again
    assert beat([u["update_id"] for u in first]) == []


def test_account_locks_after_five_wrong_passwords(apps):
    manage("create-doctor", "--email", "lock@test.lk", "--name", "x", "--hospitals", "AAA")
    codes = [apps["auth"].post("/api/auth/login", json={"email": "lock@test.lk", "password": "no"}).status_code
             for _ in range(6)]
    assert codes == [401] * 5 + [429]
