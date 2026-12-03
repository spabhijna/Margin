"""Pydantic models shared by the reader, the API and (later) the tutor stages."""

import asyncio
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .checker.sympy_check import Counterexample
from .solver import Solution


class Line(BaseModel):
    """One line of the student's handwritten work."""

    line_no: int
    latex: str  # for display, exactly as the student wrote it (mistakes included)
    sympy_expr: str | None = None  # plain ASCII for SymPy; None for prose lines
    # [x, y, w, h], each normalised to 0..1 of the (preprocessed) image
    # None for lines the student typed when rewriting (they are not on the photo)
    bbox: tuple[float, float, float, float] | None = None
    confidence: float = Field(ge=0, le=1)


class Transcription(BaseModel):
    question_text: str
    question_latex: str | None = None
    lines: list[Line]
    reader_model: str | None = None  # 'provider:model' that read the page; boxes are best from Gemini


class LineResult(BaseModel):
    """Verdict for one line (LOCAL: valid step from the student's own earlier line?)."""

    line_no: int
    relation: Literal["transform", "new_quantity", "case_split", "setup", "conclusion"]
    derives_from: int
    verdict: Literal["ok", "broken"]
    path: Literal["sympy", "llm"]  # which judge decided this line
    sympy_note: str | None = None


class Analysis(BaseModel):
    """Server-side result of the step checker. Contains hidden material: never send it whole."""

    status: Literal["error", "stuck", "correct"]
    k_star: int | None = None
    line_results: list[LineResult]
    hidden_note: str | None = None  # what is wrong at k_star (may contain the correction)
    counterexample: Counterexample | None = None  # from SymPy, for the substitution strategy
    propagation_note: str | None = None


class Misconception(BaseModel):
    """The wrong rule and the right one, in general form with letters (not the student's numbers)."""

    wrong_rule: str  # e.g. (a+b)^2 = a^2 + b^2
    right_rule: str  # e.g. (a+b)^2 = a^2 + 2ab + b^2


class Message(BaseModel):
    role: Literal["tutor", "student"]
    text: str


class LeakEvent(BaseModel):
    turn: int
    strategy: str
    reason: str
    action: Literal["regenerated", "templated"]


class SessionState(BaseModel):
    """Everything we remember about one student session (in memory only)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    session_id: str
    # The preprocessed JPEG that the bboxes refer to. Never serialised into API responses.
    image: bytes | None = Field(default=None, exclude=True)
    transcription: Transcription | None = None
    confirmed: bool = False
    # Fields from CLAUDE.md section 3.5; filled in by later stages.
    k_star: int | None = None
    error_type: Literal["slip", "procedural", "misconception", "misread", "strategy"] | None = None
    strategy: str | None = None
    attempts_on_strategy: int = 0
    strategies_tried: list[str] = Field(default_factory=list)
    resolved: bool = False
    language: str = "English"
    # --- tutor loop (CLAUDE.md 3.4-3.6) ---
    phase: Literal["ask_reasoning", "coaching", "transfer", "done"] = "ask_reasoning"
    misconception: Misconception | None = None
    evidence: str | None = None  # one-sentence diagnosis rationale (server side use)
    history: list[Message] = Field(default_factory=list)
    leak_log: list[LeakEvent] = Field(default_factory=list)
    decision_reason: str | None = None
    fixed_line: int | None = None  # line number of the error just resolved (for the summary)
    had_progress: bool = False  # has the current strategy already produced progress?
    failed_attempts: int = 0  # failed attempts on the current error, across strategies
    turn: int = 0  # number of student turns so far
    transfer_question: str | None = None
    teacher_summary: str | None = None
    fixed_errors: list[dict] = Field(default_factory=list)  # one entry per error the student resolved
    original_lines: list[Line] = Field(default_factory=list)  # the photo's lines, for circle positions
    circle_bbox: tuple[float, float, float, float] | None = None  # where the red circle sits
    # Re-upload: a new photo was read and awaits confirmation; the old lines are kept for comparison.
    pending_recheck: bool = False
    previous_lines: list[Line] = Field(default_factory=list)
    # Hidden / server-side only: excluded from every serialised response.
    solver_task: asyncio.Task | None = Field(default=None, exclude=True)
    solver_question: str | None = Field(default=None, exclude=True)
    solution: Solution | None = Field(default=None, exclude=True)
    analysis: Analysis | None = Field(default=None, exclude=True)
    status: Literal["error", "stuck", "correct"] | None = None
    # Which 'provider:model' answered each stage: reader, solver, checker (shown in the debug panel).
    models: dict[str, str] = Field(default_factory=dict)


class ConfirmedLines(BaseModel):
    """Body of PUT /api/sessions/{id}/lines: what the student confirmed or edited."""

    question_text: str
    lines: list[Line]
