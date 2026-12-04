# Margin

A Class 10 maths tutor that finds the first broken line in a student's handwritten attempt and guides them to fix it without giving the answer. The name is a teacher's note in the margin of a notebook: one circled line, one short hint, never the full solution.

Demo video: [watch on Google Drive](https://drive.google.com/file/d/1nKmzCBGGSZBNw9rSDVajkPfyx9CK1__d/view?usp=sharing) (3 min 42 s, silent with captions; a copy is also in the repo as [demo.mp4](demo.mp4)). Two students: **Student A** makes a small slip (moves `2x` across the `=` sign without changing its sign) and fixes it after one pointed question; **Student B** has a misconception (believes `(a+b)^2 = a^2 + b^2`), so Margin changes strategy to a right-versus-wrong rule contrast before B fixes the line. Waiting time is cut and typing is sped up.

## What it does

- The student uploads one photo of their handwritten work, with the question written at the top. The question is read from the same page (or built from line 1 if the page has no written question), and the student can correct it on the confirm screen, where they are asked to type it if it could not be found. The API still accepts an optional question photo or text, for scripts and tests.
- Margin reads the work line by line, exactly as written, mistakes included. The student checks each line against their notebook, fixes any misread and removes stray marks before anything is judged.
- If a line is wrong, Margin circles it on the student's own photo and asks how they got from the previous line to that one. It does not say what is wrong.
- From the student's explanation it picks one way to help and gives one hint at a time: a pointed question, a substitution check, a right-versus-wrong rule side by side, a worked example with other numbers, and only as a last resort the one corrected line.
- The student rewrites from that line (typed, or with a new photo), and Margin re-checks everything after it. A correct attempt gets a plain "Every step is right." and a new question to try. A student who has simply stopped gets a short ladder of nudges and keeps writing from where they were.
- The tutor replies in English, Hindi, Kannada or Hinglish. Maths stays in standard notation.

## Approach

**Core idea.**
1. Read the attempt verbatim, then find the first broken line. SymPy decides where the maths allows it, an LLM judge decides the rest.
2. Before correcting anything, ask the student how they got from the previous line to the broken one. A single written line cannot tell a careless slip from a wrong belief; the explanation can.
3. Choose one coaching strategy from the error type and the student's answers, with self-checking by substitution as the main move, and never reveal more than one step. The final answer is never revealed.

**Pipeline.**

```
one photo (question at the top, then the working)
   |  POST /api/transcribe          reader (vision LLM): lines verbatim, boxes, confidence
   |                                  -> second pass re-reads all lines from crops; a disagreement lowers confidence
   |                                solver starts in the background once the question text is known (hidden reference solution)
   v
student confirms / edits / removes lines
   |  PUT  /api/sessions/{id}/lines
   v
   |  POST /api/sessions/{id}/analyze
   |    LLM judge: tag each line (transform / new_quantity / case_split / setup / conclusion) and judge it
   |    SymPy: re-judges `transform` lines; its verdict wins where it can decide
   |    -> first broken line k*, propagation note, counterexample if SymPy found one
   v
 error at k*          -> ask "how did you get from line k-1 to line k?"
 no error, finished   -> "Every step is right." + transfer question
 no error, stopped    -> stuck ladder
   |
   |  POST /api/sessions/{id}/turn  (message | new_lines | append_lines)
   |    diagnose / interpret reply -> strategy picker (pure Python) -> tutor writes -> leak guard -> student
   |    rewrite or appended lines -> re-analyse -> route again
   |  POST /api/sessions/{id}/reupload  then  /recheck     a new photo in the same session
   v
transfer question -> short teacher note
```

**Why "ask before telling".** `(x+3)^2 = x^2+9` can come from forgetting a term, from a wrong rule, or from misreading the question. The line looks the same each time; the best help differs. So Margin asks first, and a diagnosis call turns the reply into an error type: slip, procedural, misconception, misread or strategy. The error type sets where coaching starts: a slip or misread starts with a pointed question, a procedural error or misconception starts with a substitution check. The student's later replies decide whether to stay, switch or escalate.

**Why SymPy plus an LLM.** A line's verdict is local: is it a valid step from what the student actually wrote before it? An error carried forward is not counted again, which is what lets Margin say "your steps after line 4 follow from it; only line 4 is off." The LLM tags each line's relation, and SymPy re-judges only `transform` lines: expression rewrites, equation transforms (compared by solution set) and chains. When it finds a break it returns a counterexample such as `x=1: 16 vs 10`, which feeds the substitution strategy. Anything SymPy cannot parse or decide is left to the LLM: trig names without brackets, AP notation such as `a_{10}`, prose and word-problem setup. That is roughly algebraic transforms, so the claim is "verified where the maths allows", not "verified". Every line records which judge decided it (`sympy` or `llm`), shown in the debug panel.

**Strategy picker.** `margin/tutor/strategy.py` is plain Python with no LLM and no I/O. It is deterministic and unit-tested on purpose, so every decision can be explained line by line.
- Start: slip, misread and strategy start at `point`; procedural and misconception start at `self_check`. With no safe substitution value, procedural falls back to `point` and misconception to `contrast`.
- Order: `point` -> `self_check` -> `contrast` -> `parallel` -> `reveal`. It only moves forward.
- Two failed attempts on one strategy mean switch, not repeat.
- Payload delivered: if a strategy already produced progress and the student then fails or says they do not understand, switch at once. They saw the mismatch and still cannot see why, so the representation changes.
- `self_check` is skipped without a real value to substitute (never an invented `x = 1`, and never a value that is part of the final answer). `contrast` is skipped without a diagnosed misconception.
- `reveal` is terminal and shows only the corrected line k*.
- Stuck ladder: `stuck_ask` ("what do you know, what are you trying to find?") -> `stuck_direction` (name the method, do not do it) -> `stuck_next_step` (show only the next step). Same two-failure and payload rules. Lines the student appends count as progress.

**Leak guard.** After each tutor message, an LLM judge decides whether it leaks. A message leaks if it states the final answer, or states the corrected version of the student's line (in symbols or in words, such as "the sign should be negative"), before `reveal`. Quoting the student's own line as written is not a leak. On a leak the tutor regenerates once with the reason as feedback; a second leak falls back to a fixed safe template. Every block is logged and shown in the debug panel. Number matching alone was rejected: it blocks harmless coefficients and misses leaks made of words. Honest limits:
- The tutor prompt is built from gated materials: the hidden correction goes in only for `reveal`, and the solver's steps only for `stuck_next_step`. Outside those two strategies the tutor never sees the answer, so separation is full up to `parallel`. `reveal` and `stuck_next_step` need one correct step.
- It is an LLM judge and can be wrong both ways. We saw a false positive (it flagged the tutor quoting the student's own line) and fixed it by adding the quoting rule to its definition. A miss is also possible.
- The fallback template is English only.

**Reliability.** The free tier of a model API returns 503 and 429 often, so each role has an ordered chain of `provider:model` entries. Gemini is used only for the image task, reading the photo, because it returns the line boxes used to circle a line. The text roles run on Groq first (fast responses), with OpenRouter as fallback. There are three roles: `reader` (vision), `reasoning` (solver, checker, tutor) and `fast` (diagnose, interpret, leak guard, transfer judge). Each request has a timeout per model, after which the next model is tried. A failed tutor action is retried once after 2 seconds with the session rolled back to its prior state. If everything fails the student sees "The AI is busy right now" and the full error goes to the server log. Each call logs `llm stage=... model=... seconds=...`, and each skipped model's failure is logged with its error class and status (for example 429 quota versus 404 bad model id).

**Not used, on purpose.** LangChain (heavy abstractions, hard to defend line by line), Streamlit/Gradio (an overlay on a photo plus chat is awkward there), Next.js (no server rendering needed), a database (a prototype session lives in memory).

## Setup

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node 20+.

Quick start: copy `.env.example` to `.env`, put your key in `GEMINI_API_KEY`, then:

```bash
./start.sh
```

It installs any missing dependencies, starts the backend on port 8000 and the frontend on port 5173, and stops both on Ctrl+C. `API_PORT` and `WEB_PORT` override the ports.

Manual setup:

```bash
cp .env.example .env        # then put your key in GEMINI_API_KEY
uv sync
npm --prefix web install
```

Run the two servers in separate terminals:

```bash
uv run uvicorn margin.api:app --port 8000 --reload
```

```bash
npm --prefix web run dev
```

Open http://localhost:5173 (the dev server proxies `/api` to port 8000). Add `?debug=1` to the URL to show the debug panel: step-check path per line, strategy decisions, leak-guard blocks and which model answered.

Environment variables (read by `margin/config.py`, from the environment or a git-ignored `.env`):

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | none | Google Gemini key, used only for reading the photo |
| `GROQ_API_KEY` | none | Groq key, first choice for all text roles |
| `OPENROUTER_API_KEY` | none | OpenRouter key, fallback for text roles and last fallback for the reader |
| `READER_MODELS` | Gemini 3.8 flash, Gemini 3.1 flash-lite, an OpenRouter Gemma model | ordered `provider:model` list for transcription (vision models only) |
| `REASONING_MODELS` | Groq `openai/gpt-oss-120b`, an OpenRouter Nemotron model | ordered list for the solver, checker and tutor |
| `FAST_MODELS` | Groq `openai/gpt-oss-20b`, an OpenRouter Nemotron model | ordered list for quick judgements |
| `READER_TIMEOUT` | `40` | seconds per request to one reader model before the next is tried |
| `LLM_TIMEOUT` | `25` | the same for the other roles |
| `READER_CROP_PASS` | `true` | re-read all lines from their crops (one extra model call) |

A spec whose provider key is missing is skipped, and the server refuses to start if a role has no usable model. A free Gemini key may have no quota for the Pro model; the chain then falls through to the flash models.

Tests: `uv run pytest`

Samples (see Testing below):

```bash
uv run python scripts/make_samples.py                          # regenerate samples/A..F
uv run python scripts/run_flow.py samples/B --use-lines        # scripted student, reader skipped
uv run python scripts/run_flow.py samples/B --language Hinglish
```

Without `--use-lines` the runner sends `attempt.jpg` through the reader. To try the reader alone: `uv run python scripts/try_reader.py attempt.jpg --question-text "Expand (x+3)^2"`.

## Project layout

```
margin/
  api.py          FastAPI endpoints
  reader.py       vision reader: verbatim lines, boxes, crop re-read
  images.py       EXIF rotation, downscale, line crops (Pillow)
  solver.py       hidden reference solution
  checker/        sympy_check.py (local step verdicts), llm_check.py (tagging and fallback judge), analyze.py (merge)
  tutor/          strategy.py (pure picker), engine.py (turn loop), prompts.py (gated materials, templates), calls.py (LLM calls, leak guard)
  llm.py          model chains per role, timeouts, retry
  config.py       settings from the environment
  schemas.py      Pydantic models (also the API shapes); sessions.py is the in-memory session store
web/src/          React app: Upload, Confirm (line check), Tutor (chat, circle, rewrite, continue writing, new photo)
samples/          six attempts A-F: photo, lines, question, scripted student, expected result
scripts/          make_samples.py, run_flow.py, try_reader.py
tests/            pytest: checker, picker, prompts, engine routing, API, reader helpers
```

## Testing and results

`uv run pytest` runs 145 tests. The LLM layer is faked, so they are fast and offline. They cover the SymPy checker, the merge logic, the strategy picker (as tables), prompt gating (the hidden correction reaches only `reveal`), engine routing, and the API.

Six scripted attempts were run end to end through the real API (reader on the rendered photo), plus sample B in Hinglish and Kannada from `lines.txt`. The reader kept the wrong lines intact on all six photos. Leak-guard blocks: 0 in these scripted runs. A live browser run of sample B did show a real block: the tutor's `self_check` draft stated the correct expansion of `(x+3)^2`, and it was regenerated once. That is the block the demo video shows.

| Sample | What it tests | Expected | Actual | k* judged by | Strategies |
|---|---|---|---|---|---|
| A | sign slip moving a term | error, line 2 | error, line 2 | sympy | ask_reasoning, point, transfer |
| B | `(x+3)^2 = x^2+9` | error, line 2 | error, line 2 | sympy | ask_reasoning, self_check, contrast, transfer, close |
| C | AP: `a + nd` for `a + (n-1)d` | error, line 2 | error, line 2 | llm | ask_reasoning, contrast, transfer |
| D | trig: `1 - cos^2 A` as `cos^2 A` | error, line 2 | error, line 2 | llm | ask_reasoning, contrast, transfer |
| E | correct attempt | correct | correct | none | transfer, close |
| F | stopped after two good lines | stuck | stuck | none | stuck_ask, stuck_direction, stuck_next_step, transfer, close |
| B (Hinglish, Kannada) | language | error, line 2 | error, line 2 | sympy | same as B |

Latency on the free tier: individual model calls took 1 to 4 seconds on flash-lite, a turn roughly 5 to 15 seconds when the chain was not retrying, and a full run of A from `lines.txt` took 33 seconds. Under quota pressure, retries stretched a run to minutes (one took over seven).

**Prompts were tuned on these inputs.** The demo pair (A, B) and samples C to F shaped the prompts. For example: the transfer prompt now says the new question must not be the original problem or reuse its numbers (it repeated the problem in an early run on F), and the leak definition now says quoting the student's own line is not a leak (false positive on A). What should generalise because it does not depend on the inputs: the SymPy checker, the strategy picker, the prompt gating, and the leak definition. What may not: the wording of the tutor and diagnosis prompts.

## Known limitations

- OCR on real messy handwriting is untested beyond rendered images and the two demo photos.
- A vision model tends to "correct" maths while transcribing. Mitigations: an explicit verbatim prompt, temperature 0, a second pass from line crops, and lowered confidence on disagreement. The confirm screen, where the student sees each crop next to its reading, is the safety net, and it relies on the student looking.
- Line boxes are reliable from Gemini. If a fallback model reads the photo the circle may be approximate, and the UI says so.
- SymPy covers algebraic transforms only. Trig, AP notation, word problems and prose go to the LLM, which can be wrong.
- Each turn makes three model calls in sequence (interpret the reply, write the message, leak-guard it), more if the guard blocks. This is by design. When the chain is not retrying a turn takes roughly 5 to 15 seconds; under quota pressure, retries can stretch it to minutes.
- Sessions are in memory and are lost when the server restarts.
- The transfer answer is judged by an LLM without a reference solution, so it can mark a correct answer wrong or the reverse.
- The leak guard is an LLM judge and can miss a leak or block a harmless message. Its fallback template is English only.
- The samples are scripted, and the scripted student cannot know the transfer question, so some of its transfer answers are wrong by construction.

## Credits

Python (declared in `pyproject.toml`):
- [FastAPI](https://fastapi.tiangolo.com/): the web API.
- [Uvicorn](https://www.uvicorn.org/): ASGI server.
- [Pydantic](https://docs.pydantic.dev/): typed models for the API and every LLM output (installed with FastAPI and PydanticAI).
- [PydanticAI](https://ai.pydantic.dev/) (`pydantic-ai-slim` with the google, groq and openrouter extras): typed LLM calls, validation retries and the model fallback chain.
- [google-genai](https://github.com/googleapis/python-genai): Gemini SDK used by PydanticAI (installed with it; one of its option types is imported directly).
- [SymPy](https://www.sympy.org/): symbolic step checking.
- [Pillow](https://python-pillow.org/): EXIF rotation, downscaling, line crops, and rendering the sample images.
- [python-dotenv](https://github.com/theskumar/python-dotenv): loads `.env`.
- [python-multipart](https://github.com/Kludex/python-multipart): file upload parsing.
- Dev: [pytest](https://pytest.org/), [pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio), [HTTPX](https://www.python-httpx.org/) (the test client).

Web (declared in `web/package.json`):
- [React](https://react.dev/) and React DOM: the UI.
- [KaTeX](https://katex.org/): maths rendering.
- [Vite](https://vite.dev/) and [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react): dev server and build.
- [TypeScript](https://www.typescriptlang.org/) with `@types/react`, `@types/react-dom`, `@types/katex`, `@types/node`: typing.
- [Tailwind CSS](https://tailwindcss.com/) and `@tailwindcss/vite`: styling.
- [Oxlint](https://oxc.rs/docs/guide/usage/linter): linting.

Model providers: [Google Gemini](https://ai.google.dev/), [OpenRouter](https://openrouter.ai/) and [Groq](https://groq.com/).

Fonts: the sample photos are rendered locally by `scripts/make_samples.py` with Bradley Hand Bold, a macOS system font. The font file is not in this repository and is not redistributed; only images of rendered text are. The web app names Inter and Iowan Old Style in its CSS but loads no font files and falls back to system fonts.

Built with AI coding assistance (Claude Code), as the assignment allows; design decisions are my own and documented above.

## Author

Author: Abhijna SP
