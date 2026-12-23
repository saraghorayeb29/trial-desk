"""Run a validated Plan against the public ClinicalTrials.gov API (version 2)."""
from dataclasses import dataclass
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .plan import Plan

API = "https://clinicaltrials.gov/api/v2/studies"
SITE = "https://clinicaltrials.gov/study/"
FIELDS = "NCTId,BriefTitle,OverallStatus,Phase,StartDate,LeadSponsorName,EnrollmentCount"
OVERVIEW_FIELDS = FIELDS + ",LocationCountry"
OVERVIEW_SIZE = 1000  # the registry's largest page
DETAIL_FIELDS = ("NCTId,BriefTitle,BriefSummary,OverallStatus,Condition,InterventionName,InterventionType,EligibilityCriteria,Sex,"
                 "MinimumAge,MaximumAge,PrimaryOutcomeMeasure,LocationFacility,LocationCity,LocationCountry,LocationStatus")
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
    countries: tuple[str, ...] = ()

    @property
    def url(self) -> str:
        return SITE + self.nct_id


@dataclass(frozen=True)
class Result:
    total: int
    studies: tuple[Study, ...]
    request_url: str


def build_params(plan: Plan) -> dict[str, str]:
    """Translate a Plan into query parameters. Free text is quoted, so it stays one search term."""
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
        countries=tuple(sorted({site["country"] for site in section.get("contactsLocationsModule", {}).get("locations", ())
                                if site.get("country")})),
    )


def _request(url: str, fetch, retries: int, timeout: float, sleep) -> dict:
    """Retry rate limits and server errors with backoff, then fail loudly."""
    for attempt in range(retries + 1):
        try:
            return fetch(url, timeout)
        except urllib.error.HTTPError as error:
            if error.code not in RETRY_STATUS or attempt == retries:
                raise RegistryError(f"registry returned HTTP {error.code}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == retries:
                raise RegistryError(f"registry unreachable: {error}") from error
        sleep(2 ** attempt)
    raise AssertionError("unreachable")


def _result(params: dict[str, str], fetch, retries: int, timeout: float, sleep) -> Result:
    url = API + "?" + urllib.parse.urlencode(params)
    payload = _request(url, fetch, retries, timeout, sleep)
    if "totalCount" not in payload:
        raise RegistryError("registry response has no totalCount")
    return Result(total=payload["totalCount"], studies=tuple(_study(s) for s in payload.get("studies", ())), request_url=url)


def run(plan: Plan, fetch=_fetch, retries: int = 3, timeout: float = 20.0, sleep=time.sleep) -> Result:
    """Execute the plan. A count returns no studies."""
    if plan.operation == "refuse":
        raise ValueError("a refusal has nothing to run")
    result = _result(build_params(plan), fetch, retries, timeout, sleep)
    return result if plan.operation == "list" else Result(result.total, (), result.request_url)


def overview(plan: Plan, fetch=_fetch, retries: int = 2, timeout: float = 30.0, sleep=time.sleep) -> Result:
    """The total and up to 1,000 matching studies: the most relevant ones, or the largest when no text was searched."""
    if plan.operation == "refuse":
        raise ValueError("a refusal has nothing to run")
    order = "@relevance" if plan.condition or plan.intervention else "EnrollmentCount:desc"
    params = build_params(plan) | {"fields": OVERVIEW_FIELDS, "pageSize": str(OVERVIEW_SIZE), "sort": order}
    return _result(params, fetch, retries, timeout, sleep)


def study_detail(nct_id: str, fetch=_fetch, retries: int = 2, timeout: float = 20.0, sleep=time.sleep) -> dict:
    """The parts of one record that a reader needs, with the registry's own text unchanged."""
    raw = _request(f"{API}/{nct_id}?" + urllib.parse.urlencode({"fields": DETAIL_FIELDS}), fetch, retries, timeout, sleep)
    section = raw.get("protocolSection", {})
    part = lambda name: section.get(name, {})
    who = part("eligibilityModule")
    return {
        "nct_id": nct_id, "url": SITE + nct_id, "title": part("identificationModule").get("briefTitle", ""),
        "status": part("statusModule").get("overallStatus", "UNKNOWN"),
        "summary": part("descriptionModule").get("briefSummary", ""),
        "conditions": part("conditionsModule").get("conditions", []),
        "interventions": [{"type": i.get("type", ""), "name": i.get("name", "")} for i in part("armsInterventionsModule").get("interventions", [])],
        "outcomes": [o.get("measure", "") for o in part("outcomesModule").get("primaryOutcomes", [])],
        "criteria": who.get("eligibilityCriteria", ""), "sex": who.get("sex"),
        "min_age": who.get("minimumAge"), "max_age": who.get("maximumAge"),
        "sites": [{k: site.get(k) for k in ("facility", "city", "country", "status")} for site in part("contactsLocationsModule").get("locations", [])],
    }
