"""Reader stage (CLAUDE.md 3.1): photo -> verbatim lines with bounding boxes.

The biggest risk in the whole system is a vision model silently "correcting" the maths while
transcribing: if the student wrote (x+3)^2 = x^2+9 and we return x^2+6x+9, the error vanishes from
every later stage. So the prompts below are about one thing: copy, never fix.
"""

import logging
from functools import cache

from pydantic import BaseModel
from pydantic_ai import Agent, BinaryContent

from . import images
from .config import get_settings
from .llm import answered_by, make_agent, run_agent
from .schemas import Line, Transcription

log = logging.getLogger("margin.reader")

# Confidence is capped at this when the full-page reading and the crop reading disagree,
# so the UI (threshold 0.7) highlights the line for the student to check.
DISAGREE_CAP = 0.5

VERBATIM_RULES = """\
You are a transcriber, NOT a maths teacher. Copy what is written, exactly.
- Transcribe VERBATIM, mistakes included. Never fix, simplify, complete, reorder or "correct"
  anything. If the student wrote (x+3)^2 = x^2+9, return exactly that, NOT x^2+6x+9.
- Wrong arithmetic, wrong signs, missing terms, dropped brackets: keep them as written.
- Do not solve anything. Do not add steps the student did not write.
- Crossed-out or scribbled-over work is skipped.
- If a symbol is genuinely unreadable, give your best guess and lower the confidence.
"""

PAGE_PROMPT = VERBATIM_RULES + """
You will receive the student's attempt photo, and possibly a separate photo of the question.
Return:
- question_text: the question as printed/written (plain text, with maths inline). If a separate
  question photo is given, read it from there. If the attempt photo contains both the question
  and the work, separate them: the question goes in question_text, NOT in lines.
  If no question photo is given and the page has no separately written question (no heading such
  as Q., Question, Solve, Find, Prove, or a printed problem), do NOT move any of the student's
  lines out of `lines`. Keep line 1 as line 1, and set question_text to a short statement built
  from the first line, e.g. 'Solve (x+3)^2 = 2x + 17' for an equation, or 'Simplify <expr>' for
  an expression. Only treat text as the question when it is clearly marked or visibly separate
  from the working.
- question_latex: the question's maths as LaTeX if it is mainly one expression/equation, else null.
- lines: ONE entry per line of the student's written work, top to bottom, in the order written
  (a line is one row of working, e.g. one equation; do not merge rows or split one row).
  For each line:
  * latex: LaTeX for display, verbatim.
  * sympy_expr: the same line as plain ASCII that SymPy can parse: ** for powers, explicit *
    for multiplication, "=" kept as it is, sqrt(...) for roots, and ALWAYS explicit brackets for
    functions: sin(x), cos(2*x), sin(x)**2, never sinx or sin^2 x. null if it cannot be expressed
    (prose, a diagram, a unit sentence). Still verbatim: do not correct it.
  * box_2d: [ymin, xmin, ymax, xmax], integers 0-1000, relative to the attempt photo, tight
    around that line's handwriting.
  * confidence: 0..1, how sure you are the transcription is exactly what is written.
"""

CROP_PROMPT = VERBATIM_RULES + """
You will receive several tight crops, each containing ONE line of a student's handwritten maths
(a crop may include a sliver of the neighbouring lines at the edges; ignore those). Each image is
labelled with its number. Return `readings`: exactly one entry per image, in the same order.
For each entry give latex (verbatim LaTeX), sympy_expr (plain ASCII for SymPy, ** for powers, explicit *, or
null if not expressible; functions always with brackets, e.g. sin(x)**2) and confidence 0..1.
"""


# ---- what the model returns (raw), before we convert to our own schemas ----

class RawLine(BaseModel):
    latex: str
    sympy_expr: str | None = None
    box_2d: tuple[float, float, float, float]  # Gemini convention: [ymin, xmin, ymax, xmax], 0-1000
    confidence: float


class RawTranscription(BaseModel):
    question_text: str
    question_latex: str | None = None
    lines: list[RawLine]


class CropReading(BaseModel):
    latex: str
    sympy_expr: str | None = None
    confidence: float


class CropReadings(BaseModel):
    readings: list[CropReading]  # exactly one per image, in the order the images were given


# ---- pure helpers (unit-tested) ----

def _clamp(v: float) -> float:
    return max(0.0, min(1.0, v))


def gemini_box_to_bbox(box_2d: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """Gemini [ymin, xmin, ymax, xmax] in 0-1000  ->  our [x, y, w, h] normalised 0..1, clamped."""
    ymin, xmin, ymax, xmax = (_clamp(v / 1000) for v in box_2d)
    # Order defensively in case the model swaps min and max.
    x0, x1 = sorted((xmin, xmax))
    y0, y1 = sorted((ymin, ymax))
    return (x0, y0, x1 - x0, y1 - y0)


def _canon(latex: str) -> str:
    """Strip cosmetic differences so only real disagreements count."""
    for junk in (r"\left", r"\right", r"\,", r"\;", r"\!", r"\ ", "{", "}", " ", "$"):
        latex = latex.replace(junk, "")
    return latex.replace(r"\dfrac", r"\frac").replace(r"\cdot", "*").replace(r"\times", "*")


def merge_crop_reading(line: Line, crop: CropReading) -> Line:
    """Use the crop's text for the line; if it disagrees with the page reading, cap confidence."""
    agree = _canon(line.latex) == _canon(crop.latex)
    conf = min(line.confidence, crop.confidence)
    if not agree:
        conf = min(conf, DISAGREE_CAP)
    return line.model_copy(update={
        "latex": crop.latex,
        "sympy_expr": crop.sympy_expr,
        "confidence": _clamp(conf),
    })


def to_transcription(raw: RawTranscription) -> Transcription:
    lines = [
        Line(
            line_no=i,
            latex=r.latex,
            sympy_expr=r.sympy_expr,
            bbox=gemini_box_to_bbox(r.box_2d),
            confidence=_clamp(r.confidence),
        )
        for i, r in enumerate(raw.lines, start=1)
    ]
    return Transcription(question_text=raw.question_text, question_latex=raw.question_latex, lines=lines)


# ---- agents ----

@cache
def _page_agent() -> Agent:
    return make_agent("reader", RawTranscription, PAGE_PROMPT)


@cache
def _crop_agent() -> Agent:
    return make_agent("reader", CropReadings, CROP_PROMPT)


def _jpeg(data: bytes) -> BinaryContent:
    return BinaryContent(data=data, media_type="image/jpeg")


def merge_crop_readings(lines: list[Line], readings: list[CropReading]) -> list[Line]:
    """Pair crop reading i with line i. If the counts differ the pairing can't be trusted, so ignore
    the crops: keep the page reading with its own confidences. No second opinion is not evidence of
    a misread. Only a real per-line disagreement caps confidence."""
    if len(readings) != len(lines):
        log.warning("crop pass returned %d readings for %d lines: ignoring it", len(readings), len(lines))
        return lines
    return [merge_crop_reading(l, r) for l, r in zip(lines, readings)]


async def _crop_pass(page, lines: list[Line]) -> list[Line]:
    """Re-read every line from its own crop in ONE model call (not one call per line: a burst of
    parallel calls trips per-minute rate limits). If the call fails, keep the page reading as it is."""
    prompt: list = []
    for l in lines:
        prompt += [f"Image {l.line_no - lines[0].line_no + 1} is line {l.line_no}.",
                   _jpeg(images.to_jpeg(images.crop(page, l.bbox)))]
    try:
        result = await run_agent(_crop_agent(), prompt, "reader-crops")
        return merge_crop_readings(lines, result.output.readings)
    except Exception as e:
        log.warning("crop pass failed (%s): keeping the page reading's own confidences", type(e).__name__)
        return lines


async def transcribe(
    attempt_jpeg: bytes,
    question_jpeg: bytes | None = None,
    question_text: str | None = None,
) -> Transcription:
    """Both images must already be preprocessed (images.preprocess). Two model calls in total:
    one for the page, one for all the line crops."""
    prompt: list = ["Image 1 is the student's attempt."]
    content: list = [_jpeg(attempt_jpeg)]
    if question_jpeg is not None:
        prompt.append("Image 2 is a separate photo of the question.")
        content.append(_jpeg(question_jpeg))
    result = await run_agent(_page_agent(), [" ".join(prompt), *content], "reader-page")
    transcription = to_transcription(result.output)
    transcription.reader_model = answered_by(result)  # which model really answered (fallbacks!)

    # A typed question is exact, so it beats anything read from a photo.
    if question_text and question_text.strip():
        transcription.question_text = question_text.strip()

    if get_settings().reader_crop_pass and transcription.lines:
        transcription.lines = await _crop_pass(images.open_image(attempt_jpeg), transcription.lines)
    return transcription
