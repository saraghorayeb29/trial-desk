"""Score a planner against the labelled questions. No network call and no model call for the keyword planner."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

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


# Written before the held-out run (see evals/HELDOUT_PLAN.md) and applied identically to every case file.
# Each group lists names that query.cond or query.intr treat as the same search term.
SYNONYMS = (
    ("type 2 diabetes", "type 2 diabetes mellitus", "t2dm", "t2d", "diabetes mellitus, type 2", "diabetes mellitus type 2",
     "type ii diabetes", "type ii diabetes mellitus"),
    ("type 1 diabetes", "type 1 diabetes mellitus", "t1d", "t1dm", "diabetes mellitus, type 1", "diabetes mellitus type 1",
     "type i diabetes"),
    ("non small cell lung cancer", "nsclc", "non small cell lung carcinoma", "carcinoma, non small cell lung"),
    ("myocardial infarction", "mi", "heart attack"),
    ("chronic obstructive pulmonary disease", "copd"),
    ("amyotrophic lateral sclerosis", "als"),
    ("rheumatoid arthritis", "ra"),
    ("psoriatic arthritis", "psa"),
    ("ulcerative colitis", "uc"),
    ("chronic kidney disease", "ckd"),
    ("idiopathic pulmonary fibrosis", "ipf"),
    ("hepatitis c", "hcv", "hepatitis c virus infection", "hcv infection"),
    ("systemic lupus erythematosus", "sle"),
    ("alzheimer disease", "alzheimer", "alzheimers", "alzheimers disease"),
    ("parkinson disease", "parkinson", "parkinsons", "parkinsons disease"),
    ("crohn disease", "crohns disease", "crohns"),
    ("leukemia", "leukaemia"),
    ("cystic fibrosis", "mucoviscidosis"),
    ("long covid", "long covid 19", "post covid 19 condition", "post covid condition", "post acute covid 19 syndrome"),
    ("hypertension", "high blood pressure"),
)
_CANONICAL = {name: group[0] for group in SYNONYMS for name in group}
EQUIVALENT_TEXT_FIELDS = ("condition", "intervention")


def _norm(value):
    return value.lower() if isinstance(value, str) else value


def equivalent_text(value):
    """Lower case, curly quotes straight, possessive 's dropped, hyphens as spaces, then one name per synonym group."""
    if not isinstance(value, str):
        return value
    text = value.lower().replace("\u2019", "'")
    text = re.sub(r"'s\b", "", text).replace("'", "").replace("-", " ")
    text = " ".join(re.sub(r"^the ", "", text.strip()).split())
    return _CANONICAL.get(text, text)


def field_errors(expected: Plan, got: Plan, equivalent: bool = False) -> list[str]:
    """Names of the fields where the plans differ. Text compares without case; limit counts only for a list.

    With equivalent=True, condition and intervention also pass when they name the same synonym group."""
    def norm(name, value):
        return equivalent_text(value) if equivalent and name in EQUIVALENT_TEXT_FIELDS else _norm(value)
    wrong = [f for f in SCORED_FIELDS if norm(f, getattr(expected, f)) != norm(f, getattr(got, f))]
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
            equivalent = not field_errors(expected, got, equivalent=True)
        except PlanError as exc:
            got, error, wrong, equivalent = None, str(exc), ["invalid_plan"], False
        ok = not wrong
        field_misses.update(wrong)
        by_tag[case["tag"]][0] += ok
        by_tag[case["tag"]][1] += 1
        said_refuse = got is not None and got.operation == "refuse"
        confusion[("refuse" if expected.operation == "refuse" else "answer", "refuse" if said_refuse else "answer")] += 1
        rows.append({"id": case["id"], "tag": case["tag"], "ok": ok, "equivalent": equivalent, "wrong": wrong, "error": error,
                     "got": got.to_dict() if got else None})
    tp, fp, fn = confusion[("refuse", "refuse")], confusion[("answer", "refuse")], confusion[("refuse", "answer")]
    return {
        "cases": len(cases),
        "exact_plan_match": sum(r["ok"] for r in rows),
        "equivalent_plan_match": sum(r["equivalent"] for r in rows),
        "by_tag": {tag: {"ok": ok, "n": n} for tag, (ok, n) in sorted(by_tag.items())},
        "refusal": {"should_refuse": tp + fn, "refused_correctly": tp, "refused_wrongly": fp, "missed": fn},
        "field_misses": dict(field_misses.most_common()),
        "rows": rows,
    }


def format_report(name: str, report: dict) -> str:
    n, hit = report["cases"], report["exact_plan_match"]
    r = report["refusal"]
    eq = report["equivalent_plan_match"]
    lines = [f"planner: {name}", f"exact plan match: {hit}/{n} ({hit / n:.0%})",
             f"equivalent plan match: {eq}/{n} ({eq / n:.0%})", "", "by case type:"]
    lines += [f"  {tag:<22} {v['ok']}/{v['n']}" for tag, v in report["by_tag"].items()]
    lines += ["", f"refusals: {r['refused_correctly']}/{r['should_refuse']} correct, {r['missed']} missed, "
                  f"{r['refused_wrongly']} answerable questions refused", "", "fields most often wrong:"]
    lines += [f"  {name_:<14} {count}" for name_, count in report["field_misses"].items()] or ["  none"]
    lines += ["", "failed cases:"] + [f"  {row['id']}: {', '.join(row['wrong'])}{' (equivalent)' if row['equivalent'] else ''}"
                                   for row in report["rows"] if not row["ok"]]
    return "\n".join(lines)
