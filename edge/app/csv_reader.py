"""Reads and checks the session CSV.

If your ML program uses other column names, do not change this code. Create
edge/csv_columns.json that maps OUR name to YOUR name, for example:
    {"max_rom_deg": "peak_angle", "label": "prediction"}
"""
import csv
import json
from pathlib import Path

from .config import EDGE_DIR

NUMBERS = ["start_s", "duration_s", "max_rom_deg", "min_elbow_deg", "max_trunk_tilt_deg", "confidence"]
LIMITS = {"duration_s": (0, 600), "max_rom_deg": (0, 200), "min_elbow_deg": (0, 200),
          "max_trunk_tilt_deg": (0, 90), "confidence": (0, 1)}


class BadCsv(ValueError):
    pass


def read_reps(path: Path) -> list[dict]:
    mapping_file = EDGE_DIR / "csv_columns.json"
    mapping = json.loads(mapping_file.read_text("utf-8")) if mapping_file.exists() else {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        needed = {name: mapping.get(name, name) for name in [*NUMBERS, "label"]}
        missing = [theirs for theirs in needed.values() if theirs not in (reader.fieldnames or [])]
        if missing:
            raise BadCsv(f"{path.name} has no column(s) {missing}. Found: {reader.fieldnames}")
        reps = []
        for line, raw in enumerate(reader, start=2):
            rep = {"rep": len(reps) + 1}
            for name in NUMBERS:
                try:
                    rep[name] = float(raw[needed[name]])
                except (TypeError, ValueError):
                    raise BadCsv(f"{path.name} line {line}: {needed[name]} is not a number") from None
                low, high = LIMITS.get(name, (0, 1e6))
                if not low <= rep[name] <= high:
                    raise BadCsv(f"{path.name} line {line}: {needed[name]}={rep[name]} is outside {low}..{high}")
            rep["label"] = (raw[needed["label"]] or "").strip().lower()
            if rep["label"] not in ("correct", "incorrect"):
                raise BadCsv(f"{path.name} line {line}: label must be correct or incorrect")
            reps.append(rep)
    if not reps:
        raise BadCsv(f"{path.name} contains no repetitions")
    return reps
