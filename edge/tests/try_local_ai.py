"""Runs the local AI on simulated sessions and prints what passed. Not part of the automatic tests.
Usage, from the edge folder with the virtual environment active:  python tests/try_local_ai.py 5
"""
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

EDGE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(EDGE))
from app import local_ai, metrics  # noqa: E402
from app.csv_reader import read_reps  # noqa: E402

count = int(sys.argv[1]) if len(sys.argv) > 1 else 5
accepted = 0
for i in range(count):
    out = Path(tempfile.mkdtemp()) / "s.csv"
    session_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, str(i)))
    subprocess.run([sys.executable, EDGE / "ml/simulate_session.py", "--session-id", session_id, "--exercise",
                    "raise_arm", "--arm", "right", "--target-rom", "90", "--max-tilt", "12", "--reps", "10",
                    "--out", out, "--rep-seconds", "0"], check=True, stdout=subprocess.DEVNULL)
    m, flags = metrics.compute(read_reps(out), 90, 12)
    begin = time.time()
    text = local_ai.summarise("raise_arm", "right", m, flags)
    accepted += text is not None
    print(f"\n[{i + 1}] {time.time() - begin:.0f} s, flags {flags}")
    print(f"    {text or 'REJECTED, template used'}", flush=True)
print(f"\n{accepted} of {count} AI summaries passed the checks")
