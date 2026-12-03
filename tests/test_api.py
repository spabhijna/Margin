import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from margin import api, sessions
from margin.checker import analyze as analyze_mod
from margin.checker.llm_check import LineJudgement, LLMCheck
from margin.solver import Solution
from margin.schemas import Line, Message, Transcription
from margin.tutor import calls as tutor_calls


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, format="PNG")
    return buf.getvalue()


FAKE = Transcription(
    question_text="Expand (x+3)^2",
    lines=[Line(line_no=1, latex="(x+3)^2 = x^2+9", sympy_expr=None, bbox=(0.1, 0.1, 0.5, 0.1), confidence=0.9)],
)


@pytest.fixture
def client(monkeypatch):
    calls = {}

    async def fake_transcribe(attempt, question_jpeg=None, question_text=None):
        calls["args"] = (attempt, question_jpeg, question_text)
        return FAKE

    async def fake_solve(question):
        return Solution(final_answer="SECRET-ANSWER", steps=["SECRET-STEP"]), "google:solver-model"

    async def fake_tutor(ctx):
        return "How did you get from line 1 to line 2?", "google:tutor"

    async def fake_guard(*a):
        return tutor_calls.LeakVerdict(leaks=False, reason="no leak")

    monkeypatch.setattr(tutor_calls, "write_tutor_message", fake_tutor)
    monkeypatch.setattr(tutor_calls, "leak_guard", fake_guard)
    monkeypatch.setattr(api, "transcribe", fake_transcribe)
    monkeypatch.setattr(sessions, "solve", fake_solve)  # never hit the network in tests
    c = TestClient(api.app)
    c.calls = calls
    return c


def _post(client, **kw):
    files = {"attempt": ("a.png", kw.pop("attempt", _png()), "image/png")}
    if "question_image" in kw:
        files["question_image"] = ("q.png", kw.pop("question_image"), "image/png")
    return client.post("/api/transcribe", files=files, data=kw)


def test_missing_attempt_is_422(client):
    assert client.post("/api/transcribe", data={"question_text": "x"}).status_code == 422


def test_attempt_only_upload_succeeds_and_solver_starts_from_the_read_question(client):
    r = _post(client)
    assert r.status_code == 200
    assert client.calls["args"][1:] == (None, None)  # question_jpeg=None, question_text=None
    state = sessions.get(r.json()["session_id"])
    assert state.solver_question == "Expand (x+3)^2"


def test_blank_question_from_reader_skips_solver_until_confirmed(client, monkeypatch):
    async def blank(attempt, question_jpeg=None, question_text=None):
        return FAKE.model_copy(update={"question_text": "  "})

    monkeypatch.setattr(api, "transcribe", blank)
    r = _post(client)
    assert r.status_code == 200
    sid = r.json()["session_id"]
    state = sessions.get(sid)
    assert state.solver_task is None
    lines = [FAKE.lines[0].model_dump()]
    assert client.put(f"/api/sessions/{sid}/lines", json={"question_text": "  ", "lines": lines}).status_code == 400
    assert client.put(f"/api/sessions/{sid}/lines", json={"question_text": "Expand (x+3)^2", "lines": lines}).status_code == 200
    assert state.solver_question == "Expand (x+3)^2" and state.solver_task is not None


def test_bad_image_is_400(client):
    assert _post(client, attempt=b"junk", question_text="q").status_code == 400


def test_empty_attempt_is_400(client):
    assert _post(client, attempt=b"", question_text="q").status_code == 400


def test_reader_failure_is_friendly_503_and_retried_once(client, monkeypatch):
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    async def no_sleep(_):
        pass

    monkeypatch.setattr("margin.llm.asyncio.sleep", no_sleep)
    attempts = []

    async def boom(*a, **k):
        attempts.append(1)
        raise UnexpectedModelBehavior("SECRET internal detail")

    monkeypatch.setattr(api, "transcribe", boom)
    r = _post(client, question_text="q")
    assert r.status_code == 503 and r.json()["detail"] == "The AI is busy right now, please try again in a minute."
    assert "SECRET" not in r.text and len(attempts) == 2


def test_reader_recovers_on_the_retry(client, monkeypatch):
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    async def no_sleep(_):
        pass

    monkeypatch.setattr("margin.llm.asyncio.sleep", no_sleep)
    n = []

    async def flaky(*a, **k):
        n.append(1)
        if len(n) == 1:
            raise UnexpectedModelBehavior("x")
        return FAKE

    monkeypatch.setattr(api, "transcribe", flaky)
    assert _post(client, question_text="q").status_code == 200


def test_happy_path_then_image_and_confirm(client):
    r = _post(client, question_text="Expand (x+3)^2")
    assert r.status_code == 200
    body = r.json()
    sid = body["session_id"]
    assert body["transcription"]["lines"][0]["latex"] == "(x+3)^2 = x^2+9"

    img = client.get(f"/api/sessions/{sid}/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"

    edited = {"question_text": "Expand (x+3)^2", "lines": [FAKE.lines[0].model_dump()]}
    put = client.put(f"/api/sessions/{sid}/lines", json=edited)
    assert put.status_code == 200
    state = put.json()
    assert state["confirmed"] is True and "image" not in state


def _confirm(client, lines):
    sid = _post(client, question_text="Expand (x+3)^2").json()["session_id"]
    body = {"question_text": "Expand (x+3)^2", "lines": [l.model_dump() for l in lines]}
    assert client.put(f"/api/sessions/{sid}/lines", json=body).status_code == 200
    return sid


def _ln(no, latex, expr, y):
    return Line(line_no=no, latex=latex, sympy_expr=expr, bbox=(0.1, y, 0.5, 0.1), confidence=0.9)


def test_analyze_requires_confirmed_lines(client):
    sid = _post(client, question_text="q").json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/analyze").status_code == 409
    assert client.post("/api/sessions/nope/analyze").status_code == 404


def test_analyze_end_to_end_is_student_safe(client, monkeypatch):
    seen = {}

    async def fake_llm(question, lines, solution):
        seen["solution"] = solution
        return LLMCheck(
            lines=[
                LineJudgement(line_no=1, relation="setup", derives_from=0, verdict="ok"),
                # LLM wrongly says ok; SymPy must override it
                LineJudgement(line_no=2, relation="transform", derives_from=1, verdict="ok"),
                LineJudgement(line_no=3, relation="conclusion", derives_from=2, verdict="ok"),
            ],
            reached_conclusion=True, answer_matches_reference=False), "groq:checker-model"

    monkeypatch.setattr(analyze_mod, "llm_check", fake_llm)
    sid = _confirm(client, [_ln(1, "(x+3)^2", "(x+3)**2", 0.1), _ln(2, "= x^2+9", "= x**2+9", 0.3),
                            _ln(3, "done", None, 0.5)])
    r = client.post(f"/api/sessions/{sid}/analyze")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "error" and body["k_star"] == 2
    assert body["bbox_of_k_star"] == [0.1, 0.3, 0.5, 0.1]
    assert body["first_message"] == "How did you get from line 1 to line 2?"
    assert "follow correctly" in body["propagation_note"]
    assert {l["path"] for l in body["debug"]["lines"]} == {"sympy", "llm"}
    assert body["debug"]["models"] == {"reader": None, "solver": "google:solver-model",
                                       "checker": "groq:checker-model", "tutor": "google:tutor"}
    assert body["phase"] == "ask_reasoning" and body["reply"] == body["first_message"]
    assert seen["solution"].final_answer == "SECRET-ANSWER"  # solver reached the checker...
    text = r.text
    assert "SECRET" not in text and "x=1" not in text  # ...but nothing hidden reaches the student


def test_put_lines_restarts_solver_when_question_changes(client, monkeypatch):
    asked = []

    async def fake_solve(question):
        asked.append(question)
        return Solution(final_answer="a", steps=[]), "google:m"

    monkeypatch.setattr(sessions, "solve", fake_solve)
    sid = _post(client, question_text="old question").json()["session_id"]
    body = {"question_text": "new question", "lines": [FAKE.lines[0].model_dump()]}
    client.put(f"/api/sessions/{sid}/lines", json=body)
    assert asked[-1] == "new question"


def test_question_image_accepted(client):
    r = _post(client, question_image=_png())
    assert r.status_code == 200
    assert client.calls["args"][1] is not None


def test_unknown_session_404(client):
    assert client.get("/api/sessions/nope/image").status_code == 404
    body = {"question_text": "q", "lines": [FAKE.lines[0].model_dump()]}
    assert client.put("/api/sessions/nope/lines", json=body).status_code == 404


def test_put_empty_lines_400(client):
    sid = _post(client, question_text="q").json()["session_id"]
    assert client.put(f"/api/sessions/{sid}/lines", json={"question_text": "q", "lines": []}).status_code == 400


def test_turn_validation_and_order(client, monkeypatch):
    sid = _post(client, question_text="q").json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/turn", json={}).status_code == 400
    assert client.post(f"/api/sessions/{sid}/turn", json={"message": "  ", "new_lines": ["", " "]}).status_code == 400
    assert client.post(f"/api/sessions/{sid}/turn", json={"message": "hi"}).status_code == 409  # not analysed yet
    assert client.post("/api/sessions/nope/turn", json={"message": "hi"}).status_code == 404
    assert client.post(f"/api/sessions/{sid}/analyze", json={"language": "Klingon"}).status_code == 422


# ---------- append / re-upload ----------

def _analysed(client, monkeypatch, status="error", k=2):
    """A session that has been confirmed and analysed with a scripted checker."""
    from margin.schemas import Analysis

    async def fake_analyze(state):
        a = Analysis(status=status, k_star=k if status == "error" else None, line_results=[],
                     hidden_note="HIDDEN" if status == "error" else None)
        state.analysis, state.k_star, state.status = a, a.k_star, a.status
        return a

    monkeypatch.setattr(api, "analyze", fake_analyze)  # /analyze
    monkeypatch.setattr(analyze_mod, "analyze", fake_analyze)  # the tutor engine's re-checks
    sid = _confirm(client, [_ln(1, "(x+3)^2", "(x+3)**2", 0.1), _ln(2, "= x^2+9", "= x**2+9", 0.3)])
    assert client.post(f"/api/sessions/{sid}/analyze").status_code == 200
    return sid, fake_analyze


def test_append_lines_only_when_stuck(client, monkeypatch):
    sid, _ = _analysed(client, monkeypatch, "error", 2)
    r = client.post(f"/api/sessions/{sid}/turn", json={"append_lines": ["x = 3"]})
    assert r.status_code == 409


def test_append_lines_when_stuck_extends_and_reanalyses(client, monkeypatch):
    sid, _ = _analysed(client, monkeypatch, "stuck")
    state = sessions.get(sid)
    from margin.schemas import Analysis

    async def correct(state):
        a = Analysis(status="correct", line_results=[])
        state.analysis, state.k_star, state.status = a, None, "correct"
        return a

    monkeypatch.setattr(analyze_mod, "analyze", correct)

    async def judge(q, r):
        return tutor_calls.TransferJudgement(correct=True, reason="ok")

    r = client.post(f"/api/sessions/{sid}/turn", json={"append_lines": ["x = 3", "done"]})
    assert r.status_code == 200 and r.json()["phase"] == "transfer" and r.json()["status"] == "correct"
    assert [l.line_no for l in state.transcription.lines] == [1, 2, 3, 4]


def test_reupload_keeps_session_then_recheck_routes(client, monkeypatch):
    sid, fake = _analysed(client, monkeypatch, "error", 2)
    state = sessions.get(sid)
    state.history.append(Message(role="student", text="earlier chat"))
    earlier = len(state.history) - 1
    state.language = "Hindi"
    new = Transcription(question_text="WRONG, ignored", lines=[
        Line(line_no=1, latex="(x+3)^2", sympy_expr="(x+3)**2", bbox=(0.3, 0.1, 0.5, 0.1), confidence=0.9),
        Line(line_no=2, latex="= x^2+9", sympy_expr="= x**2+9", bbox=(0.3, 0.5, 0.5, 0.1), confidence=0.9)])

    async def fake_transcribe(attempt, question_jpeg=None, question_text=None):
        client.calls["q"] = question_text
        return new

    monkeypatch.setattr(api, "transcribe", fake_transcribe)
    assert client.post(f"/api/sessions/{sid}/recheck").status_code == 409  # nothing uploaded yet
    r = client.post(f"/api/sessions/{sid}/reupload", files={"attempt": ("n.png", _png(), "image/png")})
    assert r.status_code == 200 and client.calls["q"] == "Expand (x+3)^2"
    assert r.json()["transcription"]["question_text"] == "Expand (x+3)^2"
    assert state.pending_recheck and state.history[earlier].text == "earlier chat" and state.language == "Hindi"
    assert state.k_star == 2 and state.analysis is not None  # old analysis kept until the recheck

    assert client.post(f"/api/sessions/{sid}/recheck").status_code == 409  # not confirmed yet
    body = {"question_text": "Expand (x+3)^2", "lines": [l.model_dump() for l in new.lines]}
    assert client.put(f"/api/sessions/{sid}/lines", json=body).status_code == 200
    assert state.analysis is not None  # confirming did not wipe it
    assert client.post(f"/api/sessions/{sid}/turn", json={"message": "hi"}).status_code == 409  # confirm flow first
    r = client.post(f"/api/sessions/{sid}/recheck")
    assert r.status_code == 200 and r.json()["k_star"] == 2
    assert r.json()["bbox_of_k_star"] == [0.3, 0.5, 0.5, 0.1]  # the NEW photo's box
    assert state.pending_recheck is False and state.history[earlier].text == "earlier chat"


def test_reupload_refused_when_finished_or_not_analysed(client, monkeypatch):
    sid = _post(client, question_text="q").json()["session_id"]
    files = {"attempt": ("n.png", _png(), "image/png")}
    assert client.post(f"/api/sessions/{sid}/reupload", files=files).status_code == 409
    assert client.post("/api/sessions/nope/reupload", files=files).status_code == 404
    assert client.post("/api/sessions/nope/recheck").status_code == 404
