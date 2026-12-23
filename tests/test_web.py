from http.server import ThreadingHTTPServer
import io
import json
import threading
import urllib.error
import urllib.request

import pytest

from trial_desk.plan import Plan
from trial_desk.registry import RegistryError, Result, Study, overview, study_detail
from trial_desk.web import Limits, Unavailable, cached, make_handler, openrouter

STUDY = Study("NCT00000001", "A <b>study</b>", "RECRUITING", ("PHASE3",), "2024-01", "Sponsor", 12)


def execute(plan):
    return Result(41, (STUDY,), "https://clinicaltrials.gov/api/v2/studies?x=1")


@pytest.fixture
def serve():
    servers = []

    def start(planner=lambda q: Plan("count", condition="asthma"), limits=None, execute=execute, detail=lambda nct_id: {"nct_id": nct_id}):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(planner, limits or Limits(), execute, detail))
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
    assert "Search clinical trials in plain English" in send("/")[1]
    assert send("/app.js")[0] == send("/style.css")[0] == 200
    assert send("/web.py")[0] == send("/../web.py")[0] == 404


def test_study_detail_takes_only_a_registry_id(serve):
    send = serve()
    assert json.loads(send("/api/study/NCT00000001")[1]) == {"nct_id": "NCT00000001"}
    assert send("/api/study/NCT1")[0] == send("/api/study/NCT00000001/x")[0] == 404


def test_count_question_returns_total_and_studies(serve):
    status, body = serve()("/api/ask", {"question": "How many asthma trials?"})
    data = json.loads(body)
    assert status == 200 and data["total"] == 41
    assert data["plan"]["operation"] == "count"
    assert data["studies"][0]["nct_id"] == "NCT00000001"


def test_refusal_makes_no_registry_call(serve):
    def never(plan):
        raise AssertionError("the registry was called")
    send = serve(planner=lambda q: Plan("refuse", refusal="medical_advice"), execute=never)
    status, body = send("/api/ask", {"question": "Which trial should I join?"})
    assert status == 200 and json.loads(body)["outcome"] == "refused"


def test_changed_filters_are_validated_and_need_no_model(serve):
    def never(question):
        raise AssertionError("the model was called")
    send = serve(planner=never)
    assert send("/api/search", {"plan": {"operation": "count", "condition": "asthma"}})[0] == 200
    assert send("/api/search", {"plan": {"operation": "count", "condition": "x] OR AREA[y"}})[0] == 400
    assert send("/api/search", {"plan": {"operation": "count"}})[0] == 400


@pytest.mark.parametrize("body", [{"question": "x" * 301}, {"question": ""}, ["not", "an", "object"], {"question": "y" * 5000}])
def test_bad_requests_are_rejected(serve, body):
    assert serve()("/api/ask", body)[0] == 400


def test_registry_failure_shows_no_result(serve):
    def broken(plan):
        raise RegistryError("HTTP 500")
    status, body = serve(execute=broken)("/api/ask", {"question": "How many asthma trials?"})
    assert status == 502 and "total" not in json.loads(body)


def test_each_visitor_has_a_limit(serve):
    send = serve(limits=Limits(per_minute=1))
    ask = lambda address: send("/api/ask", {"question": "asthma trials"}, {"X-Forwarded-For": address})[0]
    assert [ask("1.1.1.1"), ask("1.1.1.1"), ask("2.2.2.2"), ask("9.9.9.9, 1.1.1.1")] == [200, 503, 200, 503]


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


def test_overview_asks_for_the_best_matches_with_countries():
    urls = []

    def fetch(url, timeout):
        urls.append(url)
        sites = [{"country": "France"}, {"country": "France"}, {"country": "Chile"}]
        return {"totalCount": 5000, "studies": [{"protocolSection": {"identificationModule": {"nctId": "NCT00000001"},
                                                                     "contactsLocationsModule": {"locations": sites}}}]}
    result = overview(Plan("count", condition="asthma"), fetch)
    assert result.total == 5000 and result.studies[0].countries == ("Chile", "France")
    assert "pageSize=1000" in urls[0] and "sort=%40relevance" in urls[0]
    overview(Plan("count", phase=("PHASE3",)), fetch)
    assert "sort=EnrollmentCount%3Adesc" in urls[1]


def test_study_detail_survives_an_almost_empty_record():
    record = study_detail("NCT00000001", lambda url, timeout: {"protocolSection": {}})
    assert record["sites"] == [] and record["summary"] == "" and record["status"] == "UNKNOWN"


def test_repeated_searches_use_the_kept_answer():
    calls = []
    search = cached(lambda plan: calls.append(plan) or len(calls), 4)
    assert search(Plan("count", condition="asthma")) == search(Plan("count", condition="asthma"))
    assert len(calls) == 1
