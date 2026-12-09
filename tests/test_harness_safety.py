"""Harness step 1: the rule guard between the model and the browser, model retries, the user's
Stop button, the owner's off switch, never applying twice, and the record kept of each run."""

import pytest

import config
import run_control
from database import SessionLocal
from tests.test_demo_flow import FAKE_JOBS, _guest, fake_agent  # noqa: F401  (fixture)
from tests.test_public_automation import _paused_for_review, _wait, public_automation  # noqa: F401
from tools import apply_guard

# --- rule guard -----------------------------------------------------------------------------------


@pytest.mark.parametrize("action", [
    {"action": "click", "point": [500, 500], "target": "Next"},
    {"action": "type", "point": [10, 990], "target": "Email", "value": "a@b.c"},
    {"action": "type", "point": [10, 10], "target": "Expected pay", "value": "30000"},
    {"action": "scroll_down"},
    {"action": "done"},
])
def test_guard_allows_normal_actions(action):
    assert apply_guard.check_action(action) == ""


@pytest.mark.parametrize("action,why", [
    ({"action": "submit_everything"}, "Unknown action"),
    ({"action": "click"}, "needs \"point\""),
    ({"action": "click", "point": [500, 1500]}, "inside the screenshot"),
    ({"action": "click", "point": [True, 4]}, "needs \"point\""),
    ({"action": "type", "point": [1, 1], "value": ""}, "needs a \"value\""),
    ({"action": "type", "point": [1, 1], "value": "x" * 3000}, "too long"),
    ({"action": "click", "point": [1, 1], "target": "Pay registration fee"}, "Payments are not allowed"),
    ({"action": "click", "point": [1, 1], "target": "Checkout"}, "Payments are not allowed"),
    ({"action": "type", "point": [1, 1], "target": "Card number", "value": "4111"}, "card or bank"),
])
def test_guard_refuses_bad_actions(action, why):
    assert why in apply_guard.check_action(action)


@pytest.mark.parametrize("url,blocked", [
    ("https://www.linkedin.com/jobs/view/123", False),
    ("https://careers.acme.com/apply?id=7", False),
    ("about:blank", False),
    ("https://www.paypal.com/checkoutnow?token=1", True),
    ("https://checkout.stripe.com/c/pay/cs_1", True),
    ("https://jobs.example.com/payment/fee", True),
    ("https://jobs.example.com/checkout", True),
    ("mailto:hr@acme.com", True),
    ("tel:+6620000000", True),
    ("intent://scan/#Intent;scheme=zxing;end", True),
])
def test_blocked_urls(url, blocked):
    assert bool(apply_guard.blocked_url(url)) is blocked


# --- model retries --------------------------------------------------------------------------------

class Flaky(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


def test_model_call_retries_transient_errors(monkeypatch):
    import tools.auto_apply_agent as agent

    monkeypatch.setattr(agent, "RETRY_WAITS", (0, 0, 0))
    replies = iter([Flaky(429), Flaky(503), '{"action": "done"}'])

    def call():
        r = next(replies)
        if isinstance(r, Exception):
            raise r
        return r

    assert agent._ask_model(call) == ('{"action": "done"}', 3)


def test_model_call_gives_up_and_stops_the_run(monkeypatch):
    import tools.auto_apply_agent as agent

    monkeypatch.setattr(agent, "RETRY_WAITS", (0, 0, 0))
    calls = []

    def down():
        calls.append(1)
        raise Flaky(503)

    with pytest.raises(agent.ModelUnavailable):
        agent._ask_model(down)
    assert len(calls) == 4  # the first try and three retries

    def bad_key():
        calls.append(1)
        raise Flaky(403)

    calls.clear()
    with pytest.raises(agent.ModelUnavailable):
        agent._ask_model(bad_key)
    assert len(calls) == 1  # a retry can't fix a bad key


# --- stopping a run -------------------------------------------------------------------------------

def _fake_apply_each(monkeypatch, outcomes):
    """Runs the real _apply_each with auto_apply_to_job faked: each job gets the next outcome."""
    import tools.auto_apply_agent as agent
    from tools import job_boards

    monkeypatch.setattr(job_boards, "load_state", lambda user_key: {})
    monkeypatch.setattr(job_boards, "board_for_url", lambda url: None)
    monkeypatch.setattr(job_boards, "profile_dir", lambda user_key: "/tmp/none")
    seen = []

    def fake_job(job, should_stop=None, **kw):
        seen.append(job["link"])
        status = outcomes[len(seen) - 1]
        if callable(status):
            status = status()
        return {"success": status == "submitted", "final_status": status, "steps_taken": 3, "action_log": []}

    monkeypatch.setattr(agent, "auto_apply_to_job", fake_job)
    return agent, seen


JOBS = [{"title": f"Job {i}", "company": "Acme", "link": f"https://acme.com/jobs/{i}"} for i in range(3)]


def test_stop_button_stops_after_the_current_job(monkeypatch):
    def submit_then_stop():
        run_control.request_stop("user_42")
        return "submitted"

    agent, seen = _fake_apply_each(monkeypatch, [submit_then_stop, "submitted", "submitted"])
    run_control.begin("user_42")
    try:
        results = agent._apply_each(JOBS, {}, "", None, "user_42", model=object())
    finally:
        run_control.end("user_42")
    assert len(seen) == 1
    assert [r["final_status"] for r in results] == ["submitted", "not_started", "not_started"]
    assert results[1]["stop_reason"] == "stopped"


def test_ai_outage_leaves_the_other_jobs_untouched(monkeypatch):
    agent, seen = _fake_apply_each(monkeypatch, ["submitted", "ai_unavailable", "submitted"])
    results = agent._apply_each(JOBS, {}, "", None, "user_43", model=object())
    assert len(seen) == 2
    assert [r["final_status"] for r in results] == ["submitted", "ai_unavailable", "not_started"]


def test_stop_endpoint_needs_a_running_run(client, make_user):
    _, _, headers = make_user()
    assert client.post("/api/job-finder/apply-stop", headers=headers).status_code == 404
    me = client.get("/api/me", headers=headers).json()
    run_control.begin(f"user_{me['user_id']}")
    try:
        assert client.post("/api/job-finder/apply-stop", headers=headers).json() == {"status": "stopping"}
        assert run_control.stop_reason(f"user_{me['user_id']}") == "stopped"
    finally:
        run_control.end(f"user_{me['user_id']}")


# --- the owner's off switch -----------------------------------------------------------------------

@pytest.fixture
def owner(client, make_user, monkeypatch):
    username, _, headers = make_user()
    monkeypatch.setattr(config, "OWNER_USERNAMES", {username.lower()})
    yield headers
    run_control.set_paused(False)


def test_only_the_owner_sees_the_switch(client, make_user, owner):
    _, _, someone = make_user()
    assert client.get("/api/admin/auto-apply", headers=someone).status_code == 404
    assert client.put("/api/admin/auto-apply", json={"paused": True}, headers=someone).status_code == 404
    assert client.get("/api/me", headers=someone).json()["is_owner"] is False
    assert client.get("/api/me", headers=owner).json()["is_owner"] is True


def test_off_switch_gives_everyone_the_dry_run(client, make_user, fake_agent, public_automation, owner, monkeypatch):  # noqa: F811
    import agent.graph as graph

    monkeypatch.setattr(graph, "auto_apply_node", lambda state: pytest.fail("auto-apply is paused"))
    assert client.put("/api/admin/auto-apply", json={"paused": True}, headers=owner).json()["paused"] is True
    assert client.get("/api/config").json()["automation_paused"] is True
    assert run_control.stop_reason("user_99") == "paused_by_owner"  # runs going stop at their next step

    _, _, headers = make_user()
    sid = _paused_for_review(client, headers)
    res = client.post("/api/job-finder/resume", json={"session_id": sid, "feedback": "approve", "jobs": FAKE_JOBS},
                      headers=headers)
    assert res.json()["status"] == "completed"
    assert {a["status"] for a in client.get("/api/applications", headers=headers).json()} == {"Dry run (not submitted)"}


def test_off_switch_is_ignored_by_the_local_build(owner, monkeypatch):
    monkeypatch.setattr(config, "IS_PRODUCTION", False)
    run_control.set_paused(True)
    assert run_control.stop_reason("user_99") == ""


# --- never apply twice, and the run record ----------------------------------------------------------

def _user_key(client, headers):
    return f"user_{client.get('/api/me', headers=headers).json()['user_id']}"


def test_already_applied_jobs_are_skipped_and_reported(client, make_user, monkeypatch):
    import agent.nodes as nodes
    import tools.auto_apply_agent as aaa
    from models import AgentRun, Application

    _, _, headers = make_user()
    key = _user_key(client, headers)
    uid = int(key.split("_")[1])
    with SessionLocal() as db:
        db.add(Application(user_id=uid, job_title="Data Analyst", company="Acme",
                           job_link="https://www.acme.com/jobs/1?utm_source=x", status="Applied"))
        db.add(Application(user_id=uid, job_title="BI Analyst", company="Beta", status="Failed (stuck)"))
        db.commit()

    sent = []

    def fake_jobs(jobs, **kw):
        sent.extend(j["title"] for j in jobs)
        return [{"job": j, "success": True, "final_status": "submitted", "steps_taken": 4, "model_calls": 5,
                 "seconds": 12.0} for j in jobs]

    monkeypatch.setattr(nodes, "_local_cv_path", lambda user_id: None)
    monkeypatch.setattr(aaa, "auto_apply_to_jobs", fake_jobs)
    jobs = [
        {"title": "Senior Data Analyst", "company": "Acme", "link": "https://acme.com/jobs/1/"},  # same link
        {"title": "BI Analyst", "company": "Beta", "link": "https://beta.com/2"},                 # failed before: retry
        {"title": "ML Engineer", "company": "Gamma", "link": "https://gamma.com/3"},
        {"title": "ML Engineer", "company": "Gamma", "link": "https://gamma.com/3?ref=feed"},    # same job twice
    ]
    out = nodes.auto_apply_node({"scored_jobs": jobs, "structured_profile": {}, "user_id": key, "session_id": "s1"})

    assert sent == ["BI Analyst", "ML Engineer"]
    statuses = [r["final_status"] for r in out["application_results"]]
    assert statuses.count("already_applied") == 2 and statuses.count("submitted") == 2
    message = out["messages"][0].content
    assert "2 of 4 applications submitted" in message
    assert "Skipped, already applied: Senior Data Analyst at Acme (on " in message
    assert "ML Engineer at Gamma (earlier in this run)" in message

    with SessionLocal() as db:
        run = db.query(AgentRun).filter(AgentRun.user_id == uid).one()
    assert run.session_id == "s1" and run.stop_reason == "completed" and run.model_calls == 10
    assert run.model == config.VISION_MODEL and run.prompt_version == aaa.PROMPT_VERSION
    assert [j["title"] for j in run.jobs] == ["BI Analyst", "ML Engineer"]


def test_run_record_names_why_it_stopped(client, make_user, monkeypatch):
    import agent.nodes as nodes
    import tools.auto_apply_agent as aaa
    from models import AgentRun

    _, _, headers = make_user()
    key = _user_key(client, headers)
    monkeypatch.setattr(nodes, "_local_cv_path", lambda user_id: None)
    monkeypatch.setattr(aaa, "auto_apply_to_jobs", lambda jobs, **kw: [
        {"job": jobs[0], "success": False, "final_status": "stopped", "steps_taken": 2},
        {"job": jobs[1], "success": False, "final_status": "not_started", "stop_reason": "stopped"}])
    out = nodes.auto_apply_node({"scored_jobs": FAKE_JOBS, "structured_profile": {}, "user_id": key})
    assert "You stopped the run." in out["messages"][0].content
    assert "Not started: BI Analyst" in out["messages"][0].content
    with SessionLocal() as db:
        run = db.query(AgentRun).filter(AgentRun.user_id == int(key.split("_")[1])).one()
    assert run.stop_reason == "stopped"


def test_duplicates_are_not_logged_again(client, make_user, fake_agent, public_automation, monkeypatch):  # noqa: F811
    import agent.graph as graph

    def fake_apply(state):
        return {"application_results": [
            {"title": "Data Analyst", "company": FAKE_JOBS[0]["company"], "final_status": "already_applied"},
            {"title": "BI Analyst", "company": FAKE_JOBS[1]["company"], "final_status": "submitted"}]}

    monkeypatch.setattr(graph, "auto_apply_node", fake_apply)
    _, _, headers = make_user()
    sid = _paused_for_review(client, headers)
    me = client.get("/api/me", headers=headers).json()
    from tools import job_boards
    for board in ("linkedin", "jobsdb"):
        job_boards.set_signed_in(f"user_{me['user_id']}", board, True)
    client.post("/api/job-finder/resume", json={"session_id": sid, "feedback": "approve", "jobs": FAKE_JOBS},
                headers=headers)
    body = _wait(client, f"/api/job-finder/apply-status/{sid}", headers)
    assert body["result"]["already_applied"] == 1 and body["result"]["submitted"] == 1
    apps = client.get("/api/applications", headers=headers).json()
    assert [a["job_title"] for a in apps] == ["BI Analyst"]


def test_a_stalled_model_call_times_out_instead_of_hanging_the_run(monkeypatch):
    """A Gemini call that never answered used to hang auto-apply on one step for good."""
    import socket
    import threading
    import time

    from tools import auto_apply_agent as agent

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    held = []
    threading.Thread(target=lambda: [held.append(server.accept()) for _ in range(8)], daemon=True).start()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.getsockname()[1]}")
    monkeypatch.setenv("GOOGLE_API_KEY", "test")
    monkeypatch.setattr(agent.config, "MODEL_TIMEOUT_S", 1)
    monkeypatch.setattr(agent, "RETRY_WAITS", (0.1,))

    model = agent.GeminiModel()
    started = time.monotonic()
    with pytest.raises(agent.ModelUnavailable):
        agent._ask_model(lambda: model.look(b"\x89PNG", "next step?"))
    assert time.monotonic() - started < 10     # two tries of about a second, not forever
    assert len(held) == 2                       # it really asked twice
    server.close()
