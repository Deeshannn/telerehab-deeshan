import httpx

from app import local_ai, metrics

FACTS = {"exercise": "raise arm", "arm": "right", "total_reps": 10, "correct_reps": 7, "incorrect_reps": 3,
         "correct_percent": 70, "average_rom_deg": 84, "target_rom_deg": 90, "observations": []}
GOOD = "The patient completed 10 repetitions with the right arm and 7 were correct. Average motion was 84 degrees."


def test_checks():
    assert local_ai.problem_with(GOOD, FACTS) is None
    assert "numbers" in local_ai.problem_with(GOOD + " It improved by 15 degrees.", FACTS)
    assert "numbers" in local_ai.problem_with(GOOD + " Six were poor.", FACTS)
    assert "forbidden" in local_ai.problem_with(GOOD + " The patient should rest.", FACTS)
    reached = FACTS | {"reps_reaching_target": 3}
    assert "was not reached" in local_ai.problem_with(GOOD + " The patient did not reach the target.", reached)
    assert "counts" in local_ai.problem_with("The patient moved the right arm to 84 degrees on average.", FACTS)


def test_falls_back_when_ollama_is_down(monkeypatch):
    def refuse(*_, **__):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "post", refuse)
    m, flags = metrics.compute([{"label": "correct", "max_rom_deg": 90, "max_trunk_tilt_deg": 3,
                                 "duration_s": 3, "confidence": 0.9}], 90, 12)
    assert local_ai.summarise("raise_arm", "right", m, flags) is None
