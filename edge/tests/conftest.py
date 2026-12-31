import os
import sys
import tempfile
from pathlib import Path

EDGE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(EDGE), str(EDGE / "ml")]
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["ML_COMMAND"] = "python ml/simulate_session.py --rep-seconds 0"
os.environ["FOG_URL"] = ""
os.environ["AI_ENABLED"] = "false"
