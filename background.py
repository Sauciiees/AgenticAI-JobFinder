"""Long browser tasks (job-board sign-in, real auto-apply) run in background threads.

They take minutes, but a request through Cloudflare is cut off after 100 seconds, so the endpoint
starts the task and returns at once, and the web app polls its status. Tasks live in this
process's memory: the browser build runs a single server process, and a task can't outlive the
browser it drives anyway.
"""

from __future__ import annotations

import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import sentry_sdk

KEEP_FINISHED_S = 60 * 60  # finished tasks are kept for an hour so the web app can read the result


@dataclass
class Task:
    key: str
    state: str = "running"          # running | done | error
    result: Any = None
    error: str | None = None        # message safe to show the user
    progress: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    finish: threading.Event = field(default_factory=threading.Event)  # "I'm done" from the user

    def public(self) -> dict:
        return {"state": self.state, "result": self.result, "error": self.error, "progress": self.progress}


_tasks: dict[str, Task] = {}
_guard = threading.Lock()


class AlreadyRunning(RuntimeError):
    pass


def _prune() -> None:
    now = time.time()
    for key in [k for k, t in _tasks.items() if t.finished_at and now - t.finished_at > KEEP_FINISHED_S]:
        del _tasks[key]


def get(key: str) -> Task | None:
    with _guard:
        _prune()
        return _tasks.get(key)


def running_for(prefix: str) -> list[Task]:
    with _guard:
        return [t for k, t in _tasks.items() if k.startswith(prefix) and t.state == "running"]


def start(key: str, fn: Callable[[Task], Any], user_errors: tuple[type[BaseException], ...] = (RuntimeError,)) -> Task:
    """Runs fn(task) in a thread. Exceptions of user_errors types show their message to the user;
    anything else is logged and reported as a generic failure."""
    with _guard:
        _prune()
        existing = _tasks.get(key)
        if existing and existing.state == "running":
            raise AlreadyRunning("That's already running. Wait for it to finish first.")
        task = Task(key=key)
        _tasks[key] = task

    def run() -> None:
        try:
            task.result = fn(task)
            task.state = "done"
        except user_errors as e:
            task.error = str(e)
            task.state = "error"
        except Exception:
            print(f"BACKGROUND TASK {key} ERROR:\n" + traceback.format_exc().encode("ascii", "ignore").decode("ascii"))
            sentry_sdk.capture_exception()
            task.error = "Something went wrong on the server. Please try again."
            task.state = "error"
        finally:
            task.finished_at = time.time()

    threading.Thread(target=run, name=f"task-{key}", daemon=True).start()
    return task
