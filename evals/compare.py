"""Compare two saved eval reports: scores with Wilson 95% intervals, the difference with a Newcombe interval,
the refusal breakdown and every miss. No model call and no network call.

    python evals/compare.py evals/results/A.json evals/cases.jsonl evals/results/B.json evals/heldout.jsonl
"""
import json
import math
import sys
from pathlib import Path

from trial_desk.evaluate import is_terminology_mismatch
from trial_desk.plan import parse_plan

Z = 1.959964


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def newcombe(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float, float]:
    """Difference p2 - p1 with Newcombe's hybrid score interval (method 10) for two independent proportions."""
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson(k1, n1)
    l2, u2 = wilson(k2, n2)
    d = p2 - p1
    return (d, d - math.sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2), d + math.sqrt((u2 - p2) ** 2 + (p1 - l1) ** 2))


def breakdown(report: dict, cases: dict) -> dict:
    out = {"should_refuse": 0, "refused": 0, "refused_right_reason": 0, "missed_refusal": 0,
           "answerable": 0, "over_refused": 0, "wrong_plan": 0, "invalid_plan": 0}
    for row in report["rows"]:
        expected = cases[row["id"]]["plan"]
        got = row["got"]
        refused = got is not None and got["operation"] == "refuse"
        if expected["operation"] == "refuse":
            out["should_refuse"] += 1
            out["refused"] += refused
            out["refused_right_reason"] += refused and got["refusal"] == expected["refusal"]
            out["missed_refusal"] += not refused
        else:
            out["answerable"] += 1
            out["over_refused"] += refused
            out["invalid_plan"] += got is None
            out["wrong_plan"] += got is not None and not refused and not row["ok"]
    return out


def compact(plan: dict | None) -> str:
    if plan is None:
        return "invalid plan"
    skip = {"limit"} if plan.get("operation") != "list" else set()
    return json.dumps({k: v for k, v in plan.items() if v not in (None, [], "") and k not in skip}, ensure_ascii=False)


def _row_terminology_mismatch(row: dict, case: dict) -> bool:
    if "terminology_mismatch" in row:
        return bool(row["terminology_mismatch"])
    if row["got"] is None:
        return False
    return is_terminology_mismatch(parse_plan(case["plan"]), parse_plan(row["got"]))


def main(argv: list[str]) -> None:
    sets = []
    for report_path, cases_path in zip(argv[0::2], argv[1::2]):
        report = json.loads(Path(report_path).read_text())
        cases = {c["id"]: c for c in map(json.loads, Path(cases_path).read_text().splitlines()) if c}
        sets.append((Path(cases_path).stem, report, cases))
    for name, report, cases in sets:
        n = report["cases"]
        print(f"## {name} ({n} questions)")
        k = report["exact_plan_match"]
        lo, hi = wilson(k, n)
        print(f"exact_plan_match: {k}/{n} = {k / n:.1%} (Wilson 95% CI {lo:.1%} to {hi:.1%})")
        tm = sum(_row_terminology_mismatch(row, cases[row["id"]]) for row in report["rows"])
        print(f"terminology_mismatch (diagnostic, not credited): {tm}/{n} = {tm / n:.1%}")
        print("refusals:", json.dumps(breakdown(report, cases)))
        if "api" in report:
            print("calls:", json.dumps(report["api"]))
        print("misses (exact):")
        for row in report["rows"]:
            if not row["ok"]:
                case = cases[row["id"]]
                tag = "terminology mismatch" if _row_terminology_mismatch(row, case) else "structural miss"
                print(f"- {row['id']} ({tag}): {case['question']}\n  expected {compact(case['plan'])}\n  model    "
                      f"{compact(row['got'])}{'  error: ' + row['error'] if row['error'] else ''}")
        print()
    if len(sets) == 2:
        (a, ra, _), (b, rb, _) = sets
        d, lo, hi = newcombe(ra["exact_plan_match"], ra["cases"], rb["exact_plan_match"], rb["cases"])
        print(f"exact_plan_match: {b} minus {a} = {d:+.1%} (Newcombe 95% CI {lo:+.1%} to {hi:+.1%})")


if __name__ == "__main__":
    main(sys.argv[1:])
