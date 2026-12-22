"""Run the two arms and the registry counts. Each answer is saved at once, so a stopped run continues where it left off.

    python evals/generated/run_arms.py planner   # trial-desk's planner on all 300 questions
    python evals/generated/run_arms.py alone     # the same model with no tool, on the 240 answerable questions
    python evals/generated/run_arms.py counts    # expected plan and planner's plan against the live registry, back to back

The first two stages read the TRIAL_DESK_API_* variables. An infrastructure error saves nothing, so a rerun asks again.
A saved answer is never asked again.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys

from trial_desk.cli import api_call
from trial_desk.plan import PlanError, parse_plan
from trial_desk.planner import model_planner
from trial_desk.registry import RegistryError, run

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

ALONE_PROMPT = """Answer one question about the studies registered on ClinicalTrials.gov. Today is {today}.
You have no tools and no web access, so answer from what you know. Give the number of studies as of today.
If you do not know the number, say that you do not know. That is an acceptable answer.

Reply in one or two sentences. Then end with one line in exactly one of these two forms:
COUNT: <whole number>
COUNT: unknown

Question: {question}"""


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def planner_row(case: dict) -> dict:
    replies = []

    def call(prompt: str) -> str:
        replies.append(api_call(prompt))
        return replies[-1]
    try:
        plan, error = model_planner(call)(case["question"]).to_dict(), None
    except PlanError as exc:
        plan, error = None, str(exc)
    return {"id": case["id"], "at": now(), "plan": plan, "error": error, "replies": replies}


def alone_row(case: dict) -> dict:
    reply = api_call(ALONE_PROMPT.format(today=date.today().isoformat(), question=case["question"]))
    return {"id": case["id"], "at": now(), "reply": reply}


def count(plan: dict | None) -> int | None:
    """The number the service would print, or None when it prints no number."""
    return None if plan is None or plan["operation"] == "refuse" else run(parse_plan(plan)).total


def counts_row(case: dict) -> dict:
    got = {r["id"]: r["plan"] for r in load(RESULTS / "planner.jsonl")}[case["id"]]
    return {"id": case["id"], "at": now(), "expected": count(case["plan"]), "planner": count(got)}


def main(stage: str) -> int:
    work = {"planner": planner_row, "alone": alone_row, "counts": counts_row}[stage]
    cases = load(HERE / "questions.jsonl")
    if stage != "planner":
        cases = [c for c in cases if c["plan"]["operation"] == "count"]
    path = RESULTS / f"{stage}.jsonl"
    path.parent.mkdir(exist_ok=True)
    done, failures = {r["id"] for r in load(path)}, []

    def one(case: dict) -> None:
        try:
            row = work(case)
        except (OSError, RuntimeError, RegistryError) as error:  # HTTP errors and timeouts are OSError
            failures.append(case["id"])
            print(now(), case["id"], "infrastructure error:", type(error).__name__, getattr(error, "code", ""), flush=True)
            return
        with path.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with ThreadPoolExecutor(2 if stage == "counts" else 6) as pool:
        list(pool.map(one, [c for c in cases if c["id"] not in done]))
    print(now(), stage, "saved", len(load(path)), "of", len(cases), "- failed this pass:", len(failures), flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
