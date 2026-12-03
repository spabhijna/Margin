# Margin

A Class 10 maths tutor that finds the first broken line in a student's handwritten attempt and
guides them to fix it without giving the answer. (Approach note, limitations and credits come later.)

## Setup

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 20+.

```bash
cp .env.example .env        # then put your key in GEMINI_API_KEY
uv sync
npm --prefix web install
```

Environment variables (`.env`, git-ignored):

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | (none) | Gemini API key (main provider) |
| `OPENROUTER_API_KEY` | (none) | optional fallback provider |
| `GROQ_API_KEY` | (none) | optional fallback provider |
| `READER_MODELS` | Gemini 3.8 flash, Gemini 3.1 flash-lite, then an OpenRouter Gemma vision model | ordered `provider:model` list for transcription (vision models only) |
| `REASONING_MODELS` | Gemini 3.1 pro, then Gemini flash models, then an OpenRouter Nemotron model | ordered list for the solver and checker |
| `FAST_MODELS` | Gemini flash-lite, Gemini 3.8 flash, then an OpenRouter Nemotron model | ordered list for quick judgements (interpret, leak guard, diagnose) |
| `READER_TIMEOUT` / `LLM_TIMEOUT` | `40` / `25` | seconds per request to one model before the next one is tried |
| `READER_CROP_PASS` | `true` | re-read all lines from their crops (one extra model call) |

Each model list is tried in order: if a model errors (overloaded, quota), the next is used. A spec whose
provider key is missing is skipped; the server refuses to start if a role has no usable model. Groq has no
default model id (see the comment in `.env.example`). Line bounding boxes are only reliable from Gemini; if a
fallback model reads the photo, the UI says the boxes may be approximate.

The tutor screen hides its debug panel (step-check paths, strategy decisions, leak-guard blocks, which model
answered) unless the URL has `?debug=1`.

A failed AI call is retried once after 2 s; if every model fails the student sees "The AI is busy right now"
and the full error goes to the server log. Each LLM call logs `llm stage=… model=… seconds=…`.

## Run

```bash
uv run uvicorn margin.api:app --port 8000 --reload   # backend
```

```bash
npm --prefix web run dev                             # frontend on http://localhost:5173 (proxies /api to :8000)
```

Try the reader alone on a photo:

```bash
uv run python scripts/try_reader.py attempt.jpg --question-text "Expand (x+3)^2"
```

Tests: `uv run pytest`

## Samples and the flow runner

`samples/` holds six attempts (A to F), each with `attempt.jpg` (a handwriting-style render), `lines.txt`,
`question.txt`, `script.json` (what a scripted student says) and `expected.json`. They are made by
`uv run python scripts/make_samples.py` (macOS handwriting font; edit `FONT` for another system).

| Sample | What it exercises |
|---|---|
| A | sign slip when moving a term: the student knows the rule |
| B | `(x+3)^2 = x^2+9`: a real misconception, the student stays confused |
| C | AP formula `a + nd` instead of `a + (n-1)d` |
| D | trig identity, `1 - cos^2 A` replaced by `cos^2 A` |
| E | a correct attempt: confirm plainly, then a transfer question |
| F | stuck: two good lines, then nothing; climbs the stuck ladder and continues writing |

```bash
uv run python scripts/run_flow.py samples/B                       # reads attempt.jpg with the reader
uv run python scripts/run_flow.py samples/B --use-lines --language Hinglish   # skips the reader
```

The runner drives the API in-process, prints every turn (phase, strategy, decision reason, leak-guard
blocks, seconds) and ends with one `SUMMARY` JSON line. Prompts were tuned on the demo pair (A, B); C to F
are the generalisation check.
