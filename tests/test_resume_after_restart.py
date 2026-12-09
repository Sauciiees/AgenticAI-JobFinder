"""Starting auto-apply again after the automation server restarted mid-run. The cut-off run's
values were still pending in the checkpoint, and the second start failed with LangGraph's
"At key 'real_apply': Can receive only one value per step" (a 500 in the web app)."""

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = textwrap.dedent('''
    import os, sqlite3, sys
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt
    from agent.state import State

    def review(state):
        interrupt("approve?")
        return {}

    def apply(state):
        if sys.argv[2] == "kill":
            os._exit(1)                      # the container is replaced mid-run
        return {"application_results": [{"final_status": "submitted"}]}

    g = StateGraph(State)
    g.add_node("review", review)
    g.add_node("apply", apply)
    g.add_edge(START, "review")
    g.add_edge("review", "apply")
    g.add_edge("apply", END)
    app = g.compile(checkpointer=SqliteSaver(sqlite3.connect(sys.argv[1], check_same_thread=False)))
    cfg = {"configurable": {"thread_id": "chat-1"}}
    if sys.argv[2] == "start":
        list(app.stream({"messages": []}, cfg))
    else:
        list(app.stream(Command(resume="approve", update={"real_apply": True, "session_id": "chat-1"}), cfg))
        print(app.get_state(cfg).values["application_results"])
''')


def _run(db, mode):
    return subprocess.run([sys.executable, "-c", SCRIPT, str(db), mode], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_auto_apply_can_start_again_after_a_run_was_cut_off(tmp_path):
    db = tmp_path / "checkpoints.sqlite"
    assert _run(db, "start").returncode == 0
    assert _run(db, "kill").returncode == 1
    again = _run(db, "again")
    assert again.returncode == 0, again.stderr[-800:]
    assert "submitted" in again.stdout
