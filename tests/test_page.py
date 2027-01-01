"""Browser tests for the page. The registry and model are deterministic fakes."""
from http.server import ThreadingHTTPServer
import json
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


CRITERIA = ("Inclusion Criteria:\n\n\\- Completed week 12\n\nExclusion Criteria:\n\n* A value \\>5 times the limit\n* Any of these:\n\n  1. Asthma\n  2. <b>Eczema</b>\n"
            "* Pregnancy")


def detail(nct_id):
    time.sleep(.15 if nct_id.endswith("0001") else .01)
    return {"nct_id": nct_id, "url": "https://clinicaltrials.gov/study/" + nct_id, "title": "Record " + nct_id,
            "status": "RECRUITING", "summary": "A summary.", "description": "", "conditions": [], "interventions": [],
            "outcomes": [], "criteria": CRITERIA, "sex": "ALL", "min_age": None, "max_age": None,
            "sites": [{"facility": "Hospital", "city": "Lyon", "country": "France", "status": "RECRUITING", "geoPoint": None}]}


def reply(messages, info):
    last = messages[-1].parts[-1]
    if not info.function_tools:
        return ModelResponse(parts=[TextPart(f"You would visit the clinic [{re.findall(r'NCT[0-9]{8}', last.content)[-1]}].")])
    if isinstance(last, ToolReturnPart):
        ids = re.findall(r"NCT\d{8}", last.model_response_str())
        return ModelResponse(parts=[TextPart(f"One trial tests a drug [{ids[0]}]." if ids else "No trial.")])
    if "slow" in last.content:
        time.sleep(1.5)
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


COVERED = """() => [...document.querySelectorAll('button, a, input, select, summary')].filter(e => {
  if (!e.checkVisibility() || e.closest('.maplibregl-map') || e.disabled) return false;
  const panel = document.querySelector('#panel');
  if (!panel.hidden && e.closest('#found, #right') || innerWidth <= 860 && !panel.hidden && e.closest('#chat')) return false;  // behind the open trial on purpose
  e.scrollIntoView({ block: 'center', inline: 'center' });
  const r = e.getBoundingClientRect(), at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return !at || !(e === at || e.contains(at) || at.contains(e) && at.closest('label, button, .f'));
}).map(e => e.outerHTML.slice(0, 90))"""


@pytest.mark.parametrize("width", [320, 390, 600, 860, 861, 1000, 1180, 1181, 1440])
def test_nothing_covers_a_control_in_any_state(page, width):
    page.set_viewport_size({"width": width, "height": 700})
    assert page.evaluate(COVERED) == []
    ask(page, "trials cancer")
    expect(page.locator("#suggest input")).to_be_attached()
    assert page.evaluate(COVERED) == []
    if width <= 860:
        page.locator("#tabs [data-tab=results]").click()
        assert page.evaluate(COVERED) == []
    page.locator(".card").first.click()
    expect(page.locator("#panel h2")).to_be_visible()
    assert page.evaluate(COVERED) == []
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight")


@pytest.mark.parametrize("start", ["chat", "results"])
@pytest.mark.parametrize("target", ["chat", "results"])
def test_a_tab_works_while_a_trial_is_open(page, start, target):
    page.set_viewport_size({"width": 600, "height": 800})
    ask(page, "trials asthma")
    page.locator(f"#tabs [data-tab={start}]").click()
    page.locator(".turn .cite" if start == "chat" else ".card").first.click()
    expect(page.locator("#panel h2")).to_be_visible()
    page.locator(f"#tabs [data-tab={target}]").click()
    expect(page.locator("#panel")).to_be_hidden()
    expect(page.locator("#chat" if target == "chat" else "#found")).to_be_visible()
    expect(page.locator("#found" if target == "chat" else "#chat")).to_be_hidden()
    page.go_back()
    expect(page.locator("#home")).to_be_visible()


def test_closing_a_trial_keeps_your_place_in_the_list_and_the_chat(page):
    ask(page, "trials cancer")
    page.locator(".more").click()
    expect(page.locator(".card")).to_have_count(40)
    page.locator(".card").nth(33).click()
    expect(page.locator("#panel h2")).to_be_visible()
    before = page.evaluate("document.querySelector('#found').scrollTop")
    for close in (lambda: page.locator("#panel .close").click(), page.go_back):
        close()
        expect(page.locator("#panel")).to_be_hidden()
        expect(page.locator(".card")).to_have_count(40)
        assert before > 500 and page.evaluate("document.querySelector('#found').scrollTop") == before
        page.locator(".card").nth(33).click()
        expect(page.locator("#panel h2")).to_be_visible()


def test_a_second_trial_replaces_the_first_so_back_returns_to_the_list(page):
    ask(page, "trials asthma")
    page.locator(".card").nth(1).click()
    expect(page.locator("#panel h2")).to_be_visible()
    page.locator(".turn .cite").first.click()
    page.go_back()
    expect(page.locator("#panel")).to_be_hidden(); shows(page, "asthma")


def test_going_back_while_an_answer_is_written_stops_it(page):
    ask(page, "trials asthma"); follow(page, "actually eczema")
    page.locator(".follow input").fill("slow gout"); page.locator(".follow input").press("Enter")
    expect(page.locator(".turn .wait")).to_have_count(1)
    page.go_back(); shows(page, "asthma")
    page.wait_for_timeout(2200)
    shows(page, "asthma"); expect(page.locator(".turn")).to_have_count(1)
    follow(page, "now cancer"); shows(page, "cancer")
    expect(page.locator(".turn")).to_have_count(2)


def test_a_trial_opened_while_waiting_stays_open_and_closes_to_the_new_answer(page):
    ask(page, "trials asthma")
    page.locator(".follow input").fill("slow eczema"); page.locator(".follow input").press("Enter")
    page.locator(".card").first.click()
    expect(page.locator(".turn .wait")).to_have_count(0)
    expect(page.locator("#panel h2")).to_be_visible()
    page.locator("#panel .close").click()
    expect(page.locator("#panel")).to_be_hidden(); shows(page, "eczema")
    page.go_back(); shows(page, "asthma")
    expect(page.locator("#panel")).to_be_hidden()


def test_asking_with_a_trial_open_leaves_no_dead_step(page):
    ask(page, "trials asthma")
    page.locator(".card").first.click()
    expect(page.locator("#panel h2")).to_be_visible()
    follow(page, "actually eczema"); shows(page, "eczema")
    page.go_back(); shows(page, "asthma")
    expect(page.locator("#panel")).to_be_hidden()


def test_the_newest_filter_change_wins(page):
    ask(page, "trials asthma")
    held = []
    page.route("**/api/search", lambda route: held.append(route) if "PHASE2" in route.request.post_data else route.continue_())
    page.get_by_label("Any phase").select_option("PHASE2")
    page.get_by_label("Any phase").select_option("PHASE3")
    expect(page.locator(".f.set select")).to_have_value("PHASE3")
    held[0].continue_()
    page.wait_for_timeout(400)
    expect(page.locator(".f.set select")).to_have_value("PHASE3")


def test_a_failed_question_can_be_asked_again_in_place(page):
    page.route("**/api/ask", lambda route: route.abort(), times=1)
    ask(page, "trials asthma")
    page.locator(".again").click()
    shows(page, "asthma"); expect(page.locator(".turn")).to_have_count(1)


def test_criteria_show_as_lists_without_escape_marks(page):
    ask(page, "trials asthma")
    page.locator(".card").first.click()
    page.locator("#panel summary").first.click()
    box = page.locator("#panel details .record")
    expect(box.locator(".lead")).to_have_text(["Inclusion Criteria:", "Exclusion Criteria:"])
    expect(box.locator("> ul > li")).to_have_count(4)
    expect(box.locator("li li")).to_have_text(["Asthma", "<b>Eczema</b>"])
    assert "\\" not in box.inner_text() and "A value >5 times the limit" in box.inner_text()


def test_steps_dropped_from_storage_are_searched_again(page):
    ask(page, "trials asthma"); follow(page, "actually eczema")
    page.evaluate("sessionStorage.clear(); saved.clear()")
    page.go_back(); shows(page, "asthma")
    page.reload(); shows(page, "asthma")


def test_an_answer_that_arrives_on_the_results_tab_is_shown_on_return(page):
    page.set_viewport_size({"width": 390, "height": 700})
    ask(page, "trials asthma")
    for n in range(5):
        follow(page, f"question {n} about asthma")
    page.locator(".follow input").fill("slow eczema"); page.locator(".follow input").press("Enter")
    page.locator("#tabs [data-tab=results]").click()
    shows(page, "eczema")
    page.locator("#tabs [data-tab=chat]").click()
    expect(page.locator(".turn h2").last).to_be_in_viewport()


def test_on_a_phone_the_first_trial_is_on_screen_under_a_broad_search(page):
    page.set_viewport_size({"width": 390, "height": 700})
    ask(page, "trials cancer")
    page.locator("#tabs [data-tab=results]").click()
    expect(page.locator("#cover summary")).to_be_visible()
    expect(page.locator("#cover .charts")).to_be_hidden()
    expect(page.locator(".card").first).to_be_in_viewport()


def test_a_rejected_filter_says_what_to_change(page):
    ask(page, "trials asthma")
    box = page.get_by_label("Condition", exact=True)
    box.fill("asthma (severe)!!"); box.press("Enter")
    expect(page.locator("#results [role=alert]")).to_have_text("Use only letters, numbers and simple punctuation in the condition.")
    expect(page.get_by_label("Condition", exact=True)).to_have_value("asthma")
    expect(page.locator(".card")).to_have_count(3)


def test_a_widened_search_without_an_answer_says_so(page):
    events = [{"done": "progeria, near Reykjavik", "total": 0}, {"done": "progeria", "total": 3}, {"done": "progeria", "total": 3}]
    final = page.request.post(page.address + "api/search", data={"view": {"condition": "asthma"}}).json() | {"text": None, "session": "s"}
    page.route("**/api/ask", lambda route: route.fulfill(content_type="text/event-stream", body="".join(f"data: {json.dumps(e)}\n\n" for e in [*events, final])))
    ask(page, "progeria near Reykjavik")
    expect(page.locator(".turn")).to_contain_text("the list shows a wider one: progeria.")
    expect(page.locator(".turn .steps li")).to_have_count(2)


@pytest.mark.parametrize("question", ["which is best", "busy"])
def test_a_chat_without_results_survives_a_reload(page, question):
    ask(page, question)
    page.reload()
    expect(page.locator(".turn h2")).to_have_text(question)
    expect(page.locator("#home")).to_be_hidden()
    follow(page, "trials asthma"); shows(page, "asthma")
    page.go_back()
    expect(page.locator(".turn")).to_have_count(1)
    expect(page.locator("#home")).to_be_hidden()
    expect(page.locator(".card")).to_have_count(0)
    assert page.evaluate("state.pins.length") == 0


def test_opening_the_page_again_in_the_same_tab_brings_the_chat_back(page):
    ask(page, "trials asthma"); follow(page, "search for more trials eczema")
    session = page.evaluate("state.session")
    page.goto(page.address + "?v=2")
    shows(page, "eczema")
    expect(page.locator(".turn")).to_have_count(2)
    assert page.evaluate("state.session") == session
    follow(page, "now cancer"); shows(page, "cancer")


def test_opening_the_page_again_while_an_answer_is_written_keeps_the_chat(page):
    ask(page, "trials asthma")
    page.locator(".follow input").fill("slow more trials"); page.locator(".follow input").press("Enter")
    expect(page.locator(".turn .wait")).to_have_count(1)
    page.goto(page.address + "?v=2")
    shows(page, "asthma"); expect(page.locator(".turn")).to_have_count(1)


@pytest.mark.parametrize("link", [".new", ".logo"])
def test_new_chat_starts_empty_and_stays_empty(page, link):
    ask(page, "trials asthma")
    page.locator(link).click()
    expect(page.locator("#home")).to_be_visible()
    page.reload()
    expect(page.locator("#home")).to_be_visible()
    expect(page.locator(".turn")).to_have_count(0)
