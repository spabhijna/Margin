"""Merge the solver, the LLM judge and SymPy into one analysis (CLAUDE.md 3.3).

Verdicts are LOCAL (see sympy_check.py): "is this line a valid step from what the student wrote
before it?", never "does it match the reference?".
"""

import asyncio

from ..schemas import Analysis, Line, LineResult, SessionState
from .llm_check import LineJudgement, LLMCheck, llm_check
from .sympy_check import StepCheck, check_step


def _prev_line(lines: list[Line], j: LineJudgement) -> Line | None:
    return next((l for l in lines if l.line_no == j.derives_from), None) if j.derives_from >= 1 else None


async def run_sympy(lines: list[Line], judgements: list[LineJudgement]) -> dict[int, StepCheck]:
    """SymPy only looks at lines the LLM tagged `transform`. Runs in threads (each has a timeout)."""
    by_no = {l.line_no: l for l in lines}
    todo: list[tuple[int, str | None, str | None]] = []
    for j in judgements:
        cur, prev = by_no.get(j.line_no), _prev_line(lines, j)
        if j.relation == "transform" and cur and prev:
            todo.append((j.line_no, prev.sympy_expr, cur.sympy_expr))
    results = await asyncio.gather(*(asyncio.to_thread(check_step, p, c) for _, p, c in todo))
    return {no: r for (no, _, _), r in zip(todo, results)}


def merge(lines: list[Line], llm: LLMCheck, sympy: dict[int, StepCheck]) -> Analysis:
    """Pure merge logic (unit-tested). A decided SymPy verdict overrides the LLM's; `unknown` defers."""
    judged = {j.line_no: j for j in llm.lines}
    results: list[LineResult] = []
    for l in lines:
        # If the LLM skipped a line, assume a plain step from the previous line rather than crash.
        j = judged.get(l.line_no) or LineJudgement(
            line_no=l.line_no, relation="new_quantity", derives_from=l.line_no - 1, verdict="ok")
        sp = sympy.get(l.line_no)
        if sp is not None and sp.verdict in ("ok", "broken"):
            verdict, path, note = sp.verdict, "sympy", sp.note
        else:
            verdict, path, note = j.verdict, "llm", None
        results.append(LineResult(line_no=l.line_no, relation=j.relation, derives_from=j.derives_from,
                                  verdict=verdict, path=path, sympy_note=note))

    broken = [r for r in results if r.verdict == "broken"]
    k_star = broken[0].line_no if broken else None

    if k_star is not None:
        status = "error"  # even if the final answer is right: errors that cancel out still count
    elif llm.reached_conclusion and llm.answer_matches_reference:
        status = "correct"
    else:
        status = "stuck"

    hidden_note = counterexample = propagation = None
    if k_star is not None:
        r = next(r for r in results if r.line_no == k_star)
        sp = sympy.get(k_star)
        if r.path == "sympy" and sp is not None:
            counterexample = sp.counterexample
        hidden_note = (judged[k_star].hidden_note if k_star in judged else None)
        if not hidden_note and counterexample is not None:
            hidden_note = (f"Line {k_star} is not equivalent to line {r.derives_from}: "
                           f"{counterexample.description}")
        elif not hidden_note and sp is not None and sp.note:
            hidden_note = f"Line {k_star}: {sp.note}"
        later_bad = [b.line_no for b in broken if b.line_no > k_star]
        if not later_bad:
            propagation = (f"Your steps after line {k_star} follow correctly from it; "
                           f"only line {k_star} is off.")
        else:
            propagation = (f"Line {k_star} is the first problem. Line {later_bad[0]} also has an issue; "
                           f"we'll fix line {k_star} first and then check again.")

    return Analysis(status=status, k_star=k_star, line_results=results, hidden_note=hidden_note,
                    counterexample=counterexample, propagation_note=propagation)


async def analyze(state: SessionState) -> Analysis:
    t = state.transcription
    assert t is not None
    # The solver has been running since upload; usually it is done by now.
    if state.solver_task is not None:
        try:
            state.solution, state.models["solver"] = await state.solver_task
        except Exception:
            state.solution = None  # checker still works, just without a reference
    llm, state.models["checker"] = await llm_check(t.question_text, t.lines, state.solution)
    sympy = await run_sympy(t.lines, llm.lines)
    analysis = merge(t.lines, llm, sympy)
    state.analysis, state.k_star, state.status = analysis, analysis.k_star, analysis.status
    return analysis


def first_message(analysis: Analysis) -> str:
    """Templated for now; the strategy picker replaces it later. Never contains the hidden note."""
    k = analysis.k_star
    if analysis.status == "error" and k is not None:
        if k == 1:
            return "How did you get line 1 from the question?"
        return f"How did you get from line {k - 1} to line {k}?"
    if analysis.status == "stuck":
        return "What do you know, and what are you trying to find?"
    return "Your working is correct, step by step."
