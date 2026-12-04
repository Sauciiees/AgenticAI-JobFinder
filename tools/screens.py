"""
Private virtual screens for browser windows
===========================================
In Docker (VIRTUAL_SCREENS=true) every user's visible browser windows (job-board sign-in and
auto-apply) run on a virtual screen of their own: an Xvfb display plus an x11vnc server that
listens on this container's loopback only. The web app shows that screen to its owner, and only
to them, through the /api/browser-view/ws websocket (server.py), which bridges to the VNC port.

At most MAX_BROWSER_SCREENS users can have a browser open at once; the next one is told to wait.

Without virtual screens (running straight on your own computer) the windows open on the desktop
and nothing here is used.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import config

WIDTH, HEIGHT = 1280, 900
FIRST_DISPLAY = 100   # :100, :101, ... (Docker's own display numbers stay free)
FIRST_VNC_PORT = 5910


class ScreensBusy(RuntimeError):
    """Every virtual screen is in use by other users."""


@dataclass
class Screen:
    slot: int
    user_key: str
    purpose: str
    display_num: int = 0
    vnc_port: int = 0
    procs: list[subprocess.Popen] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)

    @property
    def display(self) -> str:
        return f":{self.display_num}"


_screens: dict[str, Screen] = {}  # user_key -> their screen
_guard = threading.Lock()


def enabled() -> bool:
    return config.VIRTUAL_SCREENS


def get(user_key: str) -> Screen | None:
    with _guard:
        return _screens.get(user_key)


def in_use() -> int:
    with _guard:
        return len(_screens)


def _wait_for(check, timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.1)
    raise RuntimeError(f"{what} didn't start")


def _port_open(port: int) -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _display_free(n: int) -> bool:
    """False while another X server holds display :n. A lock left by a crashed run is removed."""
    lock = f"/tmp/.X{n}-lock"
    try:
        with open(lock) as f:
            pid = int(f.read().strip() or 0)
    except (OSError, ValueError):
        pid = 0
    if pid:
        try:
            os.kill(pid, 0)
            return False  # that X server is still running
        except ProcessLookupError:
            pass
        except PermissionError:
            return False
    for stale in (lock, f"/tmp/.X11-unix/X{n}"):
        try:
            os.remove(stale)
        except OSError:
            pass
    return True


def _start(screen: Screen) -> None:
    # Each slot tries its own display and port first, then skips past any another process holds.
    n = FIRST_DISPLAY + screen.slot
    while not _display_free(n):
        n += 16
        if n > FIRST_DISPLAY + 400:
            raise RuntimeError("No free virtual display")
    screen.display_num = n
    port = FIRST_VNC_PORT + screen.slot
    while _port_open(port):
        port += 16
    screen.vnc_port = port
    xvfb = subprocess.Popen(["Xvfb", screen.display, "-screen", "0", f"{WIDTH}x{HEIGHT}x24", "-nolisten", "tcp"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    screen.procs.append(xvfb)
    _wait_for(lambda: os.path.exists(f"/tmp/.X11-unix/X{n}") or xvfb.poll() is not None, 10, "The virtual screen")
    if xvfb.poll() is not None:
        raise RuntimeError("The virtual screen didn't start")
    # -localhost: only this container can connect; the websocket bridge checks who the user is.
    vnc = subprocess.Popen(["x11vnc", "-display", screen.display, "-localhost", "-rfbport", str(screen.vnc_port),
                            "-forever", "-shared", "-nopw", "-quiet", "-noxdamage"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    screen.procs.append(vnc)
    _wait_for(lambda: _port_open(screen.vnc_port) or vnc.poll() is not None, 10, "The screen sharing")
    if vnc.poll() is not None:
        raise RuntimeError("The screen sharing didn't start")


def _stop(screen: Screen) -> None:
    for proc in reversed(screen.procs):
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def acquire(user_key: str, purpose: str) -> Screen:
    """Starts a private screen for this user. Raises ScreensBusy when all screens are taken."""
    if not shutil.which("Xvfb") or not shutil.which("x11vnc"):
        raise RuntimeError("Xvfb and x11vnc are needed for virtual screens (they're in the Docker image).")
    with _guard:
        if user_key in _screens:
            raise RuntimeError("A browser window for your account is already open. Finish there first.")
        taken = {s.slot for s in _screens.values()}
        free = [i for i in range(max(config.MAX_BROWSER_SCREENS, 0)) if i not in taken]
        if not free:
            raise ScreensBusy("All browser windows are in use by other people right now. Please try again in a few minutes.")
        screen = Screen(slot=free[0], user_key=user_key, purpose=purpose)
        _screens[user_key] = screen  # reserve the slot before the slow start
    try:
        _start(screen)
    except Exception:
        _stop(screen)
        with _guard:
            _screens.pop(user_key, None)
        raise
    return screen


def release(user_key: str) -> None:
    with _guard:
        screen = _screens.pop(user_key, None)
    if screen:
        _stop(screen)


@contextmanager
def session(user_key: str, purpose: str) -> Iterator[Screen | None]:
    """A private screen for the duration of the block, or None when virtual screens are off."""
    if not enabled():
        yield None
        return
    screen = acquire(user_key, purpose)
    try:
        yield screen
    finally:
        release(user_key)


def browser_launch_options(screen: Screen | None) -> dict:
    """Extra Playwright launch options for a window on this screen.

    The browser gets a minimal environment: the server's own (API keys, database URL) never reaches
    a process that other people's clicks control. The Docker image's browser policy
    (docker/chromium-policy.json) also blocks file://, chrome:// pages and downloads.
    """
    if screen is None:
        return {}
    env = {"DISPLAY": screen.display, "HOME": os.environ.get("HOME", "/tmp"),
           "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": os.environ.get("LANG", "C.UTF-8")}
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    return {"env": env, "extra_args": [f"--window-size={WIDTH},{HEIGHT}", "--window-position=0,0"]}


def launch_args(base: dict, screen: Screen | None) -> dict:
    """Merges browser_launch_options into a launch_persistent_context kwargs dict."""
    opts = browser_launch_options(screen)
    if not opts:
        return dict(base)
    merged = dict(base)
    merged["args"] = list(base.get("args", [])) + opts["extra_args"]
    merged["env"] = opts["env"]
    return merged
