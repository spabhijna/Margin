import pytest

from margin.tutor.strategy import MAX_ATTEMPTS, decide, initial_strategy, next_strategy


@pytest.mark.parametrize("error,expected", [
    ("slip", "point"), ("procedural", "self_check"), ("misconception", "self_check"),
    ("misread", "point"), ("strategy", "point"),
])
def test_initial_strategy(error, expected):
    assert initial_strategy(error) == expected


def test_order_with_misconception():
    tried = ["self_check"]
    seq = ["self_check"]
    while seq[-1] != "reveal":
        nxt = next_strategy(seq[-1], tried, True)
        tried.append(nxt)
        seq.append(nxt)
    assert seq == ["self_check", "contrast", "parallel", "reveal"]


def test_contrast_skipped_without_misconception():
    assert next_strategy("self_check", ["self_check"], False) == "parallel"
    assert next_strategy("point", ["point"], False) == "self_check"
    assert next_strategy("point", ["point"], True) == "self_check"


def test_never_repeats_a_tried_strategy_except_reveal():
    assert next_strategy("point", ["point", "self_check"], True) == "contrast"
    assert next_strategy("point", ["point", "self_check", "contrast"], True) == "parallel"
    assert next_strategy("reveal", ["reveal"], True) == "reveal"
    assert next_strategy("parallel", ["parallel", "reveal"], True) == "reveal"


def test_progress_keeps_strategy_and_attempts():
    d = decide("self_check", 1, ["self_check"], True, "progress")
    assert (d.strategy, d.attempts_on_strategy, d.switched) == ("self_check", 1, False)


def test_first_failure_stays_second_switches_and_resets():
    d1 = decide("self_check", 0, ["self_check"], True, "no_progress")
    assert (d1.strategy, d1.attempts_on_strategy, d1.switched) == ("self_check", 1, False)
    d2 = decide("self_check", 1, ["self_check"], True, "no_progress")
    assert (d2.strategy, d2.attempts_on_strategy, d2.switched) == ("contrast", 0, True)
    assert d2.strategies_tried == ("self_check", "contrast")
    assert MAX_ATTEMPTS == 2


def test_dont_understand_counts_and_requests_re_explain():
    d1 = decide("self_check", 0, ["self_check"], True, "dont_understand")
    assert d1.attempts_on_strategy == 1 and d1.re_explain and not d1.switched
    d2 = decide("self_check", 1, ["self_check"], True, "dont_understand")
    assert d2.switched and d2.re_explain and d2.strategy == "contrast"


def test_failed_fix_counts_as_failed_attempt():
    d = decide("point", 1, ["point"], False, "fix_failed")
    assert d.switched and d.strategy == "self_check"


def test_off_topic_redirects_without_counting():
    d = decide("contrast", 1, ["self_check", "contrast"], True, "off_topic")
    assert d.redirect and d.attempts_on_strategy == 1 and d.strategy == "contrast" and not d.switched


def test_reveal_is_terminal():
    d = decide("reveal", 1, ["reveal"], True, "no_progress")
    assert d.strategy == "reveal" and not d.switched
    assert decide("reveal", 5, ["reveal"], True, "fix_failed").strategy == "reveal"


def test_full_escalation_from_slip():
    tried, strat, att, seen = ["point"], "point", 0, ["point"]
    for _ in range(20):
        d = decide(strat, att, tried, False, "no_progress")
        strat, att, tried = d.strategy, d.attempts_on_strategy, list(d.strategies_tried)
        if not seen or seen[-1] != strat:
            seen.append(strat)
    assert seen == ["point", "self_check", "parallel", "reveal"]


def test_bad_outcome_rejected():
    with pytest.raises(ValueError):
        decide("point", 0, ["point"], False, "nonsense")


def test_progress_sets_had_progress_and_failure_after_progress_switches_immediately():
    d1 = decide("self_check", 0, ["self_check"], True, "progress")
    assert d1.had_progress and d1.strategy == "self_check"
    for outcome in ("no_progress", "dont_understand"):
        d2 = decide("self_check", 0, ["self_check"], True, outcome, had_progress=True)
        assert d2.switched and d2.strategy == "contrast" and d2.attempts_on_strategy == 0
        assert not d2.had_progress and d2.strategies_tried == ("self_check", "contrast")
        assert "payload" in d2.reason
    assert decide("self_check", 0, ["self_check"], True, "dont_understand", had_progress=True).re_explain


def test_had_progress_does_not_affect_other_outcomes_or_reveal():
    assert decide("self_check", 0, ["self_check"], True, "fix_failed", had_progress=True).switched is False
    assert decide("self_check", 1, ["self_check"], True, "off_topic", had_progress=True).had_progress
    r = decide("reveal", 0, ["reveal"], True, "no_progress", had_progress=True)
    assert r.strategy == "reveal" and not r.switched


def test_initial_strategy_without_check_value():
    assert initial_strategy("procedural", True, False) == "point"
    assert initial_strategy("misconception", True, False) == "contrast"
    assert initial_strategy("misconception", False, False) == "parallel"
    assert initial_strategy("slip", True, False) == "point"
    assert initial_strategy("misconception", True, True) == "self_check"


def test_next_strategy_skips_self_check_without_value():
    assert next_strategy("point", ["point"], True, has_check_value=False) == "contrast"
    assert next_strategy("point", ["point"], False, has_check_value=False) == "parallel"
    assert next_strategy("point", ["point"], True, has_check_value=True) == "self_check"


# ---------- stuck ladder ----------

from margin.tutor.strategy import STUCK_ORDER, decide_stuck, next_stuck  # noqa: E402


def test_stuck_order_and_terminal():
    assert STUCK_ORDER == ["stuck_ask", "stuck_direction", "stuck_next_step"]
    assert next_stuck("stuck_ask") == "stuck_direction"
    assert next_stuck("stuck_direction") == "stuck_next_step"
    assert next_stuck("stuck_next_step") == "stuck_next_step"


def test_stuck_two_failures_switch_rung():
    d1 = decide_stuck("stuck_ask", 0, ["stuck_ask"], "no_progress")
    assert (d1.strategy, d1.attempts_on_strategy, d1.switched) == ("stuck_ask", 1, False)
    d2 = decide_stuck("stuck_ask", 1, ["stuck_ask"], "dont_understand")
    assert (d2.strategy, d2.attempts_on_strategy, d2.switched, d2.re_explain) == ("stuck_direction", 0, True, True)
    assert d2.strategies_tried == ("stuck_ask", "stuck_direction")


def test_stuck_progress_then_failure_switches_immediately():
    d = decide_stuck("stuck_ask", 0, ["stuck_ask"], "progress")
    assert d.had_progress and d.strategy == "stuck_ask"
    d2 = decide_stuck("stuck_ask", 0, ["stuck_ask"], "dont_understand", had_progress=True)
    assert d2.switched and d2.strategy == "stuck_direction" and "payload" in d2.reason


def test_stuck_off_topic_and_terminal_and_bad_outcome():
    assert decide_stuck("stuck_direction", 1, ["stuck_ask", "stuck_direction"], "off_topic").redirect
    t = decide_stuck("stuck_next_step", 1, ["stuck_next_step"], "no_progress", had_progress=True)
    assert t.strategy == "stuck_next_step" and not t.switched
    with pytest.raises(ValueError):
        decide_stuck("stuck_ask", 0, [], "bogus")
