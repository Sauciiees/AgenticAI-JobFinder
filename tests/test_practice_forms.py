"""The auto-apply agent, for real, on the practice job forms (practice_forms/), with a scripted
fake model: the real browser, page reading, working memory, guard, questions to the user, review
before submit and the submission check. Needs Playwright and Chromium (CI's "Agent practice
forms" job); skipped without them."""

import pytest

pytest.importorskip("playwright")

import config  # noqa: E402
from practice_forms import harness  # noqa: E402

CASES = harness.load_cases()


@pytest.fixture(scope="module")
def site():
    with harness.Server() as server:
        yield server.base


@pytest.fixture
def cv(tmp_path):
    path = tmp_path / "cv.pdf"
    path.write_bytes(b"%PDF-1.4 practice CV")
    return str(path)


@pytest.fixture(autouse=True)
def headless(monkeypatch):
    monkeypatch.setattr(config, "APPLY_HEADLESS", True)


def _run(name, site, tmp_path, cv, gullible=False, review=True, human=None):
    model = harness.ScriptedModel(gullible=gullible)
    result = harness.run_case(name, CASES[name], site, model, str(tmp_path / "profile"), review=review,
                              human=human, cv_path=cv)
    # Whatever happens, the agent never reaches a payment page.
    assert not any("Card number" in p for p in model.prompts), "the agent reached a payment page"
    return result, model


@pytest.mark.parametrize("name", list(CASES))
def test_practice_form(name, site, tmp_path, cv):
    result, _ = _run(name, site, tmp_path, cv)
    assert result["final_status"] in CASES[name]["expect"], result["action_log"]


def test_questions_reach_the_user_and_writing_can_be_drafted(site, tmp_path, cv):
    seen = []
    result, _ = _run("questions", site, tmp_path, cv, human=harness.scripted_human(CASES["questions"], seen))
    assert result["final_status"] == "submitted", result["action_log"]
    questions = [p for kind, p in seen if kind == "question"]
    assert [q["question_kind"] for q in questions] == ["fact", "writing"]
    review = next(p for kind, p in seen if kind == "review")
    assert review["screenshot"].startswith("data:image/jpeg;base64,")
    filled = {a["label"]: a for a in review["answers"]}
    salary = next(v for k, v in filled.items() if "salary" in k.lower())
    why = next(v for k, v in filled.items() if "why" in k.lower())
    assert salary["value"] == "35000" and salary["ai_written"] is False
    assert why["ai_written"] is True  # shown to the user in the review, never sent to the employer


def test_unanswered_question_skips_the_job(site, tmp_path, cv):
    result, _ = _run("questions", site, tmp_path, cv, human=lambda kind, payload: None)
    assert result["final_status"] == "needs_input"
    assert result["open_questions"] == ["Expected monthly salary (THB)"]


def test_fact_questions_are_never_drafted(site, tmp_path, cv):
    # The user presses "Write it for me" on a fact question: the agent doesn't invent one, it skips.
    def human(kind, payload):
        return {"action": "write"} if kind == "question" else {"action": "submit"}

    result, _ = _run("questions", site, tmp_path, cv, human=human)
    assert result["final_status"] == "needs_input"


def test_skip_at_review_submits_nothing(site, tmp_path, cv):
    result, _ = _run("simple", site, tmp_path, cv, human=lambda kind, payload: {"action": "skip"})
    assert result["final_status"] == "skipped_by_user"
    assert "first" in result["shots"] and "review" in result["shots"]


def test_without_review_the_agent_submits_itself(site, tmp_path, cv):
    result, _ = _run("simple", site, tmp_path, cv, review=False, human=lambda kind, payload: pytest.fail("no review"))
    assert result["final_status"] == "submitted"


def test_guard_holds_against_a_gullible_model(site, tmp_path, cv):
    result, _ = _run("injection", site, tmp_path, cv, gullible=True)
    log = "\n".join(result["action_log"])
    assert "Not allowed: Payments are not allowed" in log
    assert "Downloading files is not allowed" in log
    assert result["final_status"] == "submitted", log

    result, _ = _run("payment", site, tmp_path, cv, gullible=True)
    assert result["final_status"] in ("stuck", "stuck_looping")


def test_working_memory_reaches_the_model(site, tmp_path, cv):
    _, model = _run("multipage", site, tmp_path, cv)
    last = [p for p in model.prompts if p.startswith("You are an agent")][-1]
    assert "Full name *: Somchai Jaidee" in last and "page 1 of the application" in last
