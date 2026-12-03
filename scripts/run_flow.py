"""Drive one whole tutoring session through the real API, in-process, with a scripted student.

    uv run python scripts/run_flow.py samples/B
    uv run python scripts/run_flow.py samples/B --language Hinglish --use-lines

A sample folder holds question.txt, script.json and either attempt.jpg (read by the reader) or lines.txt
(--use-lines, or no photo: the reader is skipped and the lines are used as if the student confirmed them).
script.json is a list of student steps, each one of:
    {"message": "..."}              a chat reply
    {"new_lines": ["...", "..."]}   rewrite from line k*
    {"append_lines": ["..."]}       continue writing (stuck path)
A step that gets a 502/503 (busy AI) is retried after a pause. Prints every turn, then one SUMMARY line of
JSON: sample, status, k*, which judge decided line k* (sympy or llm), strategy sequence, leak events, seconds.
"""

import argparse
import io
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from margin import api  # noqa: E402
from margin.schemas import Line, Transcription  # noqa: E402

RETRIES, PAUSE = 6, 30


def post(client, *a, **k):
    for _ in range(RETRIES):
        r = client.post(*a, **k)
        if r.status_code not in (502, 503):
            return r
        print(f"  (AI busy: {r.status_code}, retrying in {PAUSE}s)", flush=True)
        time.sleep(PAUSE)
    return r


def show(tag: str, v: dict, seconds: float, seen_leaks: int) -> int:
    d = v["debug"]
    print(f"\n--- {tag} ({seconds:.0f}s)\nTUTOR: {v['reply']}")
    print(f"  [phase={v['phase']} status={v['status']} k*={v['k_star']} resolved={v['resolved']} "
          f"error={d['error_type']} strategy={d['strategy']} attempts={d['attempts_on_strategy']} "
          f"tried={d['strategies_tried']}]")
    print(f"  decision: {d['decision_reason']}")
    for e in d["leak_log"][seen_leaks:]:
        print(f"  LEAK BLOCKED ({e['action']}) on {e['strategy']}: {e['reason']}")
    if v.get("teacher_summary"):
        print(f"  TEACHER SUMMARY: {v['teacher_summary']}")
    return len(d["leak_log"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("sample")
    p.add_argument("--language", default="English", choices=["English", "Hindi", "Kannada", "Hinglish"])
    p.add_argument("--use-lines", action="store_true", help="skip the reader: use lines.txt")
    args = p.parse_args()

    folder = Path(args.sample)
    question = (folder / "question.txt").read_text().strip()
    script = json.loads((folder / "script.json").read_text())
    photo = folder / "attempt.jpg"
    use_lines = args.use_lines or not photo.exists()

    if use_lines:  # fake the reader: the lines are what the student would have confirmed
        texts = [t.strip() for t in (folder / "lines.txt").read_text().splitlines() if t.strip()]
        fake = Transcription(question_text=question, lines=[
            Line(line_no=i + 1, latex=t, sympy_expr=t, bbox=(0.1, 0.1 + 0.15 * i, 0.6, 0.1), confidence=1.0)
            for i, t in enumerate(texts)])

        async def fake_transcribe(attempt, question_jpeg=None, question_text=None):
            return fake

        api.transcribe = fake_transcribe
        buf = io.BytesIO()
        Image.new("RGB", (60, 40), "white").save(buf, format="JPEG")
        upload = buf.getvalue()
    else:
        upload = photo.read_bytes()

    t_start = time.time()
    strategies: list[str] = []
    leaks = 0
    with TestClient(api.app) as client:  # one event loop for the whole run (the solver task lives on it)
        r = post(client, "/api/transcribe", files={"attempt": ("a.jpg", upload, "image/jpeg")},
                 data={"question_text": question})
        r.raise_for_status()
        j = r.json()
        sid, lines = j["session_id"], j["transcription"]["lines"]
        print(f"READ ({'lines.txt' if use_lines else 'reader: ' + str(j['transcription'].get('reader_model'))}):")
        for l in lines:
            print(f"  {l['line_no']}. {l['latex']}   (confidence {l['confidence']:.2f})")
        client.put(f"/api/sessions/{sid}/lines", json={"question_text": question, "lines": lines}).raise_for_status()

        t0 = time.time()
        r = post(client, f"/api/sessions/{sid}/analyze", json={"language": args.language})
        if r.status_code != 200:
            sys.exit(f"analyze failed: {r.status_code} {r.text[:300]}")
        v = r.json()
        first = v
        leaks = show("analyze", v, time.time() - t0, leaks)
        if v["debug"]["strategy"]:
            strategies.append(v["debug"]["strategy"])
        elif v["phase"] == "ask_reasoning":
            strategies.append("ask_reasoning")
        else:
            strategies.append(v["phase"])

        for step in script:
            if v["phase"] == "done":
                print("\n(session finished; remaining script steps skipped)")
                break
            print(f"\nSTUDENT: {json.dumps(step, ensure_ascii=False)}")
            t0 = time.time()
            r = post(client, f"/api/sessions/{sid}/turn", json={**step, "language": args.language})
            if r.status_code != 200:
                print(f"  ERROR {r.status_code}: {r.text[:300]}")
                break
            v = r.json()
            leaks = show("turn", v, time.time() - t0, leaks)
            # once the work is resolved the leftover strategy name is stale: show transfer / close instead
            tag = {"transfer": "transfer", "done": "close"}.get(v["phase"]) or v["debug"]["strategy"] or v["phase"]
            if not strategies or strategies[-1] != tag:
                strategies.append(tag)

    k = first["k_star"]
    path = next((l["path"] for l in first["debug"]["lines"] if l["line_no"] == k), None) if k else None
    summary = {
        "sample": folder.name, "language": args.language, "status": first["status"], "k_star": k,
        "k_star_path": path, "strategies": strategies, "final_phase": v["phase"], "resolved": v["resolved"],
        "leak_events": leaks, "seconds": round(time.time() - t_start),
    }
    print("\nSUMMARY " + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
