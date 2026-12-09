"""The job-board sign-in window survives a "Sign in with Google" style popup closing itself.
Needs Playwright and Chromium (CI's "Agent practice forms" job); skipped without them."""

import threading

import pytest

pytest.importorskip("playwright")

from practice_forms import harness  # noqa: E402
from tools import job_boards  # noqa: E402


def test_sign_in_survives_a_provider_popup(tmp_path, monkeypatch):
    with harness.Server() as server:
        board = {"name": "Practice Board", "hosts": ("127.0.0.1",), "login_url": server.base + "board_login.html",
                 "cookie_url": server.base, "auth_cookie": "board_session", "login_paths": ("/board_login",)}
        monkeypatch.setitem(job_boards.BOARDS, "practice", board)
        monkeypatch.setattr(job_boards, "PROFILE_ROOT", str(tmp_path))
        monkeypatch.setattr(job_boards, "BROWSER_ARGS", {**job_boards.BROWSER_ARGS, "headless": True})
        monkeypatch.setattr(job_boards, "LOGIN_WINDOW_TIMEOUT_S", 30)

        # Press "Sign in with Google" the first time the window loop looks at the board's page,
        # like the user would.
        result = {}
        runner = threading.Thread(target=lambda: result.update(job_boards.open_sign_in_window("user_1", "practice")))
        original = job_boards._open_page
        clicked = []

        def open_page_and_click(context):
            page = original(context)
            if page is not None and not clicked and "board_login.html" in page.url:
                clicked.append(True)
                page.click("#google")
            return page

        monkeypatch.setattr(job_boards, "_open_page", open_page_and_click)
        runner.start()
        runner.join(40)
        assert not runner.is_alive()
        assert clicked and result == {"board": "practice", "signed_in": True}


def test_the_site_guard_lets_sign_in_popups_open_and_still_blocks_other_sites(tmp_path):
    """On the public site the sign-in browser only goes to the board and sign-in providers. A
    popup's first page arrives before Playwright knows its frame; the guard used to crash there,
    so "Sign in with Google" never opened."""
    from playwright.sync_api import sync_playwright

    with harness.Server() as server, sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(tmp_path / "profile"), headless=True)
        try:
            job_boards._keep_on_board(context, {"hosts": ("127.0.0.1",)})
            page = context.pages[0]
            page.goto(server.base + "board_login.html")

            with context.expect_page() as allowed:
                page.evaluate("window.open('board_login.html?popup=1', 'provider', 'width=480,height=560')")
            allowed.value.wait_for_load_state("domcontentloaded")
            assert allowed.value.url.endswith("board_login.html?popup=1")

            other = server.base.replace("127.0.0.1", "localhost") + "board_login.html"   # not the board
            with context.expect_page() as blocked:
                page.evaluate(f"window.open('{other}', 'elsewhere', 'width=480,height=560')")
            blocked.value.wait_for_timeout(1500)
            assert blocked.value.evaluate("document.title") != "Practice board: sign in"
        finally:
            context.close()


def test_a_left_over_cookie_does_not_count_while_still_on_the_login_page(tmp_path, monkeypatch):
    """A sign-in cookie from an earlier, unfinished attempt used to close the window at once
    ("signed in") while the board still showed its login page."""
    import time

    from playwright.sync_api import sync_playwright

    with harness.Server() as server:
        board = {"name": "Practice Board", "hosts": ("127.0.0.1",), "login_url": server.base + "board_login.html",
                 "cookie_url": server.base, "auth_cookie": "board_session", "login_paths": ("/board_login",)}
        monkeypatch.setitem(job_boards.BOARDS, "practice", board)
        monkeypatch.setattr(job_boards, "PROFILE_ROOT", str(tmp_path))
        monkeypatch.setattr(job_boards, "BROWSER_ARGS", {**job_boards.BROWSER_ARGS, "headless": True})
        with sync_playwright() as p:   # the stale cookie, left in the user's browser profile
            context = p.chromium.launch_persistent_context(job_boards.profile_dir("user_2"), headless=True)
            context.add_cookies([{"name": "board_session", "value": "old", "url": server.base,
                                  "expires": time.time() + 86400}])
            context.close()

        finish = threading.Event()
        threading.Timer(7, finish.set).start()   # the user gives up with "I'm done"
        started = time.monotonic()
        result = job_boards.open_sign_in_window("user_2", "practice", finish=finish)
        assert time.monotonic() - started >= 6.5          # the window waited for the user
        assert result == {"board": "practice", "signed_in": False}


def test_a_lock_left_by_an_old_container_does_not_block_the_browser(tmp_path, monkeypatch):
    """After a rebuild, Chrome's lock from the old container stayed in the saved profile and every
    sign-in failed with "The profile appears to be in use by another Chromium process"."""
    import os
    import socket

    with harness.Server() as server:
        board = {"name": "Practice Board", "hosts": ("127.0.0.1",), "login_url": server.base + "board_login.html",
                 "cookie_url": server.base, "auth_cookie": "board_session", "login_paths": ("/board_login",)}
        monkeypatch.setitem(job_boards.BOARDS, "practice", board)
        monkeypatch.setattr(job_boards, "PROFILE_ROOT", str(tmp_path))
        monkeypatch.setattr(job_boards, "BROWSER_ARGS", {**job_boards.BROWSER_ARGS, "headless": True})
        path = job_boards.profile_dir("user_3")

        os.symlink(f"{socket.gethostname()}-{os.getpid()}", os.path.join(path, "SingletonLock"))
        assert job_boards.clear_stale_lock(path) is False       # a Chrome that's still running here
        os.unlink(os.path.join(path, "SingletonLock"))

        os.symlink("5ffc870a6aa6-551", os.path.join(path, "SingletonLock"))   # the old container's
        os.symlink("12345", os.path.join(path, "SingletonCookie"))
        finish = threading.Event()
        threading.Timer(3, finish.set).start()
        assert job_boards.open_sign_in_window("user_3", "practice", finish=finish) == {
            "board": "practice", "signed_in": False}             # opened (no crash), user gave up
        assert not os.path.lexists(os.path.join(path, "SingletonCookie"))
