from margin.checker.analyze import first_message, merge
from margin.checker.llm_check import LineJudgement, LLMCheck
from margin.checker.sympy_check import Counterexample, StepCheck
from margin.schemas import Line


def lines(n):
    return [Line(line_no=i, latex=str(i), bbox=(0, 0, 1, 0.1), confidence=1) for i in range(1, n + 1)]


def j(no, verdict="ok", relation="transform", note=None, frm=None):
    return LineJudgement(line_no=no, relation=relation, derives_from=no - 1 if frm is None else frm,
                         verdict=verdict, hidden_note=note)


def llm(js, concluded=True, matches=True):
    return LLMCheck(lines=js, reached_conclusion=concluded, answer_matches_reference=matches)


CE = Counterexample(assignment={"x": "1"}, left_value="16", right_value="10", description="x=1: 16 vs 10")


def test_sympy_broken_overrides_llm_ok_and_builds_note_from_counterexample():
    a = merge(lines(3), llm([j(1, relation="setup"), j(2), j(3)]),
              {2: StepCheck(verdict="broken", counterexample=CE)})
    assert a.k_star == 2 and a.status == "error"
    assert a.line_results[1].path == "sympy"
    assert a.counterexample == CE
    assert "x=1: 16 vs 10" in a.hidden_note
    assert "follow correctly" in a.propagation_note


def test_sympy_ok_overrides_llm_broken():
    a = merge(lines(2), llm([j(1, relation="setup"), j(2, "broken", note="bad")]),
              {2: StepCheck(verdict="ok")})
    assert a.k_star is None and a.line_results[1].verdict == "ok"


def test_sympy_unknown_keeps_llm_verdict_and_note():
    a = merge(lines(2), llm([j(1, relation="setup"), j(2, "broken", note="sign slip")]),
              {2: StepCheck(verdict="unknown")})
    assert a.k_star == 2 and a.line_results[1].path == "llm"
    assert a.hidden_note == "sign slip" and a.counterexample is None


def test_llm_note_preferred_over_built_note():
    a = merge(lines(2), llm([j(1, relation="setup"), j(2, "broken", note="LLM says")]),
              {2: StepCheck(verdict="broken", counterexample=CE)})
    assert a.hidden_note == "LLM says" and a.counterexample == CE


def test_status_stuck_and_correct():
    ok = [j(1, relation="setup"), j(2)]
    assert merge(lines(2), llm(ok, concluded=False, matches=False), {}).status == "stuck"
    assert merge(lines(2), llm(ok, concluded=True, matches=False), {}).status == "stuck"
    assert merge(lines(2), llm(ok), {}).status == "correct"


def test_right_answer_with_broken_line_is_still_error():
    a = merge(lines(3), llm([j(1), j(2, "broken"), j(3)], concluded=True, matches=True), {})
    assert a.status == "error" and a.k_star == 2


def test_propagation_note_when_later_line_also_broken():
    a = merge(lines(4), llm([j(1), j(2, "broken"), j(3), j(4, "broken")]), {})
    assert a.k_star == 2
    assert "Line 4 also has an issue" in a.propagation_note


def test_missing_llm_line_defaults_to_ok():
    a = merge(lines(2), llm([j(1)]), {})
    assert a.line_results[1].verdict == "ok"


def test_first_messages():
    err = lambda k: merge(lines(4), llm([j(i, "broken" if i == k else "ok") for i in range(1, 5)]), {})
    assert first_message(err(3)) == "How did you get from line 2 to line 3?"
    assert first_message(err(1)) == "How did you get line 1 from the question?"
    stuck = merge(lines(1), llm([j(1)], concluded=False, matches=False), {})
    assert first_message(stuck) == "What do you know, and what are you trying to find?"
    assert first_message(merge(lines(1), llm([j(1)]), {})) == "Your working is correct, step by step."
