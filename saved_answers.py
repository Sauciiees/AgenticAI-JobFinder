"""Answers the user gave the auto-apply agent, reused on later applications.

Two kinds of question:
- fact: expected salary, notice period, visa or work permit, start date, eligibility, criminal
  record... The model never answers these itself: only the user's own answer is ever used.
- writing: "why do you want to work here", "tell us about yourself", a cover letter. The user may
  answer, or press "Write it for me" and the model drafts one from their profile and the job ad.
  Writing answers are kept for that company only.

The "AI-written" mark is for the user (the review card and Settings); nothing marks an answer as
AI-written to the employer.
"""

from __future__ import annotations

import re
from typing import Any

# Any of these makes a question a fact question, whatever the model thought.
FACT_WORDS = re.compile(
    r"\b(salary|pay|compensation|wage|expected|notice|visa|permit|authori[sz]ed|eligib\w*|sponsor\w*|"
    r"start(ing)? date|available|availability|convict\w*|criminal|record|age|birth|nationality|citizen\w*|"
    r"gender|disabilit\w*|veteran|military|religion|marital|id card|passport|license|licence|"
    r"how many years|years of experience|gpa|grade|degree|relocat\w*|reference|referee|phone|email|address)\b",
    re.I)
WRITING_WORDS = re.compile(
    r"\b(why|tell us|describe|cover letter|motivation|about yourself|what (makes|interests|excites)|"
    r"how would you|share|explain|summary|introduce)\b", re.I)


def question_kind(question: str, model_kind: str = "") -> str:
    """"writing" only when the question reads like one and asks for no fact; "fact" otherwise."""
    q = question or ""
    if FACT_WORDS.search(q):
        return "fact"
    if model_kind == "writing" or WRITING_WORDS.search(q):
        return "writing"
    return "fact"


def question_key(question: str) -> str:
    words = re.sub(r"[^\w\s]", " ", (question or "").lower()).split()
    return " ".join(w for w in words if w not in {"please", "your", "the", "a", "an", "you", "do", "what", "is"})[:200]


def _company_key(company: str | None) -> str | None:
    c = " ".join((company or "").lower().split())
    return c or None


def for_job(user_id: int, company: str | None) -> list[dict[str, Any]]:
    """The user's general answers plus the ones for this company."""
    from database import SessionLocal
    from models import SavedAnswer

    company_key = _company_key(company)
    with SessionLocal() as db:
        rows = db.query(SavedAnswer).filter(SavedAnswer.user_id == user_id).all()
        return [{"id": r.id, "question": r.question, "key": r.question_key, "answer": r.answer, "kind": r.kind,
                 "company": r.company, "ai_written": r.ai_written}
                for r in rows if r.company is None or r.company == company_key]


def find(answers: list[dict[str, Any]], question: str) -> dict[str, Any] | None:
    key = question_key(question)
    if not key:
        return None
    # A company-specific answer wins over a general one.
    matches = [a for a in answers if a["key"] == key]
    return next((a for a in matches if a["company"]), matches[0] if matches else None)


def save(user_id: int, question: str, answer: str, company: str | None, kind: str, ai_written: bool) -> None:
    """Keeps the answer (writing answers for this company only), replacing an earlier one."""
    from database import SessionLocal, utcnow
    from models import SavedAnswer

    key = question_key(question)
    scope = _company_key(company) if kind == "writing" else None
    with SessionLocal() as db:
        row = (db.query(SavedAnswer)
               .filter(SavedAnswer.user_id == user_id, SavedAnswer.question_key == key, SavedAnswer.company.is_(None)
                       if scope is None else SavedAnswer.company == scope)
               .first())
        if row is None:
            row = SavedAnswer(user_id=user_id, question_key=key, company=scope)
            db.add(row)
        row.question = question[:500]
        row.answer = answer[:4000]
        row.kind = kind
        row.ai_written = ai_written
        row.updated_at = utcnow()
        db.commit()


def draft_prompt(question: str, profile: dict, job: dict) -> str:
    """The "Write it for me" prompt: only facts from the profile, the job ad treated as data."""
    from agent.untrusted import wrap

    facts = "\n".join(f"- {k}: {v}" for k, v in profile.items() if v and k not in ("password",))
    return f"""Write the applicant's answer to one question on a job application form.

QUESTION: {question}

THE APPLICANT (use ONLY these facts; never invent experience, skills, numbers or qualifications):
{facts or "- (no profile details)"}

THE JOB: {job.get('title', '')} at {job.get('company', '')}
{wrap(str(job.get('full_jd') or job.get('description') or job.get('snippet') or ''), 3000)}

Rules:
- First person, warm and specific, 60 to 150 words, plain text with no headings or bullet points.
- Connect real facts from the applicant's profile to this job and company.
- Never mention AI, a model, or that this was written for them.
Reply with the answer text only."""
