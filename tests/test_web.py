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


def use(name, **arguments):
    return {"content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def script(*replies):
    """A model that gives these replies in order, and keeps the messages it was sent."""
    left, sent = list(replies), []

    def call(messages, tools=None, last=False):
        sent.append(json.loads(json.dumps(messages)))
        return left.pop(0) if left else {"content": "One trial tests a drug [NCT00000001]."}
    call.sent = sent
    return call


def events(body):
    return [json.loads(part[6:]) for part in body.split("\n\n") if part]


def study(nct_id="NCT00000001"):
    return {"nct_id": nct_id, "title": "A <b>study</b>", "status": "RECRUITING", "phases": ["PHASE3"], "sponsor": "S", "enrollment": 12,
            "start_date": "2024-01", "min_age": "6 Years", "max_age": None, "summary": "Text", "treatments": ["Drug"],
            "treatment_types": ["DRUG"], "sites": [{"lat": 1.0, "lon": 2.0, "city": "Lyon", "country": "France"}], "near": None}


def found(*args):
    return {"total": 41, "studies": [study()], "source": "https://clinicaltrials.gov/api/v2/studies?x=1"}


def nothing(*args):
    return {"total": 41, "read": 41, "conditions": [], "kinds": [], "phases": []}


def never(*args):
    raise AssertionError("this must not be called")


@pytest.fixture
def serve():
    servers = []

    def start(call=None, limits=None, explore=found, locate=lambda city, country: (45.7, 4.8, "France"),
              detail=lambda nct_id: {"nct_id": nct_id, "status": "COMPLETED", "description": "", "criteria": "", "sites": []}, survey=nothing):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Desk(call or script(use("search_trials", **ASTHMA)), explore, locate, detail, survey=survey, matches=never), limits or Limits()))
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






def test_changed_filters_are_validated_and_need_no_model(serve):
    send = serve(call=never)
    assert send("/api/search", {"view": ASTHMA})[0] == 200
    for bad in ({"condition": "x] OR AREA[y"}, {}, {"city": "x] OR AREA[y"}, {"city": "Lyon", "age": 200}, {"condition": "asthma", "limit": 5}):
        assert send("/api/search", {"view": bad})[0] == 400


@pytest.mark.parametrize("body", [{"question": "x" * 301}, {"question": ""}, ["not", "an", "object"], {"question": "y" * 9000}])
def test_bad_requests_are_rejected(serve, body):
    assert serve()("/api/ask", body)[0] == 400



def test_an_empty_search_offers_changes_that_find_something(serve):
    def explore(plan, point, within_km, age, treatment_type, words):
        return found() if age is None else {"total": 0, "studies": [], "source": ""}
    data = json.loads(serve(explore=explore)("/api/search", {"view": {**ASTHMA, "city": "Lyon", "age": 12}})[1])
    assert [(x["label"], x["total"]) for x in data["instead"]] == [("Any age", 41)]


def test_each_visitor_has_a_limit(serve):
    send = serve(limits=Limits(per_minute=1))
    ask = lambda address: send("/api/ask", {"question": "asthma trials"}, {"X-Forwarded-For": address})[0]
    assert [ask("1.1.1.1"), ask("1.1.1.1"), ask("2.2.2.2"), ask("9.9.9.9, 1.1.1.1")] == [200, 503, 200, 503]


def test_an_answer_may_cite_only_the_records_it_was_given():
    write = lambda reply: write_answer(lambda messages: {"content": reply}, "q", None, [study()])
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
    result = explore(Plan("count", condition="asthma"), (45.7, 4.8), 500, 12, "DRUG", fetch=fetch)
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
    desk = Desk(lambda m: prompts.append(m[0]["content"]) or {"content": "Most test drugs. One is [NCT00000001]."}, explore, never, never, lambda *a: counts, count)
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
    assert call([])["content"] == "{}" and asked == ["first:free", "second:free"]
    with pytest.raises(Unavailable, match="limit for today"):
        call([])


def test_model_needs_a_key(monkeypatch):
    monkeypatch.delenv("TRIAL_DESK_OPENROUTER_KEY", raising=False)
    with pytest.raises(Unavailable, match="No model"):
        openrouter(Limits())([])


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



def test_a_word_is_searched_in_the_whole_record_and_validated():
    from trial_desk.assistant import parse_view
    from trial_desk.registry import _view_params
    view = parse_view({"condition": "iron deficiency", "words": "ferritin"})
    assert view.to_dict() == {"condition": "iron deficiency", "words": "ferritin"}
    params = _view_params(view.plan, None, 200, None, None, view.words)
    assert (params["query.cond"], params["query.term"]) == ("iron deficiency", "ferritin")
    for bad in ("x] OR AREA[y", "iron OR gout"):
        with pytest.raises(PlanError):
            parse_view({"condition": "asthma", "words": bad})


def test_the_agent_searches_again_when_the_first_search_finds_nothing(serve):
    explore = lambda plan, *rest: found() if rest[-1] == "ferritin" else {"total": 0, "studies": [], "source": ""}
    model = script(use("search_trials", condition="iron deficiency ferritine"), use("search_trials", condition="iron deficiency", words="ferritin"))
    history = [{"question": "iron deficiency trials", "answer": "Most test iron."}]
    status, body = serve(call=model, explore=explore)("/api/ask", {"question": "what about ferritine", "history": history, "view": {"condition": "iron deficiency"}})
    steps = events(body)
    assert status == 200 and [e["total"] for e in steps if "done" in e] == [0, 41]
    assert steps[-1]["view"] == {"condition": "iron deficiency", "words": "ferritin"} and "[NCT00000001]" in steps[-1]["text"]
    assert steps[-1]["studies"][0]["sites"] == [[2.0, 1.0, "Lyon", "France"]]
    assert '"condition": "iron deficiency"' in model.sent[0][0]["content"] and model.sent[0][1]["content"] == "iron deficiency trials"
    assert json.loads(model.sent[1][-1]["content"])["total"] == 0


def test_the_agent_must_look_before_it_answers_and_cite_what_it_saw(serve):
    model = script({"content": "Trust me [NCT00000009]."}, use("search_trials", **ASTHMA), {"content": "One tests a drug [NCT00000009]."})
    final = events(serve(call=model)("/api/ask", {"question": "asthma trials"})[1])[-1]
    assert "not looked at any trial" in model.sent[1][-1]["content"] and "NCT00000009" in model.sent[3][-1]["content"]
    assert final["text"] == "One trial tests a drug [NCT00000001]."


def test_a_bad_tool_call_is_returned_to_the_agent(serve):
    model = script(use("search_trials", condition="asthma OR gout"), use("search_trials", **ASTHMA))
    final = events(serve(call=model)("/api/ask", {"question": "asthma trials"})[1])[-1]
    assert "Correct the call" in model.sent[1][-1]["content"] and final["total"] == 41


def test_reading_one_trial_keeps_the_list_and_gives_its_status(serve):
    final = events(serve(call=script(use("read_trial", nct_id="NCT00000001")))("/api/ask", {"question": "the first one?", "view": ASTHMA})[1])[-1]
    assert (final["nct_id"], final["status"]) == ("NCT00000001", "COMPLETED") and "studies" not in final


def test_the_agent_can_decline_and_makes_no_registry_call(serve):
    final = events(serve(call=script(use("decline", reason="medical_advice")), explore=never)("/api/ask", {"question": "Which should I join?"})[1])[-1]
    assert final["outcome"] == "refused" and "cannot advise" in final["message"]


def test_the_loop_ends(serve):
    model = script(*[use("search_trials", **ASTHMA)] * 20)
    final = events(serve(call=model)("/api/ask", {"question": "asthma trials"})[1])[-1]
    assert len(model.sent) == 7 and final["total"] == 41 and final["text"] is None


def test_registry_failure_shows_no_result(serve):
    def broken(*args):
        raise RegistryError("HTTP 500")
    body = serve(call=script(*[use("search_trials", **ASTHMA)] * 20), explore=broken)("/api/ask", {"question": "asthma trials"})[1]
    assert "did not answer" in events(body)[-1]["error"] and "total" not in body


def test_a_long_answer_is_sent_back_once_and_bold_is_removed(serve):
    model = script(use("search_trials", **ASTHMA), {"content": "word " * 130 + "[NCT00000001]"}, {"content": "**One** tests a drug [NCT00000001]."})
    final = events(serve(call=model)("/api/ask", {"question": "asthma trials"})[1])[-1]
    assert "too long" in model.sent[2][-1]["content"] and final["text"] == "One tests a drug [NCT00000001]."


def test_a_partial_breakdown_reaches_the_model_as_shares_and_not_as_totals(serve):
    partial = lambda *args: {"total": 17150, "read": 5000, "conditions": [], "kinds": [("DRUG", 2050)], "phases": [("PHASE2", 1278)]}
    model = script(use("search_trials", **ASTHMA))
    serve(call=model, survey=partial)("/api/ask", {"question": "asthma trials"})
    given = json.loads(model.sent[1][-1]["content"])["breakdown"]
    assert given["kinds"] == [["DRUG", "41%"]] and given["phases"] == [["PHASE2", "26%"]] and "5,000 of 17,150" in given["basis"]


def test_a_broad_answer_may_describe_the_whole_set_without_a_citation(serve):
    model = script(use("search_trials", **ASTHMA), {"content": "Many of these trials test a drug."})
    final = events(serve(call=model)("/api/ask", {"question": "asthma trials"})[1])[-1]
    assert len(model.sent) == 2 and final["text"] == "Many of these trials test a drug."


def test_a_narrow_answer_still_needs_a_citation_and_the_check_is_kept_private(serve):
    few = lambda *args: found() | {"total": 3}
    model = script(use("search_trials", **ASTHMA), {"content": "One tests a drug."})
    final = events(serve(call=model, explore=few)("/api/ask", {"question": "asthma trials"})[1])[-1]
    sent_back = model.sent[2][-1]["content"]
    assert "Cite the trials" in sent_back and "did not see" in sent_back and "asthma trials" in sent_back
    assert final["text"] == "One trial tests a drug [NCT00000001]."
