"""FastAPI app. Endpoints: POST /api/transcribe, GET image, PUT lines."""

import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from . import images, sessions
from .checker.analyze import analyze
from .llm import AI_ERRORS, BUSY_MESSAGE, retry_once, validate_models
from .reader import transcribe
from .schemas import ConfirmedLines, SessionState, Transcription
from .tutor import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
for noisy in ("google_genai", "httpx", "httpx2", "httpcore"):  # keep the log readable: our timing lines matter
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("margin.api")
Language = Literal["English", "Hindi", "Kannada", "Hinglish"]
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_models()  # refuse to start if a role has no usable model (clear message, not a 502 later)
    yield


app = FastAPI(title="Margin", lifespan=lifespan)


async def _read_upload(upload: UploadFile, what: str) -> bytes:
    data = await upload.read()
    if not data:
        raise HTTPException(400, f"{what} is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"{what} is larger than 15 MB")
    try:
        return images.preprocess(data)
    except ValueError:
        raise HTTPException(400, f"{what} is not a readable image")


@app.post("/api/transcribe")
async def post_transcribe(
    attempt: UploadFile = File(...),
    question_image: UploadFile | None = File(None),
    question_text: str | None = Form(None),
) -> dict:
    has_text = bool(question_text and question_text.strip())
    has_image = question_image is not None and bool(question_image.filename)
    # The question is optional: with neither, the reader pulls it out of the attempt photo (if it is there).

    attempt_jpeg = await _read_upload(attempt, "attempt")
    question_jpeg = await _read_upload(question_image, "question_image") if has_image else None

    # A typed question is known now, so the hidden solver can start while the reader works.
    state = sessions.create()
    if has_text:
        sessions.start_solver(state, question_text.strip())
    try:
        transcription = await retry_once(lambda: transcribe(attempt_jpeg, question_jpeg, question_text))
    except AI_ERRORS:  # every model failed: friendly message, full error is in the server log
        log.exception("reader failed")
        sessions.discard(state)
        raise HTTPException(503, BUSY_MESSAGE)

    found = transcription.question_text.strip()
    if not has_text and found:  # question came from a photo: known only after reading
        sessions.start_solver(state, found)
    # (nothing found: no solver yet, the confirm screen makes the student type the question)
    state.image = attempt_jpeg
    state.transcription = transcription
    if transcription.reader_model:
        state.models["reader"] = transcription.reader_model
    return {"session_id": state.session_id, "transcription": transcription.model_dump()}


def _session_or_404(session_id: str) -> SessionState:
    state = sessions.get(session_id)
    if state is None:
        raise HTTPException(404, "unknown session")
    return state


@app.get("/api/sessions/{session_id}/image")
def get_image(session_id: str) -> Response:
    state = _session_or_404(session_id)
    return Response(content=state.image, media_type="image/jpeg")


@app.put("/api/sessions/{session_id}/lines")
async def put_lines(session_id: str, body: ConfirmedLines) -> SessionState:
    state = _session_or_404(session_id)
    if not body.lines:
        raise HTTPException(400, "at least one line is required")
    if not body.question_text.strip():
        raise HTTPException(400, "the question is required")
    old = state.transcription
    state.transcription = Transcription(
        question_text=body.question_text,
        question_latex=old.question_latex if old else None,
        reader_model=old.reader_model if old else None,
        lines=body.lines,
    )
    state.confirmed = True
    if not state.pending_recheck:  # (a re-uploaded photo keeps the old analysis until /recheck compares them)
        state.analysis = state.k_star = state.status = None  # lines changed: any old analysis is stale
    # If the student corrected the question text, the solver must solve the corrected question.
    if body.question_text.strip() != state.solver_question:
        sessions.start_solver(state, body.question_text.strip())
    return state


class AnalyzeBody(BaseModel):
    language: Language | None = None


class TurnBody(BaseModel):
    message: str | None = None
    new_lines: list[str] | None = None  # replacement text for lines k*..end
    append_lines: list[str] | None = None  # stuck student: more lines after their last one
    language: Language | None = None


async def _with_retry(state: SessionState, work) -> dict:
    """Run a tutor action with one app-level retry. A failed attempt is rolled back (the session is
    exactly as before), and the student only ever sees the friendly message."""
    snap = engine.snapshot(state)
    try:
        return await retry_once(work, restore=lambda: engine.restore(state, snap))
    except AI_ERRORS:
        log.exception("tutor action failed")
        raise HTTPException(503, BUSY_MESSAGE)


@app.post("/api/sessions/{session_id}/analyze")
async def post_analyze(session_id: str, body: AnalyzeBody | None = None) -> dict:
    """Find the first broken line and open the conversation. The response is student-safe: no
    hidden note, no reference answer, no counterexample values (the tutor uses them server-side)."""
    state = _session_or_404(session_id)
    if not state.confirmed or state.transcription is None:
        raise HTTPException(409, "confirm your lines first")

    async def work() -> dict:
        await analyze(state)
        return engine.view(state, await engine.begin(state, body.language if body else None))

    return await _with_retry(state, work)


@app.post("/api/sessions/{session_id}/turn")
async def post_turn(session_id: str, body: TurnBody) -> dict:
    state = _session_or_404(session_id)
    has_message = bool(body.message and body.message.strip())
    has_lines = bool(body.new_lines and any(t.strip() for t in body.new_lines))
    has_append = bool(body.append_lines and any(t.strip() for t in body.append_lines))
    if not has_message and not has_lines and not has_append:
        raise HTTPException(400, "send a message, new_lines or append_lines")
    if state.analysis is None:
        raise HTTPException(409, "analyze the session first")
    if has_append and (state.status != "stuck" or state.phase in ("transfer", "done")):
        raise HTTPException(409, "append_lines is only for a student who is stuck")
    if state.pending_recheck:
        raise HTTPException(409, "confirm the new photo first")

    async def work() -> dict:
        return engine.view(state, await engine.handle_turn(
            state, body.message, body.new_lines, body.language, body.append_lines))

    return await _with_retry(state, work)


@app.post("/api/sessions/{session_id}/reupload")
async def post_reupload(session_id: str, attempt: UploadFile = File(...)) -> dict:
    """Read a new photo of the student's work into the SAME session (history, solver result, language,
    leak log and strategy state are kept). The student confirms the lines, then calls /recheck."""
    state = _session_or_404(session_id)
    if state.analysis is None or state.transcription is None:
        raise HTTPException(409, "analyze the session first")
    if state.phase in ("transfer", "done"):
        raise HTTPException(409, "this problem is already finished")
    jpeg = await _read_upload(attempt, "attempt")
    question = state.transcription.question_text
    try:
        transcription = await retry_once(lambda: transcribe(jpeg, None, question))
    except AI_ERRORS:
        log.exception("reader failed on re-upload")
        raise HTTPException(503, BUSY_MESSAGE)
    # Only now change the session: a failed read leaves everything as it was.
    state.previous_lines = list(state.transcription.lines)
    state.image = jpeg
    transcription.question_text = question  # the question is already settled
    state.transcription = transcription
    state.original_lines = list(transcription.lines)  # the circle uses the new photo's boxes
    state.pending_recheck, state.confirmed = True, False
    if transcription.reader_model:
        state.models["reader"] = transcription.reader_model
    return {"session_id": state.session_id, "transcription": transcription.model_dump()}


@app.post("/api/sessions/{session_id}/recheck")
async def post_recheck(session_id: str) -> dict:
    """Re-analyse the confirmed new photo and route like a rewrite (same line, new error, correct, stuck)."""
    state = _session_or_404(session_id)
    if not state.pending_recheck:
        raise HTTPException(409, "upload a new photo first")
    if not state.confirmed:
        raise HTTPException(409, "confirm your lines first")

    async def work() -> dict:
        return engine.view(state, await engine.recheck(state))

    return await _with_retry(state, work)
