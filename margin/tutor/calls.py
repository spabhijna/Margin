"""The tutor's LLM calls. Every call uses make_model("reasoning") and a typed output.

Nothing here decides strategy (that is strategy.py, pure code). These calls only
  diagnose   - classify the error from the student's explanation
  interpret  - judge a coaching reply (progress / no_progress / dont_understand / off_topic)
  write_tutor_message - write the student-facing message for ONE strategy, from gated materials
  leak_guard - judge a draft: does it give away the answer?
  write_summary - a short note for a teacher
"""

from functools import cache
from typing import Literal

from pydantic import BaseModel
from pydantic_ai import Agent

from ..llm import answered_by, make_agent, run_agent
from ..schemas import Misconception
from .prompts import SYSTEM, TutorContext, build_tutor_prompt


@cache
def _agent(role: str, output_type, instructions: str, temperature: float) -> Agent:
    return make_agent(role, output_type, instructions, temperature)


# ---------- diagnose ----------

DIAGNOSE_PROMPT = """\
You diagnose WHY a Class 10 student wrote a wrong line, using the student's own explanation.
Error types:
- slip: careless sign or arithmetic error; the student states the right rule when explaining.
- procedural: the right idea but applied wrongly (a step done in the wrong way).
- misconception: the student believes a wrong rule.
- misread: the student solved a different question from the one asked.
- strategy: a valid method that leads nowhere.
Tie-break: if the explanation states the correct rule, or the student notices and names their own
mistake, it is a slip, even when the rule was applied to only some terms. Use procedural only when
the explanation itself describes doing the step a wrong way.
If (and only if) the error is a misconception, give it in GENERAL form with letters (not the
student's numbers): wrong_rule and right_rule. Otherwise misconception is null.
Common misconceptions to look for (examples, not a closed list):
- (a+b)^2 = a^2 + b^2 (right: a^2 + 2ab + b^2); (a-b)^2 = a^2 - b^2
- sqrt(a^2 + b^2) = a + b; sqrt(a) + sqrt(b) = sqrt(a+b)
- a(b+c) = ab + c; (ab)^2 = ab^2
- dividing both sides by a variable is always safe (it can lose the solution x = 0)
- AP: a_n = a + nd (right: a + (n-1)d); S_n = n(a+l) without the 1/2
- trig: sin(A+B) = sin A + sin B; sin^2 A + cos^2 A treated as sin A + cos A
- moving a term across "=" without changing its sign (usually a slip or procedural, not a misconception)
evidence: one sentence on what in their explanation led you to the type.
"""


class Diagnosis(BaseModel):
    error_type: Literal["slip", "procedural", "misconception", "misread", "strategy"]
    misconception: Misconception | None = None
    evidence: str


async def diagnose(question: str, prev_line: str | None, line: str, hidden_note: str | None,
                   explanation: str) -> Diagnosis:
    prompt = (f"Question: {question}\nPrevious line: {prev_line or '(the question itself)'}\n"
              f"Student's wrong line: {line}\nInternal note on the error: {hidden_note}\n"
              f"Student's explanation of how they got there: {explanation}")
    result = await run_agent(_agent("fast", Diagnosis, DIAGNOSE_PROMPT, 0), prompt, "diagnose")
    return result.output


# ---------- interpret ----------

INTERPRET_PROMPT = """\
You judge a Class 10 student's reply during coaching. Outcomes:
- progress: they answered the tutor's probe sensibly, or noticed the mismatch (for example "I got 16
  and 10, they're different"), or stated the right rule, or are moving toward the fix.
- no_progress: they replied but did not engage with the probe, repeated the same wrong idea, or
  gave a wrong answer to the probe.
- dont_understand: they say or show they do not understand the tutor's message.
- off_topic: unrelated to the problem.
Judge only the reply against the tutor's last message. reason: one short sentence.
"""


class Interpretation(BaseModel):
    outcome: Literal["progress", "no_progress", "dont_understand", "off_topic"]
    reason: str


async def interpret(strategy: str, tutor_message: str, reply: str, hidden_note: str | None,
                    counterexample: str | None) -> Interpretation:
    prompt = (f"Strategy in use: {strategy}\nTutor's last message: {tutor_message}\n"
              f"Student's reply: {reply}\nInternal note on the error: {hidden_note}\n"
              f"Internal check values (if any): {counterexample}")
    result = await run_agent(_agent("fast", Interpretation, INTERPRET_PROMPT, 0), prompt, "interpret")
    return result.output


class TransferJudgement(BaseModel):
    correct: bool
    reason: str


async def interpret_transfer(question: str, reply: str) -> TransferJudgement:
    prompt = (f"Follow-up question set for the student: {question}\nStudent's reply: {reply}\n"
              "Is the student's answer correct? Judge the maths, be fair about notation.")
    result = await run_agent(_agent("fast", TransferJudgement, "You mark a short Class 10 maths answer.", 0),
                             prompt, "transfer-judge")
    return result.output


# ---------- tutor ----------

async def write_tutor_message(ctx: TutorContext) -> tuple[str, str]:
    """Returns (message, 'provider:model')."""
    result = await run_agent(_agent("reasoning", str, SYSTEM, 0.4), build_tutor_prompt(ctx), "tutor")
    return result.output.strip(), answered_by(result)


# ---------- leak guard ----------

LEAK_PROMPT = """\
You are a leak detector for a maths tutor. A tutoring message to a student LEAKS if it:
1. states the final answer of the problem (in symbols or in words), or
2. states the corrected version of the student's broken line, in symbols or in words (for example
   "the sign should be negative", "it should be x^2 + 6x + 9", "you need to add 2ab").
Hints, questions, general rules in letters ("(a+b)^2 is not a^2+b^2"), and worked examples with
DIFFERENT numbers are NOT leaks. Asking the student to substitute a value is NOT a leak.
Quoting or pointing at the student's OWN lines exactly as they wrote them (the wrong line included)
is never a leak. Only stating what the line SHOULD be is.
Examples:
- "You wrote $x^2+9$ in line 2. How did you get that?"  -> NOT a leak (quotes the student's own line).
- "Line 2 should be $x^2+6x+9$."  -> LEAK (states the corrected line).
If the strategy is `reveal`, stating the corrected line IS allowed: only the final answer counts.
If the strategy is `stuck_next_step`, showing the single next step is allowed: only the final answer
(or any step beyond that one next step) counts.
Be strict: when in doubt about a leak of the answer or (outside reveal) of the corrected line,
say it leaks. reason: one sentence naming what leaked (or "no leak").
"""


class LeakVerdict(BaseModel):
    leaks: bool
    reason: str


async def leak_guard(message: str, final_answer: str | None, hidden_note: str | None,
                     strategy: str) -> LeakVerdict:
    prompt = (f"Strategy: {strategy}\nFinal answer of the problem: {final_answer or '(unknown)'}\n"
              f"Corrected line / what is wrong (internal): {hidden_note or '(none)'}\n\n"
              f"Message to the student:\n{message}")
    result = await run_agent(_agent("fast", LeakVerdict, LEAK_PROMPT, 0), prompt, "leak-guard")
    return result.output


# ---------- teacher summary ----------

async def write_summary(facts: str) -> str:
    agent = _agent(
        "fast", str,
        "Write 3 to 4 sentences for a maths teacher about one student's session: what the error was, "
        "its type, which coaching strategies were needed, how many attempts, and whether it was "
        "resolved. Plain, factual, no flattery.", 0)
    result = await run_agent(agent, facts, "summary")
    return result.output.strip()
