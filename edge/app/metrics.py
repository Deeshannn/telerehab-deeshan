"""Calculates every number a doctor will see. No AI is involved here.

The same CSV always gives the same numbers. The local AI (Phase 3) may only
describe these numbers in words.
"""

# Starting values. Ask your physiotherapist to confirm or change them.
FLAG_COMPENSATION_SHARE = 0.20  # flag if 20% or more of the repetitions had too much trunk tilt
FLAG_TARGET_SHARE = 0.50        # flag if fewer than half of the repetitions reached the target
FLAG_LOW_CONFIDENCE = 0.60      # flag if the model was unsure on average
FLAG_FATIGUE_DROP_DEG = 10.0    # flag if the second half is this much lower than the first half


def mean(values) -> float:
    values = list(values)
    return sum(values) / len(values)


def compute(reps: list[dict], target_rom: float, max_tilt: float, complete: bool = True) -> tuple[dict, list[str]]:
    total = len(reps)
    correct = sum(r["label"] == "correct" for r in reps)
    reached = sum(r["max_rom_deg"] >= target_rom for r in reps)
    tilted = sum(r["max_trunk_tilt_deg"] > max_tilt for r in reps)
    metrics = {
        "total_reps": total,
        "correct_reps": correct,
        "incorrect_reps": total - correct,
        "correct_percent": round(100 * correct / total),
        "target_rom_deg": round(target_rom),
        "average_rom_deg": round(mean(r["max_rom_deg"] for r in reps)),
        "best_rom_deg": round(max(r["max_rom_deg"] for r in reps)),
        "reps_reaching_target": reached,
        "max_trunk_tilt_allowed_deg": round(max_tilt),
        "highest_trunk_tilt_deg": round(max(r["max_trunk_tilt_deg"] for r in reps)),
        "reps_with_too_much_trunk_tilt": tilted,
        "average_rep_seconds": round(mean(r["duration_s"] for r in reps), 1),
        "average_model_confidence": round(mean(r["confidence"] for r in reps), 2),
    }
    flags = []
    if not complete:
        flags.append("incomplete_session")
    if tilted / total >= FLAG_COMPENSATION_SHARE:
        flags.append("trunk_compensation")
    if reached / total < FLAG_TARGET_SHARE:
        flags.append("below_target_rom")
    if metrics["average_model_confidence"] < FLAG_LOW_CONFIDENCE:
        flags.append("low_model_confidence")
    if total >= 6:
        half = total // 2
        drop = mean(r["max_rom_deg"] for r in reps[:half]) - mean(r["max_rom_deg"] for r in reps[half:])
        metrics["rom_drop_second_half_deg"] = max(0, round(drop))
        if drop >= FLAG_FATIGUE_DROP_DEG:
            flags.append("possible_fatigue")
    return metrics, flags


def template_summary(exercise: str, arm: str, m: dict, flags: list[str]) -> str:
    """The plain summary used when the local AI is off, slow or gets a number wrong."""
    text = (
        f"The patient completed {m['total_reps']} repetitions of {exercise.replace('_', ' ')} "
        f"with the {arm} arm, {m['correct_reps']} of them correct ({m['correct_percent']}%). "
        f"Average range of motion was {m['average_rom_deg']} degrees against a target of "
        f"{m['target_rom_deg']} degrees, and the best repetition reached {m['best_rom_deg']} degrees. "
        f"Trunk tilt went over the {m['max_trunk_tilt_allowed_deg']} degree limit in "
        f"{m['reps_with_too_much_trunk_tilt']} repetitions."
    )
    if "incomplete_session" in flags:
        text += " The session ended early."
    return text
