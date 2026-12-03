"""LLM judge (CLAUDE.md 3.3): tags each line's relation to earlier lines and judges it.

One call does tagging AND diagnosis on purpose: merging them saves a round trip (CLAUDE.md 5).
SymPy then overrides the verdict on `transform` lines where it can decide (see analyze.py).
"""

from functools import cache
from typing import Literal

from pydantic import BaseModel
from pydantic_ai import Agent

from ..llm import answered_by, make_agent, run_agent
from ..schemas import Line
from ..solver import Solution

PROMPT = """\
You check a Class 10 student's handwritten working, line by line. You do NOT teach and you do NOT
talk to the student; your output is read by a program.

THE KEY DEFINITION. A line's verdict is LOCAL. Ask: "is this line a valid step from the line(s)
the student actually wrote before it?" Do NOT ask "does it match the reference solution?".
If an earlier line was wrong and this line correctly follows from that wrong line, this line is
"ok". The error is counted once, at the first line where it was introduced.

For every line give:
- relation: how it relates to earlier lines:
    transform    rewrites an earlier line (should be equivalent to it): expanding, moving terms,
                 simplifying, dividing both sides, ...
    new_quantity defines something new, e.g. "D = b^2 - 4ac = 1", or substitutes numbers into a formula
    case_split   e.g. "x = 2 or x = 3"
    setup        translates a word problem into maths, e.g. "let the speed be x"
    conclusion   states the final answer in words or as a result
- derives_from: the line_no this line is derived from (0 = the question itself). Usually the
  previous line. For a transform this is the line being rewritten.
- verdict: "ok" or "broken" under the local definition above. Be strict about real maths errors
  (sign slips, wrong expansion, arithmetic, wrong formula, losing a solution) and generous about
  notation (missing units, shorthand, "=" continuation lines). A step that is valid but merely not
  the method you would choose is "ok".
- hidden_note: ONLY for broken lines: one sentence on exactly what is wrong and what the correct
  line would be. Internal only, may contain the correction. null for ok lines.

Overall:
- reached_conclusion: did the student state a final answer to the question?
- answer_matches_reference: does that final answer agree with the reference answer (any equivalent
  form, any valid method)? false if no final answer was reached.

Every confirmed line must appear exactly once in `lines`, in order. Transcription of the lines has
already been confirmed by the student: judge exactly what is written, never "fix" it first.
"""


class LineJudgement(BaseModel):
    line_no: int
    relation: Literal["transform", "new_quantity", "case_split", "setup", "conclusion"]
    derives_from: int
    verdict: Literal["ok", "broken"]
    hidden_note: str | None = None


class LLMCheck(BaseModel):
    lines: list[LineJudgement]
    reached_conclusion: bool
    answer_matches_reference: bool


@cache
def _agent() -> Agent:
    return make_agent("reasoning", LLMCheck, PROMPT)


def build_prompt(question: str, lines: list[Line], solution: Solution | None) -> str:
    ref = "(reference solution unavailable: set answer_matches_reference by your own judgement)"
    if solution is not None:
        ref = f"Reference final answer: {solution.final_answer}\nReference steps:\n" + "\n".join(
            f"- {s}" for s in solution.steps
        ) + ("\nOther valid methods:\n" + "\n".join(f"- {m}" for m in solution.alternative_methods)
             if solution.alternative_methods else "")
    work = "\n".join(f"Line {l.line_no}: {l.latex}" for l in lines)
    return f"Question (line 0): {question}\n\n{ref}\n\nStudent's confirmed lines:\n{work}"


async def llm_check(question: str, lines: list[Line], solution: Solution | None) -> tuple[LLMCheck, str]:
    """Returns the judgement and the 'provider:model' that produced it."""
    result = await run_agent(_agent(), build_prompt(question, lines, solution), "checker")
    return result.output, answered_by(result)
