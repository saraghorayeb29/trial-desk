"""Answer a question end to end. The model plans; code runs the plan and writes the answer."""
from dataclasses import dataclass

from .plan import Plan, PlanError
from .planner import Planner
from .registry import RegistryError, Result, run

REFUSAL_TEXT = {
    "medical_advice": "I cannot advise on treatment or on which trial suits a person. A clinician can. "
                      "I can search the registry for trials by condition, drug, sponsor, country, phase, status or start date.",
    "out_of_scope": "I answer questions about clinical trials registered on ClinicalTrials.gov.",
    "unsupported_question": "I cannot answer that from the registry fields I search: condition, drug, sponsor, "
                            "country, phase, status, study type and start date.",
}


@dataclass(frozen=True)
class Answer:
    outcome: str  # "answered", "refused" or "failed"
    text: str
    plan: Plan | None = None
    result: Result | None = None


def describe(plan: Plan) -> str:
    """State the filters in words, so the user can see what was searched."""
    parts = []
    for label, value in (("condition", plan.condition), ("intervention", plan.intervention), ("lead sponsor", plan.sponsor),
                         ("country", plan.country), ("study type", plan.study_type)):
        if value:
            parts.append(f"{label} = {value}")
    if plan.status:
        parts.append("status = " + " or ".join(plan.status))
    if plan.phase:
        parts.append("phase = " + " or ".join(plan.phase))
    if plan.start_from or plan.start_to:
        parts.append(f"start date from {plan.start_from or 'any'} to {plan.start_to or 'any'}")
    return "; ".join(parts)


def render(plan: Plan, result: Result) -> str:
    lines = [f"{result.total} studies match ({describe(plan)})."]
    if plan.operation == "list" and result.studies:
        lines.append(f"The {len(result.studies)} largest by enrollment:")
        for s in result.studies:
            phase = "/".join(s.phases) or "no phase"
            lines.append(f"- {s.nct_id}: {s.title} ({s.sponsor or 'sponsor not stated'}; {phase}; {s.status}; "
                         f"enrollment {s.enrollment if s.enrollment is not None else 'not stated'}) {s.url}")
    lines.append(f"Source: {result.request_url}")
    return "\n".join(lines)


def ask(question: str, planner: Planner, execute=run) -> Answer:
    try:
        plan = planner(question)
    except PlanError as error:
        return Answer("failed", f"I could not turn the question into a valid search ({error}). Please rephrase it.")
    if plan.operation == "refuse":
        return Answer("refused", REFUSAL_TEXT[plan.refusal], plan)
    try:
        result = execute(plan)
    except RegistryError as error:
        return Answer("failed", f"The registry did not answer ({error}). No result is shown.", plan)
    return Answer("answered", render(plan, result), plan, result)
