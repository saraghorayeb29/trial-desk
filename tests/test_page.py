"""Browser tests for the page. The registry and model are deterministic fakes."""
from http.server import ThreadingHTTPServer
import os
import re
import threading
import time

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from trial_desk.registry import RegistryError
from trial_desk.web import Desk, Limits, Unavailable, make_handler

pw = pytest.importorskip("playwright.sync_api")
expect = pw.expect


def study(name, n):
    return {"nct_id": f"NCT{sum(map(ord, name)):04d}{n:04d}", "title": f"{name.title()} study {n}", "status": "RECRUITING",
            "phases": ["PHASE3"], "sponsor": "S", "enrollment": 12, "start_date": "2024-01", "min_age": "6 Years",
            "max_age": None, "summary": "Text <img src=x onerror=window.hacked=1>", "measures": [], "treatments": ["Drug"],
            "treatment_types": ["DRUG"], "sites": [{"lat": 45.7, "lon": 4.8, "city": "Lyon", "country": "France"}], "near": None}


def explore(plan, point, within, age, kind, words):
    if plan.condition == "broken":
        raise RegistryError("HTTP 500")
    total = 0 if age == 99 else {"asthma": 3, "eczema": 2, "cancer": 500}.get(plan.condition, 1)
    return {"total": total, "studies": [study(plan.condition or "any", n) for n in range(1, min(total, 200) + 1)], "source": ""}


def detail(nct_id):
    time.sleep(.15 if nct_id.endswith("0001") else .01)
    return {"nct_id": nct_id, "url": "https://clinicaltrials.gov/study/" + nct_id, "title": "Record " + nct_id,
            "status": "RECRUITING", "summary": "A summary.", "description": "", "conditions": [], "interventions": [],
            "outcomes": [], "criteria": "Adults", "sex": "ALL", "min_age": None, "max_age": None,
            "sites": [{"facility": "Hospital", "city": "Lyon", "country": "France", "status": "RECRUITING", "geoPoint": None}]}


def reply(messages, info):
    last = messages[-1].parts[-1]
    if not info.function_tools:
        return ModelResponse(parts=[TextPart(f"You would visit the clinic [{re.findall(r'NCT[0-9]{8}', last.content)[-1]}].")])
    if isinstance(last, ToolReturnPart):
        ids = re.findall(r"NCT\d{8}", last.model_response_str())
        return ModelResponse(parts=[TextPart(f"One trial tests a drug [{ids[0]}]." if ids else "No trial.")])
    if "busy" in last.content:
        raise Unavailable("The free model is busy. Try again in a minute.")
    if "best" in last.content:
        return ModelResponse(parts=[ToolCallPart("decline", {"reason": "medical_advice"})])
    return ModelResponse(parts=[ToolCallPart("search_trials", {"condition": last.content.split()[-1]})])


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as play:
        browser = play.chromium.launch(channel=os.environ.get("TRIAL_DESK_BROWSER", "chrome"))
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    survey = lambda *a: {"total": 500, "read": 500, "conditions": [], "kinds": [("DRUG", 300), ("DEVICE", 100)], "phases": [("PHASE2", 90), ("PHASE3", 80)]}
    desk = Desk(FunctionModel(reply), explore, lambda *a: (45.7, 4.8, "France"), detail, survey, lambda *a: 1)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(desk, Limits(per_minute=1000)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.route(lambda u: "127.0.0.1" not in u, lambda route: route.abort())
    page = context.new_page()
    page.set_default_timeout(8000)
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.address = f"http://127.0.0.1:{server.server_address[1]}/"
    page.goto(page.address)
    yield page
    context.close(); server.shutdown(); server.server_close()
    assert not page.errors, page.errors


def ask(page, text, selector="#home .ask"):
    page.locator(selector + " input").fill(text)
    page.locator(selector + " input").press("Enter")
    expect(page.locator(".turn h2").last).to_have_text(text)
    expect(page.locator(".turn .wait")).to_have_count(0)


def follow(page, text):
    ask(page, text, ".follow")


def shows(page, name):
    expect(page.locator(".card h3").first).to_contain_text(name.title())


def test_back_from_trial_returns_to_results(page):
    ask(page, "trials asthma")
    page.locator(".card").first.click()
    expect(page.locator("#panel h2")).to_be_visible()
    page.go_back()
    expect(page.locator("#panel")).to_be_hidden()
    shows(page, "asthma")


def test_back_and_forward_restore_conversation_and_results(page):
    ask(page, "trials asthma")
    follow(page, "actually eczema")
    shows(page, "eczema")
    page.go_back(); shows(page, "asthma")
    expect(page.locator(".turn")).to_have_count(1)
    page.go_forward(); shows(page, "eczema")
    expect(page.locator(".turn")).to_have_count(2)


def test_back_from_first_results_returns_home(page):
    ask(page, "trials asthma")
    page.go_back()
    expect(page.locator("#home")).to_be_visible()
    expect(page.locator(".card")).to_have_count(0)
    page.go_forward(); shows(page, "asthma")


def test_filter_change_is_in_history(page):
    ask(page, "trials asthma")
    with page.expect_response(re.compile(r"/api/search$")) as response:
        page.get_by_label("Any phase").select_option("PHASE3")
    assert response.value.ok
    expect(page.get_by_label("Any phase")).to_have_value("PHASE3")
    page.go_back()
    expect(page.get_by_label("Any phase")).to_have_value("")


def test_reload_restores_results_and_conversation(page):
    ask(page, "trials asthma"); follow(page, "actually eczema")
    page.reload(); shows(page, "eczema")
    expect(page.locator(".turn")).to_have_count(2)


def test_double_click_asks_once(page):
    page.locator("#home .ask input").fill("trials asthma")
    page.locator("#home .ask button").dblclick()
    shows(page, "asthma")
    expect(page.locator(".turn")).to_have_count(1)


def test_failures_leave_a_working_page(page):
    ask(page, "busy")
    expect(page.locator(".turn").last).to_contain_text("busy")
    follow(page, "trials asthma"); shows(page, "asthma")


def test_involve_stays_in_panel(page):
    ask(page, "trials asthma")
    page.locator(".card").first.click()
    page.get_by_role("button", name="What would it involve?").click()
    expect(page.locator("#involve")).to_contain_text("visit the clinic")
    expect(page.locator(".turn")).to_have_count(1)


def test_last_rapidly_opened_trial_wins(page):
    ask(page, "trials asthma")
    ids = page.locator(".card").evaluate_all("x => x.map(c => c.dataset.id)")
    page.evaluate("ids => { open(ids[0]); open(ids[1]); }", ids)
    expect(page.locator("#panel h2")).to_have_text("Record " + ids[1])


def test_escape_closes_panel_and_restores_focus(page):
    ask(page, "trials asthma")
    card = page.locator(".card").nth(1)
    card.focus(); page.keyboard.press("Enter")
    expect(page.locator("#panel .close")).to_be_focused()
    page.keyboard.press("Escape")
    expect(page.locator("#panel")).to_be_hidden()
    expect(card).to_be_focused()


def test_registry_text_is_text_not_html(page):
    ask(page, "trials asthma")
    assert page.evaluate("window.hacked") is None


@pytest.mark.parametrize("width", [320, 390, 768, 1280])
def test_layout_fits(page, width):
    page.set_viewport_size({"width": width, "height": 740})
    ask(page, "trials cancer")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if width <= 860:
        page.locator(".turn .see").click()
    page.locator(".card").first.click()
    expect(page.locator("#panel .close")).to_be_in_viewport()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_removing_only_filter_gives_plain_message(page):
    ask(page, "trials asthma")
    page.locator("#filters .f", has_text="Condition").get_by_label("Remove").click()
    expect(page.locator("#results [role=alert]")).to_contain_text("Add a filter")
    assert "plan" not in page.locator("#results [role=alert]").inner_text()


def test_a_question_after_going_back_continues_from_that_point(page):
    sent = []
    page.on("request", lambda r: sent.append(r.post_data_json) if r.url.endswith("/api/ask") else None)
    ask(page, "trials asthma"); first = page.evaluate("state.session")
    follow(page, "actually eczema"); assert page.evaluate("state.session") not in (None, first)
    page.go_back(); shows(page, "asthma")
    follow(page, "what about gout")
    assert sent[-1]["session"] == first and [h["question"] for h in sent[-1]["history"]] == ["trials asthma"]


@pytest.mark.parametrize("width", [390, 1000, 1440])
def test_a_long_conversation_scrolls_alone_and_never_moves_the_results(page, width):
    page.set_viewport_size({"width": width, "height": 760})
    ask(page, "trials asthma")
    top = page.evaluate("document.querySelector('.card').getBoundingClientRect().top")
    for n in range(12):
        follow(page, f"question {n} about asthma")
    expect(page.locator(".turn")).to_have_count(13)
    assert page.evaluate("document.querySelector('.card').getBoundingClientRect().top") == top
    assert page.evaluate("document.querySelector('#talk').scrollHeight > document.querySelector('#talk').clientHeight")
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")
    expect(page.locator(".turn h2").last).to_be_in_viewport()
    expect(page.locator(".follow input")).to_be_in_viewport()
    if width > 860:
        expect(page.locator(".card").first).to_be_in_viewport()


def test_on_a_phone_the_chat_and_results_take_turns(page):
    page.set_viewport_size({"width": 390, "height": 760})
    ask(page, "trials asthma")
    expect(page.locator(".card").first).not_to_be_visible()
    page.locator(".turn .see").click()
    expect(page.locator(".card").first).to_be_visible()
    expect(page.locator(".follow input")).not_to_be_visible()
    page.locator("#tabs button", has_text="Chat").click()
    expect(page.locator(".turn h2")).to_be_visible()


def test_a_suggestion_answers_in_the_chat_and_joins_the_conversation(page):
    ask(page, "trials cancer")
    page.locator("#suggest input").fill("Lyon")
    page.locator("#suggest button").click()
    expect(page.locator(".turn h2").last).to_have_text("Near Lyon")
    expect(page.locator(".turn").last).to_contain_text("visit the clinic")
    expect(page.locator(".turn")).to_have_count(2)
    page.go_back()
    expect(page.locator(".turn")).to_have_count(1)


def test_on_a_phone_nothing_from_the_map_shows_over_the_chat(page):
    page.set_viewport_size({"width": 390, "height": 760})
    ask(page, "trials asthma")
    expect(page.locator("#right")).to_be_hidden()
    page.locator(".turn .cite").first.click()
    expect(page.locator("#panel h2")).to_be_visible()
    page.locator("#panel .close").click()
    expect(page.locator(".turn h2")).to_be_visible()
    assert page.locator("header").bounding_box()["height"] < 60
