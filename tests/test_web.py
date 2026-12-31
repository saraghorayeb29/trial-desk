from http.server import ThreadingHTTPServer
import io
import json
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

from trial_desk.assistant import for_answer, parse_view, write_answer
from trial_desk.plan import Plan, PlanError
from trial_desk.registry import RegistryError, explore, locate, study_detail, survey
from trial_desk.web import Desk, Limits, Unavailable, cached, make_handler, openrouter

ASTHMA = {"condition": "asthma", "status": ["RECRUITING"]}
SEARCH = json.dumps({"action": "search", **ASTHMA})


def study(nct_id="NCT00000001"):
    return {"nct_id": nct_id, "title": "A <b>study</b>", "status": "RECRUITING", "phases": ["PHASE3"], "sponsor": "S", "enrollment": 12,
            "start_date": "2024-01", "min_age": "6 Years", "max_age": None, "summary": "Text", "treatments": ["Drug"],
            "treatment_types": ["DRUG"], "sites": [{"lat": 1.0, "lon": 2.0, "city": "Lyon", "country": "France"}], "near": None}


def found(*args):
    return {"total": 41, "studies": [study()], "source": "https://clinicaltrials.gov/api/v2/studies?x=1"}


def never(*args):
    raise AssertionError("this must not be called")


@pytest.fixture
def serve():
    servers = []

    def start(call=lambda prompt: SEARCH, limits=None, explore=found, locate=lambda city, country: (45.7, 4.8, "France"),
              detail=lambda nct_id: {"nct_id": nct_id, "description": "", "criteria": "", "sites": []}):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Desk(call, explore, locate, detail), limits or Limits()))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)

        def send(path, body=None, headers=None):
            data = None if body is None else json.dumps(body).encode()
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}{path}", data=data, headers=headers or {})
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status, response.read().decode()
            except urllib.error.HTTPError as error:
                return error.code, error.read().decode()
        return send
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_page_loads_and_other_paths_do_not(serve):
    send = serve()
    assert "Ask about clinical trials" in send("/")[1]
    assert send("/app.js")[0] == send("/style.css")[0] == send("/map.json")[0] == 200
    assert send("/web.py")[0] == send("/../web.py")[0] == 404


def test_study_detail_takes_only_a_registry_id(serve):
    send = serve()
    assert json.loads(send("/api/study/NCT00000001")[1])["nct_id"] == "NCT00000001"
    assert send("/api/study/NCT1")[0] == send("/api/study/NCT00000001/x")[0] == 404


def test_question_returns_filters_and_studies(serve):
    status, body = serve()("/api/ask", {"question": "asthma trials"})
    data = json.loads(body)
    assert status == 200 and data["total"] == 41 and data["view"] == ASTHMA
    assert data["studies"][0]["sites"] == [[2.0, 1.0, "Lyon", "France"]]


def test_follow_up_sends_the_current_filters_and_list_to_the_model(serve):
    prompts = []
    send = serve(call=lambda prompt: prompts.append(prompt) or json.dumps({"action": "study", "nct_id": "NCT00000001"}))
    data = json.loads(send("/api/ask", {"question": "What about the first one?", "history": ["asthma trials"], "view": ASTHMA})[1])
    assert data == {"outcome": "study", "nct_id": "NCT00000001"}
    assert '"condition": "asthma"' in prompts[0] and "NCT00000001" in prompts[0] and "asthma trials" in prompts[0]


def test_a_study_the_user_never_saw_is_not_opened(serve):
    send = serve(call=lambda prompt: json.dumps({"action": "study", "nct_id": "NCT09999999"}))
    assert json.loads(send("/api/ask", {"question": "the first one", "view": ASTHMA})[1])["outcome"] == "refused"


def test_refusal_makes_no_registry_call(serve):
    send = serve(call=lambda prompt: '{"action": "refuse", "refusal": "medical_advice"}', explore=never)
    status, body = send("/api/ask", {"question": "Which trial should I join?"})
    assert status == 200 and json.loads(body)["outcome"] == "refused"


def test_changed_filters_are_validated_and_need_no_model(serve):
    send = serve(call=never)
    assert send("/api/search", {"view": ASTHMA})[0] == 200
    for bad in ({"condition": "x] OR AREA[y"}, {}, {"city": "x] OR AREA[y"}, {"city": "Lyon", "age": 200}, {"condition": "asthma", "limit": 5}):
        assert send("/api/search", {"view": bad})[0] == 400


@pytest.mark.parametrize("body", [{"question": "x" * 301}, {"question": ""}, ["not", "an", "object"], {"question": "y" * 9000}])
def test_bad_requests_are_rejected(serve, body):
    assert serve()("/api/ask", body)[0] == 400


def test_registry_failure_shows_no_result(serve):
    def broken(*args):
        raise RegistryError("HTTP 500")
    status, body = serve(explore=broken)("/api/ask", {"question": "asthma trials"})
    assert status == 502 and "total" not in json.loads(body)


def test_an_empty_search_offers_changes_that_find_something(serve):
    def explore(plan, point, within_km, age, treatment_type):
        return found() if age is None else {"total": 0, "studies": [], "source": ""}
    data = json.loads(serve(explore=explore)("/api/search", {"view": {**ASTHMA, "city": "Lyon", "age": 12}})[1])
    assert [(x["label"], x["total"]) for x in data["instead"]] == [("Any age", 41)]


def test_each_visitor_has_a_limit(serve):
    send = serve(limits=Limits(per_minute=1))
    ask = lambda address: send("/api/ask", {"question": "asthma trials"}, {"X-Forwarded-For": address})[0]
    assert [ask("1.1.1.1"), ask("1.1.1.1"), ask("2.2.2.2"), ask("9.9.9.9, 1.1.1.1")] == [200, 503, 200, 503]


def test_an_answer_may_cite_only_the_records_it_was_given():
    write = lambda reply: write_answer(lambda prompt: reply, "q", None, [study()])
    assert write("It tests a drug [NCT00000001].") == "It tests a drug [NCT00000001]."
    assert write("It tests a drug [NCT00000002].") is None and write("It tests a drug.") is None


def test_the_answer_step_reads_the_cities_in_the_country_searched():
    assert for_answer(study(), "france")["cities_in_france"] == ["Lyon"]
    assert not any(k.startswith("cities") for k in [*for_answer(study(), "Spain"), *for_answer(study())])


def test_a_place_or_an_age_alone_means_recruiting_trials():
    assert parse_view({"city": "Z\u00fcrich"}).to_dict() == {"status": ["RECRUITING"], "city": "Zurich", "within_km": 200}
    with pytest.raises(PlanError):
        parse_view({"condition": "asthma", "age": "12"})


def record(nct_id, *sites):
    return {"protocolSection": {"identificationModule": {"nctId": nct_id}, "contactsLocationsModule": {"locations": [
        {"city": city, "country": "France", "status": status, "geoPoint": {"lat": lat, "lon": 4.8}} for city, status, lat in sites]}}}


def test_the_nearest_open_site_comes_first():
    urls = []

    def fetch(url, timeout):
        urls.append(urllib.parse.unquote_plus(url))
        return {"totalCount": 2, "studies": [record("NCT00000001", ("Lyon", "COMPLETED", 45.7), ("Paris", "RECRUITING", 48.8)),
                                             record("NCT00000002", ("Grenoble", "RECRUITING", 45.1))]}
    result = explore(Plan("count", condition="asthma"), (45.7, 4.8), 500, 12, "DRUG", fetch)
    assert [(s["nct_id"], s["near"]["city"]) for s in result["studies"]] == [("NCT00000002", "Grenoble"), ("NCT00000001", "Paris")]
    assert "distance(45.7,4.8,500km)" in urls[0] and "AREA[MinimumAge]MISSING" in urls[0] and "AREA[InterventionType]DRUG" in urls[0]


def test_an_open_site_outside_the_radius_is_not_offered():
    fetch = lambda url, timeout: {"totalCount": 1, "studies": [record("NCT00000001", ("Lyon", "COMPLETED", 45.7), ("Paris", "RECRUITING", 48.8))]}
    near = explore(Plan("count", condition="asthma"), (45.7, 4.8), 200, fetch=fetch)["studies"][0]["near"]
    assert near["city"] == "Lyon" and near["lat"] == 45.7 and not near["open"]


def test_a_survey_counts_each_study_once_over_all_pages():
    raw = {"derivedSection": {"conditionBrowseModule": {"meshes": [{"term": "Crohn Disease"}]}}, "protocolSection": {
        "armsInterventionsModule": {"interventions": [{"type": "DRUG"}, {"type": "DRUG"}]}, "designModule": {"phases": ["PHASE2"]}}}
    fetch = lambda url, timeout: {"studies": [raw]} if "pageToken=x" in url else {"totalCount": 2, "studies": [raw], "nextPageToken": "x"}
    result = survey(Plan("count", condition="ibd"), fetch=fetch)
    assert result["read"] == 2 and result["kinds"] == [("DRUG", 2)] and result["conditions"] == [("Crohn Disease", 2)]


def test_a_broad_search_offers_only_conditions_inside_it():
    totals = {"ibd": 500, "Crohn Disease": 220, "Ulcerative Colitis": 210, "Psoriasis": 900}
    count = lambda plan, *rest: totals[plan.condition]
    explore = lambda plan, *rest: found() | {"total": count(plan)}
    counts = {"total": 500, "read": 500, "kinds": [("DRUG", 9)], "phases": [],
              "conditions": [("Crohn Disease", 200), ("Colitis, Ulcerative", 190), ("Psoriasis", 60)]}
    prompts = []
    desk = Desk(lambda p: prompts.append(p) or "Most test drugs. One is [NCT00000001].", explore, never, never, lambda *a: counts, count)
    cover = desk.cover(parse_view({"condition": "ibd"}))
    assert cover["ask"] == "condition" and [o["label"] for o in cover["options"]] == ["Crohn Disease", "Ulcerative Colitis"]
    assert desk.answer("ibd trials", {"condition": "ibd"}, None)["text"] and "Breakdown of all matching trials" in prompts[0]


def test_a_city_is_found_from_study_sites():
    fetch = lambda url, timeout: {"studies": [record("NCT00000001", ("Lyon", "RECRUITING", 45.7), ("Paris", "RECRUITING", 48.8))]}
    assert locate("lyon", None, fetch) == (45.7, 4.8, "France") and locate("Nowhere", None, fetch) is None


def test_model_falls_back_and_stops_at_the_daily_limit(monkeypatch):
    monkeypatch.setenv("TRIAL_DESK_OPENROUTER_KEY", "test")
    monkeypatch.setenv("TRIAL_DESK_MODELS", "first:free,second:free")
    asked = []

    def urlopen(request, timeout):
        model = json.loads(request.data)["model"]
        asked.append(model)
        if model == "first:free":
            raise urllib.error.HTTPError(request.full_url, 429, "busy", {}, None)
        return io.BytesIO(b'{"choices": [{"message": {"content": "{}"}}]}')
    call = openrouter(Limits(per_day=3), urlopen)
    assert call("prompt") == "{}" and asked == ["first:free", "second:free"]
    with pytest.raises(Unavailable, match="limit for today"):
        call("prompt")


def test_model_needs_a_key(monkeypatch):
    monkeypatch.delenv("TRIAL_DESK_OPENROUTER_KEY", raising=False)
    with pytest.raises(Unavailable, match="No model"):
        openrouter(Limits())("prompt")


def test_study_detail_survives_an_almost_empty_record():
    record = study_detail("NCT00000001", lambda url, timeout: {"protocolSection": {}})
    assert record["sites"] == [] and record["summary"] == "" and record["status"] == "UNKNOWN"


def test_repeated_searches_use_the_kept_answer():
    calls = []
    search = cached(lambda plan: calls.append(plan) or len(calls), 4)
    assert search(Plan("count", condition="asthma")) == search(Plan("count", condition="asthma"))
    assert len(calls) == 1


def test_country_forms_become_the_registry_name():
    from trial_desk.assistant import parse_view
    for given, name in (("USA", "United States"), ("U.S.", "United States"), ("UK", "United Kingdom"), ("Lyon, France", "France"), ("Spain", "Spain")):
        assert parse_view({"condition": "asthma", "city": "X", "city_country": given}).city_country == name
        assert parse_view({"condition": "asthma", "country": given}).plan.country == name


def test_small_format_slips_from_the_model_are_accepted():
    from trial_desk.assistant import _parse_reply
    reply = '{"action": "search", "filters": {"condition": "asthma", "treatment_type": ["DEVICE"]}}'
    action, view = _parse_reply(reply)
    assert (action, view.plan.condition, view.treatment_type) == ("search", "asthma", "DEVICE")
