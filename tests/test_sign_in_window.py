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
                 "cookie_url": server.base, "auth_cookie": "board_session"}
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
