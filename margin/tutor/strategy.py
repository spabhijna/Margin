"""Strategy picker (CLAUDE.md 3.5): pure and deterministic. No LLM, no I/O, easy to test.

Strategies, in escalation order:
    point -> self_check -> contrast -> parallel -> reveal
The starting point depends on the error type; after that we only move forward, and only after
two failed attempts on the current strategy (switch, don't repeat). `reveal` is terminal.

Two more rules:
* PAYLOAD DELIVERED: if the current strategy has already produced `progress` and the student then
  gives `no_progress` or `dont_understand`, switch IMMEDIATELY. The strategy has delivered its
  payload (they saw the mismatch) but they still can't see why, so change the representation
  instead of repeating it.
* NO CHECK VALUE: `self_check` needs a real value to substitute. Without one it is skipped.
"""

from dataclasses import dataclass

ORDER = ["point", "self_check", "contrast", "parallel", "reveal"]
MAX_ATTEMPTS = 2  # failed attempts on one strategy before switching

START = {
    "slip": "point",
    "procedural": "self_check",
    "misconception": "self_check",
    "misread": "point",  # ask them to reread the question
    "strategy": "point",
}

# Outcomes the picker understands. The first four come from the `interpret` call; `fix_failed`
# is produced by the engine when a rewrite is re-checked and the same line is still broken.
OUTCOMES = ("progress", "no_progress", "dont_understand", "off_topic", "fix_failed")


@dataclass(frozen=True)
class Decision:
    strategy: str
    reason: str
    attempts_on_strategy: int
    strategies_tried: tuple[str, ...]
    switched: bool = False
    re_explain: bool = False  # tell the tutor: "explain differently, not the same words"
    redirect: bool = False  # tell the tutor: gently bring them back on topic
    had_progress: bool = False  # has the (new) current strategy produced progress yet?


def initial_strategy(error_type: str, has_misconception: bool = True, has_check_value: bool = True) -> str:
    start = START.get(error_type, "point")
    if start == "self_check" and not has_check_value:
        # procedural errors fall back to pointing; misconceptions go on to the contrast case
        return "point" if error_type == "procedural" else next_strategy("self_check", [], has_misconception, False)
    return start


def next_strategy(current: str, tried: tuple[str, ...] | list[str], has_misconception: bool,
                  has_check_value: bool = True) -> str:
    """The next strategy after `current`: skip contrast without a misconception, skip self_check
    without a check value, never repeat one already tried (except the terminal `reveal`)."""
    if current == "reveal":
        return "reveal"
    for cand in ORDER[ORDER.index(current) + 1:]:
        if cand == "contrast" and not has_misconception:
            continue
        if cand == "self_check" and not has_check_value:
            continue
        if cand in tried and cand != "reveal":
            continue
        return cand
    return "reveal"


def decide(current: str, attempts: int, tried: list[str], has_misconception: bool, outcome: str,
           had_progress: bool = False, has_check_value: bool = True) -> Decision:
    """Apply the rules to one student outcome and return the next state."""
    tried_t = tuple(tried)
    if outcome == "progress":
        return Decision(current, "progress: stay on this strategy", attempts, tried_t, had_progress=True)
    if outcome == "off_topic":
        return Decision(current, "off topic: redirect, attempts unchanged", attempts, tried_t,
                        redirect=True, had_progress=had_progress)
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")

    attempts += 1
    re_explain = outcome == "dont_understand"
    payload_delivered = had_progress and outcome in ("no_progress", "dont_understand") and current != "reveal"
    if payload_delivered:
        nxt = next_strategy(current, tried_t, has_misconception, has_check_value)
        new_tried = tried_t if nxt in tried_t else (*tried_t, nxt)
        return Decision(nxt, f"{outcome} after progress on {current}: the strategy delivered its payload "
                        f"but they still can't see why, switch to {nxt}", 0, new_tried, switched=True,
                        re_explain=re_explain)
    if attempts < MAX_ATTEMPTS or current == "reveal":
        why = f"{outcome}: attempt {attempts}/{MAX_ATTEMPTS} on {current}"
        if current == "reveal":
            why = f"{outcome} after reveal: stay on reveal, student must write the line themselves"
        return Decision(current, why, attempts, tried_t, re_explain=re_explain, had_progress=had_progress)
    nxt = next_strategy(current, tried_t, has_misconception, has_check_value)
    new_tried = tried_t if nxt in tried_t else (*tried_t, nxt)
    return Decision(nxt, f"{outcome}: {MAX_ATTEMPTS} failed attempts on {current}, switch to {nxt}",
                    0, new_tried, switched=True, re_explain=re_explain)


# ---------- the stuck ladder (no broken line: the student just stopped) ----------
#
# Its own small ladder, same rules as the main one: two failed attempts switch to the next rung,
# and a rung that already produced progress is dropped at the next failure (payload delivered).
#   stuck_ask        "What do you know? What are you trying to find?"
#   stuck_direction  name the idea/method for the next step, without doing it
#   stuck_next_step  show ONLY the next single step (terminal)

STUCK_ORDER = ["stuck_ask", "stuck_direction", "stuck_next_step"]
STUCK_STRATEGIES = frozenset(STUCK_ORDER)


def next_stuck(current: str) -> str:
    i = STUCK_ORDER.index(current)
    return STUCK_ORDER[min(i + 1, len(STUCK_ORDER) - 1)]


def decide_stuck(current: str, attempts: int, tried: list[str], outcome: str,
                 had_progress: bool = False) -> Decision:
    tried_t = tuple(tried)
    terminal = current == STUCK_ORDER[-1]
    if outcome == "progress":
        return Decision(current, "progress: stay on this rung", attempts, tried_t, had_progress=True)
    if outcome == "off_topic":
        return Decision(current, "off topic: redirect, attempts unchanged", attempts, tried_t,
                        redirect=True, had_progress=had_progress)
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")
    attempts += 1
    re_explain = outcome == "dont_understand"
    payload = had_progress and outcome in ("no_progress", "dont_understand") and not terminal
    if payload or (attempts >= MAX_ATTEMPTS and not terminal):
        nxt = next_stuck(current)
        why = (f"{outcome} after progress on {current}: payload delivered, move to {nxt}" if payload
               else f"{outcome}: {MAX_ATTEMPTS} failed attempts on {current}, move to {nxt}")
        return Decision(nxt, why, 0, (*tried_t, nxt) if nxt not in tried_t else tried_t, switched=True,
                        re_explain=re_explain)
    return Decision(current, f"{outcome}: attempt {attempts}/{MAX_ATTEMPTS} on {current}", attempts, tried_t,
                    re_explain=re_explain, had_progress=had_progress)
