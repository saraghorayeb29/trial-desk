"""The query plan: the only thing the model is allowed to produce."""
from dataclasses import asdict, dataclass, field
from datetime import date
import re

OPERATIONS = ("count", "list", "refuse")
STATUSES = ("ACTIVE_NOT_RECRUITING", "COMPLETED", "ENROLLING_BY_INVITATION", "NOT_YET_RECRUITING", "RECRUITING",
            "SUSPENDED", "TERMINATED", "WITHDRAWN", "UNKNOWN")
PHASES = ("EARLY_PHASE1", "PHASE1", "PHASE2", "PHASE3", "PHASE4", "NA")
STUDY_TYPES = ("INTERVENTIONAL", "OBSERVATIONAL", "EXPANDED_ACCESS")
REFUSALS = ("medical_advice", "out_of_scope", "unsupported_question")
TEXT_FIELDS = ("condition", "intervention", "sponsor", "country")
UNQUOTED_TEXT_FIELDS = ("condition", "intervention")
SAFE_TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .,'&/+-]{0,79}")
ESSIE_OPERATORS = re.compile(r"\b(?:AND|OR|NOT)\b")
MAX_LIMIT = 20


class PlanError(ValueError):
    """The plan is not one the service will run."""


@dataclass(frozen=True)
class Plan:
    operation: str
    condition: str | None = None
    intervention: str | None = None
    sponsor: str | None = None
    country: str | None = None
    status: tuple[str, ...] = field(default_factory=tuple)
    phase: tuple[str, ...] = field(default_factory=tuple)
    study_type: str | None = None
    start_from: str | None = None
    start_to: str | None = None
    limit: int = 5
    refusal: str | None = None

    def to_dict(self) -> dict:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(self).items()}


def _enum_list(name: str, value, allowed: tuple[str, ...]) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    if not isinstance(value, (list, tuple)):
        raise PlanError(f"{name} must be a list")
    bad = [v for v in value if v not in allowed]
    if bad:
        raise PlanError(f"{name} has values outside the allowed set: {bad}")
    return tuple(sorted(set(value), key=allowed.index))


def _iso_date(name: str, value) -> str | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise PlanError(f"{name} must be a date in the form YYYY-MM-DD") from None


def parse_plan(raw: dict) -> Plan:
    """Validate a raw mapping and return a Plan, or raise PlanError."""
    if not isinstance(raw, dict):
        raise PlanError("the plan must be a JSON object")
    unknown = set(raw) - set(Plan.__dataclass_fields__)
    if unknown:
        raise PlanError(f"unknown fields: {sorted(unknown)}")
    operation = raw.get("operation")
    if operation not in OPERATIONS:
        raise PlanError(f"operation must be one of {OPERATIONS}")
    if operation == "refuse":
        if raw.get("refusal") not in REFUSALS:
            raise PlanError(f"a refusal needs a reason from {REFUSALS}")
        return Plan(operation="refuse", refusal=raw["refusal"])
    text = {}
    for name in TEXT_FIELDS:
        value = raw.get(name)
        if value in (None, ""):
            text[name] = None
            continue
        value = " ".join(str(value).split())
        if not SAFE_TEXT.fullmatch(value):
            raise PlanError(f"{name} has characters outside the allowed set")
        if name in UNQUOTED_TEXT_FIELDS and ESSIE_OPERATORS.search(value):
            raise PlanError(f"{name} must not contain Essie boolean operators (AND, OR, NOT)")
        text[name] = value
    study_type = raw.get("study_type") or None
    if study_type is not None and study_type not in STUDY_TYPES:
        raise PlanError(f"study_type must be one of {STUDY_TYPES}")
    start_from, start_to = _iso_date("start_from", raw.get("start_from")), _iso_date("start_to", raw.get("start_to"))
    if start_from and start_to and start_from > start_to:
        raise PlanError("start_from is after start_to")
    limit = raw.get("limit", 5)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise PlanError(f"limit must be a whole number from 1 to {MAX_LIMIT}")
    plan = Plan(operation=operation, status=_enum_list("status", raw.get("status"), STATUSES),
                phase=_enum_list("phase", raw.get("phase"), PHASES), study_type=study_type,
                start_from=start_from, start_to=start_to, limit=limit, **text)
    if not (any(text.values()) or plan.status or plan.phase or plan.study_type or start_from or start_to):
        raise PlanError("the plan has no filter, so it would match every study")
    return plan
