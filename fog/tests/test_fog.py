"""Needs an empty PostgreSQL (see Phase 4, step 4). GitHub Actions starts one automatically."""
import json
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app import worker
from app.api import app
from app.cloud_sync import CloudSync
from app.db import pool

STAFF = ("admin", "test")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def enrol(client, device_id):
    key = client.post("/console/api/devices", json={"device_id": device_id, "label": "x"}, auth=STAFF).json()["key"]
    return {"X-Device-Id": device_id, "Authorization": f"Bearer {key}"}


def register(client):
    return client.post("/console/api/patients", auth=STAFF, json={
        "display_name": "Secret Name", "birth_year": 1960, "affected_side": "left"}).json()["code"]


def beat(client, headers, acks=()):
    r = client.post("/edge/v1/heartbeat", headers=headers, json={
        "waiting": 0, "acks": list(acks), "patients_version": "", "current_patient": None,
        "device_time": datetime.now(timezone.utc).isoformat()})
    assert r.status_code == 200
    return r.json()


def send(client, headers, code, item_id=None):
    item = {"item_id": item_id or str(uuid.uuid4()), "kind": "session", "created_at": "2027-01-04T04:00:00+00:00",
            "payload": {"patient_code": code}}
    return client.post("/edge/v1/items", headers=headers, json={"items": [item]}).json()["results"][0]


def test_duplicates_and_unknown_patients(client):
    h, code = enrol(client, "edge-a"), register(client)
    first = send(client, h, code)
    assert first["status"] == "accepted"
    assert send(client, h, code, first["item_id"])["status"] == "duplicate"
    assert send(client, h, "PGH-9999")["status"] == "rejected"


def test_wrong_key_is_refused(client):
    enrol(client, "edge-b")
    bad = {"X-Device-Id": "edge-b", "Authorization": "Bearer x"}
    r = client.post("/edge/v1/items", json={"items": []}, headers=bad)
    assert r.status_code == 401


def test_each_laptop_is_watched_separately(client):
    for d in ("edge-c", "edge-d"):
        beat(client, enrol(client, d))
    with pool.connection() as con:
        con.execute("UPDATE devices SET last_seen=now()-interval '2 minutes' WHERE device_id='edge-c'")
    worker.watch_devices()
    states = {d["device_id"]: d["state"] for d in client.get("/console/api/state", auth=STAFF).json()["devices"]}
    assert (states["edge-c"], states["edge-d"]) == ("OFFLINE", "ONLINE")


def test_cloud_outage_then_recovery(client, monkeypatch):
    """The answer of the first upload is lost. The second try must finish the job, without the name."""
    h, code = enrol(client, "edge-e"), register(client)
    send(client, h, code)
    stored, update_id, calls = {}, str(uuid.uuid4()), {"items": 0}

    def fake_cloud(request: httpx.Request) -> httpx.Response:
        assert b"Secret Name" not in request.content
        body = json.loads(request.content)
        if request.url.path.endswith("heartbeat"):
            return httpx.Response(200, json={"updates": [] if update_id in body["acks"] else [
                {"update_id": update_id, "patient_code": code, "kind": "message", "body": {"text": "Well done"},
                 "created_at": "2027-01-04T05:00:00+00:00"}]})
        results = [{"item_id": i["item_id"], "detail": "",
                    "status": "duplicate" if i["item_id"] in stored else "accepted"} for i in body["items"]]
        stored.update({i["item_id"]: i for i in body["items"]})
        calls["items"] += 1
        if calls["items"] == 1:
            raise httpx.ReadTimeout("the line dropped before the answer arrived")
        return httpx.Response(200, json={"results": results})

    sync = CloudSync()
    sync.client = httpx.Client(base_url="http://cloud", transport=httpx.MockTransport(fake_cloud))
    monkeypatch.setattr("app.cloud_sync.explain", lambda e: "test")
    for _ in range(3):
        sync.next_try = 0
        sync.step()
    state = client.get("/console/api/state", auth=STAFF).json()
    assert {q["state"] for q in state["queue"]} == {"sent"}
    assert state["cloud"]["state"] == "UP"
    # The doctor's message reaches the laptop, and stops after the laptop confirms it.
    assert [u["update_id"] for u in beat(client, h)["updates"]] == [update_id]
    assert beat(client, h, [update_id])["updates"] == []
