"""In-memory session store. No database: a prototype session lives as long as the server."""

import asyncio
import uuid

from .schemas import SessionState
from .solver import solve

_sessions: dict[str, SessionState] = {}


def create() -> SessionState:
    state = SessionState(session_id=uuid.uuid4().hex)
    _sessions[state.session_id] = state
    return state


def get(session_id: str) -> SessionState | None:
    return _sessions.get(session_id)


def start_solver(state: SessionState, question_text: str) -> None:
    """(Re)start the hidden solver for this question. Cancels a solver running on an older question."""
    if state.solver_task is not None and not state.solver_task.done():
        state.solver_task.cancel()
    state.solver_question = question_text
    state.solution = None
    state.solver_task = asyncio.create_task(solve(question_text))


def discard(state: SessionState) -> None:
    """Drop a session that never got going (e.g. the reader failed)."""
    if state.solver_task is not None:
        state.solver_task.cancel()
    _sessions.pop(state.session_id, None)
