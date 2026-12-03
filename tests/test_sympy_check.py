import time

from margin.checker import sympy_check as sc
from margin.checker.sympy_check import check_step


def test_square_dropped_cross_term_is_broken_with_counterexample():
    r = check_step("(x+3)^2", "x^2+9")
    assert r.verdict == "broken"
    assert r.counterexample.description == "x=1: 16 vs 10"
    assert r.counterexample.assignment == {"x": "1"}


def test_correct_expansion_ok():
    assert check_step("(x+3)^2", "x^2+6x+9").verdict == "ok"


def test_continuation_line():
    assert check_step("(x+3)**2", "= x**2 + 9").verdict == "broken"
    assert check_step("(x+3)**2", "= x**2 + 6*x + 9").verdict == "ok"


def test_chain_on_one_line():
    assert check_step("x", "(x+3)^2 = x^2+6x+9 = x^2+9").verdict == "broken"
    assert check_step("x", "(x+3)^2 = x^2+6x+9 = (x+3)(x+3)").verdict == "ok"


def test_equation_sign_slip_moving_term():
    r = check_step("5x + 3 = 2x + 12", "5x + 2x = 12 - 3")
    assert r.verdict == "broken"
    assert r.counterexample is not None
    assert r.counterexample.assignment == {"x": "3"}  # true root of the earlier line


def test_equation_correct_steps():
    assert check_step("5x + 3 = 2x + 12", "5x - 2x = 12 - 3").verdict == "ok"
    assert check_step("5x + 3 = 2x + 12", "3x = 9").verdict == "ok"


def test_one_side_changed_gives_side_counterexample():
    r = check_step("(x+3)^2 = 2x+17", "x^2+9 = 2x+17")
    assert r.verdict == "broken"
    assert r.counterexample.description == "x=1: 16 vs 10"


def test_squaring_both_sides_ok_with_note():
    r = check_step("x = 2", "x^2 = 4")
    assert r.verdict == "ok" and "extraneous" in r.note


def test_losing_a_root_is_broken():
    r = check_step("x^2 = 3x", "x = 3")
    assert r.verdict == "broken"
    assert r.counterexample.assignment == {"x": "0"}


def test_implicit_multiplication_and_caret():
    assert check_step("2x(x+1)", "2x^2 + 2x").verdict == "ok"
    assert check_step("2x(x+1)", "2x^2 + 1").verdict == "broken"


def test_pure_arithmetic_slip():
    r = check_step("3*4 + 2", "13")
    assert r.verdict == "broken" and r.counterexample.description == "14 vs 13"


def test_multi_variable_equation_constant_factor():
    assert check_step("x + y = 5", "y = 5 - x").verdict == "ok"
    assert check_step("x + y = 5", "2x + 2y = 10").verdict == "ok"
    assert check_step("x + y = 5", "x - y = 5").verdict == "unknown"


def test_unknown_cases():
    assert check_step("x^2 - 5x + 6 = 0", "x = 2 or x = 3").verdict == "unknown"
    assert check_step("x = 2", "Hence the answer is x").verdict == "unknown"
    assert check_step("x = 2", "x < 3").verdict == "unknown"
    assert check_step("x = 2", "x = (").verdict == "unknown"
    assert check_step("", "x = 2").verdict == "unknown"
    assert check_step("x", "__import__('os')").verdict == "unknown"


def test_equation_vs_expression_mismatch_unknown():
    assert check_step("x + 1 = 3", "x + 1").verdict == "unknown"


def test_timeout_gives_unknown(monkeypatch):
    def slow(prev, cur):
        time.sleep(2)
        return sc.StepCheck(verdict="ok")

    monkeypatch.setattr(sc, "_check", slow)
    t0 = time.time()
    assert check_step("x", "x", timeout=0.2).verdict == "unknown"
    assert time.time() - t0 < 1.5


def test_unbracketed_function_names_are_unknown_not_broken():
    assert check_step("2sinx cosx", "sin2x").verdict == "unknown"
    assert check_step("sin^2 x + cos^2 x", "1").verdict == "unknown"
    assert check_step("tanx", "sinx/cosx").verdict == "unknown"


def test_bracketed_functions_are_checked():
    assert check_step("2*sin(x)*cos(x)", "sin(2*x)").verdict == "ok"
    assert check_step("sin(x)**2 + cos(x)**2", "1").verdict == "ok"
    assert check_step("sin(x)**2 + cos(x)**2", "2").verdict == "broken"
    assert check_step("sqrt(x**2)", "x").verdict in ("ok", "broken", "unknown")  # parses, no crash


def test_dividing_both_sides_reports_the_lost_root_not_a_side_comparison():
    r = check_step("x(x-3) = 0", "x - 3 = 0")
    assert r.verdict == "broken"
    assert r.counterexample.assignment == {"x": "0"}
    assert "earlier line true" in r.counterexample.description


def test_lost_root_x_squared_equals_3x_reports_zero():
    assert check_step("x^2 = 3x", "x = 3").counterexample.assignment == {"x": "0"}


def test_demo_b_still_gives_side_level_counterexample():
    r = check_step("(x+3)^2 = 2x+17", "x^2+9 = 2x+17")
    assert r.counterexample.description == "x=1: 16 vs 10"
