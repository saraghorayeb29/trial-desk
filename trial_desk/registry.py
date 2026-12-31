"""Run a validated Plan against the public ClinicalTrials.gov API (version 2)."""
from collections import Counter
from dataclasses import dataclass
import json
import math
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from .plan import ESSIE_OPERATORS, SAFE_TEXT, Plan, PlanError

API = "https://clinicaltrials.gov/api/v2/studies"
SITE = "https://clinicaltrials.gov/study/"
FIELDS = "NCTId,BriefTitle,OverallStatus,Phase,StartDate,LeadSponsorName,EnrollmentCount"
PAGE_SIZE = 1000  # the registry's largest page
DETAIL_FIELDS = ("NCTId,BriefTitle,BriefSummary,DetailedDescription,OverallStatus,Condition,InterventionName,InterventionType,EligibilityCriteria,Sex,"
                 "MinimumAge,MaximumAge,PrimaryOutcomeMeasure,LocationFacility,LocationCity,LocationCountry,LocationStatus,LocationGeoPoint")
SITE_FIELDS = FIELDS + (",BriefSummary,PrimaryOutcomeMeasure,MinimumAge,MaximumAge,InterventionType,InterventionName,LocationFacility,LocationCity,"
                        "LocationCountry,LocationStatus,LocationGeoPoint")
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
        "description": part("descriptionModule").get("detailedDescription", ""),
        "conditions": part("conditionsModule").get("conditions", []),
        "interventions": [{"type": i.get("type", ""), "name": i.get("name", "")} for i in part("armsInterventionsModule").get("interventions", [])],
        "outcomes": [o.get("measure", "") for o in part("outcomesModule").get("primaryOutcomes", [])],
        "criteria": who.get("eligibilityCriteria", ""), "sex": who.get("sex"),
        "min_age": who.get("minimumAge"), "max_age": who.get("maximumAge"),
        "sites": [{k: site.get(k) for k in ("facility", "city", "country", "status", "geoPoint")} for site in part("contactsLocationsModule").get("locations", [])],
    }


def plain(text: str) -> str:
    """Remove accents, because the registry writes Zurich and Sao Paulo without them."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def locate(city: str, country: str | None, fetch=_fetch, retries: int = 2, timeout: float = 20.0, sleep=time.sleep):
    """(latitude, longitude, country) of a city, read from the registry's own study sites. None when no site is there."""
    params = {"query.locn": plain(city), "fields": "LocationCity,LocationCountry,LocationGeoPoint", "pageSize": "50"}
    if country:
        params["filter.advanced"] = f'AREA[LocationCountry]"{plain(country)}"'
    payload = _request(API + "?" + urllib.parse.urlencode(params), fetch, retries, timeout, sleep)
    found = Counter()
    for raw in payload.get("studies", ()):
        for site in raw.get("protocolSection", {}).get("contactsLocationsModule", {}).get("locations", ()):
            same = plain(site.get("city", "")).casefold() == plain(city).casefold()
            if same and site.get("geoPoint") and (not country or plain(site.get("country", "")).casefold() == plain(country).casefold()):
                found[(site["geoPoint"]["lat"], site["geoPoint"]["lon"], site.get("country"))] += 1
    return found.most_common(1)[0][0] if found else None


def _view_params(plan: Plan, point, within_km: int, age: int | None, treatment_type: str | None, words: str | None) -> dict[str, str]:
    if words and (not SAFE_TEXT.fullmatch(words) or ESSIE_OPERATORS.search(words)):
        raise PlanError("words contains disallowed query syntax")
    params = build_params(plan) | {"sort": "@relevance" if plan.condition or plan.intervention or words else "EnrollmentCount:desc"}
    if words:  # anywhere in the record, not only in the condition
        params["query.term"] = words
    clauses = [params["filter.advanced"]] if "filter.advanced" in params else []
    if age is not None:  # a study that states no limit accepts every age
        clauses += [f"(AREA[MinimumAge]RANGE[MIN, {age} years] OR AREA[MinimumAge]MISSING)",
                    f"(AREA[MaximumAge]RANGE[{age} years, MAX] OR AREA[MaximumAge]MISSING)"]
    if treatment_type:
        clauses.append(f"AREA[InterventionType]{treatment_type}")
    if clauses:
        params["filter.advanced"] = " AND ".join(clauses)
    if point:
        params["filter.geo"] = f"distance({point[0]},{point[1]},{within_km}km)"
    return params


def matches(plan: Plan, point=None, within_km: int = 200, age: int | None = None, treatment_type: str | None = None, words: str | None = None,
            fetch=_fetch, retries: int = 2, timeout: float = 20.0, sleep=time.sleep) -> int:
    """Only the number of matching studies, which is much faster than reading them."""
    params = _view_params(plan, point, within_km, age, treatment_type, words) | {"fields": "NCTId", "pageSize": "1"}
    return _request(API + "?" + urllib.parse.urlencode(params), fetch, retries, timeout, sleep).get("totalCount", 0)


def survey(plan: Plan, point=None, within_km: int = 200, age: int | None = None, treatment_type: str | None = None, words: str | None = None,
           fetch=_fetch, retries: int = 2, timeout: float = 40.0, sleep=time.sleep) -> dict:
    """What the matching studies cover: how many have each condition, kind of treatment and phase. Reads up to 5,000 studies."""
    params = _view_params(plan, point, within_km, age, treatment_type, words) | {
        "fields": "NCTId,ConditionMeshTerm,InterventionType,Phase", "pageSize": str(PAGE_SIZE)}
    conditions, kinds, phases, read, total = Counter(), Counter(), Counter(), 0, 0
    for _ in range(5):
        payload = _request(API + "?" + urllib.parse.urlencode(params), fetch, retries, timeout, sleep)
        total = payload.get("totalCount", total)
        for raw in payload.get("studies", ()):
            section = raw.get("protocolSection", {})
            read += 1
            conditions.update({m["term"] for m in raw.get("derivedSection", {}).get("conditionBrowseModule", {}).get("meshes", ())})
            kinds.update({i["type"] for i in section.get("armsInterventionsModule", {}).get("interventions", ()) if i.get("type")})
            phases.update(p for p in section.get("designModule", {}).get("phases", ()) if p != "NA")
        if not payload.get("nextPageToken"):
            break
        params["pageToken"] = payload["nextPageToken"]
    return {"total": total, "read": read, "conditions": conditions.most_common(8), "kinds": kinds.most_common(6), "phases": sorted(phases.items())}


def explore(plan: Plan, point=None, within_km: int = 200, age: int | None = None, treatment_type: str | None = None, words: str | None = None,
            fetch=_fetch, retries: int = 2, timeout: float = 40.0, sleep=time.sleep) -> dict:
    """Matching studies with their sites. With a point, the studies with the nearest open site come first."""
    params = _view_params(plan, point, within_km, age, treatment_type, words) | {"fields": SITE_FIELDS, "pageSize": str(PAGE_SIZE if point else 200)}
    url = API + "?" + urllib.parse.urlencode(params)
    payload = _request(url, fetch, retries, timeout, sleep)
    if "totalCount" not in payload:
        raise RegistryError("registry response has no totalCount")
    studies = [_with_sites(raw, point, within_km) for raw in payload.get("studies", ())]
    if point:
        studies.sort(key=lambda s: (not s["near"], bool(s["near"]) and not s["near"]["open"], s["near"]["km"] if s["near"] else 0))
    return {"total": payload["totalCount"], "studies": studies, "source": url}


def _with_sites(raw: dict, point, within_km: int) -> dict:
    section, base = raw.get("protocolSection", {}), _study(raw)
    who = section.get("eligibilityModule", {})
    treatments = section.get("armsInterventionsModule", {}).get("interventions", ())
    sites = [{"lat": x["geoPoint"]["lat"], "lon": x["geoPoint"]["lon"], "city": x.get("city"), "country": x.get("country"),
              "facility": x.get("facility"), "status": x.get("status")}
             for x in section.get("contactsLocationsModule", {}).get("locations", ()) if x.get("geoPoint")]
    near = None
    if point and sites:
        is_open = lambda x: x["status"] in (None, "RECRUITING")
        km = lambda x: distance_km(point, (x["lat"], x["lon"]))
        best = min(sites, key=lambda x: (km(x) > within_km, not is_open(x), km(x)))  # an open site outside the radius does not count
        near = {"km": round(km(best)), "lat": best["lat"], "lon": best["lon"], "city": best["city"], "facility": best["facility"],
                "status": best["status"], "open": is_open(best)}
    return {"nct_id": base.nct_id, "title": base.title, "status": base.status, "phases": list(base.phases), "sponsor": base.sponsor,
            "enrollment": base.enrollment, "start_date": base.start_date, "min_age": who.get("minimumAge"), "max_age": who.get("maximumAge"),
            "summary": section.get("descriptionModule", {}).get("briefSummary", "")[:600],
            "measures": [o.get("measure", "") for o in section.get("outcomesModule", {}).get("primaryOutcomes", ())][:3],
            "treatments": [t.get("name", "") for t in treatments][:5], "treatment_types": sorted({t.get("type", "") for t in treatments} - {""}),
            "sites": sites, "near": near}
