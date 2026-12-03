import pytest

from margin.checker import analyze as analyze_mod
from margin.checker.sympy_check import Counterexample
from margin.schemas import Analysis, Line, LineResult, Misconception, SessionState, Transcription
from margin.solver import Solution
from margin.tutor import calls, engine
from margin.tutor.calls import Diagnosis, Interpretation, LeakVerdict, TransferJudgement
from margin.tutor.engine import replace_lines

NOTE = "HIDDEN: line 2 should be x^2+6x+9"
CE = Counterexample(assignment={"x": "1"}, left_value="16", right_value="10", description="x=1: 16 vs 10")
MIS = Misconception(wrong_rule="(a+b)^2 = a^2+b^2", right_rule="(a+b)^2 = a^2+2ab+b^2")


def L(no, text):
    return Line(line_no=no, latex=text, sympy_expr=text, bbox=(0.1, round(0.1 * no, 2), 0.5, 0.08), confidence=1)


def analysis(status, k=None):
    return Analysis(status=status, k_star=k, hidden_note=NOTE if k else None, counterexample=CE if k else None,
                    propagation_note="Your steps after line 2 follow correctly from it; only line 2 is off." if k else None,
                    line_results=[LineResult(line_no=1, relation="setup", derives_from=0, verdict="ok", path="llm")])


class Fakes:
    """Scripted LLM layer: records prompts, never touches the network."""

    def __init__(self, monkeypatch):
        self.drafts, self.verdicts, self.outcomes = [], [], []
        self.tutor_ctx, self.guard_calls = [], []
        self.analyses = []
        self.diagnosis = Diagnosis(error_type="misconception", misconception=MIS, evidence="believes (a+b)^2=a^2+b^2")
        self.transfer_correct = True
        monkeypatch.setattr(calls, "write_tutor_message", self.tutor)
        monkeypatch.setattr(calls, "leak_guard", self.guard)
        monkeypatch.setattr(calls, "interpret", self.interpret)
        monkeypatch.setattr(calls, "diagnose", self.diagnose)
        monkeypatch.setattr(calls, "interpret_transfer", self.transfer)
        monkeypatch.setattr(calls, "write_summary", self.summary)
        monkeypatch.setattr(analyze_mod, "analyze", self.analyze)

    async def tutor(self, ctx):
        self.tutor_ctx.append(ctx)
        return (self.drafts.pop(0) if self.drafts else f"[{ctx.strategy}]"), "google:fake"

    async def guard(self, message, final, note, strategy):
        self.guard_calls.append((message, strategy))
        leaks = self.verdicts.pop(0) if self.verdicts else False
        return LeakVerdict(leaks=leaks, reason="states the answer" if leaks else "no leak")

    async def interpret(self, strategy, tutor_message, reply, note, ce):
        return Interpretation(outcome=self.outcomes.pop(0), reason="because")

    async def diagnose(self, *a):
        return self.diagnosis

    async def transfer(self, q, reply):
        return TransferJudgement(correct=self.transfer_correct, reason="ok")

    async def summary(self, facts):
        self.facts = facts
        return "SUMMARY"

    async def analyze(self, state):
        a = self.analyses.pop(0)
        state.analysis, state.k_star, state.status = a, a.k_star, a.status
        return a


@pytest.fixture
def fakes(monkeypatch):
    return Fakes(monkeypatch)


def make_state(k=2, lines=None):
    s = SessionState(session_id="s", confirmed=True)
    s.transcription = Transcription(question_text="Solve (x+3)^2 = 2x+17",
                                    lines=lines or [L(1, "(x+3)^2 = 2x+17"), L(2, "x^2+9 = 2x+17"), L(3, "x^2-2x-8 = 0")])
    s.solution = Solution(final_answer="x = 4 or x = -2", steps=[])
    s.analysis = analysis("error", k)
    s.k_star, s.status = k, "error"
    return s


# ---------- pure ----------

def test_replace_lines_keeps_earlier_lines_and_renumbers():
    lines = [L(1, "a"), L(2, "b"), L(3, "c"), L(4, "d")]
    out = replace_lines(lines, 2, ["x", "  ", "y", "z"])
    assert [(l.line_no, l.latex) for l in out] == [(1, "a"), (2, "x"), (3, "y"), (4, "z")]
    assert out[0].bbox is not None and all(l.bbox is None for l in out[1:])  # typed lines: no bbox
    assert [l.latex for l in replace_lines(lines, 3, ["q"])] == ["a", "b", "q"]
    with pytest.raises(ValueError):
        replace_lines(lines, 2, ["", "  "])


# ---------- leak guard flow ----------

async def test_no_leak_passes_through(fakes):
    s = make_state()
    fakes.drafts = ["clean message"]
    reply = await engine.begin(s)
    assert reply == "clean message" and s.leak_log == []
    assert s.history[-1].text == "clean message" and s.models["tutor"] == "google:fake"


async def test_leak_is_regenerated_once_and_logged(fakes):
    s = make_state()
    fakes.drafts, fakes.verdicts = ["leaky", "clean"], [True, False]
    assert await engine.begin(s) == "clean"
    assert [(e.action, e.strategy) for e in s.leak_log] == [("regenerated", "ask_reasoning")]
    assert fakes.tutor_ctx[1].feedback == "states the answer"  # reason fed back to the tutor


async def test_leak_twice_falls_back_to_template_and_logs_both(fakes):
    s = make_state()
    fakes.drafts, fakes.verdicts = ["leaky1", "leaky2"], [True, True]
    reply = await engine.begin(s)
    assert reply == "Take a look at line 2. How did you get from line 1 to line 2?"
    assert [e.action for e in s.leak_log] == ["regenerated", "templated"]


# ---------- turn routing ----------

async def test_begin_by_status(fakes):
    s = make_state()
    await engine.begin(s, "Hindi")
    assert s.phase == "ask_reasoning" and s.language == "Hindi" and fakes.tutor_ctx[0].language == "Hindi"
    assert s.circle_bbox == (0.1, 0.2, 0.5, 0.08)

    s2 = make_state()
    s2.analysis = analysis("stuck")
    s2.k_star = None
    await engine.begin(s2)
    assert s2.strategy == "stuck_ask" and fakes.tutor_ctx[-1].strategy == "stuck_ask"

    s3 = make_state()
    s3.analysis = analysis("correct")
    s3.k_star = None
    await engine.begin(s3)
    assert s3.phase == "transfer" and s3.resolved and s3.transfer_question
    assert fakes.tutor_ctx[-1].strategy == "transfer" and fakes.tutor_ctx[-1].confirm_correct


async def test_first_reply_diagnoses_and_starts_strategy_by_error_type(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "(x+3)^2 is x^2 + 3^2", None)
    assert (s.phase, s.error_type, s.strategy, s.strategies_tried) == ("coaching", "misconception", "self_check", ["self_check"])
    assert s.misconception == MIS and "start with self_check" in s.decision_reason

    s2 = make_state()
    fakes.diagnosis = Diagnosis(error_type="slip", evidence="states right rule")
    await engine.begin(s2)
    await engine.handle_turn(s2, "I moved 2x and forgot the sign", None)
    assert s2.strategy == "point"


async def test_coaching_without_progress_needs_two_failures_to_switch(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)  # -> self_check
    fakes.outcomes = ["dont_understand", "no_progress"]
    await engine.handle_turn(s, "I don't get it", None)
    assert s.strategy == "self_check" and s.attempts_on_strategy == 1 and fakes.tutor_ctx[-1].re_explain
    await engine.handle_turn(s, "hmm", None)
    assert (s.strategy, s.attempts_on_strategy) == ("contrast", 0)
    assert s.strategies_tried == ["self_check", "contrast"] and s.failed_attempts == 2
    assert fakes.tutor_ctx[-1].strategy == "contrast" and fakes.tutor_ctx[-1].misconception == MIS


async def test_progress_nudges_and_keeps_strategy(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)
    fakes.outcomes = ["progress"]
    await engine.handle_turn(s, "I got 16 and 10", None)
    assert s.strategy == "self_check" and s.attempts_on_strategy == 0 and fakes.tutor_ctx[-1].nudge


async def test_hidden_note_reaches_tutor_only_in_reveal(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "x", None)
    fakes.outcomes = ["no_progress"] * 8
    for _ in range(8):
        await engine.handle_turn(s, "idk", None)
    seen = {c.strategy: c.corrected for c in fakes.tutor_ctx}
    assert seen["reveal"] == NOTE
    assert all(v is None for k, v in seen.items() if k != "reveal")


async def test_same_kstar_after_rewrite_is_a_failed_attempt(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)  # self_check, attempts 0
    fakes.analyses = [analysis("error", 2), analysis("error", 2)]
    await engine.handle_turn(s, None, ["x^2+9 = 2x+17", "x^2-2x-8=0"])
    assert s.attempts_on_strategy == 1 and fakes.tutor_ctx[-1].fix_failed
    assert [l.line_no for l in s.transcription.lines] == [1, 2, 3]
    assert s.transcription.lines[1].bbox is None
    await engine.handle_turn(s, None, ["x^2+9 = 2x+17"])
    assert s.strategy == "contrast" and s.attempts_on_strategy == 0


async def test_later_kstar_resets_state_for_new_error(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)
    fakes.analyses = [analysis("error", 3)]
    await engine.handle_turn(s, None, ["x^2+6x+9 = 2x+17", "x^2 - 2x = 0"])
    assert s.phase == "ask_reasoning" and s.k_star == 3 and s.error_type is None
    assert s.strategies_tried == [] and s.attempts_on_strategy == 0 and s.misconception is None
    assert fakes.tutor_ctx[-1].strategy == "ask_reasoning" and fakes.tutor_ctx[-1].k == 3
    assert s.fixed_errors[0]["line"] == 2 and s.fixed_errors[0]["error_type"] == "misconception"
    assert s.circle_bbox == (0.1, 0.3, 0.5, 0.08)  # original photo box of line 3


async def test_correct_goes_to_transfer_then_done_with_summary(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)
    fakes.analyses = [analysis("correct")]
    await engine.handle_turn(s, None, ["x^2+6x+9 = 2x+17"])
    assert s.phase == "transfer" and s.resolved and s.transfer_question and fakes.tutor_ctx[-1].strategy == "transfer"
    await engine.handle_turn(s, "x = 2", None)
    assert s.phase == "done" and s.teacher_summary == "SUMMARY"
    assert fakes.tutor_ctx[-1].strategy == "close" and "correct" in fakes.tutor_ctx[-1].close_verdict
    assert "misconception" in fakes.facts and "Resolved: True" in fakes.facts
    n = len(fakes.tutor_ctx)
    assert await engine.handle_turn(s, "more?", None) == engine.DONE_REPLY and len(fakes.tutor_ctx) == n  # no loop


async def test_rewrite_leaving_student_stuck_hands_over(fakes):
    s = make_state()
    await engine.begin(s)
    fakes.analyses = [analysis("stuck")]
    await engine.handle_turn(s, None, ["x = ?"])
    assert s.strategy == "stuck_ask" and fakes.tutor_ctx[-1].strategy == "stuck_ask"


async def test_view_is_student_safe(fakes):
    s = make_state()
    reply = await engine.begin(s)
    v = engine.view(s, reply)
    assert "HIDDEN" not in str(v) and "16" not in str(v)
    assert v["bbox_of_k_star"] == (0.1, 0.2, 0.5, 0.08) and v["phase"] == "ask_reasoning"


async def test_failed_turn_is_rolled_back_by_snapshot_restore(fakes):
    s = make_state()
    await engine.begin(s)
    snap = engine.snapshot(s)
    before = (len(s.history), s.turn, s.strategy)
    s.history.append(engine.Message(role="student", text="x"))
    s.turn += 5
    s.strategy = "reveal"
    engine.restore(s, snap)
    assert (len(s.history), s.turn, s.strategy) == before


async def test_progress_then_dont_understand_switches_to_contrast_immediately(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)  # self_check
    fakes.outcomes = ["progress", "dont_understand"]
    await engine.handle_turn(s, "I got 16 and 10", None)
    assert s.had_progress and s.strategy == "self_check"
    await engine.handle_turn(s, "I don't get it", None)
    assert s.strategy == "contrast" and s.attempts_on_strategy == 0 and not s.had_progress
    assert "payload" in s.decision_reason and fakes.tutor_ctx[-1].re_explain


async def test_no_check_value_skips_self_check(fakes):
    s = make_state()
    s.analysis = Analysis(status="error", k_star=2, hidden_note=NOTE, counterexample=None, line_results=[])
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)  # misconception, but nothing to substitute
    assert s.strategy == "contrast"
    assert fakes.tutor_ctx[-1].check_value is None


async def test_carried_forward_lines_get_redo_rest_not_a_new_error(fakes):
    s = make_state(lines=[L(1, "(x+3)^2 = 2x+17"), L(2, "x^2+9 = 2x+17"), L(3, "x^2-2x-8 = 0"), L(4, "(x-4)(x+2) = 0")])
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)
    # student fixes line 2 but retypes the old line 3 and 4 unchanged; checker flags line 3
    fakes.analyses = [analysis("error", 3)]
    await engine.handle_turn(s, None, ["x^2+6x+9 = 2x+17", "x^2 - 2x - 8 = 0", "(x-4)(x+2) = 0"])
    assert fakes.tutor_ctx[-1].strategy == "redo_rest" and fakes.tutor_ctx[-1].k_fixed == 2
    assert "redo_rest" in s.decision_reason
    assert s.error_type is None and s.fixed_errors[0]["line"] == 2


async def test_genuinely_new_line_is_still_a_new_error(fakes):
    s = make_state()
    await engine.begin(s)
    await engine.handle_turn(s, "explanation", None)
    fakes.analyses = [analysis("error", 3)]
    await engine.handle_turn(s, None, ["x^2+6x+9 = 2x+17", "x^2 + 4x - 7 = 0"])  # brand new, wrong line 3
    assert fakes.tutor_ctx[-1].strategy == "ask_reasoning" and fakes.tutor_ctx[-1].k == 3


# ---------- stuck ladder, append, correct path ----------

QUAD = "Solve x^2 - 5x + 6 = 0"


def stuck_state(n_lines=2):
    s = SessionState(session_id="s", confirmed=True)
    s.transcription = Transcription(question_text=QUAD, lines=[L(1, "x^2-5x+6=0"), L(2, "x^2-2x-3x+6=0")][:n_lines])
    s.solution = Solution(final_answer="x = 2 or x = 3", steps=["x(x-2)-3(x-2)=0", "(x-2)(x-3)=0"])
    s.analysis = analysis("stuck")
    s.k_star, s.status = None, "stuck"
    return s


async def test_stuck_ladder_two_failures_per_rung_and_only_last_rung_sees_steps(fakes):
    s = stuck_state()
    await engine.begin(s)
    assert fakes.tutor_ctx[-1].strategy == "stuck_ask" and fakes.tutor_ctx[-1].student_lines
    fakes.outcomes = ["no_progress", "dont_understand", "no_progress", "no_progress", "no_progress"]
    await engine.handle_turn(s, "idk", None)
    assert s.strategy == "stuck_ask" and s.attempts_on_strategy == 1
    await engine.handle_turn(s, "i dont get it", None)
    assert s.strategy == "stuck_direction" and fakes.tutor_ctx[-1].ref_steps is None
    await engine.handle_turn(s, "hmm", None)
    await engine.handle_turn(s, "no", None)
    assert s.strategy == "stuck_next_step" and fakes.tutor_ctx[-1].ref_steps == s.solution.steps
    await engine.handle_turn(s, "still no", None)
    assert s.strategy == "stuck_next_step"  # terminal rung: stays
    assert all(c.ref_steps is None for c in fakes.tutor_ctx if c.strategy != "stuck_next_step")


async def test_stuck_leak_guard_runs_on_every_stuck_message(fakes):
    s = stuck_state()
    await engine.begin(s)
    fakes.outcomes = ["no_progress"]
    await engine.handle_turn(s, "idk", None)
    assert [g[1] for g in fakes.guard_calls] == ["stuck_ask", "stuck_ask"]


async def test_two_correct_lines_stuck_then_append_correct_lines_gives_transfer(fakes):
    s = stuck_state()
    await engine.begin(s)
    assert s.status == "stuck"
    fakes.analyses = [analysis("correct")]
    await engine.handle_turn(s, None, None, append_lines=["x(x-2)-3(x-2)=0", "(x-2)(x-3)=0", "x=2 or x=3"])
    assert [l.line_no for l in s.transcription.lines] == [1, 2, 3, 4, 5]
    assert s.transcription.lines[2].bbox is None  # typed lines have no box
    assert s.phase == "transfer" and s.resolved and fakes.tutor_ctx[-1].confirm_correct
    assert s.fixed_errors[0]["error_type"] == "stuck"


async def test_append_still_stuck_moves_up_a_rung(fakes):
    s = stuck_state()
    await engine.begin(s)
    fakes.analyses = [analysis("stuck")]
    await engine.handle_turn(s, None, None, append_lines=["x(x-2)-3(x-2)=0"])
    assert s.strategy == "stuck_direction" and s.phase == "coaching" and s.k_star is None
    fakes.analyses = [analysis("stuck")]
    await engine.handle_turn(s, None, None, append_lines=["(x-2)(x-3)"])
    assert s.strategy == "stuck_next_step"


async def test_append_exposing_an_error_asks_for_reasoning_on_the_new_line(fakes):
    s = stuck_state()
    await engine.begin(s)
    fakes.analyses = [analysis("error", 3)]
    await engine.handle_turn(s, None, None, append_lines=["x(x-2)+3(x-2)=0"])
    assert s.phase == "ask_reasoning" and s.k_star == 3 and fakes.tutor_ctx[-1].strategy == "ask_reasoning"
    assert s.circle_bbox is None  # line 3 is typed and not on the photo: no stale circle


async def test_new_lines_when_nothing_is_broken_count_as_appended(fakes):
    s = stuck_state()
    await engine.begin(s)
    fakes.analyses = [analysis("correct")]
    await engine.handle_turn(s, None, ["(x-2)(x-3)=0"])
    assert [l.line_no for l in s.transcription.lines] == [1, 2, 3] and s.phase == "transfer"


async def test_correct_attempt_first_message_confirms_before_transfer(fakes):
    from margin.tutor.prompts import build_tutor_prompt
    s = make_state()
    s.analysis, s.k_star, s.status = analysis("correct"), None, "correct"
    await engine.begin(s, "Hinglish")
    p = build_tutor_prompt(fakes.tutor_ctx[-1])
    assert "Every step is right." in p and "Do not hint at any error" in p and "Hinglish" in p
    # after a fix the usual "well done" is used instead
    s2 = make_state()
    await engine.begin(s2)
    fakes.analyses = [analysis("correct")]
    await engine.handle_turn(s2, None, ["x^2+6x+9 = 2x+17"])
    assert "Every step is right." not in build_tutor_prompt(fakes.tutor_ctx[-1])


# ---------- re-upload: recheck routing ----------

def reuploaded(s, texts):
    """What POST /reupload leaves behind: new lines (with boxes), old lines kept for comparison."""
    s.previous_lines = list(s.transcription.lines)
    s.transcription.lines = [L(i + 1, t) for i, t in enumerate(texts)]
    s.original_lines = list(s.transcription.lines)
    s.pending_recheck = True


async def test_recheck_same_k_is_a_failed_attempt_and_keeps_history(fakes):
    s = make_state()
    await engine.begin(s)
    fakes.outcomes, fakes.diagnosis = [], Diagnosis(error_type="misconception", misconception=MIS, evidence="e")
    await engine.handle_turn(s, "I squared each", None)
    history = len(s.history)
    reuploaded(s, ["(x+3)^2 = 2x+17", "x^2+9 = 2x+17"])
    fakes.analyses = [analysis("error", 2)]
    await engine.recheck(s)
    assert s.pending_recheck is False and s.previous_lines == []
    assert s.failed_attempts == 1 and s.attempts_on_strategy == 1 and fakes.tutor_ctx[-1].fix_failed
    assert len(s.history) > history and s.history[history].text.startswith("(uploaded a new photo")


async def test_recheck_later_k_correct_and_stuck(fakes):
    s = make_state()
    await engine.begin(s)
    reuploaded(s, ["(x+3)^2 = 2x+17", "x^2+6x+9 = 2x+17", "x^2+4x-8 = 1"])
    fakes.analyses = [analysis("error", 3)]
    await engine.recheck(s)
    assert s.k_star == 3 and s.phase == "ask_reasoning" and s.fixed_errors[0]["line"] == 2

    s2 = make_state()
    await engine.begin(s2)
    reuploaded(s2, ["a", "b"])
    fakes.analyses = [analysis("correct")]
    await engine.recheck(s2)
    assert s2.phase == "transfer" and s2.resolved and not fakes.tutor_ctx[-1].confirm_correct

    s3 = make_state()
    await engine.begin(s3)
    reuploaded(s3, ["a"])
    fakes.analyses = [analysis("stuck")]
    await engine.recheck(s3)
    assert s3.strategy == "stuck_ask" and s3.fixed_errors[0]["line"] == 2


async def test_recheck_uses_the_new_photos_boxes_for_the_circle(fakes):
    s = make_state()
    await engine.begin(s)
    reuploaded(s, ["(x+3)^2 = 2x+17", "x^2+9 = 2x+17"])
    s.transcription.lines[1] = Line(line_no=2, latex="x^2+9 = 2x+17", sympy_expr=None,
                                    bbox=(0.2, 0.7, 0.4, 0.1), confidence=1)
    fakes.analyses = [analysis("error", 2)]
    await engine.recheck(s)
    assert s.circle_bbox == (0.2, 0.7, 0.4, 0.1)
