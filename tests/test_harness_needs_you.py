"""Harness steps 4-6: the "Agent needs you" card, saved answers, and the step log, screenshots and
Retry on the Applications page."""

import threading
import time

import pytest

import config
import run_control
import saved_answers
from database import SessionLocal
from tests.test_public_automation import _wait, public_automation  # noqa: F401


def _uid(client, headers):
    return client.get("/api/me", headers=headers).json()["user_id"]


# --- fact or writing ------------------------------------------------------------------------------

@pytest.mark.parametrize("question,model_kind,kind", [
    ("Expected monthly salary (THB)", "writing", "fact"),      # never drafted, whatever the model says
    ("Do you need visa sponsorship?", "", "fact"),
    ("Notice period", "writing", "fact"),
    ("Why do you want to work at Gamma?", "", "writing"),
    ("Tell us about yourself", "fact", "writing"),
    ("Cover letter", "writing", "writing"),
    ("Favourite colour", "", "fact"),                          # unsure: treated as a fact
])
def test_question_kind(question, model_kind, kind):
    assert saved_answers.question_kind(question, model_kind) == kind


def test_answers_are_reused_and_writing_ones_stay_with_their_company(client, make_user):
    _, _, headers = make_user()
    uid = _uid(client, headers)
    saved_answers.save(uid, "Expected monthly salary (THB) *", "35000", "Gamma", "fact", False)
    saved_answers.save(uid, "Why do you want to work here?", "Gamma's data team.", "Gamma", "writing", True)

    gamma = saved_answers.for_job(uid, "gamma ")
    assert saved_answers.find(gamma, "Expected monthly salary (THB)")["answer"] == "35000"
    assert saved_answers.find(gamma, "Why do you want to work here")["ai_written"] is True
    other = saved_answers.for_job(uid, "Delta")
    assert saved_answers.find(other, "Expected monthly salary (THB)") is not None   # facts are general
    assert saved_answers.find(other, "Why do you want to work here?") is None       # writing isn't

    rows = client.get("/api/answers", headers=headers).json()
    assert {r["question"] for r in rows} == {"Expected monthly salary (THB) *", "Why do you want to work here?"}
    why = next(r for r in rows if r["kind"] == "writing")
    assert why["company"] == "gamma" and why["ai_written"] is True
    assert client.put(f"/api/answers/{why['id']}", json={"answer": "My own words."}, headers=headers).status_code == 200
    why = next(r for r in client.get("/api/answers", headers=headers).json() if r["kind"] == "writing")
    assert why["answer"] == "My own words." and why["ai_written"] is False          # edited by you
    _, _, someone = make_user()
    assert client.delete(f"/api/answers/{why['id']}", headers=someone).status_code == 404
    assert client.delete(f"/api/answers/{why['id']}", headers=headers).status_code == 200
    assert len(client.get("/api/answers", headers=headers).json()) == 1


# --- the card -------------------------------------------------------------------------------------

def test_the_agent_waits_for_the_users_answer(client, make_user):
    _, _, headers = make_user()
    key = f"user_{_uid(client, headers)}"
    run_control.begin(key)
    got = {}
    waiting = threading.Thread(target=lambda: got.update(r=run_control.ask(
        key, "question", {"title": "BI Analyst", "company": "Gamma"},
        {"question": "Expected salary", "question_kind": "fact"}, timeout=10)))
    waiting.start()
    try:
        deadline = time.monotonic() + 5
        while run_control.pending(key) is None and time.monotonic() < deadline:
            time.sleep(0.02)
        card = run_control.pending(key)
        assert card["kind"] == "question" and card["question"] == "Expected salary" and card["job"]["company"] == "Gamma"
        assert 0 < card["seconds_left"] <= 10

        assert client.post("/api/job-finder/needs-you", json={"id": card["id"], "action": "answer", "answer": ""},
                           headers=headers).status_code == 400
        _, _, someone = make_user()
        assert client.post("/api/job-finder/needs-you", json={"id": card["id"], "action": "answer", "answer": "1"},
                           headers=someone).status_code == 409                       # not their card
        res = client.post("/api/job-finder/needs-you", json={"id": card["id"], "action": "answer", "answer": "35000"},
                          headers=headers)
        assert res.status_code == 200
        waiting.join(5)
        assert got["r"] == {"action": "answer", "answer": "35000"}
        assert run_control.pending(key) is None
    finally:
        run_control.end(key)


def test_nobody_answering_times_out_and_stop_ends_the_wait():
    run_control.begin("user_900")
    try:
        assert run_control.ask("user_900", "question", {}, {"question": "x"}, timeout=0.2) is None
        run_control.request_stop("user_900")
        assert run_control.ask("user_900", "review", {}, {}, timeout=10) == {"action": "stop"}
    finally:
        run_control.end("user_900")


# --- Applications: log, screenshots, retry ---------------------------------------------------------

def _application(uid, **kw):
    from models import Application

    with SessionLocal() as db:
        row = Application(user_id=uid, job_title="BI Analyst", company="Gamma", job_link="https://gamma.com/jobs/2", **kw)
        db.add(row)
        db.commit()
        return row.id


def test_log_and_screenshots_are_only_for_the_owner(client, make_user):
    from storage import get_storage

    _, _, headers = make_user()
    uid = _uid(client, headers)
    get_storage().put(f"user_{uid}/shots/abc-first.jpg", b"\xff\xd8jpeg", "image/jpeg")
    app_id = _application(uid, status="Needs your input", action_log=["Step 1: type on \"Email\""],
                          screenshots=[f"user_{uid}/shots/abc-first.jpg"], open_questions=["Expected salary"])
    row = next(a for a in client.get("/api/applications", headers=headers).json() if a["id"] == app_id)
    assert row["has_log"] and row["screenshots"] == 1 and row["open_questions"] == ["Expected salary"]
    log = client.get(f"/api/applications/{app_id}/log", headers=headers).json()
    assert log["screenshots"] == [{"n": 0, "label": "First page"}] and log["log"] == ["Step 1: type on \"Email\""]
    shot = client.get(f"/api/applications/{app_id}/screenshots/0", headers=headers)
    assert shot.status_code == 200 and shot.headers["content-type"] == "image/jpeg"
    _, _, someone = make_user()
    assert client.get(f"/api/applications/{app_id}/log", headers=someone).status_code == 404
    assert client.get(f"/api/applications/{app_id}/screenshots/0", headers=someone).status_code == 404


def test_old_screenshots_are_deleted(client, make_user):
    from datetime import timedelta

    import retention
    from database import utcnow
    from models import Application
    from storage import get_storage

    _, _, headers = make_user()
    uid = _uid(client, headers)
    key = f"user_{uid}/shots/old-final.jpg"
    get_storage().put(key, b"jpeg", "image/jpeg")
    app_id = _application(uid, status="Applied", screenshots=[key], action_log=["Step 1"])
    with SessionLocal() as db:
        db.get(Application, app_id).timestamp = utcnow() - timedelta(days=config.DATA_RETENTION_DAYS + 1)
        db.commit()
        counts = retention.run_cleanup(db)
        row = db.get(Application, app_id)
        assert counts["screenshots"] >= 1 and row.screenshots is None and row.action_log == ["Step 1"]
    assert get_storage().get(key) is None


def test_retry_runs_the_agent_again_on_one_job(client, make_user, public_automation, monkeypatch):  # noqa: F811
    import agent.nodes as nodes

    _, _, headers = make_user()
    uid = _uid(client, headers)
    app_id = _application(uid, status="Needs your input", open_questions=["Expected salary"])
    applied = []

    def fake_node(state):
        applied.append(state["scored_jobs"][0]["link"])
        return {"messages": [type("M", (), {"content": "Auto-apply finished: 1 of 1 applications submitted."})()],
                "application_results": [{"final_status": "submitted", "action_log": ["Step 1: done"],
                                         "screenshots": [], "open_questions": []}]}

    monkeypatch.setattr(nodes, "auto_apply_node", fake_node)
    other = _application(uid, status="Applied")
    assert client.post(f"/api/applications/{other}/retry", headers=headers).status_code == 409   # already applied
    assert client.post(f"/api/applications/{app_id}/retry", headers=headers).json() == {"status": "running"}
    body = _wait(client, f"/api/applications/{app_id}/retry", headers)
    assert body["state"] == "done" and body["result"]["status"] == "Applied"
    assert applied == ["https://gamma.com/jobs/2"]
    row = next(a for a in client.get("/api/applications", headers=headers).json() if a["id"] == app_id)
    assert row["status"] == "Applied" and row["open_questions"] == []


# --- step 8: owner stats and the success-rate alert ------------------------------------------------

def _run(uid, statuses, days_ago=0, version="apply-v3"):
    from datetime import timedelta

    from database import utcnow
    from models import AgentRun

    with SessionLocal() as db:
        db.add(AgentRun(user_id=uid, started_at=utcnow() - timedelta(days=days_ago, minutes=len(statuses)),
                        model="gemini-x", prompt_version=version, stop_reason="completed", model_calls=10,
                        jobs=[{"title": "t", "final_status": s} for s in statuses]))
        db.commit()


def test_owner_stats(client, make_user, monkeypatch):
    username, _, owner = make_user()
    monkeypatch.setattr(config, "OWNER_USERNAMES", {username.lower()})
    uid = _uid(client, owner)
    _run(uid, ["submitted", "submitted", "stuck", "needs_input"], version="apply-v2")
    _run(uid, ["submitted", "unconfirmed"], days_ago=1)
    _, _, someone = make_user()
    assert client.get("/api/admin/stats", headers=someone).status_code == 404
    d = client.get("/api/admin/stats", headers=owner).json()
    assert d["runs"] >= 2 and d["model_calls"] >= 20
    versions = {v["version"]: v for v in d["by_version"]}
    assert versions["gemini-x · apply-v2"]["success_rate"] == round(2 / 3, 3)   # needs_input isn't counted
    assert dict(d["not_submitted"])["unconfirmed"] >= 1


def test_success_rate_drop_alerts_once_a_day(client, make_user, monkeypatch):
    import sentry_sdk

    import agent_stats
    from models import AgentRun

    with SessionLocal() as db:   # start from a clean slate of runs
        db.query(AgentRun).delete()
        db.commit()
    sent = []
    monkeypatch.setattr(sentry_sdk, "capture_message", lambda msg, level=None: sent.append(msg))
    _, _, headers = make_user()
    uid = _uid(client, headers)
    _run(uid, ["submitted"] * 18 + ["stuck"] * 2, days_ago=3)    # 90% the week before
    assert agent_stats.check_alert() is None                    # not enough recent jobs yet
    _run(uid, ["stuck"] * 16 + ["submitted"] * 4)                # 20% now
    assert "dropped: 20%" in agent_stats.check_alert()
    assert agent_stats.check_alert() is None                    # once a day
    assert len(sent) == 1
