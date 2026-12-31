"""Stands in for the real ML program, so the rest of the system can be built first.

It accepts exactly the arguments the edge app passes to the real program.
--fail-after N simulates a crash after N repetitions.
"""
import argparse
import random
import sys
import time

from session_csv import SessionWriter

p = argparse.ArgumentParser()
p.add_argument("--session-id", required=True)
p.add_argument("--exercise", required=True)
p.add_argument("--arm", required=True)
p.add_argument("--target-rom", type=float, required=True)
p.add_argument("--max-tilt", type=float, required=True)
p.add_argument("--reps", type=int, required=True)
p.add_argument("--out", required=True)
p.add_argument("--rep-seconds", type=float, default=0.3)
p.add_argument("--fail-after", type=int, default=0)
a = p.parse_args()

rng = random.Random(a.session_id)  # the same session id always gives the same data
ability = rng.uniform(0.80, 1.02)
writer = SessionWriter(a.out)
clock = 2.0
for i in range(a.reps):
    if a.fail_after and i == a.fail_after:
        sys.exit("simulated crash")
    rom = a.target_rom * (ability - 0.008 * i) + rng.uniform(-6, 6)
    tilt = max(0.5, rng.gauss(7 + 0.4 * i, 2.5))
    good = rom >= a.target_rom * 0.85 and tilt <= a.max_tilt
    duration = rng.uniform(2.6, 4.4)
    writer.add_rep(
        start_s=round(clock, 1), duration_s=round(duration, 1),
        max_rom_deg=round(rom, 1), min_elbow_deg=round(rng.uniform(140, 172), 1),
        max_trunk_tilt_deg=round(tilt, 1),
        label="correct" if good else "incorrect",
        confidence=round(rng.uniform(0.62, 0.97), 2),
    )
    print(f"rep {i + 1}/{a.reps}: ROM {rom:.0f} deg, tilt {tilt:.0f} deg", flush=True)
    clock += duration + 1
    time.sleep(a.rep_seconds)
writer.finish()
