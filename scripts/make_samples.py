"""Render the sample set: handwriting-style photos of student attempts plus their test scripts.

    uv run python scripts/make_samples.py

For each sample this writes, under samples/<id>/:
    attempt.jpg    the attempt as a (fake) photo: ruled paper, handwriting font, slight tilt and noise
    lines.txt      the same lines as text (run_flow.py --use-lines skips the reader with it)
    question.txt   the question
    script.json    what the scripted student says next (see scripts/run_flow.py)
    expected.json  what the checker should find: status and first broken line

The samples are written to exercise one path each; they are NOT a benchmark. The prompts were tuned on
the demo pair (A, B), so C to F are the honest generalisation check.
"""

import json
import random
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent / "samples"
FONT = "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf"  # on macOS; swap for any handwriting font

SAMPLES = {
    "A": dict(  # a sign slip moving 2x across: the student knows the rule, so a quick fix
        question="Solve 5x + 3 = 2x + 12",
        lines=["5x + 3 = 2x + 12", "5x + 2x = 12 - 3", "7x = 9", "x = 9/7"],
        expected=dict(status="error", k_star=2),
        script=[{"message": "When a term moves to the other side its sign changes. I wrote +2x, it should be -2x."},
                {"new_lines": ["5x - 2x = 12 - 3", "3x = 9", "x = 3"]},
                {"message": "x = 2"}]),
    "B": dict(  # (x+3)^2 = x^2 + 9: a real misconception, the student stays confused for a while
        question="Solve (x+3)^2 = 2x + 17",
        lines=["(x+3)^2 = 2x + 17", "x^2 + 9 = 2x + 17", "x^2 - 2x - 8 = 0", "(x - 4)(x + 2) = 0", "x = 4 or x = -2"],
        expected=dict(status="error", k_star=2),
        script=[{"message": "(x+3)^2 is x^2 + 3^2, you square each part"},
                {"message": "I got 16 and 10, I'm not sure why they differ"},
                {"message": "I don't get it"},
                {"new_lines": ["x^2 + 6x + 9 = 2x + 17", "x^2 + 4x - 8 = 0",
                               "x = -2 + 2*sqrt(3) or x = -2 - 2*sqrt(3)"]},
                {"message": "x = 1"}]),
    "C": dict(  # AP: a + nd instead of a + (n-1)d
        question="Find the 10th term of the AP 3, 7, 11, ...",
        lines=["a = 3, d = 4", "a_10 = a + 10d", "a_10 = 3 + 40", "a_10 = 43"],
        expected=dict(status="error", k_star=2),
        script=[{"message": "I used a_n = a + nd for the nth term"},
                {"message": "With n = 1 I get 7, but the first term is 3. Oh."},
                {"new_lines": ["a_10 = a + (10 - 1)d", "a_10 = 3 + 9 x 4", "a_10 = 39"]},
                {"message": "a_20 = 79"}]),
    "D": dict(  # trig identity: 1 - cos^2 A = cos^2 A
        question="Prove that (1 - cos^2 A) cosec^2 A = 1",
        lines=["LHS = (1 - cos^2 A) cosec^2 A", "= cos^2 A cosec^2 A", "= cos^2 A x 1/sin^2 A", "= cot^2 A", "= 1 = RHS"],
        expected=dict(status="error", k_star=2),
        script=[{"message": "I thought 1 - cos^2 A just becomes cos^2 A"},
                {"message": "sin^2 A + cos^2 A = 1, so 1 - cos^2 A must be sin^2 A"},
                {"new_lines": ["= sin^2 A x cosec^2 A", "= sin^2 A x 1/sin^2 A", "= 1 = RHS"]},
                {"message": "1 + tan^2 A = sec^2 A"}]),
    "E": dict(  # a correct attempt: say so plainly, then one transfer question
        question="Solve x^2 - 5x + 6 = 0",
        lines=["x^2 - 5x + 6 = 0", "x^2 - 2x - 3x + 6 = 0", "x(x - 2) - 3(x - 2) = 0", "(x - 2)(x - 3) = 0", "x = 2 or x = 3"],
        expected=dict(status="correct", k_star=None),
        script=[{"message": "x = 2 or x = 5"}]),
    "F": dict(  # stuck: two good lines, then stops. Climbs the stuck ladder, then continues writing
        question="Solve x^2 - 7x + 12 = 0",
        lines=["x^2 - 7x + 12 = 0", "x^2 - 3x - 4x + 12 = 0"],
        expected=dict(status="stuck", k_star=None),
        script=[{"message": "I don't know"},
                {"message": "I don't understand what to do"},
                {"append_lines": ["x(x - 3) - 4(x - 3) = 0"]},
                {"append_lines": ["(x - 3)(x - 4) = 0", "x = 3 or x = 4"]},
                {"message": "x = 2 or x = 5"}]),
}


def _tokens(text: str):
    """Split "a_10 = x^2" into (text, kind) pieces; kind is 'n' (normal), 'sup' or 'sub'."""
    out, pos = [], 0
    for m in re.finditer(r"\^(\w+)|_(\w+)", text):
        if m.start() > pos:
            out.append((text[pos:m.start()], "n"))
        out.append((m.group(1) or m.group(2), "sup" if m.group(1) else "sub"))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], "n"))
    return out


def render(lines: list[str], seed: int) -> Image.Image:
    rnd = random.Random(seed)
    w, step, top, left = 1100, 120, 70, 90
    h = top + step * len(lines) + 70
    paper = Image.new("RGB", (w, h), (247, 243, 232))
    d = ImageDraw.Draw(paper)
    for y in range(top + 55, h, step // 2):  # ruled lines
        d.line([(0, y), (w, y)], fill=(196, 208, 226), width=2)
    d.line([(left - 30, 0), (left - 30, h)], fill=(226, 150, 150), width=3)  # margin rule
    big, small = ImageFont.truetype(FONT, 62), ImageFont.truetype(FONT, 40)
    for i, text in enumerate(lines):
        layer = Image.new("RGBA", (w, step), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        x, base = left + rnd.randint(-6, 12), 20 + rnd.randint(-4, 4)
        for piece, kind in _tokens(text):
            font = big if kind == "n" else small
            dy = {"n": 0, "sup": -16, "sub": 18}[kind]
            ld.text((x, base + dy + rnd.randint(-2, 2)), piece, font=font, fill=(24, 30, 70, 255))
            x += ld.textlength(piece, font=font) + rnd.randint(0, 3)
        layer = layer.rotate(rnd.uniform(-1.2, 1.2), resample=Image.BICUBIC, center=(left, 50))
        paper.paste(layer, (0, top + i * step - 20), layer)
    paper = paper.rotate(rnd.uniform(-1.0, 1.0), resample=Image.BICUBIC, expand=True, fillcolor=(235, 231, 220))
    paper = paper.filter(ImageFilter.GaussianBlur(0.8))
    px = paper.load()  # a little sensor noise
    for _ in range(paper.width * paper.height // 40):
        x, y = rnd.randrange(paper.width), rnd.randrange(paper.height)
        r, g, b = px[x, y]
        n = rnd.randint(-12, 12)
        px[x, y] = (max(0, min(255, r + n)), max(0, min(255, g + n)), max(0, min(255, b + n)))
    return paper


def main() -> None:
    if not Path(FONT).exists():
        sys.exit(f"font not found: {FONT} (edit FONT at the top of this file)")
    for i, (sid, s) in enumerate(SAMPLES.items()):
        folder = ROOT / sid
        folder.mkdir(parents=True, exist_ok=True)
        render(s["lines"], seed=100 + i).save(folder / "attempt.jpg", quality=88)
        (folder / "lines.txt").write_text("\n".join(s["lines"]) + "\n")
        (folder / "question.txt").write_text(s["question"] + "\n")
        (folder / "script.json").write_text(json.dumps(s["script"], indent=2) + "\n")
        (folder / "expected.json").write_text(json.dumps(s["expected"]) + "\n")
        print("wrote", folder)


if __name__ == "__main__":
    main()
