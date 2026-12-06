"""Controlling a running auto-apply: the user's Stop button, the owner's off switch for everyone,
and the "Agent needs you" card (the agent waiting for the user's answer, review or CAPTCHA).

- Stop: the web app asks to stop a user's run. The agent finishes its current step, then stops;
  jobs it already submitted stay logged and the rest are marked "not applied".
- Off switch: an app setting ("auto_apply_paused") the owner flips without redeploying. While it's
  on, the public site gives everyone the dry run, and runs already going stop at their next step.
  It lives in the shared database, so the web app on Render and the auto-apply computer agree.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import config

PAUSED_KEY = "auto_apply_paused"
_CACHE_S = 10.0

_stops: dict[str, threading.Event] = {}
_guard = threading.Lock()
_paused_cache: tuple[float, bool] = (0.0, False)


def begin(user_key: str) -> None:
    """A new run starts with no stop pending."""
    with _guard:
        _stops[user_key] = threading.Event()


def request_stop(user_key: str) -> bool:
    """Asks this user's run to stop. False when no run of theirs is going."""
    with _guard:
        event = _stops.get(user_key)
    if event is None:
        return False
    event.set()
    return True


def end(user_key: str) -> None:
    with _guard:
        _stops.pop(user_key, None)
        _progress.pop(user_key, None)
        request = _requests.pop(user_key, None)
    if request:
        request.event.set()


def stop_reason(user_key: str) -> str:
    """"stopped" (the user), "paused_by_owner" (the off switch), or "" to carry on."""
    with _guard:
        event = _stops.get(user_key)
    if event is not None and event.is_set():
        return "stopped"
    if switch_applies() and paused(fresh=False):
        return "paused_by_owner"
    return ""


# --- the owner's off switch ---------------------------------------------------------------------

def switch_applies() -> bool:
    """The off switch is for the public site; your own local build ignores it."""
    return config.IS_PRODUCTION


def paused(fresh: bool = True) -> bool:
    global _paused_cache
    now = time.monotonic()
    if not fresh and now - _paused_cache[0] < _CACHE_S:
        return _paused_cache[1]
    from database import SessionLocal
    from models import AppSetting

    try:
        with SessionLocal() as db:
            row = db.get(AppSetting, PAUSED_KEY)
            value = bool(row and row.value == "1")
    except Exception:
        value = _paused_cache[1]  # keep the last known answer if the database blips
    _paused_cache = (now, value)
    return value


def set_paused(value: bool) -> None:
    global _paused_cache
    from database import SessionLocal, utcnow
    from models import AppSetting

    with SessionLocal() as db:
        row = db.get(AppSetting, PAUSED_KEY)
        if row is None:
            db.add(AppSetting(key=PAUSED_KEY, value="1" if value else "0", updated_at=utcnow()))
        else:
            row.value = "1" if value else "0"
            row.updated_at = utcnow()
        db.commit()
    _paused_cache = (time.monotonic(), value)  # runs going on this server see it at their next step


# --- progress and the "Agent needs you" card ----------------------------------------------------

_progress: dict[str, str] = {}


def set_progress(user_key: str, text: str) -> None:
    with _guard:
        _progress[user_key] = text[:200]


def progress(user_key: str) -> str:
    with _guard:
        return _progress.get(user_key, "")


@dataclass
class Request:
    """One thing the agent needs from the user: kind is "question", "review" or "captcha"."""
    kind: str
    job: dict[str, Any]
    payload: dict[str, Any]
    deadline: float
    id: str = field(default_factory=lambda: secrets.token_urlsafe(8))
    response: dict[str, Any] | None = None
    event: threading.Event = field(default_factory=threading.Event)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "job": self.job, **self.payload,
                "seconds_left": max(0, round(self.deadline - time.time()))}


_requests: dict[str, Request] = {}


def ask(user_key: str, kind: str, job: dict, payload: dict, timeout: float) -> dict[str, Any] | None:
    """Shows the card and waits for the user. Returns their response, {"action": "stop"} when the run
    is being stopped, or None when nobody answered in time."""
    request = Request(kind=kind, job={"title": job.get("title"), "company": job.get("company")},
                      payload=payload, deadline=time.time() + timeout)
    with _guard:
        _requests[user_key] = request
    try:
        while not request.event.wait(0.5):
            if stop_reason(user_key):
                return {"action": "stop"}
            if time.time() >= request.deadline:
                return None
        return request.response
    finally:
        with _guard:
            if _requests.get(user_key) is request:
                del _requests[user_key]


def pending(user_key: str) -> dict[str, Any] | None:
    with _guard:
        request = _requests.get(user_key)
    return request.public() if request else None


def respond(user_key: str, request_id: str, response: dict[str, Any]) -> bool:
    """The user's answer to the card. False when that card is no longer waiting."""
    with _guard:
        request = _requests.get(user_key)
    if request is None or request.id != request_id or request.event.is_set():
        return False
    request.response = response
    request.event.set()
    return True
