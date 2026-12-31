"""End-to-end failure drill. Breaks the running system on purpose and checks that no session is lost.

Needs: the cloud stack and the fog stack running with Docker Compose on this computer, connected to each
other (Phase 8), and the edge virtual environment. Run from the project root:

    edge/.venv/bin/python tests/e2e/drill.py
"""
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
CLOUD = os.environ.get("DRILL_CLOUD", "http://localhost:8080")
FOG = os.environ.get("DRILL_FOG", "https://localhost:8443")
env = dict(line.split("=", 1) for line in (ROOT / "fog/.env").read_text().splitlines() if "=" in line)
HOSPITAL = env["HOSPITAL_CODE"]
fog = httpx.Client(base_url=FOG, verify=str(ROOT / "fog/certs/ca.crt"), auth=("admin", env["CONSOLE_PASSWORD"]))
results = []


def compose(layer: str, *args: str) -> str:
    return subprocess.run(["docker", "compose", *args], cwd=ROOT / layer, check=True,
                          capture_output=True, text=True).stdout


def wait(what: str, check, seconds: int = 150) -> float:
    begin = time.time()
    while time.time() - begin < seconds:
        try:
            if check():
                return time.time() - begin
        except (httpx.HTTPError, KeyError, StopIteration):
            pass
        time.sleep(0.5)
    sys.exit(f"FAILED: waited {seconds} s for: {what}")


def passed(name: str, detail: str) -> None:
    results.append((name, detail))
    print(f"PASS  {name}: {detail}", flush=True)


class Edge:
    """One simulated laptop: the real edge app with its own database."""

    def __init__(self, device_id: str, port: int):
        self.id, self.port, self.data = device_id, port, tempfile.mkdtemp()
        self.key = fog.post("/console/api/devices", json={"device_id": device_id, "label": "drill"}).json()["key"]
        self.api = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=20)

    def start(self, rep_seconds: float = 0) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(self.port), "--log-level", "warning"],
            cwd=ROOT / "edge", start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=os.environ | {"DEVICE_ID": self.id, "DATA_DIR": self.data, "FOG_URL": FOG, "FOG_DEVICE_KEY": self.key,
                              "FOG_CA_FILE": str(ROOT / "fog/certs/ca.crt"), "HEARTBEAT_SECONDS": "2",
                              "AI_ENABLED": os.environ.get("DRILL_AI", "false"),
                              "ML_COMMAND": f"python ml/simulate_session.py --rep-seconds {rep_seconds}"})
        wait(f"{self.id} to start", lambda: self.api.get("/healthz").is_success)

    def power_cut(self) -> None:
        os.killpg(self.process.pid, signal.SIGKILL)  # no chance to save anything
        self.process.wait()

    def session(self, patient: str, wait_for_end: bool = True) -> str:
        r = self.api.post("/api/sessions", json={"patient_code": patient, "exercise": "raise_arm", "arm": "right"})
        r.raise_for_status()
        sid = r.json()["session_id"]
        if wait_for_end:
            wait("session to finish", lambda: self.query("SELECT 1 FROM outbox WHERE item_id=?", sid))
        return sid

    def query(self, sql: str, *args):
        con = sqlite3.connect(Path(self.data) / "edge.db", timeout=30)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def unsent(self) -> int:
        return self.query("SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0]


def queue(state: str) -> int:
    return next((q["n"] for q in fog.get("/console/api/state").json()["queue"] if q["state"] == state), 0)


def device_state(device_id: str) -> str:
    return next(d["state"] for d in fog.get("/console/api/state").json()["devices"] if d["device_id"] == device_id)


def cloud_state() -> str:
    return fog.get("/console/api/state").json()["cloud"]["state"]


# ---------- prepare ----------
password = compose("cloud", "run", "--rm", "migrate", "python", "manage.py", "create-doctor", "--email",
                   "drill@example.lk", "--name", "Dr. Drill", "--hospitals", HOSPITAL).split()[-1]
login = httpx.post(f"{CLOUD}/api/auth/login", json={"email": "drill@example.lk", "password": password}).json()
doctor = httpx.Client(base_url=f"{CLOUD}/api/clinical", headers={"Authorization": f"Bearer {login['token']}"})
patients = [fog.post("/console/api/patients", json={"display_name": f"Drill Patient {i}", "birth_year": 1960,
                                                     "affected_side": "right"}).json()["code"] for i in (1, 2)]
one, two = Edge("edge-drill-1", 8101), Edge("edge-drill-2", 8102)
one.start()
two.start()
wait("patient list on both laptops", lambda: all(
    len(e.query("SELECT 1 FROM patients")) >= 2 for e in (one, two)))
sent: dict[str, list[str]] = {p: [] for p in patients}


def in_cloud(patient: str) -> list[str]:
    return [s["session_id"] for s in doctor.get(f"/patients/{patient}").json()["sessions"]]


def all_arrived() -> bool:
    return all(sorted(in_cloud(p)) == sorted(sent[p]) for p in patients)


# ---------- 1. everything healthy ----------
wait("cloud link", lambda: cloud_state() == "UP")
sent[patients[0]].append(one.session(patients[0]))
passed("Normal path", f"session visible to the doctor after {wait('session in cloud', all_arrived):.0f} s")

# ---------- 2. the internet line breaks ----------
compose("cloud", "stop", "gateway")
for _ in range(3):
    sent[patients[0]].append(one.session(patients[0]))
    sent[patients[1]].append(two.session(patients[1]))
wait("laptops to hand over", lambda: one.unsent() == two.unsent() == 0)
down = wait("fog node to report DOWN", lambda: cloud_state() == "DOWN")
waiting = queue("pending")
assert waiting >= 6, waiting
compose("cloud", "start", "gateway")
t = wait("automatic synchronisation", all_arrived)
passed("Cloud unreachable", f"{waiting} items kept on the fog node, all delivered {t:.0f} s after reconnection")

# ---------- 3. the fog worker is killed again and again while it sends ----------
compose("fog", "stop", "worker")
for _ in range(4):
    sent[patients[0]].append(one.session(patients[0]))
    sent[patients[1]].append(two.session(patients[1]))
wait("laptops to hand over", lambda: one.unsent() == two.unsent() == 0)
for pause in (1.0, 1.3, 1.6, 1.9):
    compose("fog", "start", "worker")
    time.sleep(pause)
    compose("fog", "kill", "worker")
compose("fog", "start", "worker")
wait("sessions after worker kills", all_arrived)
passed("Fog worker killed 4 times", "8 sessions, each stored exactly once")

# ---------- 4. the fog node is off, therapy continues ----------
compose("fog", "stop", "api")
for _ in range(2):
    sent[patients[1]].append(two.session(patients[1]))
kept = two.unsent()
compose("fog", "start", "api")
t = wait("laptop to deliver", all_arrived)
passed("Fog node off", f"{kept} sessions kept on the laptop, delivered {t:.0f} s after the fog node returned")

# ---------- 5. power cut on a laptop during a session ----------
one.power_cut()
one.start(rep_seconds=0.6)
sid = one.session(patients[0], wait_for_end=False)
time.sleep(3)
one.power_cut()
one.start()
sent[patients[0]].append(sid)
wait("interrupted session", all_arrived)
s = next(s for s in doctor.get(f"/patients/{patients[0]}").json()["sessions"] if s["session_id"] == sid)
assert "incomplete_session" in s["flags"]
passed("Power cut during a session", f"{s['metrics']['total_reps']} finished repetitions saved and marked incomplete")

# ---------- 6. the cloud database restarts ----------
compose("cloud", "restart", "db")
sent[patients[0]].append(one.session(patients[0]))
t = wait("services to reconnect", all_arrived)
passed("Cloud database restart", f"services reconnected by themselves, session arrived after {t:.0f} s")

# ---------- 7. doctor's decision travels back while the hospital is offline ----------
compose("fog", "stop", "worker")
doctor.put(f"/sessions/{sid}/review", json={"status": "confirmed", "comment": "Good work"}).raise_for_status()
doctor.put(f"/patients/{patients[0]}/prescriptions/raise_arm",
           json={"target_rom_deg": 120, "max_trunk_tilt_deg": 12, "reps": 8}).raise_for_status()
compose("fog", "start", "worker")
t = wait("updates on the laptop",
         lambda: len(one.query("SELECT 1 FROM updates WHERE patient_code=?", patients[0])) == 2)
assert one.query("SELECT target_rom_deg, reps FROM prescriptions WHERE patient_code=?", patients[0]) == [(120, 8)]
for (update_id,) in one.query("SELECT update_id FROM updates"):
    one.api.post(f"/api/updates/{update_id}/seen").raise_for_status()
wait("read receipts", lambda: all(
    u["seen_by_patient"] for u in doctor.get(f"/patients/{patients[0]}").json()["updates"]))
passed("Doctor to patient", f"review and new plan on the laptop {t:.0f} s after reconnection, read receipt returned")

# ---------- 8. one laptop disappears, the other is not affected ----------
two.power_cut()
t = wait("edge-drill-2 to be OFFLINE", lambda: device_state("edge-drill-2") == "OFFLINE")
assert device_state("edge-drill-1") == "ONLINE"
passed("Laptop unplugged", f"reported OFFLINE after {t:.0f} s, the other laptop stayed ONLINE")

# ---------- final count ----------
for e, p in ((one, patients[0]), (two, patients[1])):
    on_laptop = sorted(r[0] for r in e.query("SELECT session_id FROM sessions"))
    assert on_laptop == sorted(in_cloud(p)), "laptop and cloud do not match"
total = sum(map(len, sent.values()))
passed("Final count", f"{total} sessions performed, {total} in the cloud, 0 lost, 0 duplicated")
one.power_cut()
(ROOT / "drill-result.json").write_text(json.dumps(results, indent=2))
