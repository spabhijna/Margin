"""Tutor prompt building, materials gating and safe templates. Pure functions (unit-tested).

MATERIALS GATING is the heart of "never give the answer": each strategy's prompt contains ONLY
the materials listed for it here. For example the hidden note (which contains the correction) is
put in the prompt for `reveal` and for no other strategy.
"""

import re
from dataclasses import dataclass, field

from ..checker.sympy_check import Counterexample
from ..schemas import Message, Misconception
from .strategy import STUCK_STRATEGIES  # no broken line: these see all of the student's lines

SYSTEM = """\
You are Margin, a warm, concise maths tutor for a Class 10 student. You never give away the answer.
Rules:
- One idea per message. 2 to 4 short sentences. Warm, not gushing. No headings or lists.
- Maths in standard notation, LaTeX between $...$ (for example $(x+3)^2$).
- Write in the language requested. Maths notation stays standard whatever the language.
- Do exactly what the STRATEGY block says and use only the MATERIALS given.
- Never state the final answer of the student's question.
- Never state a corrected version of the student's line, in symbols or in words, unless the
  strategy is `reveal`.
"""

INSTRUCTIONS = {
    "ask_reasoning": "Ask the student how they got from {from_} to line {k}. Do not say the line is wrong and do not hint at why. One question only.",
    "point": "Say you have circled line {k}. Ask ONE probing question about what they did in that line. Do not say what is wrong.",
    "self_check": "Ask the student to put {value} into line {prev} and into line {k}, work out each of those two lines, and compare the results: do line {prev} and line {k} agree? Name the two things being compared explicitly (line {prev} and line {k}, or their two expressions from the materials). Never say 'both sides of your first line' or compare a line with itself. Do NOT state any resulting number yourself and do not say which line is wrong.",
    "contrast": "Show the two rules below side by side as Rule A and Rule B. Ask which one is always true, and why (suggest testing with small numbers if unsure). Do NOT apply the rules to the student's numbers and do NOT say which rule the student used.",
    "parallel": "Write a fully worked example of the same idea with DIFFERENT numbers from the student's problem (not the student's numbers): show each step and name the rule used. Then invite the student to look back at their own line {k} with this example in mind. Do not solve their problem.",
    "reveal": "Show ONLY the corrected line {k} (given in the materials) and say in one sentence why it is right. Do not show any later line and do not state the final answer. Ask the student to rewrite their work from line {k} themselves.",
    "transfer": "Say well done in one short sentence. Then write ONE new question testing the same idea with different numbers. It must NOT be the original problem or reuse its numbers. Do not solve it.",
    "transfer_correct": "The student's working is correct. Say so plainly, in the requested language, as the first sentence (in English: 'Every step is right.'). Do not hint at any error, slip or mistake and do not say 'but'. Then write ONE new question testing the same idea with different numbers. It must NOT be the original problem or reuse its numbers. Do not solve it.",
    "close": "The student has just answered the follow-up question; the verdict is: {verdict}. Give a warm 1 to 2 sentence close. If it was wrong, add one gentle pointer, not a full solution. Do not mention the answer to the original problem.",
    "redo_rest": "Tell the student that line {fixed} is right now. The lines after it were built on the old line, so ask them to redo those lines starting from their new line {fixed}. Do not say their reasoning was wrong.",
    "stuck_ask": "The student has not made an error; they have stopped. Ask: what do you know, and what are you trying to find? Nothing else.",
    "stuck_direction": "The student has not made an error; they have stopped after the lines shown in the materials. Name the IDEA or METHOD that would move them to the next step (for example 'factorise by splitting the middle term' or 'use the formula for the nth term of an AP'), in one or two sentences. Do NOT carry out that step and do not write any new line of working.",
    "stuck_next_step": "The student has not made an error; they have stopped, and two gentler nudges did not get them moving. Show ONLY the single next step of working that follows their last line (use the reference steps in the materials just to know which step comes next; the student's own method may differ, so follow THEIR last line). Do not show the step after it and do not state the final answer. Then ask them to carry on from there in the box below.",
}

FLAGS = {
    "re_explain": "The student said they do not understand. Explain DIFFERENTLY from your last message: different words and a different angle, not a repeat.",
    "redirect": "The student went off topic. Gently bring them back to the question in one sentence.",
    "nudge_stuck": "The student is making progress. Acknowledge it in one short sentence and invite them to write their next line in the box below (do not write it for them).",
    "nudge": "The student is making progress. Acknowledge it in one short sentence and invite them to rewrite their work from line {k} using what they found (do not state the corrected line).",
    "fix_failed": "The student rewrote their work from line {k} but it is still not right. Acknowledge the effort briefly; do not say what is wrong.",
}

LINE_STRATEGIES = {"ask_reasoning", "point", "self_check"}  # these may see the student's own lines


@dataclass
class TutorContext:
    strategy: str
    language: str
    k: int | None = None
    prev_line: str | None = None  # student's line k-1 (None: line k is the first line)
    line: str | None = None  # student's line k, verbatim
    check_value: str | None = None  # e.g. "x = 1"
    misconception: Misconception | None = None
    concept: str | None = None  # the idea being practised, in general terms
    corrected: str | None = None  # the hidden note; ONLY ever used by `reveal`
    question: str = ""
    history: list[Message] = field(default_factory=list)
    last_student: str | None = None
    re_explain: bool = False
    redirect: bool = False
    fix_failed: bool = False
    nudge: bool = False
    close_verdict: str | None = None
    feedback: str | None = None  # why the leak guard rejected the previous draft
    k_fixed: int | None = None  # redo_rest: the line that was just fixed
    student_lines: list[str] = field(default_factory=list)  # all of the student's lines (stuck strategies only)
    ref_steps: list[str] | None = None  # the solver's steps; ONLY ever used by `stuck_next_step`
    confirm_correct: bool = False  # transfer after a correct attempt: say the working is right first


def build_tutor_prompt(c: TutorContext) -> str:
    k, prev = c.k, (c.k - 1 if c.k else None)
    from_ = "the question" if (k == 1) else f"line {prev}"
    key = "transfer_correct" if c.strategy == "transfer" and c.confirm_correct else c.strategy
    instr = INSTRUCTIONS[key].format(k=k, prev=prev, from_=from_,
                                            value=c.check_value or "x = 1", verdict=c.close_verdict,
                                            fixed=c.k_fixed)
    if c.nudge:  # progress: do NOT repeat the strategy's request, invite the rewrite instead
        instr = FLAGS["nudge_stuck" if c.strategy in STUCK_STRATEGIES else "nudge"].format(k=k)
    parts = [f"Language: {c.language}", f"STRATEGY ({c.strategy}): {instr}"]
    for flag, text in FLAGS.items():
        if flag in ("re_explain", "redirect", "fix_failed") and getattr(c, flag):
            parts.append(text.format(k=k))
    if c.feedback:
        parts.append(f"Your previous draft was rejected because: {c.feedback}. Write a new one that avoids this.")

    m = []  # MATERIALS: gated per strategy
    if c.strategy in LINE_STRATEGIES:
        if c.prev_line is not None:
            m.append(f"Student's line {prev}: {c.prev_line}")
        m.append(f"Student's line {k}: {c.line}")
    if c.strategy in STUCK_STRATEGIES:
        m.append("The question: " + c.question)
        m += [f"Student's line {i}: {t}" for i, t in enumerate(c.student_lines, 1)]
    if c.strategy == "stuck_next_step" and c.ref_steps:
        m.append("Reference steps (internal, to find the next one; show only ONE step):\n"
                 + "\n".join(f"{i}. {t}" for i, t in enumerate(c.ref_steps, 1)))
    if c.strategy == "contrast" and c.misconception:
        m += [f"Rule A: {c.misconception.wrong_rule}", f"Rule B: {c.misconception.right_rule}"]
    if c.strategy == "parallel":
        m.append(f"Idea to practise: {_concept(c)}")
        m.append(f"Student's problem (use different numbers): {c.question}")
    if c.strategy == "reveal":
        m.append(f"Corrected line {k} (internal note, show only the line): {c.corrected}")
    if c.strategy == "transfer":
        m.append(f"Idea to test: {_concept(c)}")
        m.append(f"Original problem (use different numbers): {c.question}")
    if m:
        parts.append("MATERIALS:\n" + "\n".join(m))
    if c.history:
        recent = "\n".join(f"{x.role}: {x.text}" for x in c.history[-6:])
        parts.append(f"Conversation so far:\n{recent}")
    if c.last_student:
        parts.append(f"Student's latest message: {c.last_student}")
    return "\n\n".join(parts)


def _concept(c: TutorContext) -> str:
    if c.misconception:
        return f"{c.misconception.right_rule} (a common wrong version: {c.misconception.wrong_rule})"
    return c.concept or "the same kind of step"


_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:/\d+)?")


def safe_check_value(ce: Counterexample | None, final_answer: str | None) -> str | None:
    """The value the student is asked to substitute: the SymPy counterexample's value, unless that
    value is itself part of the final answer (a lost-root counterexample can be the root!).
    Returns None when there is no usable value. We do NOT invent x = 1: for equations it usually
    makes both lines false, which proves nothing, so the picker skips self_check instead."""
    if not ce or not ce.assignment:
        return None
    answer_numbers = set(_NUM.findall(final_answer or ""))
    if any(v in answer_numbers for v in ce.assignment.values()):
        return None
    return ", ".join(f"{name} = {v}" for name, v in ce.assignment.items())


def template_message(c: TutorContext) -> str:
    """Safe, English-only hint used when the leak guard blocks two drafts in a row."""
    k, prev = c.k or 1, (c.k or 1) - 1
    v = c.check_value or "x = 1"
    return {
        "ask_reasoning": (f"Take a look at line {k}. How did you get from line {prev} to line {k}?" if k > 1
                          else "Take a look at line 1. How did you get it from the question?"),
        "point": f"Look carefully at line {k}. What did you do to get it from line {prev}? Check each step.",
        "self_check": f"Look carefully at line {k}. Try putting {v} into line {prev} and line {k}. Are they equal?",
        "contrast": f"Think about the rule you used in line {k}. Is it always true? Test it with a small number.",
        "parallel": f"Let's try a simpler example first. What rule did you use in line {k}? Check it with small numbers.",
        "reveal": f"Let's fix line {k} together: work out line {k} again from line {prev}, one operation at a time, and rewrite from there.",
        "transfer": "Nice work. Try making up a similar question with different numbers and solve it the same way.",
        "close": "Good effort. That's all for this problem.",
        "stuck_ask": "What do you know, and what are you trying to find?",
        "stuck_direction": "Look at your last line and at what the question asks for. What could you do to get one step closer?",
        "stuck_next_step": "Let's go one step at a time: look at your last line and try one more operation that moves you toward what you need to find.",
        "redo_rest": (f"Line {c.k_fixed} is right now. The lines after it were built on the old line, "
                      f"so redo them from your new line {c.k_fixed}."),
    }[c.strategy]
