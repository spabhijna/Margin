"""Hidden solver (CLAUDE.md 3.2): solves the question on its own, in parallel with line confirmation.

Its output goes to the step checker (and, later, the leak guard) ONLY. It is never returned by an
endpoint and never put in the tutor's prompt.
"""

from functools import cache

from pydantic import BaseModel
from pydantic_ai import Agent

from .llm import answered_by, make_agent, run_agent

PROMPT = """\
You are solving a Class 10 (CBSE/NCERT level) maths question to produce a reference solution that a
teacher would use to check a student's work. Solve it carefully, step by step, and double-check the
final answer by substituting back where that makes sense.
- final_answer: the final answer only, short (e.g. "x = 4 or x = -2").
- steps: the main solution as a list of short steps, each one line of working.
- alternative_methods: other valid methods (one short sentence each), possibly empty.
"""


class Solution(BaseModel):
    final_answer: str
    steps: list[str]
    alternative_methods: list[str] = []


@cache
def _agent() -> Agent:
    return make_agent("reasoning", Solution, PROMPT)


async def solve(question_text: str) -> tuple[Solution, str]:
    """Returns the reference solution and the 'provider:model' that produced it."""
    result = await run_agent(_agent(), f"Question: {question_text}", "solver")
    return result.output, answered_by(result)
