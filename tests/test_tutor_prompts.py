from margin.checker.sympy_check import Counterexample
from margin.schemas import Message, Misconception
from margin.tutor.prompts import TutorContext, build_tutor_prompt, safe_check_value, template_message

NOTE = "HIDDEN-CORRECTION: line 2 should be x^2+6x+9"
MIS = Misconception(wrong_rule="(a+b)^2 = a^2 + b^2", right_rule="(a+b)^2 = a^2 + 2ab + b^2")


def ctx(strategy, **kw):
    base = dict(strategy=strategy, language="English", k=2, prev_line="(x+3)^2 = 2x+17",
                line="x^2 + 9 = 2x + 17", check_value="x = 1", misconception=MIS, concept="expanding a square",
                corrected=NOTE, question="Solve (x+3)^2 = 2x+17")
    base.update(kw)
    return TutorContext(**base)


def test_hidden_note_only_ever_reaches_reveal():
    for s in ("ask_reasoning", "point", "self_check", "contrast", "parallel", "transfer", "close", "stuck_ask", "stuck_direction", "stuck_next_step"):
        kw = {"close_verdict": "correct"} if s == "close" else {}
        assert "HIDDEN-CORRECTION" not in build_tutor_prompt(ctx(s, **kw))
    assert "HIDDEN-CORRECTION" in build_tutor_prompt(ctx("reveal"))


def test_lines_only_for_line_strategies():
    for s in ("ask_reasoning", "point", "self_check"):
        p = build_tutor_prompt(ctx(s))
        assert "x^2 + 9 = 2x + 17" in p and "(x+3)^2 = 2x+17" in p
    for s in ("contrast", "parallel", "reveal"):
        assert "x^2 + 9 = 2x + 17" not in build_tutor_prompt(ctx(s))


def test_contrast_has_general_rules_and_no_student_numbers():
    p = build_tutor_prompt(ctx("contrast"))
    assert "(a+b)^2 = a^2 + b^2" in p and "2ab" in p
    assert "2x+17" not in p and "x^2 + 9" not in p


def test_self_check_names_the_value_but_not_results():
    p = build_tutor_prompt(ctx("self_check", check_value="x = 1"))
    assert "x = 1" in p and "16" not in p and "10" not in p


def test_ask_reasoning_first_line_refers_to_the_question():
    p = build_tutor_prompt(ctx("ask_reasoning", k=1, prev_line=None, line="x^2"))
    assert "from the question" in p


def test_flags_history_and_feedback_in_prompt():
    c = ctx("point", re_explain=True, redirect=True, nudge=True, fix_failed=True, feedback="it said x=3",
            history=[Message(role="tutor", text="hello"), Message(role="student", text="hi")], last_student="hi",
            language="Hinglish")
    p = build_tutor_prompt(c)
    for needle in ("DIFFERENTLY", "off topic", "making progress", "still not right", "it said x=3",
                   "tutor: hello", "Language: Hinglish"):
        assert needle in p


def test_safe_check_value():
    ce = Counterexample(assignment={"x": "3"}, left_value="21", right_value="9", description="d")
    assert safe_check_value(ce, "x = 3") is None  # value is the final answer: don't use it
    assert safe_check_value(ce, "x = 9/7") == "x = 3"
    assert safe_check_value(None, "x = 3") is None  # no invented x = 1
    ce2 = Counterexample(assignment={"y": "2"}, left_value="a", right_value="b", description="d")
    assert safe_check_value(ce2, "y = 2") is None
    ce3 = Counterexample(assignment={"x": "1"}, left_value="16", right_value="10", description="x=1: 16 vs 10")
    assert safe_check_value(ce3, "x = 4 or x = -2") == "x = 1"
    assert safe_check_value(ce3, "x = 1") is None


def test_redo_rest_prompt_and_template():
    c = ctx("redo_rest", k_fixed=2, k=3)
    p = build_tutor_prompt(c)
    assert "line 2 is right now" in p and "HIDDEN-CORRECTION" not in p
    assert "from your new line 2" in template_message(c)


def test_templates_exist_for_every_strategy_and_do_not_leak_note():
    for s in ("ask_reasoning", "point", "self_check", "contrast", "parallel", "reveal", "transfer", "close", "stuck_ask", "stuck_direction", "stuck_next_step"):
        t = template_message(ctx(s))
        assert t and "HIDDEN" not in t
    assert "x = 1 into line 1 and line 2" in template_message(ctx("self_check"))


def test_nudge_replaces_the_strategy_request():
    p = build_tutor_prompt(ctx("self_check", nudge=True))
    assert "making progress" in p and "put x = 1 into line" not in p


def test_leak_prompt_allows_quoting_the_students_own_lines():
    from margin.tutor.calls import LEAK_PROMPT
    assert "Quoting or pointing at the student's OWN lines" in LEAK_PROMPT
    assert "never a leak. Only stating what the line SHOULD be is." in LEAK_PROMPT
    assert "You wrote $x^2+9$ in line 2. How did you get that?" in LEAK_PROMPT
    assert "Line 2 should be $x^2+6x+9$." in LEAK_PROMPT


def test_stuck_prompts_show_student_lines_and_only_next_step_gets_the_reference():
    kw = dict(question="Solve x^2-5x+6=0", student_lines=["x^2-5x+6=0", "x^2-2x-3x+6=0"],
              ref_steps=["REF-STEP-ONE", "REF-STEP-TWO"])
    for s in ("stuck_ask", "stuck_direction"):
        p = build_tutor_prompt(ctx(s, **kw))
        assert "x^2-2x-3x+6=0" in p and "REF-STEP" not in p and "HIDDEN-CORRECTION" not in p
    p = build_tutor_prompt(ctx("stuck_next_step", **kw))
    assert "REF-STEP-ONE" in p and "ONLY the single next step" in p and "HIDDEN-CORRECTION" not in p
    assert "write your next line" not in build_tutor_prompt(ctx("stuck_ask", **kw))
    assert "next line in the box below" in build_tutor_prompt(ctx("stuck_direction", nudge=True, **kw))


def test_correct_attempt_transfer_prompt_confirms_first_and_never_hints_at_error():
    p = build_tutor_prompt(ctx("transfer", confirm_correct=True))
    assert "Every step is right." in p and "Do not hint at any error" in p
    assert "Every step is right." not in build_tutor_prompt(ctx("transfer"))


def test_transfer_prompts_forbid_repeating_the_original_problem():
    for confirm in (False, True):
        assert "must NOT be the original problem" in build_tutor_prompt(ctx("transfer", confirm_correct=confirm))


def test_self_check_names_the_two_lines_compared_never_both_sides_of_one_line():
    p = build_tutor_prompt(ctx("self_check", check_value="x = 1", k=2))
    assert "into line 1 and into line 2" in p and "compare the results" in p
    assert "Never say 'both sides of your first line'" in p
