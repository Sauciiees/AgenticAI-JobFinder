"""Stopping auto-apply: the user's own Stop button, and the owner's off switch for everyone.

- Stop: the web app asks to stop a user's run. The agent finishes its current step, then stops;
  jobs it already submitted stay logged and the rest are marked "not applied".
- Off switch: an app setting ("auto_apply_paused") the owner flips without redeploying. While it's
  on, the public site gives everyone the dry run, and runs already going stop at their next step.
  It lives in the shared database, so the web app on Render and the auto-apply computer agree.
"""

from __future__ import annotations

import threading
import time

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
