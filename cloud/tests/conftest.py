import os
import subprocess
import sys
from pathlib import Path

CLOUD = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLOUD))
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("JWT_SECRET", "test-secret-that-is-longer-than-32-bytes")


def manage(*args) -> str:
    return subprocess.run([sys.executable, "manage.py", *args], cwd=CLOUD, check=True, capture_output=True,
                          text=True).stdout


manage("migrate")
