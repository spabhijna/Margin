"""Symbolic step checker: is line k a valid step from line k-1? (pure, no network)

DEFINITION (it matters, keep it in mind when reading everything downstream):
A line's verdict is LOCAL. It answers "is this line a valid step from what the student actually
wrote before it?", NOT "does it match the reference solution". An error carried forward from an
earlier line is therefore not a new error. That is what makes the propagation note possible:
"your steps after line 4 are fine; only line 4 is off".

Three kinds of check, picked from the shape of the two lines:
  * expression rewrite  (a  ->  b)           equivalent iff a - b is identically 0
  * equation transform  (L1=R1  ->  L2=R2)   compare real solution sets (one variable), or check
                                             the two (lhs - rhs) differ by a constant factor
  * chains              (a = b = c, or a continuation line "= c" that continues the previous line)

Every `broken` verdict carries a counterexample, e.g. "x=1: 16 vs 10". The tutor's later
"self-check by substitution" strategy shows exactly this to the student.

Anything we cannot parse or decide is `unknown`, and the LLM judge decides instead.
"""

import re
import threading
from typing import Callable, Literal

import sympy as sp
from pydantic import BaseModel
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)

TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)
# Single letters SymPy would otherwise read as constants/functions (E, I, S, N, ...): force symbols.
LOCALS = {n: sp.Symbol(n) for n in "EINOQSZ"}
# Values tried, in order, when looking for a counterexample ("smallest small integer first").
POINTS = [sp.Integer(v) for v in (1, 2, -1, 3, -2, 4, 5)] + [sp.Rational(1, 2), sp.Integer(7), sp.Integer(-3)]
ALLOWED = re.compile(r"^[\w\s+\-*/^().=]+$")
PROSE = re.compile(r"\bor\b|\band\b|,|<|>|!|;|:")
# Function names. Implicit multiplication would split an unbracketed "sinx" into s*i*n*x, so a
# function name not followed by "(" (or "**2(") makes the line `unknown` instead of a false "broken".
FUNCS = ("cosec", "csc", "sin", "cos", "tan", "cot", "sec", "log", "ln", "sqrt", "exp")
_CALL = re.compile(r"\s*(\*\*\s*[\w.]+\s*)?\(")


def _has_unbracketed_function(text: str) -> bool:
    for m in re.finditer(r"[A-Za-z]+", text):
        run = m.group()
        if run in FUNCS:
            if not _CALL.match(text, m.end()):
                return True
        elif any(f in run for f in FUNCS):  # e.g. "sinx", "cosx"
            return True
    return False


class Counterexample(BaseModel):
    assignment: dict[str, str]  # e.g. {"x": "1"}
    left_value: str
    right_value: str
    description: str  # e.g. "x=1: 16 vs 10"


class StepCheck(BaseModel):
    verdict: Literal["ok", "broken", "unknown"]
    path: Literal["sympy"] = "sympy"
    note: str | None = None
    counterexample: Counterexample | None = None


UNKNOWN = StepCheck(verdict="unknown")


# ---------- parsing ----------

def parse_line(text: str) -> list[sp.Expr | None] | None:
    """Split a line on '=' and parse each part. A leading '=' (continuation) gives None as part 0.

    Returns None if the line is prose, an inequality, a case split, or fails to parse.
    """
    text = text.strip().replace("==", "=")
    if not text or PROSE.search(text) or not ALLOWED.match(text) or "__" in text:
        return None
    if _has_unbracketed_function(text):
        return None
    raw = [p.strip() for p in text.split("=")]
    parts: list[sp.Expr | None] = []
    for i, p in enumerate(raw):
        if p == "":
            if i == 0 and len(raw) > 1:
                parts.append(None)  # continuation marker
                continue
            return None
        try:
            parts.append(parse_expr(p, local_dict=dict(LOCALS), transformations=TRANSFORMS))
        except Exception:
            return None
    if all(p is None for p in parts):
        return None
    return parts


# ---------- numeric helpers ----------

def _fmt(v: sp.Expr) -> str:
    return str(v) if v.is_Rational else str(sp.N(v, 4))


def _assignment(symbols: list[sp.Symbol], i: int) -> dict[sp.Symbol, sp.Expr]:
    # Different symbols get different values at the same step, so x and y are not accidentally equal.
    return {s: POINTS[(i + 3 * j) % len(POINTS)] for j, s in enumerate(symbols)}


def _values(a: sp.Expr, b: sp.Expr, point: dict) -> tuple[sp.Expr, sp.Expr] | None:
    """Evaluate both at a point; None if undefined (pole) or not real."""
    va, vb = a.subs(point), b.subs(point)
    for v in (va, vb):
        if v.has(sp.zoo, sp.nan, sp.oo, -sp.oo) or v.is_real is not True:
            return None
    return va, vb


def _describe(point: dict, va: sp.Expr, vb: sp.Expr) -> Counterexample:
    where = ", ".join(f"{s}={_fmt(v)}" for s, v in point.items())
    desc = f"{where}: {_fmt(va)} vs {_fmt(vb)}" if where else f"{_fmt(va)} vs {_fmt(vb)}"
    return Counterexample(
        assignment={str(s): _fmt(v) for s, v in point.items()},
        left_value=_fmt(va), right_value=_fmt(vb), description=desc,
    )


def expr_difference(a: sp.Expr, b: sp.Expr) -> tuple[bool | None, Counterexample | None]:
    """(equivalent?, counterexample). equivalent is None when undecidable."""
    symbols = sorted(a.free_symbols | b.free_symbols, key=str)
    usable = 0
    for i in range(len(POINTS)):
        point = _assignment(symbols, i)
        vals = _values(a, b, point)
        if vals is None:
            continue
        usable += 1
        if sp.simplify(vals[0] - vals[1]) != 0:
            return False, _describe(point, *vals)
        if not symbols:
            break  # purely numeric: one evaluation is enough
    if not symbols:
        return (True, None) if usable else (None, None)
    if sp.simplify(a - b) == 0:
        return True, None
    # Simplify could not prove it, but every sample agreed: accept if we had enough samples.
    return (True, None) if usable >= 3 else (None, None)


# ---------- the three checks ----------

def _check_chain(parts: list[sp.Expr]) -> StepCheck:
    """parts are expressions that should all be equal: a = b = c."""
    for a, b in zip(parts, parts[1:]):
        same, ce = expr_difference(a, b)
        if same is None:
            return UNKNOWN
        if not same:
            return StepCheck(verdict="broken", counterexample=ce,
                             note=f"{a} and {b} are not equal")
    return StepCheck(verdict="ok")


def _solutions(lhs: sp.Expr, rhs: sp.Expr, x: sp.Symbol):
    s = sp.solveset(lhs - rhs, x, sp.S.Reals)
    return None if s.has(sp.ConditionSet) else s


def _equation_counterexample(L1, R1, L2, R2, s1) -> Counterexample | None:
    changed_l = expr_difference(L1, L2)[0] is False
    changed_r = expr_difference(R1, R2)[0] is False
    unchanged = R1 if changed_l else L1
    # If the untouched side is 0, the student most likely multiplied/divided both sides (x(x-3)=0 ->
    # x-3=0). A side-level comparison ("x=2: -2 vs -1") would hide the real error, a lost root, so
    # skip it and fall through to the lost-root counterexample below.
    if changed_l != changed_r and sp.simplify(unchanged) != 0:  # one side rewritten: show it going wrong
        a, b = (L1, L2) if changed_l else (R1, R2)
        return expr_difference(a, b)[1]
    # Both sides changed: find a value that makes line k-1 true but line k false.
    x = next(iter((L1 - R1).free_symbols | (L2 - R2).free_symbols))
    candidates = list(s1) if isinstance(s1, sp.FiniteSet) else POINTS
    for v in candidates:
        l1, r1 = (e.subs(x, v) for e in (L1, R1))
        l2, r2 = (e.subs(x, v) for e in (L2, R2))
        if any(e.has(sp.zoo, sp.nan) or e.is_real is not True for e in (l1, r1, l2, r2)):
            continue
        if sp.simplify(l1 - r1) == 0 and sp.simplify(l2 - r2) != 0:
            desc = (f"{x}={_fmt(v)} makes the earlier line true ({_fmt(l1)} = {_fmt(r1)}) "
                    f"but this line false ({_fmt(l2)} vs {_fmt(r2)})")
            return Counterexample(assignment={str(x): _fmt(v)}, left_value=_fmt(l2),
                                  right_value=_fmt(r2), description=desc)
    return None


def _check_equation(prev: list, cur: list) -> StepCheck:
    (L1, R1), (L2, R2) = prev, cur
    symbols = sorted((L1 - R1).free_symbols | (L2 - R2).free_symbols, key=str)
    if not symbols:
        return UNKNOWN
    if len(symbols) == 1:
        x = symbols[0]
        s1, s2 = _solutions(L1, R1, x), _solutions(L2, R2, x)
        if s1 is None or s2 is None:
            return UNKNOWN
        if s1 == s2:
            return StepCheck(verdict="ok")
        if s2.is_superset(s1):  # gained solutions only (e.g. squaring both sides)
            return StepCheck(verdict="ok", note="may add extraneous roots")
        return StepCheck(verdict="broken", counterexample=_equation_counterexample(L1, R1, L2, R2, s1),
                         note=f"solutions changed from {s1} to {s2}")
    # Several variables: equivalent if (lhs - rhs) differ only by a nonzero constant factor.
    d1, d2 = sp.expand(L1 - R1), sp.expand(L2 - R2)
    if d1 == 0 or d2 == 0:
        return UNKNOWN
    ratio = sp.simplify(d2 / d1)
    if not ratio.free_symbols and ratio != 0 and ratio.is_finite:
        return StepCheck(verdict="ok")
    return UNKNOWN


def _check(prev: str, cur: str) -> StepCheck:
    c = parse_line(cur)
    if c is None:
        return UNKNOWN
    if c[0] is None:  # continuation "= rhs": continues the previous line's last expression
        p = parse_line(prev)
        if p is None or p[-1] is None:
            return UNKNOWN
        return _check_chain([p[-1], *c[1:]])
    if len(c) >= 3:  # chain on one line: a = b = c
        return _check_chain(c)
    p = parse_line(prev)
    if p is None or p[0] is None:
        return UNKNOWN
    if len(p) == 1 and len(c) == 1:  # expression rewrite
        return _check_chain([p[0], c[0]])
    if len(p) == 2 and len(c) == 2:
        return _check_equation(p, c)
    return UNKNOWN


# ---------- public entry point, with a hang guard ----------

def _run_with_timeout(fn: Callable[[], StepCheck], timeout: float) -> StepCheck:
    """SymPy can hang on nasty input. Run in a daemon thread; give up after `timeout` seconds."""
    box: list[StepCheck] = []

    def work() -> None:
        try:
            box.append(fn())
        except Exception:
            box.append(UNKNOWN)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else UNKNOWN  # still running (or crashed) -> unknown


def check_step(prev: str | None, cur: str | None, timeout: float = 2.0) -> StepCheck:
    """Check line `cur` against line `prev` (both are sympy_expr strings, as the reader produced)."""
    if not prev or not cur:
        return UNKNOWN
    return _run_with_timeout(lambda: _check(prev, cur), timeout)
