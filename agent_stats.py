"""The owner's view of the auto-apply agent, from its run records (models.AgentRun).

- stats(): success rate, model calls per day, why jobs didn't go through, and results by model
  and prompt version (Profile -> Site owner, /api/admin/stats).
- check_alert(): after each run, warns through Sentry when the recent success rate has dropped
  sharply against the week before (at most once a day).

"Success rate" counts only jobs the agent really tried: ones it didn't start, the user skipped or
that are waiting on the user (a question, a sign-in) don't count against it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

NOT_TRIED = {"not_started", "already_applied", "skipped_limit", "skipped_by_user", "needs_input", "captcha_timeout",
             "login_required", "stopped", "paused_by_owner", "no_url"}
ALERT_KEY = "auto_apply_alert_at"
RECENT_JOBS = 20
MIN_RECENT = 10


def _tried(jobs: list[dict]) -> list[dict]:
    return [j for j in jobs if j.get("final_status") not in NOT_TRIED]


def _rate(jobs: list[dict]) -> float | None:
    tried = _tried(jobs)
    return round(sum(j.get("final_status") == "submitted" for j in tried) / len(tried), 3) if tried else None


def stats(db, days: int = 14) -> dict[str, Any]:
    from database import utcnow
    from models import AgentRun

    since = utcnow() - timedelta(days=days)
    runs = db.query(AgentRun).filter(AgentRun.started_at >= since).order_by(AgentRun.started_at).all()
    per_day: dict[str, dict[str, Any]] = defaultdict(lambda: {"runs": 0, "jobs": [], "model_calls": 0})
    by_version: dict[str, list[dict]] = defaultdict(list)
    outcomes: Counter = Counter()
    endings: Counter = Counter()
    for run in runs:
        day = per_day[run.started_at.strftime("%Y-%m-%d")]
        day["runs"] += 1
        day["jobs"] += run.jobs or []
        day["model_calls"] += run.model_calls or 0
        by_version[f"{run.model} · {run.prompt_version}"] += run.jobs or []
        endings[run.stop_reason] += 1
        for job in run.jobs or []:
            if job.get("final_status") != "submitted":
                outcomes[job.get("final_status") or "unknown"] += 1
    all_jobs = [j for r in runs for j in (r.jobs or [])]
    return {
        "days": days,
        "runs": len(runs),
        "jobs": len(all_jobs),
        "submitted": sum(j.get("final_status") == "submitted" for j in all_jobs),
        "success_rate": _rate(all_jobs),
        "model_calls": sum(r.model_calls or 0 for r in runs),
        "per_day": [{"day": d, "runs": v["runs"], "jobs": len(v["jobs"]), "success_rate": _rate(v["jobs"]),
                     "model_calls": v["model_calls"]} for d, v in sorted(per_day.items(), reverse=True)],
        "not_submitted": outcomes.most_common(8),
        "run_endings": endings.most_common(),
        "by_version": [{"version": k, "jobs": len(v), "success_rate": _rate(v)} for k, v in by_version.items()],
    }


def check_alert() -> str | None:
    """Sends a Sentry warning when the last RECENT_JOBS tried jobs succeed far less often than the
    week before them. Returns the message when one was sent."""
    import sentry_sdk

    from database import SessionLocal, utcnow
    from models import AgentRun, AppSetting

    with SessionLocal() as db:
        runs = (db.query(AgentRun).filter(AgentRun.started_at >= utcnow() - timedelta(days=8))
                .order_by(AgentRun.started_at.desc()).all())
        tried = [j for r in runs for j in reversed(_tried(r.jobs or []))]  # newest first
        recent, before = tried[:RECENT_JOBS], tried[RECENT_JOBS:]
        if len(recent) < MIN_RECENT or len(before) < MIN_RECENT:
            return None
        now_rate, base_rate = _rate(recent), _rate(before)
        if now_rate is None or base_rate is None or base_rate < 0.3 or now_rate >= base_rate / 2:
            return None
        last = db.get(AppSetting, ALERT_KEY)
        if last and last.updated_at > utcnow() - timedelta(hours=24):
            return None
        message = (f"Auto-apply success rate dropped: {now_rate:.0%} over the last {len(recent)} jobs, "
                   f"against {base_rate:.0%} the week before. Check Profile -> Site owner and the run logs.")
        sentry_sdk.capture_message(message, level="warning")
        if last is None:
            db.add(AppSetting(key=ALERT_KEY, value=message[:500], updated_at=utcnow()))
        else:
            last.value, last.updated_at = message[:500], utcnow()
        db.commit()
        return message
