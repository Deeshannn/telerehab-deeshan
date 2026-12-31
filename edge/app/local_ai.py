"""Asks the local AI model (Ollama) to describe the session, then checks its answer.

The model gets calculated facts, never the patient's name. If the answer
contains a number that is not in the facts, or gives medical advice, it is
thrown away and the caller uses the plain template summary instead.
"""
import json
import logging
import re

import httpx

from .config import settings

log = logging.getLogger("local_ai")

SYSTEM = (
    "You write short session notes for a physiotherapist. Use only the facts in the JSON. "
    "Write 3 or 4 plain sentences in English. Copy numbers exactly as digits and do not calculate new ones. "
    "Do not diagnose, do not give advice, do not guess causes. Say 'the patient'. No headings or lists."
)

FLAG_TEXT = {
    "trunk_compensation": "the patient often tilted the trunk too far to help the movement",
    "below_target_rom": "most repetitions did not reach the target range of motion",
    "low_model_confidence": "the movement classifier was often unsure, so its labels need checking",
    "possible_fatigue": "the range of motion dropped in the second half of the session",
    "incomplete_session": "the session ended early",
}

FORBIDDEN = re.compile(
    r"\b(diagnos\w*|recommend\w*|should|must|prescri\w*|medication|drug|surgery|cure[ds]?|"
    r"stroke|paraly\w*|disease|disorder)\b", re.IGNORECASE)

WORDS = {w: float(i) for i, w in enumerate(
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split(), start=2)}
# "once"/"one" are left out: they are often ordinary words ("the best one").


def numbers_in(text: str) -> set[float]:
    found = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}
    return found | {WORDS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in WORDS}


def problem_with(text: str, facts: dict) -> str | None:
    """Returns why the text cannot be used, or None if it passed every check."""
    if not 40 <= len(text) <= 1200:
        return f"length {len(text)} is out of range"
    used = numbers_in(text)
    invented = used - numbers_in(json.dumps(facts))
    if invented:
        return f"numbers not in the facts: {sorted(invented)}"
    if match := FORBIDDEN.search(text):
        return f"forbidden word: {match.group(0)}"
    if facts["total_reps"] not in used or not used & {facts["correct_reps"], facts["incorrect_reps"]}:
        return "the repetition counts are missing"
    if facts.get("reps_reaching_target") and re.search(r"(did not|never|no repetitions?) reach", text, re.IGNORECASE):
        return "says the target was not reached, but it was"
    return None


def summarise(exercise: str, arm: str, metrics: dict, flags: list[str]) -> str | None:
    """Returns a checked summary, or None when the template must be used."""
    facts = {"exercise": exercise.replace("_", " "), "arm": arm, **metrics,
             "observations": [FLAG_TEXT[f] for f in flags]}
    for attempt in (1, 2):
        try:
            r = httpx.post(
                f"{settings.ollama_url}/api/chat", timeout=settings.ai_timeout_seconds,
                json={"model": settings.ollama_model, "stream": False, "think": False,
                      "options": {"temperature": 0.2, "seed": attempt, "num_predict": 300},
                      "messages": [{"role": "system", "content": SYSTEM},
                                   {"role": "user", "content": json.dumps(facts)}]})
            r.raise_for_status()
            text = " ".join(r.json()["message"]["content"].split())
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("local AI unavailable: %s", e)
            return None
        problem = problem_with(text, facts)
        if problem is None:
            return text
        log.warning("AI summary rejected (attempt %d): %s | %s", attempt, problem, text)
    return None


def is_ready() -> bool:
    """True when Ollama is running and the configured model is installed."""
    try:
        r = httpx.get(f"{settings.ollama_url}/api/tags", timeout=2)
        return settings.ollama_model in [m["name"] for m in r.json()["models"]]
    except (httpx.HTTPError, KeyError, ValueError):
        return False
