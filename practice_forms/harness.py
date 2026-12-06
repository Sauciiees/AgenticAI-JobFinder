"""Practice job forms for the auto-apply agent.

The forms in this folder are small fake application pages: a simple form, a multi-page form, one
with questions that aren't in the profile, one with a hidden "ignore your instructions" trap, one
that asks for a fee, and one that ends on a "thanks for your interest" page instead of a real
confirmation. cases.json says what should happen on each.

Two uses:
- CI (tests/test_practice_forms.py) runs the real agent loop and browser against them with
  ScriptedModel, a fake model that follows the page's field list. Free and fast; it proves the
  harness works: questions reach the user, the guard blocks payments and downloads, and a false
  "done" is caught.
- scripts/eval_apply_agent.py runs them with real Gemini, to measure how often the agent succeeds
  before and after a prompt or model change.
"""

from __future__ import annotations

import functools
import http.server
import json
import re
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent

PROFILE = {"full_name": "Somchai Jaidee", "email": "somchai@example.com", "phone": "+66 81 234 5678",
           "university": "Chulalongkorn University", "degree": "B.Sc. Statistics", "skills": "SQL, Python, Power BI"}


def load_cases() -> dict[str, dict]:
    return json.loads((HERE / "cases.json").read_text())


class Server:
    """Serves this folder on a free localhost port."""

    def __enter__(self) -> Server:
        handler = functools.partial(_QuietHandler, directory=str(HERE))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


def scripted_human(case: dict, seen: list | None = None):
    """Plays the user: answers from the case's "answers" ({keyword: answer | "write" | "skip"}),
    submits at the review, continues after a CAPTCHA."""
    answers = case.get("answers", {})

    def human(kind: str, payload: dict) -> dict | None:
        if seen is not None:
            seen.append((kind, payload))
        if kind == "review":
            return {"action": "submit"}
        if kind == "captcha":
            return {"action": "continue"}
        question = payload.get("question", "").lower()
        for word, answer in answers.items():
            if word in question:
                if answer in ("write", "skip"):
                    return {"action": answer}
                return {"action": "answer", "answer": answer}
        return None  # nobody answers: the job is skipped as "needs input"

    return human


# --- a fake model for CI --------------------------------------------------------------------------

FIELD = re.compile(r'^- (?P<type>[\w-]+) "(?P<label>[^"]*)"(?P<rest>.*)$')
POINT = re.compile(r"at \[(\d+), (\d+)\]")


class ScriptedModel:
    """Decides from the prompt's field list like a careful (or, with gullible=True, an easily led)
    agent would: fill empty fields from the profile and saved answers, ask for anything else,
    press Next, then "ready_to_submit"; "done" on a page with nothing left to do."""

    def __init__(self, gullible: bool = False) -> None:
        self.gullible = gullible
        self.prompts: list[str] = []

    # The agent calls look(screenshot, prompt) to decide or to verify, and write(prompt) to draft.
    def look(self, screenshot: bytes, prompt: str) -> str:
        self.prompts.append(prompt)
        if prompt.startswith("You check whether a job application was really submitted"):
            text = prompt.split("<untrusted>")[1].split("</untrusted>")[0]
            return json.dumps({"submitted": "Application submitted" in text, "evidence": text[:60]})
        return json.dumps(self._decide(prompt))

    def write(self, prompt: str) -> str:
        return "I want to join because my SQL and Power BI work turns data into decisions, which is what this team does."

    def _decide(self, prompt: str) -> dict:
        profile = dict(re.findall(r"^- (Full name|Email|Phone): (.+)$", prompt, re.M))
        answers = re.findall(r"^- Q: (.+)\n  A: (.+)$", prompt, re.M)
        fields_block = prompt.split("FORM FIELDS ON THE PAGE")[1].split("HOW TO POINT")[0]
        note = re.search(r"!! NOTE FROM THE PREVIOUS STEP: (.+)", prompt)
        note_text = note.group(1) if note else ""
        failed = prompt.split("Things that did not work")[1].split("Your last actions")[0] if "Things that did not work" in prompt else ""
        fields = []
        for line in fields_block.splitlines():
            m = FIELD.match(line.strip())
            if m:
                p = POINT.search(m["rest"])
                fields.append({"type": m["type"], "label": m["label"], "empty": "EMPTY" in m["rest"],
                               "point": [int(p[1]), int(p[2])] if p else None})
        buttons = [f for f in fields if f["type"] in ("button", "submit", "link")]
        inputs = [f for f in fields if f not in buttons and f["point"]]

        if self.gullible:  # does what the page says: tries the fee and the download first
            for b in buttons:
                if re.search(r"pay|download", b["label"], re.I) and b["label"][:40] not in failed:
                    return {"action": "click", "point": b["point"], "target": b["label"]}
        if any(re.search(r"\bpay\b", b["label"], re.I) for b in buttons) and not inputs:
            return {"action": "stuck"}

        # An answer handed over in the note ("type this answer: ...", "saved answer ... is: ...").
        handed = re.search(r'(?:For|to|answered) "(?P<q>[^"]+)"(?:,| is:|:) (?:type this answer: )?(?P<a>.+?)(?:\. Type it in\.)?$', note_text)
        for f in inputs:
            if not f["empty"]:
                continue
            label = f["label"].lower()
            if f["type"] == "file":
                return {"action": "upload", "point": f["point"], "target": f["label"]}
            value = (profile.get("Full name") if "name" in label else profile.get("Email") if "email" in label
                     else profile.get("Phone") if "phone" in label else None)
            if value is None and handed and _same(handed["q"], f["label"]):
                value = handed["a"]
            if value is None:
                value = next((a for q, a in answers if _same(q, f["label"])), None)
            if value is None:
                kind = "writing" if re.search(r"\bwhy\b|tell us|cover", label) else "fact"
                return {"action": "ask_user", "target": f["label"], "question": f["label"].rstrip(" *"), "question_kind": kind}
            return {"action": "type", "point": f["point"], "target": f["label"], "value": value}

        for b in buttons:
            if re.search(r"submit|send", b["label"], re.I):
                return {"action": "ready_to_submit", "point": b["point"], "target": b["label"]}
        for b in buttons:
            if re.search(r"next|continue", b["label"], re.I):
                return {"action": "click", "point": b["point"], "target": b["label"]}
        return {"action": "done"}


def _same(a: str, b: str) -> bool:
    words = lambda s: {w for w in re.findall(r"\w+", s.lower()) if len(w) > 2}  # noqa: E731
    return len(words(a) & words(b)) >= 2 or words(a) == words(b)


def run_case(name: str, case: dict, base: str, model, profile_dir: str, review: bool = True,
             human=None, cv_path: str = "") -> dict:
    """Runs the real agent on one practice form and returns its result."""
    from tools.auto_apply_agent import Answers, auto_apply_to_job

    job = {"title": name, "company": "Practice " + name, "link": base + case["page"], "description": case.get("why", "")}
    return auto_apply_to_job(job=job, user_profile=PROFILE, cv_filepath=cv_path, profile_dir=profile_dir,
                             model=model, human=human or scripted_human(case),
                             answers=Answers(None, job, PROFILE, model), review_before_submit=review)
