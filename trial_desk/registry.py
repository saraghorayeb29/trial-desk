"""Run a validated Plan against the public ClinicalTrials.gov API (version 2)."""
from dataclasses import dataclass
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .plan import ESSIE_OPERATORS, SAFE_TEXT, Plan, PlanError

API = "https://clinicaltrials.gov/api/v2/studies"
SITE = "https://clinicaltrials.gov/study/"
FIELDS = "NCTId,BriefTitle,OverallStatus,Phase,StartDate,LeadSponsorName,EnrollmentCount"
RETRY_STATUS = {429, 500, 502, 503, 504}


class RegistryError(RuntimeError):
    """The registry did not give a usable answer."""


@dataclass(frozen=True)
class Study:
    nct_id: str
    title: str
    status: str
    phases: tuple[str, ...]
    start_date: str | None
    sponsor: str | None
    enrollment: int | None

    @property
    def url(self) -> str:
        return SITE + self.nct_id


@dataclass(frozen=True)
class Result:
    total: int
    studies: tuple[Study, ...]
    request_url: str


def build_params(plan: Plan) -> dict[str, str]:
    """Translate a Plan into query parameters.

    Sponsor and country are quoted inside AREA[...] clauses in filter.advanced. Condition and
    intervention are passed to query.cond and query.intr without surrounding quotes so
    ClinicalTrials.gov retains its standard condition and intervention matching; both fields
    reject unsafe characters and standalone uppercase Essie boolean operators (AND, OR, NOT).
    """
    for name, value in (("condition", plan.condition), ("intervention", plan.intervention)):
        if value and (not SAFE_TEXT.fullmatch(value) or ESSIE_OPERATORS.search(value)):
            raise PlanError(f"{name} contains disallowed query syntax")
    for name, value in (("sponsor", plan.sponsor), ("country", plan.country)):
        if value and not SAFE_TEXT.fullmatch(value):
            raise PlanError(f"{name} contains disallowed query syntax")
    params = {"countTotal": "true", "fields": FIELDS, "pageSize": str(plan.limit if plan.operation == "list" else 1)}
    if plan.condition:
        params["query.cond"] = plan.condition
    if plan.intervention:
        params["query.intr"] = plan.intervention
    if plan.status:
        params["filter.overallStatus"] = ",".join(plan.status)
    clauses = []
    if plan.sponsor:
        clauses.append(f'AREA[LeadSponsorName]"{plan.sponsor}"')
    if plan.country:
        clauses.append(f'AREA[LocationCountry]"{plan.country}"')
    if plan.phase:
        clauses.append("AREA[Phase](" + " OR ".join(plan.phase) + ")")
    if plan.study_type:
        clauses.append(f"AREA[StudyType]{plan.study_type}")
    if plan.start_from or plan.start_to:
        clauses.append(f"AREA[StartDate]RANGE[{plan.start_from or 'MIN'},{plan.start_to or 'MAX'}]")
    if clauses:
        params["filter.advanced"] = " AND ".join(clauses)
    if plan.operation == "list":
        params["sort"] = "EnrollmentCount:desc"
    return params


def _fetch(url: str, timeout: float) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "trial-desk/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _study(raw: dict) -> Study:
    section = raw.get("protocolSection", {})
    design = section.get("designModule", {})
    status = section.get("statusModule", {})
    return Study(
        nct_id=section["identificationModule"]["nctId"],
        title=section["identificationModule"].get("briefTitle", ""),
        status=status.get("overallStatus", "UNKNOWN"),
        phases=tuple(design.get("phases", ())),
        start_date=status.get("startDateStruct", {}).get("date"),
        sponsor=section.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}).get("name"),
        enrollment=design.get("enrollmentInfo", {}).get("count"),
    )


def run(plan: Plan, fetch=_fetch, retries: int = 3, timeout: float = 20.0, sleep=time.sleep) -> Result:
    """Execute the plan. Retries rate limits and server errors with backoff, then fails loudly."""
    if plan.operation == "refuse":
        raise ValueError("a refusal has nothing to run")
    url = API + "?" + urllib.parse.urlencode(build_params(plan))
    for attempt in range(retries + 1):
        try:
            payload = fetch(url, timeout)
            break
        except urllib.error.HTTPError as error:
            if error.code not in RETRY_STATUS or attempt == retries:
                raise RegistryError(f"registry returned HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == retries:
                raise RegistryError(f"registry unreachable: {error}") from error
        sleep(2 ** attempt)
    if "totalCount" not in payload:
        raise RegistryError("registry response has no totalCount")
    studies = tuple(_study(s) for s in payload.get("studies", ())) if plan.operation == "list" else ()
    return Result(total=payload["totalCount"], studies=studies, request_url=url)
