"""
The auto-apply agent's working memory and loop detection
========================================================
The model sees one screenshot per step and forgets everything else. Instead of replaying the
whole action history (which grows with every step), each prompt carries a short summary that
stays small however long the form is:

- the fields it has filled, with their values
- which page of the form it is on
- what it tried that failed
- the last few actions in full

LoopDetector notices the agent repeating itself (the same action on the same target, or steps
that leave the page unchanged): first it warns the model, then it stops the job.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

RECENT = 5
MAX_FAILURES = 6


@dataclass
class WorkingMemory:
    filled: dict[str, str] = field(default_factory=dict)       # field label -> value typed or chosen
    ai_written: set[str] = field(default_factory=set)          # labels whose answer the model wrote
    pages: list[str] = field(default_factory=list)             # distinct pages (URL without query) in order
    failures: list[str] = field(default_factory=list)          # what didn't work, newest last
    recent: deque = field(default_factory=lambda: deque(maxlen=RECENT))
    log: list[str] = field(default_factory=list)               # the full log, for the Applications page

    def visit(self, url: str) -> None:
        page = (url or "").split("?")[0].split("#")[0]
        if page and (not self.pages or self.pages[-1] != page):
            self.pages.append(page)

    def note(self, line: str) -> None:
        """A step, as the model and the user read it ("Step 3: type on "Email" value=...")."""
        self.recent.append(line)
        self.log.append(line)
        print(f"[auto-apply]   {line[:300]}", flush=True)   # also in the server log

    def fail(self, what: str) -> None:
        if what not in self.failures:
            self.failures.append(what)
            del self.failures[:-MAX_FAILURES]

    def remember_fill(self, label: str, value: str, ai_written: bool = False) -> None:
        label = (label or "").strip()[:80] or "(unlabelled field)"
        self.filled[label] = value
        if ai_written:
            self.ai_written.add(label)

    def render(self) -> str:
        parts = []
        if self.filled:
            parts.append("Fields you have filled so far:\n" + "\n".join(
                f"  - {k}: {v[:60]}" for k, v in list(self.filled.items())[-25:]))
        else:
            parts.append("Fields you have filled so far: none yet.")
        if self.pages:
            parts.append(f"You are on page {len(self.pages)} of the application so far.")
        if self.failures:
            parts.append("Things that did not work (don't repeat them):\n" + "\n".join(f"  - {f}" for f in self.failures))
        if self.recent:
            parts.append("Your last actions:\n" + "\n".join(f"  {a}" for a in self.recent))
        return "\n".join(parts)


class LoopDetector:
    """Warns once, then says stop, when the agent repeats itself."""

    REPEATS = 3

    def __init__(self) -> None:
        self.actions: deque = deque(maxlen=self.REPEATS)
        self.states: deque = deque(maxlen=self.REPEATS + 1)
        self.warned = False

    @staticmethod
    def _signature(action: dict) -> tuple:
        point = action.get("point")
        cell = tuple(round(float(v) / 25) for v in point) if isinstance(point, (list, tuple)) and len(point) == 2 else None
        return (action.get("action"), str(action.get("target") or "").strip().lower()[:60], cell, str(action.get("value") or "")[:60])

    def check(self, action: dict, page_state: str) -> str:
        """"" to carry on, "warn" to tell the model it's looping, "stop" to end the job."""
        if action.get("action") in ("scroll_down", "scroll_up"):
            # Scrolling legitimately repeats; only an unchanged page after many scrolls counts.
            sig = self._signature({"action": action.get("action")})
        else:
            sig = self._signature(action)
        self.actions.append(sig)
        self.states.append(page_state)
        same_action = len(self.actions) == self.REPEATS and len(set(self.actions)) == 1
        unchanged = len(self.states) == self.REPEATS + 1 and len(set(self.states)) == 1
        if not (same_action or unchanged):
            return ""
        if self.warned:
            return "stop"
        self.warned = True
        self.actions.clear()
        self.states.clear()
        return "warn"


LOOP_WARNING = ("You are repeating yourself: the same action, or steps that leave the page unchanged. "
                "Try something different (scroll, a different field, dismiss a popup), or respond \"stuck\".")
