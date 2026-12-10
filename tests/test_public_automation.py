"""Real auto-apply on the public site: the browser build running in production mode behind the
Worker. Job-board sign-in and auto-apply run as background tasks, guests get the dry run, each
user only ever reaches their own browser screen, and the tunnel address is shared through the
database."""

import time

import pytest
from starlette.websockets import WebSocketDisconnect

import background
import config
import tunnel
from tests.test_demo_flow import FAKE_JOBS, _csrf, _guest, fake_agent  # noqa: F401  (fixture)


@pytest.fixture
def public_automation(monkeypatch, tmp_path):
    """The browser build as the public site's auto-apply server, with browsers faked out."""
    from tools import job_boards

    monkeypatch.setattr(config, "ENABLE_BROWSER_AUTOMATION", True)
    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(job_boards, "PROFILE_ROOT", str(tmp_path / "profiles"))
    yield job_boards


def _wait(client, path, headers, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(path, headers=headers).json()
        if body.get("state") != "running":
            return body
        time.sleep(0.05)
    raise AssertionError(f"{path} still running")


def test_config_reports_public_automation(client, public_automation):
    body = client.get("/api/config").json()
    assert body["automation"] is True
    assert body["automation_needs_account"] is True


def test_guests_cant_use_job_boards(client, public_automation):
    _guest(client)
    res = client.get("/api/job-boards")
    assert res.status_code == 403 and "account" in res.json()["detail"]
    res = client.post("/api/job-boards/linkedin/sign-in", headers=_csrf(client))
    assert res.status_code == 403


def test_sign_in_runs_in_background_until_user_is_done(client, make_user, public_automation, monkeypatch):
    job_boards = public_automation
    opened = {}

    def fake_window(user_key, board_key, finish=None):
        opened["user"] = user_key
        assert finish is not None and finish.wait(5), "the web app's 'I've signed in' should close the window"
        return {"board": board_key, "signed_in": None}

    monkeypatch.setattr(job_boards, "open_sign_in_window", fake_window)
    _, _, headers = make_user()

    res = client.post("/api/job-boards/jobsdb/sign-in", headers=headers)
    assert res.status_code == 202 and res.json()["state"] == "running"
    # A second window for the same account is refused while the first is open.
    assert client.post("/api/job-boards/jobbkk/sign-in", headers=headers).status_code == 409
    assert client.get("/api/job-boards/jobsdb/sign-in", headers=headers).json()["state"] == "running"

    assert client.post("/api/job-boards/jobsdb/sign-in/done", headers=headers).status_code == 200
    body = _wait(client, "/api/job-boards/jobsdb/sign-in", headers)
    assert body == {"state": "done", "result": {"board": "jobsdb", "signed_in": None}, "error": None, "progress": ""}
    assert opened["user"].startswith("user_")


def test_sign_in_errors_reach_the_user(client, make_user, public_automation, monkeypatch):
    def broken(user_key, board_key, finish=None):
        raise RuntimeError("All browser windows are in use by other people right now.")

    monkeypatch.setattr(public_automation, "open_sign_in_window", broken)
    _, _, headers = make_user()
    client.post("/api/job-boards/linkedin/sign-in", headers=headers)
    body = _wait(client, "/api/job-boards/linkedin/sign-in", headers)
    assert body["state"] == "error" and "in use" in body["error"]


def test_users_only_see_their_own_sign_in(client, make_user, public_automation, monkeypatch):
    monkeypatch.setattr(public_automation, "open_sign_in_window",
                        lambda u, b, finish=None: {"board": b, "signed_in": True})
    _, _, alice = make_user()
    _, _, bob = make_user()
    client.post("/api/job-boards/linkedin/sign-in", headers=alice)
    _wait(client, "/api/job-boards/linkedin/sign-in", alice)
    assert client.get("/api/job-boards/linkedin/sign-in", headers=bob).status_code == 404


def _paused_for_review(client, headers):
    sid = client.post("/api/chat-sessions", json={"title": "New Chat"}, headers=headers).json()["session_id"]
    assert client.post("/api/job-finder/start", json={"session_id": sid, "query": "find data analyst jobs"},
                       headers=headers).status_code == 200
    res = client.post("/api/job-finder/select-jobs", json={"session_id": sid, "selected_indices": [0, 1]},
                      headers=headers)
    assert res.json()["status"] == "paused_for_review"
    return sid


def test_real_auto_apply_runs_in_background(client, make_user, fake_agent, public_automation, monkeypatch):  # noqa: F811
    import agent.graph as graph

    job_boards = public_automation
    applied = {}

    def fake_apply(state):
        applied["jobs"] = [j["title"] for j in state["scored_jobs"]]
        return {"application_results": [
            {"title": j["title"], "company": j["company"], "final_status": "submitted", "success": True}
            for j in state["scored_jobs"]]}

    monkeypatch.setattr(graph, "auto_apply_node", fake_apply)
    _, _, headers = make_user()
    sid = _paused_for_review(client, headers)

    # Not signed in to the boards yet: refused, naming them.
    res = client.post("/api/job-finder/resume", json={"session_id": sid, "feedback": "approve", "jobs": FAKE_JOBS},
                      headers=headers)
    assert res.status_code == 409 and set(res.json()["detail"]["boards"]) == {"linkedin", "jobsdb"}

    me = client.get("/api/me", headers=headers).json()
    for board in ("linkedin", "jobsdb"):
        job_boards.set_signed_in(f"user_{me['user_id']}", board, True)

    res = client.post("/api/job-finder/resume", json={"session_id": sid, "feedback": "approve", "jobs": FAKE_JOBS},
                      headers=headers)
    assert res.status_code == 200 and res.json()["status"] == "running"
    body = _wait(client, f"/api/job-finder/apply-status/{sid}", headers)
    assert body["state"] == "done", body
    assert body["result"] == {"submitted": 2, "total": 2, "already_applied": 0, "stopped": None}
    assert applied["jobs"] == ["Data Analyst", "BI Analyst"]
    apps = client.get("/api/applications", headers=headers).json()
    assert sum(a["status"] == "Applied" for a in apps) == 2


def test_guests_get_the_dry_run_on_the_public_site(client, fake_agent, public_automation, monkeypatch):  # noqa: F811
    import agent.graph as graph

    monkeypatch.setattr(graph, "auto_apply_node", lambda state: pytest.fail("guests must not auto-apply for real"))
    _guest(client)
    sid = _paused_for_review(client, _csrf(client))
    res = client.post("/api/job-finder/resume", json={"session_id": sid, "feedback": "approve", "jobs": FAKE_JOBS},
                      headers=_csrf(client))
    assert res.status_code == 200 and res.json()["status"] == "completed"
    apps = client.get("/api/applications").json()
    assert sum(a["status"] == "Dry run (not submitted)" for a in apps) == 2


def test_quotas_apply_on_the_public_site_even_with_a_browser(client, fake_agent, public_automation, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "USER_DAILY_AGENT_RUNS", 0)
    _guest(client)
    sid = client.post("/api/chat-sessions", json={"title": "x"}, headers=_csrf(client)).json()["session_id"]
    res = client.post("/api/job-finder/start", json={"session_id": sid, "query": "hi"}, headers=_csrf(client))
    assert res.status_code == 429


def test_apply_run_is_capped_on_the_public_site(monkeypatch):
    import agent.nodes as nodes
    import tools.auto_apply_agent as aaa

    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "MAX_APPLY_JOBS_PER_RUN", 1)
    monkeypatch.setattr(nodes, "_local_cv_path", lambda user_id: None)
    monkeypatch.setattr(aaa, "auto_apply_to_jobs", lambda jobs, **kw: [
        {"job": j, "success": True, "final_status": "submitted"} for j in jobs])
    out = nodes.auto_apply_node({"scored_jobs": FAKE_JOBS, "structured_profile": {}, "user_id": "user_1"})
    assert [r["final_status"] for r in out["application_results"]] == ["submitted", "skipped_limit"]



def test_owner_runs_are_not_capped(monkeypatch):
    import agent.nodes as nodes
    import tools.auto_apply_agent as aaa

    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "MAX_APPLY_JOBS_PER_RUN", 1)
    monkeypatch.setattr(nodes, "_is_owner", lambda user_id: True)
    monkeypatch.setattr(nodes, "_local_cv_path", lambda user_id: None)
    monkeypatch.setattr(aaa, "auto_apply_to_jobs", lambda jobs, **kw: [
        {"job": j, "success": True, "final_status": "submitted"} for j in jobs])
    out = nodes.auto_apply_node({"scored_jobs": FAKE_JOBS, "structured_profile": {}, "user_id": "user_1"})
    assert [r["final_status"] for r in out["application_results"]] == ["submitted", "submitted"]

# --- browser view -------------------------------------------------------------------------------------

def _ws(client, origin="https://testserver"):
    return client.websocket_connect("/api/browser-view/ws", headers={"origin": origin})


def test_browser_view_needs_a_signed_in_account(client, public_automation):
    with pytest.raises(WebSocketDisconnect) as e, _ws(client):
        pass
    assert e.value.code == 4401


def test_browser_view_rejects_other_sites(client, make_user, public_automation):
    _, _, headers = make_user()
    client.cookies.set(config.SESSION_COOKIE, headers["Authorization"].split()[1])
    with pytest.raises(WebSocketDisconnect) as e, _ws(client, origin="https://evil.example"):
        pass
    assert e.value.code == 4403


def test_browser_view_only_reaches_your_own_screen(client, make_user, public_automation, monkeypatch):
    from tools import screens

    _, _, alice = make_user()
    _, _, bob = make_user()
    alice_id = client.get("/api/me", headers=alice).json()["user_id"]
    # Alice has a window open; Bob connects and must not be put through to it.
    monkeypatch.setitem(screens._screens, f"user_{alice_id}",
                        screens.Screen(slot=0, user_key=f"user_{alice_id}", purpose="Sign in to LinkedIn",
                                       display_num=100, vnc_port=1))
    client.cookies.set(config.SESSION_COOKIE, bob["Authorization"].split()[1])
    with pytest.raises(WebSocketDisconnect) as e, _ws(client):
        pass
    assert e.value.code == 4404
    assert client.get("/api/browser-view/status", headers=bob).json()["active"] is False
    assert client.get("/api/browser-view/status", headers=alice).json()["purpose"] == "Sign in to LinkedIn"


def test_browser_view_requires_the_proxy_when_configured(client, make_user, public_automation, monkeypatch):
    monkeypatch.setattr(config, "PROXY_SHARED_SECRET", "proxy-secret-value")
    with pytest.raises(WebSocketDisconnect) as e, _ws(client):
        pass
    assert e.value.code == 4403


# --- tunnel address -----------------------------------------------------------------------------------

def test_tunnel_origin_is_shared_through_the_database(client, monkeypatch):
    monkeypatch.setattr(config, "PROXY_SHARED_SECRET", "proxy-secret-value")
    assert client.get("/internal/automation-origin").status_code == 404  # needs the Worker's secret
    tunnel.store_origin("https://calm-river-1234.trycloudflare.com")
    res = client.get("/internal/automation-origin", headers={"X-Proxy-Secret": "proxy-secret-value"})
    assert res.json() == {"origin": "https://calm-river-1234.trycloudflare.com"}


def test_quick_tunnel_origin_only_accepts_trycloudflare(monkeypatch):
    import httpx

    class Res:
        status_code = 200

        def __init__(self, host):
            self.host = host

        def json(self):
            return {"hostname": self.host}

    monkeypatch.setattr(httpx, "get", lambda url, timeout: Res("calm-river-1234.trycloudflare.com"))
    assert tunnel.quick_tunnel_origin("http://tunnel:2000") == "https://calm-river-1234.trycloudflare.com"
    monkeypatch.setattr(httpx, "get", lambda url, timeout: Res("evil.example.com"))
    assert tunnel.quick_tunnel_origin("http://tunnel:2000") is None


def test_background_task_reports_unexpected_errors_generically():
    def boom(task):
        raise ValueError("internal detail")

    task = background.start("test:boom", boom)
    deadline = time.monotonic() + 5
    while task.state == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert task.state == "error" and "internal detail" not in (task.error or "")
