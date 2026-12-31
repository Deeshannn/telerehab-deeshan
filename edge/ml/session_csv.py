"""The contract between the ML program and the edge app: one CSV row per repetition.

Your ML program imports SessionWriter, calls add_rep() after each repetition
and finish() at the end. Nothing else about your model has to change.
"""
import csv
import os
from pathlib import Path

COLUMNS = [
    "rep",                 # 1, 2, 3, ...
    "start_s",             # seconds since the session started
    "duration_s",          # how long this repetition took
    "max_rom_deg",         # largest range of motion reached, in degrees
    "min_elbow_deg",       # smallest elbow angle during the repetition
    "max_trunk_tilt_deg",  # largest trunk tilt during the repetition
    "label",               # "correct" or "incorrect" (the Random Forest output)
    "confidence",          # 0.0 to 1.0 (max of predict_proba)
]


class SessionWriter:
    """Writes to <name>.csv.part and renames it to <name>.csv when finished.

    The rename is atomic, so the edge app can never read a half-written CSV.
    Every repetition is flushed to disk, so a crash loses at most one repetition.
    """

    def __init__(self, out: str | Path):
        self.final = Path(out)
        self.part = Path(str(out) + ".part")
        self.part.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.part, "w", newline="", encoding="utf-8")
        self._csv = csv.DictWriter(self._f, COLUMNS)
        self._csv.writeheader()
        self._count = 0

    def add_rep(self, **values) -> None:
        self._count += 1
        self._csv.writerow({"rep": self._count, **values})
        self._f.flush()
        os.fsync(self._f.fileno())

    def finish(self) -> None:
        self._f.close()
        os.replace(self.part, self.final)
