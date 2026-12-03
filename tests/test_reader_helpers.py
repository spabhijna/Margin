from margin.reader import (
    DISAGREE_CAP,
    CropReading,
    RawLine,
    RawTranscription,
    gemini_box_to_bbox,
    merge_crop_reading,
    merge_crop_readings,
    to_transcription,
)
from margin.schemas import Line


def test_box_conversion_basic():
    # [ymin, xmin, ymax, xmax] in 0-1000  ->  [x, y, w, h] in 0..1
    x, y, w, h = gemini_box_to_bbox((100, 200, 300, 700))
    assert (x, y) == (0.2, 0.1)
    assert abs(w - 0.5) < 1e-9 and abs(h - 0.2) < 1e-9


def test_box_conversion_clamps():
    x, y, w, h = gemini_box_to_bbox((-50, -10, 1200, 1500))
    assert (x, y, w, h) == (0.0, 0.0, 1.0, 1.0)


def test_box_conversion_swapped_corners():
    assert gemini_box_to_bbox((300, 700, 100, 200)) == gemini_box_to_bbox((100, 200, 300, 700))


def _line(latex="(x+3)^2 = x^2+9", conf=0.9):
    return Line(line_no=1, latex=latex, sympy_expr="(x+3)**2 = x**2+9", bbox=(0, 0, 1, 0.1), confidence=conf)


def test_merge_agreement_keeps_confidence_and_ignores_cosmetics():
    out = merge_crop_reading(_line(), CropReading(latex=r"(x + 3)^{2} = x^{2} + 9", confidence=0.95))
    assert out.confidence == 0.9  # min of the two
    assert out.latex == r"(x + 3)^{2} = x^{2} + 9"  # crop text wins


def test_merge_disagreement_caps_confidence():
    out = merge_crop_reading(_line(), CropReading(latex="(x+3)^2 = x^2+6x+9", confidence=0.99))
    assert out.confidence == DISAGREE_CAP


def test_to_transcription_numbers_lines_and_converts_boxes():
    raw = RawTranscription(
        question_text="Expand (x+3)^2",
        lines=[
            RawLine(latex="a", box_2d=(0, 0, 100, 1000), confidence=0.8),
            RawLine(latex="b", box_2d=(100, 0, 200, 1000), confidence=1.5),
        ],
    )
    t = to_transcription(raw)
    assert [l.line_no for l in t.lines] == [1, 2]
    assert t.lines[1].bbox == (0.0, 0.1, 1.0, 0.1)
    assert t.lines[1].confidence == 1.0  # clamped


def test_batched_crop_readings_pair_by_order():
    lines = [_line("a", 0.9), Line(line_no=2, latex="b", bbox=(0, 0.1, 1, 0.1), confidence=0.9)]
    out = merge_crop_readings(lines, [CropReading(latex="a", confidence=0.95), CropReading(latex="B", confidence=0.95)])
    assert [l.latex for l in out] == ["a", "B"]
    assert out[0].confidence == 0.9 and out[1].confidence == DISAGREE_CAP  # second disagreed


def test_batched_crop_count_mismatch_keeps_page_reading_untouched():
    lines = [_line("a", 0.9), _line("b", 0.8)]
    out = merge_crop_readings(lines, [CropReading(latex="zzz", confidence=1)])
    assert [(l.latex, l.confidence) for l in out] == [("a", 0.9), ("b", 0.8)]  # no evidence of a misread


async def test_failed_crop_call_keeps_page_confidences(monkeypatch):
    from margin import images, reader

    async def boom(*a, **k):
        raise RuntimeError("all models failed")

    monkeypatch.setattr(reader, "run_agent", boom)
    monkeypatch.setattr(reader, "_crop_agent", lambda: None)
    from PIL import Image
    lines = [_line("a", 0.9)]
    out = await reader._crop_pass(Image.new("RGB", (100, 100)), lines)
    assert out[0].confidence == 0.9 and out[0].latex == "a"


def test_page_prompt_keeps_working_lines_when_no_question_is_marked():
    from margin.reader import PAGE_PROMPT
    assert "do NOT move any of the student's" in PAGE_PROMPT
    assert "Keep line 1 as line 1" in PAGE_PROMPT
    assert "separate them: the question goes in question_text, NOT in lines" in PAGE_PROMPT
