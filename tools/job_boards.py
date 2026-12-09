"""
Job Board Sign-in
=================
Each app user gets their own browser profile (browser_profile/user_<id>/) that the
Auto-Apply Agent reuses. Before the agent applies on a job board for the first time,
the user signs in to that board once, by hand, in a visible browser window opened
with that profile. The agent itself never logs in.

Sign-in state is kept in browser_profile/user_<id>/job_boards.json:
    {"linkedin": {"signed_in": true, "verified": true, "updated_at": "..."}}

"verified" is true when the session cookie was seen in the browser (LinkedIn's li_at).
For boards whose session cookie we don't check, the user confirms the sign-in instead.
"""

import json
import os
import socket
import threading
import time
from datetime import UTC, datetime
from urllib.parse import urlparse

PROFILE_ROOT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "browser_profile")
STATE_FILE = "job_boards.json"
LOGIN_WINDOW_TIMEOUT_S = 15 * 60  # close an abandoned sign-in window after 15 minutes

# auth_cookie: the cookie that only exists while signed in. None = can't verify, ask the user.
# login_paths: pages that mean "not signed in yet". A stale cookie can outlive the sign-in, so a
# board with an auth_cookie also has to have moved past these pages.
BOARDS = {
    "linkedin": {
        "name": "LinkedIn",
        "hosts": ("linkedin.com",),
        "login_url": "https://www.linkedin.com/login",
        "cookie_url": "https://www.linkedin.com",
        "auth_cookie": "li_at",
        # Still on one of these, the sign-in isn't finished, whatever cookies are left over.
        "login_paths": ("/login", "/uas/", "/checkpoint", "/authwall", "/signup", "/start/"),
    },
    "jobsdb": {
        "name": "JobsDB",
        "hosts": ("jobsdb.com",),
        "login_url": "https://th.jobsdb.com/th",  # sign in from the site's own header
        "cookie_url": None,
        "auth_cookie": None,
    },
    "jobbkk": {
        "name": "JobBKK",
        "hosts": ("jobbkk.com",),
        "login_url": "https://www.jobbkk.com/",  # sign in from the site's own header
        "cookie_url": None,
        "auth_cookie": None,
    },
    "jobtopgun": {
        "name": "JobTopGun",
        "hosts": ("jobtopgun.com",),
        "login_url": "https://www.jobtopgun.com/th/sign-in",
        "cookie_url": None,
        "auth_cookie": None,
    },
}

BROWSER_ARGS = dict(
    headless=False,
    viewport={"width": 1280, "height": 900},
    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
)

# Chromium locks a profile folder, so one window per user at a time (sign-in or auto-apply).
_locks: dict = {}
_locks_guard = threading.Lock()


def profile_lock(user_key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(user_key, threading.Lock())


def clear_stale_lock(path: str) -> bool:
    """Removes a lock Chrome left in a profile folder when it didn't close cleanly, e.g. when the
    container was rebuilt mid-session. Chrome then refuses the profile ("in use by another Chromium
    process on another computer"). Callers hold profile_lock, so only a lock naming another computer
    or a process that's gone is removed. Returns True when one was."""
    lock = os.path.join(path, "SingletonLock")
    if not os.path.islink(lock):
        return False
    host, _, pid = os.readlink(lock).rpartition("-")
    if host == socket.gethostname() and pid.isdigit():
        try:
            os.kill(int(pid), 0)
            return False      # that Chrome is still running here
        except ProcessLookupError:
            pass
        except PermissionError:
            return False
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        try:
            os.unlink(os.path.join(path, name))
        except FileNotFoundError:
            pass
    print(f"Removed a stale browser lock in {path}")
    return True


def profile_dir(user_key: str) -> str:
    """user_key is the agent's user id string, e.g. "user_3"."""
    path = os.path.join(PROFILE_ROOT, user_key)
    os.makedirs(path, exist_ok=True)
    return path


def board_for_url(url: str):
    """Returns the board key for a job link, or None for sites that need no sign-in."""
    host = (urlparse(url or "").hostname or "").lower()
    for key, board in BOARDS.items():
        if any(host == h or host.endswith("." + h) for h in board["hosts"]):
            return key
    return None


def _state_path(user_key: str) -> str:
    return os.path.join(profile_dir(user_key), STATE_FILE)


def load_state(user_key: str) -> dict:
    try:
        with open(_state_path(user_key), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def set_signed_in(user_key: str, board: str, signed_in: bool, verified: bool = False) -> dict:
    state = load_state(user_key)
    state[board] = {
        "signed_in": bool(signed_in),
        "verified": bool(verified),
        "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    with open(_state_path(user_key), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    return state[board]


def status(user_key: str) -> list:
    """Sign-in status of every board, for the UI."""
    state = load_state(user_key)
    out = []
    for key, board in BOARDS.items():
        s = state.get(key, {})
        out.append({
            "key": key,
            "name": board["name"],
            "hosts": list(board["hosts"]),
            "signed_in": bool(s.get("signed_in")),
            "verified": bool(s.get("verified")),
            "updated_at": s.get("updated_at"),
            "can_verify": board["auth_cookie"] is not None,
        })
    return out


def missing_sign_ins(user_key: str, job_links: list) -> list:
    """Boards the given jobs are on that this user hasn't signed in to yet."""
    state = load_state(user_key)
    needed = []
    for link in job_links:
        key = board_for_url(link)
        if key and key not in needed and not state.get(key, {}).get("signed_in"):
            needed.append(key)
    return needed


def _has_auth_cookie(context, board: dict) -> bool:
    cookies = context.cookies([board["cookie_url"]])
    return any(c["name"] == board["auth_cookie"] and c.get("value") for c in cookies)


def _past_sign_in(url: str, board: dict) -> bool:
    """True when url is one of the board's own pages other than its sign-in pages."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if not any(host == h or host.endswith("." + h) for h in board["hosts"]):
        return False
    return not any(parsed.path.startswith(p) for p in board.get("login_paths", ()))


def _signed_in_now(context, url: str, board: dict) -> bool:
    return _past_sign_in(url, board) and _has_auth_cookie(context, board)


# Sign-in windows may only go to the board itself and the usual "Sign in with ..." providers.
SIGN_IN_PROVIDERS = ("accounts.google.com", "google.com", "google.co.th", "facebook.com", "appleid.apple.com",
                     "apple.com", "login.microsoftonline.com", "login.live.com", "microsoft.com")


def _open_page(context):
    """The newest tab that's still open, or None when every window is closed. "Sign in with
    Google" and the like open a popup that closes itself when it's done."""
    for page in reversed(context.pages):
        if not page.is_closed():
            return page
    return None


def _host_allowed(url: str, hosts: tuple) -> bool:
    parsed = urlparse(url or "")
    if parsed.scheme in ("about", "data", "blob"):
        return True
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and any(host == h or host.endswith("." + h) for h in hosts)


def _keep_on_board(context, board: dict) -> None:
    """Blocks top-level navigations away from the board and its sign-in providers."""
    allowed = tuple(board["hosts"]) + SIGN_IN_PROVIDERS

    def top_level(request) -> bool:
        try:
            return request.frame.parent_frame is None
        except Exception:
            # The first page of a new window ("Sign in with Google" opens a popup) arrives before
            # Playwright knows the window's frame. A new window is top-level.
            return True

    def guard(route, request):
        if request.is_navigation_request() and top_level(request) and not _host_allowed(request.url, allowed):
            route.abort("blockedbyclient")
        else:
            route.continue_()

    context.route("**/*", guard)


def open_sign_in_window(user_key: str, board_key: str, finish: threading.Event | None = None) -> dict:
    """
    Opens a visible browser on the user's own profile at the board's sign-in page and
    blocks until the user closes it, sets `finish` ("I'm done" in the web app), or, for
    verifiable boards, until the sign-in is seen.

    In Docker the window is on the user's private virtual screen (tools/screens.py).

    Returns {"board", "signed_in": True | False | None}; None means "can't tell, ask the user".
    """
    from playwright.sync_api import sync_playwright

    from tools import screens

    board = BOARDS[board_key]
    lock = profile_lock(user_key)
    if not lock.acquire(blocking=False):
        raise RuntimeError("A browser window for your account is already open. Finish there first.")
    try:
        with screens.session(user_key, f"Sign in to {board['name']}") as screen, sync_playwright() as p:
            clear_stale_lock(profile_dir(user_key))
            context = p.chromium.launch_persistent_context(
                user_data_dir=profile_dir(user_key), **screens.launch_args(BROWSER_ARGS, screen))
            if screen is not None:
                _keep_on_board(context, board)
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(board["login_url"], wait_until="domcontentloaded")

            signed_in = None if board["auth_cookie"] is None else False
            deadline = time.monotonic() + LOGIN_WINDOW_TIMEOUT_S
            seen_at = None
            last_url = page.url
            while time.monotonic() < deadline:
                try:
                    if finish is not None and finish.is_set():
                        break
                    current = _open_page(context)
                    if current is None:
                        break  # the user closed every window
                    last_url = current.url
                    if board["auth_cookie"] is not None and _signed_in_now(context, last_url, board):
                        signed_in = True
                        # Give the site a moment to finish its redirects, then close for the user.
                        seen_at = seen_at or time.monotonic()
                        if time.monotonic() - seen_at > 3:
                            break
                except Exception as e:
                    print(f"Sign-in window for {board['name']} ended: {e}")
                    break  # the browser itself went away
                try:
                    current.wait_for_timeout(1000)
                except Exception:
                    # That tab closed while we waited, e.g. a "Sign in with Google" popup finishing.
                    # The sign-in carries on in the board's own tab.
                    time.sleep(0.2)
            if board["auth_cookie"] is not None and not signed_in:
                try:
                    signed_in = _signed_in_now(context, last_url, board)
                except Exception:
                    pass
            try:
                context.close()
            except Exception:
                pass
    finally:
        lock.release()

    if signed_in is not None:
        set_signed_in(user_key, board_key, signed_in, verified=True)
    return {"board": board_key, "signed_in": signed_in}


if __name__ == "__main__":
    # Manual use: python tools/job_boards.py user_1 linkedin
    import sys
    if len(sys.argv) != 3 or sys.argv[2] not in BOARDS:
        print(f"Usage: python tools/job_boards.py <user_key, e.g. user_1> <{'|'.join(BOARDS)}>")
        sys.exit(1)
    result = open_sign_in_window(sys.argv[1], sys.argv[2])
    if result["signed_in"] is None:
        set_signed_in(sys.argv[1], sys.argv[2], True)
        result["signed_in"] = True
    print(result)
