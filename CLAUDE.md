# Margin: build brief

> Named after the notes a good teacher writes in the margin of a notebook: one circled line, one short hint, never the full solution.

This file holds the full design context for the Seekho AI Intern Stage 1 assignment. Keep it in the repo root as `CLAUDE.md` so any coding agent working in this folder starts from it.

Whiteboard with the architecture and critique: https://claude.ai/artifact/31dY46BmXP7XX4bvcnwWWJ

---

## 1. The assignment (hard constraints)

- **Deadline:** Friday 4 December 2026, 12:00 noon IST. Only the last commit pushed before then is reviewed. Push often.
- **Submit:** one public GitHub repo link, to the placement office.
- **Repo must contain:** working code, **no API keys committed** (`.env.example` only), a README with setup steps and a short approach note, and a link to a demo video of up to 5 minutes.
- **Task:** a Class 10 student uploads a photo of a maths question and their handwritten attempt. The AI finds the step where the attempt went wrong and guides the student to fix it **without giving away the answer**.
- **Demo:** two students: (A) one who gets it quickly, (B) one who stays confused. Show how the AI handles each.
- **Brief's emphasis:** "see where their own thinking broke, the way a good teacher points at one line in their notebook." "Regular, existing solutions won't work."
- **Originality:** individual work. AI coding tools allowed. Credit every open-source library in the README.
- **Stage 2:** an in-person code walkthrough. Every design decision must be explainable.

## 2. Core idea in three sentences

1. Read the attempt **verbatim**, mistakes included, and locate the first broken line, using symbolic checking (SymPy) where the maths allows and an LLM judge elsewhere.
2. Before correcting anything, **ask the student how they got from the previous line to the broken one**. Their explanation tells a careless slip apart from a misconception, which a single written line cannot.
3. Pick one coaching strategy based on the error type and that explanation, with **self-checking by substitution** as the signature move, and never reveal more than one step.

## 3. Pipeline

```
Photo upload
   -> Reader (vision LLM, line crops, verbatim, bboxes)  -> student confirms lines
   -> Solver (hidden reference)  ||  Step checker (relation tags, SymPy on transforms, LLM fallback)
   -> Locate + ask ("how did you get from line k-1 to line k?")
   -> Strategy picker (error type + student's explanation + session state)
   -> Leak guard (LLM judge)
   -> Student reply or re-upload  -> back to the strategy picker
Branch: no broken line found -> stuck path (no error, just stopped) or correct path (confirm, then transfer question)
```

### 3.1 Reader
- **Biggest risk in the whole system:** vision LLMs tend to "correct" maths while transcribing. If the student wrote `(x+3)^2 = x^2+9` and the reader returns `x^2+6x+9`, the error disappears from every later stage.
- Mitigations: prompt explicitly for exact transcription including mistakes; temperature 0; transcribe line by line from crops where possible; show each line's crop next to its transcription in the UI.
- Output per line: `{line_no, latex, bbox: [x, y, w, h] normalised 0..1, confidence}`. Also the question text.
- UI lets the student tap a line to correct a misread. Low-confidence lines are highlighted.
- **Test this first**, with the two real demo photos, before building anything downstream.

### 3.2 Solver (hidden)
- Solves the question independently. Produces a reference solution, ideally noting alternative valid methods.
- Its output goes to the step checker and the leak guard only. **It never enters the tutor's prompt** (except at the reveal-one-step strategy, see 3.5).

### 3.3 Step checker
- First tag each line's relation to earlier lines:
  - `transform`: rewrites the previous line (should be equivalent)
  - `new_quantity`: defines something new, e.g. `D = b^2 - 4ac = 1`
  - `case_split`: e.g. `x = 2 or x = 3`
  - `setup`: translating a word problem, "let speed = x"
  - `conclusion`
- Run SymPy only on `transform` lines: check that line k and line k-1 have the same solution set; fall back to substituting a few random values. Be aware that squaring both sides is a valid non-equivalence, while dividing by x (losing x = 0) is a real error.
- Everything SymPy can't parse or judge goes to the LLM judge.
- Record which path judged each line (`sympy` or `llm`). Show it in a debug panel and mention it in the README.
- Output: first broken line `k*`, plus a **propagation note**: are the lines after k* internally consistent? ("Your method after line 4 is fine; only line 4 is off.")
- Honest scope: SymPy covers roughly 30 to 40% of Class 10 (algebra transforms). Present it as "verified where the maths allows", not as the core claim.

### 3.4 Locate + ask
- Circle line k* on the student's own photo using its bbox.
- First message asks for the student's reasoning: "How did you get from line 3 to line 4?"
- Classify the reply plus the line into an error type:
  - `slip`: careless sign or arithmetic error; the student states the right rule
  - `procedural`: rule applied wrongly
  - `misconception`: wrong rule believed, e.g. `(a+b)^2 = a^2+b^2`, `sqrt(a^2+b^2) = a+b`
  - `misread`: solved a different question
  - `strategy`: valid method that leads nowhere
- Small misconception list for demo topics (quadratics, AP, trig identities). Keep it small; it is not the selling point.

### 3.5 Strategy picker (not a fixed ladder)
| Strategy | What it does | Typical trigger |
|---|---|---|
| Point at the line | Circle it, ask one probing question | slip; first move for confident students |
| Self-check by substitution | "Put x = 1 into line 3 and line 4. Equal?" The student finds the break | misconception, procedural |
| Contrast case | Right rule and wrong rule side by side, student picks | misconception after a failed self-check |
| Parallel example | Same idea, different numbers, fully worked | still confused after two strategies |
| Reveal one step | Show the corrected line k* only; the rest stays theirs | last resort |

Rules:
- Start where the error type says (a slip goes straight to "point at the line").
- Two failures with one strategy means switch strategy, not repeat it.
- "I don't understand" means re-explain differently. A wrong attempt means diagnose the new error.
- After a correct fix: re-check the remaining lines (there may be more errors), then ask one transfer question.
- Never reveal more than one step. The final answer is never revealed.
- Reply in the student's chosen language (English, Hindi, Kannada, Hinglish). Maths stays in standard notation.

Session state (call it that, not a "student model"): `{k_star, error_type, strategy, attempts_on_strategy, strategies_tried, resolved, language}`.

### 3.6 Leak guard
- An LLM judge with an explicit definition of a leak: a message leaks if it states the final answer, or states the corrected line k* (in symbols or in words, e.g. "the sign should be negative"), before the reveal strategy is active.
- On leak: regenerate once with feedback; if it leaks again, fall back to a safe templated hint.
- Number matching alone does not work: it blocks harmless coefficients and misses leaks made of words.
- Log every block to the debug panel. Show one in the demo video.
- Honest limit: the tutor is fully separated from the answer only up to the parallel-example strategy. The reveal step needs the correct line.

### 3.7 Edge paths (must exist)
- **Stuck:** no wrong line, the student just stopped. Ask "What do you know? What are you trying to find?" and guide the next step.
- **Correct attempt:** say so plainly, then a transfer question. Never invent problems.
- **Several errors:** fix the first, re-check, continue.
- **Right answer, wrong reasoning, or errors that cancel out:** flag the broken line anyway.

## 4. Demo script

- **Student A (gets it quickly):** a linear or quadratic equation with a sign slip when moving `5x` across. Circled line + one question; A explains the right rule, notices the slip and fixes it; re-check passes; transfer question answered. About 60 seconds.
- **Student B (stays confused):** writes `(x+3)^2 = x^2 + 9`. Asked to explain, states the wrong rule (misconception). Self-check at x = 1 gives 16 vs 10; B is unsure; contrast case; B fixes the line; session ends with a short summary of what B struggled with, for a teacher.
- Write both attempts by hand and photograph them.
- In the video, also show: the transcription confirmation step, the circled line on the photo, and the debug panel with the step-check paths and one leak-guard block.
- Say openly in the README that prompts were tuned on these inputs, and what generalises.

## 5. Stack

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.11+, FastAPI, `uv` | SymPy is Python; async lets the solver run in parallel; Pydantic models double as API schemas |
| LLM layer | PydanticAI | Every stage returns typed output; validation failures retry automatically; switching provider is a one-line change |
| Reader model | Gemini (current Pro or Flash tier) | Trained to return normalised bounding boxes, needed to circle the line on the photo |
| Reasoning model | One strong text model (Gemini Pro by default, for a single API key) | Checking, diagnosis, tutoring, leak guard |
| Maths | SymPy (`parse_expr` with implicit multiplication) | The reader outputs both `latex` (for display) and `sympy_expr` (plain ASCII) per line, avoiding brittle LaTeX parsing |
| Images | Pillow | Fix EXIF rotation from phone photos, downscale, crop lines by bbox for a verbatim second pass |
| Frontend | React + Vite + TypeScript, Tailwind | Overlay, editable lines and chat are easy; no server rendering needed |
| Maths display | KaTeX | Fast LaTeX rendering for lines and hints |
| Photo overlay | Absolutely positioned divs over `<img>` using normalised bboxes | No canvas library needed |
| Capture | `<input type="file" accept="image/*" capture="environment">` | Opens the phone camera directly |
| State | In-memory dict of Pydantic `SessionState` keyed by session id | No database needed for a prototype |
| Tests | pytest on the step checker | Deterministic, cheap, shows rigour at Stage 2 |
| Deploy (optional) | FastAPI serves the built frontend, one container | One deploy; rate-limit if your own key is used publicly |

- Endpoints: `POST /transcribe`, `POST /analyze`, `POST /turn`.
- Secrets: `.env` (git-ignored) + `.env.example`.
- Latency: merge diagnosis into the checker call where possible; run the solver in parallel with line confirmation. Target first response under ~15 seconds.
- Not used, on purpose: LangChain (heavy abstractions, hard to defend line by line), Streamlit/Gradio (overlay and chat UI awkward, looks generic), Next.js (no need for server rendering), a database.

## 6. Build order (about 22 hours of work)

| Order | Block | Hours | Done when |
|---|---|---|---|
| 1 | Reader + confirmation UI | 3 | Both demo photos transcribe verbatim, errors intact |
| 2 | Step checker + locate | 4 | k* correct on both demo attempts; propagation note works |
| 3 | Strategy picker + leak guard | 5 | Both demo flows run end to end |
| 4 | Stuck and correct paths | 2 | Both paths handled |
| 5 | Test on samples | 3 | A few extra attempts beyond the demo pair |
| 6 | Video + README | 3 | Pushed, video linked |
| 7 | Buffer | 2 | |

Cut first if short of time: generated visuals, text-to-speech, a large misconception library. Keep multilingual output (it is one prompt parameter).

## 7. README must include

- Setup steps (env vars, install, run).
- Approach note: the three-sentence core idea, the pipeline, why "ask before telling", why SymPy plus LLM, the leak guard and its honest limits.
- Known limitations: OCR, SymPy scope, tuned on demo inputs.
- Credits for every library used (FastAPI, SymPy, React or Next.js, model SDKs, etc.).
- Demo video link (5 minutes max).

## 8. Open questions

- Which model APIs are available: Gemini, OpenAI, Anthropic?
- Demo language: default guess is English plus Hinglish.
