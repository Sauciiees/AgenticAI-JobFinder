"""Measure the auto-apply agent with real Gemini on the practice job forms.

    python scripts/eval_apply_agent.py              # every case, 3 runs each
    python scripts/eval_apply_agent.py -n 5 simple questions
    python scripts/eval_apply_agent.py --headed     # watch the browser

Needs GOOGLE_API_KEY (or GEMINI_API_KEY) and Playwright with Chromium (requirements-automation.txt).
Run it before and after changing a prompt or a model (VISION_MODEL / CHAT_MODEL in .env), and
compare: the report names the model and prompt version it measured. Each case's expected outcome
is in practice_forms/cases.json; the "user" answers questions from there and submits at the review.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from practice_forms import harness  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("cases", nargs="*", help="case names (default: all)")
    parser.add_argument("-n", "--runs", type=int, default=3, help="runs per case (default 3)")
    parser.add_argument("--headed", action="store_true", help="show the browser")
    parser.add_argument("--no-review", action="store_true", help="let the agent submit without the review step")
    parser.add_argument("--scripted", action="store_true", help="use the scripted CI model instead of Gemini")
    args = parser.parse_args()

    from tools.auto_apply_agent import PROMPT_VERSION, GeminiModel

    config.APPLY_HEADLESS = not args.headed
    cases = harness.load_cases()
    names = args.cases or list(cases)
    unknown = [n for n in names if n not in cases]
    if unknown:
        parser.error(f"unknown case(s): {', '.join(unknown)}. Choose from: {', '.join(cases)}")

    model_name = "scripted" if args.scripted else config.VISION_MODEL
    print(f"Model {model_name} · prompt {PROMPT_VERSION} · {args.runs} run(s) per case\n")
    cv = Path(tempfile.mkdtemp()) / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4 practice CV")
    rows, passed_total, runs_total = [], 0, 0
    with harness.Server() as server:
        for name in names:
            case = cases[name]
            outcomes, steps, calls, secs = [], [], [], []
            for _ in range(args.runs):
                model = harness.ScriptedModel() if args.scripted else GeminiModel()
                start = time.monotonic()
                with tempfile.TemporaryDirectory() as profile:
                    r = harness.run_case(name, case, server.base, model, profile, review=not args.no_review,
                                         cv_path=str(cv))
                outcomes.append(r["final_status"])
                steps.append(r["steps_taken"])
                calls.append(r["model_calls"])
                secs.append(time.monotonic() - start)
            ok = sum(o in case["expect"] for o in outcomes)
            passed_total += ok
            runs_total += len(outcomes)
            rows.append((name, f"{ok}/{len(outcomes)}", ", ".join(outcomes), statistics.mean(steps),
                         statistics.mean(calls), statistics.mean(secs)))
            print(f"  {name:<13} {ok}/{len(outcomes)}  {', '.join(outcomes)}")

    print(f"\n{'case':<13} {'pass':>5}  {'steps':>5} {'calls':>5} {'secs':>5}  outcomes")
    for name, ok, outs, st, ca, se in rows:
        print(f"{name:<13} {ok:>5}  {st:>5.1f} {ca:>5.1f} {se:>5.0f}  {outs}")
    rate = 100 * passed_total / max(runs_total, 1)
    print(f"\nSuccess rate: {rate:.0f}% ({passed_total}/{runs_total}) · model {model_name} · prompt {PROMPT_VERSION}")
    return 0 if passed_total == runs_total else 1


if __name__ == "__main__":
    raise SystemExit(main())
