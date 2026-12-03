"""The tutor loop: ties diagnosis, the strategy picker, the tutor and the leak guard together.

Fixing work = rewriting lines, then re-analysing (one mechanism). The student submits replacement
text for lines k*..end; we replace those lines, re-run the checker (the solver result is cached),
and route on the outcome:
    correct            -> resolved, ask one transfer question
    error, same k*     -> the fix failed: a failed attempt on the current strategy
    error, later k*    -> progress; a NEW error: reset the strategy state and ask again
    stuck              -> the stuck ladder (stuck_ask -> stuck_direction -> stuck_next_step)

Continuing work uses the same mechanism: a stuck student APPENDS lines, a student who re-uploads a
photo gets the whole attempt re-read; both end in `_recheck_and_route` (re-analyse, route on outcome).
"""

import copy
from dataclasses import replace

from ..checker import analyze as analyze_mod
from ..schemas import LeakEvent, Line, Message, SessionState
from . import calls, strategy as picker
from .prompts import TutorContext, safe_check_value, template_message

DONE_REPLY = "We're finished with this problem. Start a new one whenever you like."


# ---------- pure helpers ----------

def snapshot(state: SessionState) -> dict:
    """Copy of every mutable field (except the shared solver task), so a failed LLM turn can be undone."""
    return {n: copy.deepcopy(getattr(state, n)) for n in SessionState.model_fields if n != "solver_task"}


def restore(state: SessionState, snap: dict) -> None:
    for n, v in snap.items():
        setattr(state, n, v)


def _norm(text: str) -> str:
    return "".join(text.split()).lower()


def replace_lines(lines: list[Line], k_star: int, texts: list[str]) -> list[Line]:
    """Keep lines 1..k*-1 as they are; replace the rest with the student's typed lines (no bbox),
    numbered k*, k*+1, ... Raises ValueError if there is no non-blank replacement text."""
    texts = [t.strip() for t in texts if t and t.strip()]
    if not texts:
        raise ValueError("no replacement lines given")
    kept = [l for l in lines if l.line_no < k_star]
    typed = [Line(line_no=k_star + i, latex=t, sympy_expr=t, bbox=None, confidence=1.0)
             for i, t in enumerate(texts)]
    return kept + typed


def _line(state: SessionState, no: int | None) -> Line | None:
    if state.transcription is None or no is None:
        return None
    return next((l for l in state.transcription.lines if l.line_no == no), None)


def update_circle(state: SessionState) -> None:
    """Where the red circle goes: line k*'s own box, else the photo's original line k* box, else
    wherever it was."""
    line = _line(state, state.k_star)
    if line is not None and line.bbox is not None:
        state.circle_bbox = line.bbox
        return
    orig = next((l for l in state.original_lines if l.line_no == state.k_star), None)
    if orig is not None and orig.bbox is not None:
        state.circle_bbox = orig.bbox
    else:  # a typed line that is not on the photo: no circle rather than a stale one
        state.circle_bbox = None


def _ctx(state: SessionState, strategy: str, **kw) -> TutorContext:
    a, k = state.analysis, state.k_star
    line, prev = _line(state, k), _line(state, k - 1 if k else None)
    final = state.solution.final_answer if state.solution else None
    return TutorContext(
        strategy=strategy, language=state.language, k=k,
        prev_line=prev.latex if prev else None, line=line.latex if line else None,
        check_value=safe_check_value(a.counterexample if a else None, final),
        misconception=state.misconception, concept=state.evidence,
        corrected=(a.hidden_note if a and strategy == "reveal" else None),  # ONLY reveal sees it
        question=state.transcription.question_text if state.transcription else "",
        history=list(state.history),
        student_lines=[l.latex for l in state.transcription.lines] if state.transcription else [],
        ref_steps=(state.solution.steps if state.solution and strategy == "stuck_next_step" else None),
        last_student=next((m.text for m in reversed(state.history) if m.role == "student"), None),
        **kw,
    )


async def say(state: SessionState, ctx: TutorContext) -> str:
    """Write a tutor message and run it through the leak guard. Leak -> regenerate once with the
    reason as feedback; leak again -> safe template. Every block is logged."""
    a = state.analysis
    final = state.solution.final_answer if state.solution else None
    note = a.hidden_note if a else None

    msg, state.models["tutor"] = await calls.write_tutor_message(ctx)
    verdict = await calls.leak_guard(msg, final, note, ctx.strategy)
    if verdict.leaks:
        state.leak_log.append(LeakEvent(turn=state.turn, strategy=ctx.strategy,
                                        reason=verdict.reason, action="regenerated"))
        msg, state.models["tutor"] = await calls.write_tutor_message(replace(ctx, feedback=verdict.reason))
        again = await calls.leak_guard(msg, final, note, ctx.strategy)
        if again.leaks:
            state.leak_log.append(LeakEvent(turn=state.turn, strategy=ctx.strategy,
                                            reason=again.reason, action="templated"))
            msg = template_message(ctx)
    state.history.append(Message(role="tutor", text=msg))
    return msg


def _has_check_value(state: SessionState) -> bool:
    a = state.analysis
    final = state.solution.final_answer if state.solution else None
    return safe_check_value(a.counterexample if a else None, final) is not None


def _reset_error_state(state: SessionState) -> None:
    state.error_type = state.misconception = state.evidence = state.strategy = None
    state.attempts_on_strategy = state.failed_attempts = 0
    state.had_progress = False
    state.strategies_tried = []


def _record_fixed(state: SessionState) -> None:
    state.fixed_errors.append({
        "line": state.fixed_line, "error_type": state.error_type,
        "misconception": state.misconception.wrong_rule if state.misconception else None,
        "strategies": list(state.strategies_tried), "failed_attempts": state.failed_attempts,
    })


# ---------- entry points ----------

async def begin(state: SessionState, language: str | None = None) -> str:
    """First tutor message after analysis (in the session's language)."""
    if language:
        state.language = language
    a = state.analysis
    assert a is not None and state.transcription is not None
    if not state.original_lines:
        state.original_lines = list(state.transcription.lines)
    state.history, state.leak_log, state.turn = [], [], 0
    state.teacher_summary, state.fixed_errors, state.resolved = None, [], False
    _reset_error_state(state)
    update_circle(state)
    if a.status == "error":
        state.phase = "ask_reasoning"
        return await say(state, _ctx(state, "ask_reasoning"))
    if a.status == "stuck":
        _start_stuck(state)
        return await say(state, _ctx(state, "stuck_ask"))
    state.phase, state.resolved = "transfer", True  # correct attempt: say so, then a transfer question
    reply = await say(state, _ctx(state, "transfer", confirm_correct=True))
    state.transfer_question = reply
    return reply


async def handle_turn(state: SessionState, message: str | None, new_lines: list[str] | None,
                      language: str | None = None, append_lines: list[str] | None = None) -> str:
    if language:
        state.language = language
    state.turn += 1
    if state.phase == "done":
        return DONE_REPLY
    if message and message.strip():
        state.history.append(Message(role="student", text=message.strip()))
    if state.phase == "transfer":
        text = (message or "").strip() or "\n".join(new_lines or [])
        if not message and new_lines:
            state.history.append(Message(role="student", text=text))
        return await _transfer_turn(state, text)
    if append_lines and any(t.strip() for t in append_lines):
        return await _append_turn(state, append_lines)
    if new_lines and any(t.strip() for t in new_lines):
        if state.k_star is None:  # nothing is broken, so there is nothing to rewrite: they are continuing
            return await _append_turn(state, new_lines)
        state.history.append(Message(role="student", text="(rewrote from line "
                                     f"{state.k_star}) " + " / ".join(t.strip() for t in new_lines if t.strip())))
        return await _fix_turn(state, new_lines)
    if state.strategy in picker.STUCK_STRATEGIES:
        return await _stuck_turn(state, message or "")
    if state.phase == "ask_reasoning":
        return await _diagnose_turn(state, message or "")
    return await _coach_turn(state, message or "")


def _apply(state: SessionState, d: picker.Decision, outcome: str, reason: str = "") -> None:
    state.strategy, state.attempts_on_strategy = d.strategy, d.attempts_on_strategy
    state.strategies_tried = list(d.strategies_tried)
    state.had_progress = d.had_progress
    if outcome in ("no_progress", "dont_understand", "fix_failed"):
        state.failed_attempts += 1
    state.decision_reason = f"{outcome}{f' ({reason})' if reason else ''} -> {d.reason}"


async def _diagnose_turn(state: SessionState, explanation: str) -> str:
    a, k = state.analysis, state.k_star
    line, prev = _line(state, k), _line(state, (k or 1) - 1)
    d = await calls.diagnose(state.transcription.question_text, prev.latex if prev else None,
                             line.latex if line else "", a.hidden_note, explanation)
    state.error_type, state.misconception, state.evidence = d.error_type, d.misconception, d.evidence
    state.strategy = picker.initial_strategy(d.error_type, d.misconception is not None, _has_check_value(state))
    state.attempts_on_strategy, state.strategies_tried, state.had_progress = 0, [state.strategy], False
    state.phase = "coaching"
    state.decision_reason = f"diagnosed {d.error_type} ({d.evidence}) -> start with {state.strategy}"
    return await say(state, _ctx(state, state.strategy))


async def _coach_turn(state: SessionState, reply: str) -> str:
    a = state.analysis
    last_tutor = next((m.text for m in reversed(state.history[:-1]) if m.role == "tutor"), "")
    ce = a.counterexample.description if a and a.counterexample else None
    ip = await calls.interpret(state.strategy, last_tutor, reply, a.hidden_note if a else None, ce)
    d = picker.decide(state.strategy, state.attempts_on_strategy, state.strategies_tried,
                      state.misconception is not None, ip.outcome, state.had_progress, _has_check_value(state))
    _apply(state, d, ip.outcome, ip.reason)
    return await say(state, _ctx(state, d.strategy, re_explain=d.re_explain, redirect=d.redirect,
                                 nudge=ip.outcome == "progress"))


def _start_stuck(state: SessionState) -> None:
    state.phase, state.strategy = "coaching", "stuck_ask"
    state.attempts_on_strategy, state.had_progress = 0, False
    state.strategies_tried = ["stuck_ask"]


def _record_stuck(state: SessionState) -> None:
    """The student got unstuck (or turned out to have an error): note the stuck episode for the summary."""
    state.fixed_errors.append({
        "line": None, "error_type": "stuck", "misconception": None,
        "strategies": list(state.strategies_tried), "failed_attempts": state.failed_attempts,
    })


async def _stuck_turn(state: SessionState, reply: str) -> str:
    """A text reply while stuck: judge it, then the stuck ladder decides (two failures = next rung)."""
    last_tutor = next((m.text for m in reversed(state.history[:-1]) if m.role == "tutor"), "")
    ip = await calls.interpret(state.strategy, last_tutor, reply, None, None)
    d = picker.decide_stuck(state.strategy, state.attempts_on_strategy, state.strategies_tried,
                            ip.outcome, state.had_progress)
    _apply(state, d, ip.outcome, ip.reason)
    return await say(state, _ctx(state, d.strategy, re_explain=d.re_explain, redirect=d.redirect,
                                 nudge=ip.outcome == "progress"))


async def _append_turn(state: SessionState, texts: list[str]) -> str:
    """A stuck student adds lines after their last one; re-check the whole attempt."""
    texts = [t.strip() for t in texts if t and t.strip()]
    old_lines = state.transcription.lines
    first = (old_lines[-1].line_no if old_lines else 0) + 1
    typed = [Line(line_no=first + i, latex=t, sympy_expr=t, bbox=None, confidence=1.0)
             for i, t in enumerate(texts)]
    state.transcription.lines = old_lines + typed
    label = f"line {first}" if len(typed) == 1 else f"lines {first}-{first + len(typed) - 1}"
    state.history.append(Message(role="student", text=f"(added {label}) " + " / ".join(texts)))
    return await _recheck_and_route(state, state.k_star, old_lines, f"added {label}")


async def _fix_turn(state: SessionState, new_lines: list[str]) -> str:
    old_k, old_lines = state.k_star, state.transcription.lines
    state.transcription.lines = replace_lines(old_lines, old_k, new_lines)
    return await _recheck_and_route(state, old_k, old_lines, f"rewrite from line {old_k}")


async def recheck(state: SessionState) -> str:
    """After a re-uploaded photo was confirmed: re-analyse the new attempt and route on the outcome."""
    old_lines = state.previous_lines
    state.pending_recheck, state.previous_lines = False, []
    state.turn += 1
    state.history.append(Message(role="student", text="(uploaded a new photo of their work)"))
    return await _recheck_and_route(state, state.k_star, old_lines, "new photo")


async def _recheck_and_route(state: SessionState, old_k: int | None, old_lines: list[Line], what: str) -> str:
    """Re-analyse after the lines changed (rewrite, appended lines or a new photo) and route.
    old_k is the line that was broken before (None: the student was stuck, not wrong)."""
    a = await analyze_mod.analyze(state)  # solver result is cached on the session
    update_circle(state)

    if a.status == "correct":
        if old_k is not None:
            state.fixed_line = old_k
            _record_fixed(state)
        else:
            _record_stuck(state)
        state.resolved, state.phase = True, "transfer"
        state.decision_reason = f"{what} re-checked: correct -> transfer question"
        reply = await say(state, _ctx(state, "transfer", confirm_correct=old_k is None))
        state.transfer_question = reply
        return reply

    if a.status == "error" and a.k_star == old_k:  # same line still broken: failed attempt
        if state.strategy is None:  # rewrote without ever explaining: start from the default
            state.strategy = picker.initial_strategy("procedural")
            state.error_type, state.strategies_tried, state.phase = "procedural", [state.strategy], "coaching"
        d = picker.decide(state.strategy, state.attempts_on_strategy, state.strategies_tried,
                          state.misconception is not None, "fix_failed", state.had_progress,
                          _has_check_value(state))
        _apply(state, d, "fix_failed")
        return await say(state, _ctx(state, d.strategy, re_explain=d.re_explain, fix_failed=True))

    if a.status == "error":
        if old_k is None:  # they were stuck; the new lines contain a broken one
            _record_stuck(state)
            _reset_error_state(state)
            state.phase = "ask_reasoning"
            state.decision_reason = f"{what}: new first error at line {a.k_star}"
            return await say(state, _ctx(state, "ask_reasoning"))
        if a.k_star < old_k:  # something earlier is now broken: a different error, ask again
            _reset_error_state(state)
            state.phase = "ask_reasoning"
            state.decision_reason = f"{what}: a different, earlier error at line {a.k_star}"
            return await say(state, _ctx(state, "ask_reasoning"))
        state.fixed_line = old_k  # a later line is now the first broken one
        carried = _line(state, a.k_star)
        _record_fixed(state)
        _reset_error_state(state)
        state.phase = "ask_reasoning"
        if carried and _norm(carried.latex) in {_norm(l.latex) for l in old_lines if l.line_no > old_k}:
            # The student fixed line k* but left the later lines as they were. The re-check flags the
            # next line only because it was built on the OLD line k*: not a new misconception.
            state.decision_reason = (f"line {old_k} fixed; line {a.k_star} is unchanged old work built on "
                                     f"the old line -> redo_rest")
            return await say(state, _ctx(state, "redo_rest", k_fixed=old_k))
        state.decision_reason = f"fixed line {old_k}; new first error at line {a.k_star}"
        return await say(state, _ctx(state, "ask_reasoning"))

    # still stuck (no broken line, no conclusion)
    if old_k is not None:  # the error is fixed, but the work stops again
        state.fixed_line = old_k
        _record_fixed(state)
        _reset_error_state(state)
        _start_stuck(state)
        state.decision_reason = f"{what}: line {old_k} fixed, work stops again -> stuck_ask"
        return await say(state, _ctx(state, "stuck_ask"))
    # Stuck before and after more lines: the lines are progress (payload delivered), so move up a rung.
    d = picker.decide_stuck(state.strategy or "stuck_ask", state.attempts_on_strategy,
                            state.strategies_tried or ["stuck_ask"], "no_progress", had_progress=True)
    _apply(state, d, "no_progress", what)
    return await say(state, _ctx(state, d.strategy, re_explain=d.re_explain))


async def _transfer_turn(state: SessionState, text: str) -> str:
    j = await calls.interpret_transfer(state.transfer_question or "", text)
    verdict = "the answer is correct" if j.correct else "the answer is not quite right"
    reply = await say(state, _ctx(state, "close", close_verdict=verdict))
    state.phase = "done"
    # j.reason may contain a worked solution, so keep it out of the (student-visible) debug field
    state.decision_reason = f"transfer answered ({'correct' if j.correct else 'not correct'}) -> close, summary written"
    state.teacher_summary = await calls.write_summary(_summary_facts(state, j.correct))
    return reply


def _summary_facts(state: SessionState, transfer_correct: bool) -> str:
    errs = "\n".join(
        f"- {'got stuck (no wrong line)' if e['line'] is None else 'line ' + str(e['line'])}: type {e['error_type']}"
        f"{' (wrong rule: ' + e['misconception'] + ')' if e['misconception'] else ''}; "
        f"strategies {', '.join(e['strategies']) or 'none'}; failed attempts {e['failed_attempts']}"
        for e in state.fixed_errors) or "- none (the attempt was already correct)"
    return (f"Question: {state.transcription.question_text}\nErrors found and resolved:\n{errs}\n"
            f"Resolved: {state.resolved}\nTransfer question answered correctly: {transfer_correct}\n"
            f"Student turns: {state.turn}")


# ---------- the student-safe view ----------

def view(state: SessionState, reply: str) -> dict:
    """Student-safe response. Never the hidden note, the reference solution or counterexample values."""
    a = state.analysis
    return {
        "reply": reply,
        "first_message": reply,
        "phase": state.phase,
        "status": a.status if a else None,
        "k_star": state.k_star,
        "bbox_of_k_star": state.circle_bbox if state.k_star else None,
        "resolved": state.resolved,
        "teacher_summary": state.teacher_summary,
        "propagation_note": a.propagation_note if a else None,
        "debug": {
            "error_type": state.error_type,
            "strategy": state.strategy,
            "attempts_on_strategy": state.attempts_on_strategy,
            "strategies_tried": state.strategies_tried,
            "decision_reason": state.decision_reason,
            "leak_log": [e.model_dump() for e in state.leak_log],
            "models": {k: state.models.get(k) for k in ("reader", "solver", "checker", "tutor")},
            "lines": [{"line_no": r.line_no, "relation": r.relation, "verdict": r.verdict, "path": r.path}
                      for r in (a.line_results if a else [])],
        },
    }
