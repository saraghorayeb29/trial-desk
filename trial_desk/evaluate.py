"""Score a planner against the labelled questions. No network call and no model call for the keyword planner."""
from collections import Counter, defaultdict
import json
from pathlib import Path

from .plan import Plan, PlanError, parse_plan
from .planner import Planner

CASES = Path(__file__).resolve().parent.parent / "evals" / "cases.jsonl"
SCORED_FIELDS = ("operation", "condition", "intervention", "sponsor", "country", "status", "phase", "study_type",
                 "start_from", "start_to", "refusal")


def load_cases(path: Path = CASES) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    for case in cases:
        case["plan"] = parse_plan(case["plan"])
    return cases


def _norm(value):
    return value.lower() if isinstance(value, str) else value


def field_errors(expected: Plan, got: Plan) -> list[str]:
    """Names of the fields where the plans differ. Text compares without case; limit counts only for a list."""
    wrong = [f for f in SCORED_FIELDS if _norm(getattr(expected, f)) != _norm(getattr(got, f))]
    if expected.operation == "list" and got.operation == "list" and expected.limit != got.limit:
        wrong.append("limit")
    return wrong


def evaluate(planner: Planner, cases: list[dict]) -> dict:
    rows, by_tag, field_misses = [], defaultdict(lambda: [0, 0]), Counter()
    confusion = Counter()
    for case in cases:
        expected = case["plan"]
        try:
            got, error = planner(case["question"]), None
            wrong = field_errors(expected, got)
        except PlanError as exc:
            got, error, wrong = None, str(exc), ["invalid_plan"]
        ok = not wrong
        field_misses.update(wrong)
        by_tag[case["tag"]][0] += ok
        by_tag[case["tag"]][1] += 1
        said_refuse = got is not None and got.operation == "refuse"
        confusion[("refuse" if expected.operation == "refuse" else "answer", "refuse" if said_refuse else "answer")] += 1
        rows.append({"id": case["id"], "tag": case["tag"], "ok": ok, "wrong": wrong, "error": error,
                     "got": got.to_dict() if got else None})
    tp, fp, fn = confusion[("refuse", "refuse")], confusion[("answer", "refuse")], confusion[("refuse", "answer")]
    return {
        "cases": len(cases),
        "exact_plan_match": sum(r["ok"] for r in rows),
        "by_tag": {tag: {"ok": ok, "n": n} for tag, (ok, n) in sorted(by_tag.items())},
        "refusal": {"should_refuse": tp + fn, "refused_correctly": tp, "refused_wrongly": fp, "missed": fn},
        "field_misses": dict(field_misses.most_common()),
        "rows": rows,
    }


def format_report(name: str, report: dict) -> str:
    n, hit = report["cases"], report["exact_plan_match"]
    r = report["refusal"]
    lines = [f"planner: {name}", f"exact plan match: {hit}/{n} ({hit / n:.0%})", "", "by case type:"]
    lines += [f"  {tag:<22} {v['ok']}/{v['n']}" for tag, v in report["by_tag"].items()]
    lines += ["", f"refusals: {r['refused_correctly']}/{r['should_refuse']} correct, {r['missed']} missed, "
                  f"{r['refused_wrongly']} answerable questions refused", "", "fields most often wrong:"]
    lines += [f"  {name_:<14} {count}" for name_, count in report["field_misses"].items()] or ["  none"]
    lines += ["", "failed cases:"] + [f"  {row['id']}: {', '.join(row['wrong'])}" for row in report["rows"] if not row["ok"]]
    return "\n".join(lines)
