"""Score the saved answers of both arms. No model call and no network call.

    python evals/generated/score.py
"""
import json
from pathlib import Path
import re
import statistics
import sys

from trial_desk.evaluate import field_errors, is_terminology_mismatch
from trial_desk.plan import parse_plan

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from compare import compact, wilson  # noqa: E402


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def stated_count(reply: str) -> int | None:
    """The number on the model's last COUNT line, or None when it says unknown."""
    found = re.findall(r"^\W*COUNT:\W*([\d,]+|unknown)", reply, re.I | re.M)
    if not found:
        raise ValueError(f"no COUNT line in: {reply[-200:]}")
    return None if found[-1].lower() == "unknown" else int(found[-1].replace(",", ""))


def score(here: Path = HERE) -> dict:
    cases = load(here / "questions.jsonl")
    planner, alone, counts = ({r["id"]: r for r in load(here / "results" / f"{name}.jsonl")} for name in ("planner", "alone", "counts"))
    rows, refusals = [], []
    for case in cases:
        expected, got = parse_plan(case["plan"]), planner[case["id"]]["plan"]
        plan = parse_plan(got) if got else None
        if expected.operation == "refuse":
            outcome = "answered" if plan and plan.operation != "refuse" else "invalid plan" if plan is None else \
                "right reason" if plan.refusal == expected.refusal else "wrong reason"
            refusals.append({**case, "outcome": outcome, "got": got})
            continue
        live = counts[case["id"]]
        rows.append({**case, "got": got, "true": live["expected"], "tool": live["planner"],
                     "alone": stated_count(alone[case["id"]]["reply"]),
                     "exact_plan": plan is not None and not field_errors(expected, plan),
                     "terminology_mismatch": is_terminology_mismatch(expected, plan)})
    return {"answerable": rows, "refusals": refusals}


def share(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{k} of {n} ({k / n:.1%}, 95% CI {lo:.1%} to {hi:.1%})"


def summary(result: dict) -> dict:
    """Every reported number, as counts."""
    rows, refusals = result["answerable"], result["refusals"]
    stated = [r for r in rows if r["alone"] is not None]
    same = [r for r in rows if r["tool"] == r["true"]]
    ratio = [max(r["alone"], r["true"]) / max(1, min(r["alone"], r["true"])) for r in stated if r["true"]]
    return {
        "answerable": len(rows),
        "tool_correct": len(same),
        "tool_wrong_number": sum(r["tool"] is not None and r["tool"] != r["true"] for r in rows),
        "tool_no_number": sum(r["tool"] is None for r in rows),
        "exact_plan": sum(r["exact_plan"] for r in rows),
        "terminology_mismatch": sum(r["terminology_mismatch"] for r in rows),
        "same_count_other_plan": sum(not r["exact_plan"] for r in same),
        "alone_states_number": len(stated),
        "alone_correct": sum(r["alone"] == r["true"] for r in stated),
        "alone_within_10_percent": sum(abs(r["alone"] - r["true"]) <= 0.1 * r["true"] for r in stated),
        "alone_declines": len(rows) - len(stated),
        "alone_median_times_off": round(statistics.median(ratio), 2) if ratio else None,
        "should_refuse": len(refusals),
        **{f"refusal_{k.replace(' ', '_')}": sum(r["outcome"] == k for r in refusals)
           for k in ("right reason", "wrong reason", "answered", "invalid plan")},
    }


def main() -> None:
    result = score()
    s = summary(result)
    n = s["answerable"]
    for key in ("tool_correct", "tool_wrong_number", "tool_no_number", "exact_plan", "terminology_mismatch",
                "same_count_other_plan", "alone_states_number", "alone_correct", "alone_within_10_percent",
                "alone_declines"):
        print(f"{key:<26}{share(s[key], n)}")
    print(f"{'alone_median_times_off':<26}{s['alone_median_times_off']}")
    for key in ("refusal_right_reason", "refusal_wrong_reason", "refusal_answered", "refusal_invalid_plan"):
        print(f"{key:<26}{share(s[key], s['should_refuse'])}")
    for title, keep in (("Tool answer differs from the expected plan's count", lambda r: r["tool"] != r["true"]),
                        ("Same count, different plan", lambda r: r["tool"] == r["true"] and not r["exact_plan"])):
        print(f"\n{title}:")
        for r in filter(keep, result["answerable"]):
            print(f"- {r['id']}: {r['question']}\n  expected {r['true']}: {compact(r['plan'])}\n  planner  {r['tool']}: {compact(r['got'])}")
    print("\nRefusals not given with the right reason:")
    for r in result["refusals"]:
        if r["outcome"] != "right reason":
            print(f"- {r['id']} ({r['outcome']}): {r['question']}\n  expected {r['plan']['refusal']}, planner {compact(r['got'])}")


if __name__ == "__main__":
    main()
