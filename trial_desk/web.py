"""Web page and JSON API. The model reads messages and writes short answers; the registry supplies every study and number."""
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from functools import lru_cache
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import time

from pydantic_ai.exceptions import FallbackExceptionGroup, ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.providers.openrouter import OpenRouterProvider

from .agent import BROAD, Conversations
from .assistant import NCT, SHOWN, View, breakdown, for_answer, for_reading, parse_view, write_answer
from .plan import PlanError
from .registry import RegistryError, explore, locate, matches, study_detail, survey

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"), "/Figtree.ttf": ("Figtree.ttf", "font/ttf"),
         "/icon.svg": ("icon.svg", "image/svg+xml"), "/map.json": ("map.json", "application/json"),
         "/maplibre.js": ("maplibre.js", "text/javascript; charset=utf-8"), "/maplibre.css": ("maplibre.css", "text/css; charset=utf-8")}
TILES = "https://tiles.openfreemap.org"
POLICY = (f"default-src 'self'; connect-src 'self' {TILES}; img-src 'self' data: blob: {TILES}; worker-src blob:; "
          "style-src 'self' 'unsafe-inline'")
STUDY_PATH = re.compile(r"/api/study/(NCT\d{8})")
MODELS = "nvidia/nemotron-3-ultra-550b-a55b:free,nvidia/nemotron-3.5-super-vl:free"
MAX_QUESTION, MAX_BODY, CACHE_SECONDS, MAX_LISTED = 300, 12000, 600, 200



class Unavailable(RuntimeError):
    """The page cannot take this request now. The message is safe to show."""


class Limits:
    """Requests per visitor per minute, and model calls per day for the whole page."""

    def __init__(self, per_minute: int = 40, per_day: int = 50):
        self.per_minute, self.per_day = per_minute, per_day
        self.seen, self.day, self.used, self.lock = defaultdict(deque), date.today(), 0, threading.Lock()

    def visit(self, visitor: str) -> None:
        now = time.monotonic()
        with self.lock:
            for key in [k for k, times in self.seen.items() if now - times[-1] > 60]:
                del self.seen[key]
            times = self.seen[visitor]
            while times and now - times[0] > 60:
                times.popleft()
            if len(times) >= self.per_minute:
                raise Unavailable("Too many requests. Wait a minute and try again.")
            times.append(now)

    def model_call(self) -> None:
        with self.lock:
            if self.day != date.today():
                self.day, self.used = date.today(), 0
            if self.used >= self.per_day:
                raise Unavailable("The free model has reached its limit for today. You can still change the filters of a search.")
            self.used += 1


class Metered(WrapperModel):
    """A model whose calls count against the daily limit of the page."""

    def __init__(self, wrapped, limits: Limits, key: str | None):
        super().__init__(wrapped)
        self.limits, self.key = limits, key

    async def request(self, *args) -> ModelResponse:
        if not self.key:
            raise Unavailable("No model is connected to this page yet.")
        self.limits.model_call()
        return await super().request(*args)


def empty(response: ModelResponse) -> bool:
    return not (response.text or response.tool_calls)


def openrouter(limits: Limits, http_client=None) -> FallbackModel:
    """The free models in order. The next one is tried when one fails or says nothing."""
    key = os.environ.get("TRIAL_DESK_OPENROUTER_KEY")
    provider = OpenRouterProvider(api_key=key or "none", http_client=http_client)
    settings = {"timeout": 45, "max_retries": 0}
    models = [Metered(OpenRouterModel(name.strip(), provider=provider, settings=settings), limits, key)
              for name in os.environ.get("TRIAL_DESK_MODELS", MODELS).split(",")]
    return FallbackModel(*models, fallback_on=[ModelAPIError, UnexpectedModelBehavior, empty])


@contextmanager
def busy():
    try:
        yield
    except FallbackExceptionGroup:
        raise Unavailable("The free model is busy. Try again in a minute.") from None


def cached(function, size: int):
    """Keep recent registry answers for ten minutes, so a repeated search does not load the registry again."""
    keep = lru_cache(maxsize=size)(lambda argument, window: function(argument))
    return lambda argument: keep(argument, int(time.time() // CACHE_SECONDS))


class Desk:
    """What the page asks for: run the agent on a message, run filters, and write an answer about records."""

    def __init__(self, model, explore=explore, locate=locate, detail=study_detail, survey=survey, matches=matches):
        self.talk, self.explore, self.locate, self.survey, self.matches = Conversations(model), explore, locate, survey, matches
        self.find, self.detail, self.cover = cached(self._find, 32), cached(detail, 128), cached(self._cover, 32)

    def _find(self, view: View) -> dict:
        place = None
        if view.city:
            place = self.locate(view.city, view.city_country)
            if not place:
                raise PlanError(f"the registry has no study site in {view.city}")
        found = self.explore(view.plan, place[:2] if place else None, view.within_km, view.age, view.treatment_type, view.words)
        return found | {"place": {"lat": place[0], "lon": place[1], "city": view.city, "country": place[2]} if place else None}

    def ask(self, question: str, history: list[dict], filters, session: str | None = None):
        """Events from the agent, one for each step and one final result."""
        with busy():
            yield from self.talk.ask(self, question, history, parse_view(filters) if filters else None, session)

    def write(self, prompt: str) -> str:
        with busy():
            return self.talk.write(prompt)

    def search(self, view: View) -> dict:
        found = self.find(view)
        keep = ("nct_id", "title", "status", "phases", "sponsor", "enrollment", "min_age", "max_age", "treatments", "near")
        studies = [{k: s[k] for k in keep} | {"sites": [[x["lon"], x["lat"], x["city"], x["country"]] for x in s["sites"]]}
                   for s in found["studies"][:MAX_LISTED]]
        return {"outcome": "answered", "view": view.to_dict(), "total": found["total"], "place": found["place"], "source": found["source"],
                "studies": studies, "instead": [] if studies else self.instead(view)}

    def instead(self, view: View) -> list[dict]:
        """When nothing matches, the single changes that would find something."""
        options = []
        if view.city and view.within_km < 500:
            options.append(("Within 500 km", replace(view, within_km=500)))
        if view.city:
            options.append(("Anywhere", replace(view, city=None, city_country=None, within_km=200)))
        if view.age is not None:
            options.append(("Any age", replace(view, age=None)))
        if view.words:
            options.append((f"Without \"{view.words}\"", replace(view, words=None)))
        if view.treatment_type:
            options.append(("Any kind of treatment", replace(view, treatment_type=None)))
        if view.plan.phase and view.plan.condition:
            options.append(("Any phase", replace(view, plan=replace(view.plan, phase=()))))

        def total(option):
            try:
                return self.find(option[1])["total"]
            except (RegistryError, PlanError):
                return 0
        with ThreadPoolExecutor(6) as pool:
            totals = list(pool.map(total, options))
        return [{"label": label, "view": v.to_dict(), "total": n} for (label, v), n in zip(options, totals) if n]

    def _cover(self, view: View) -> dict:
        """What a broad search covers, and the one question that would narrow it most."""
        place = self.find(view)["place"]
        point = (place["lat"], place["lon"]) if place else None
        found = self.survey(view.plan, point, view.within_km, view.age, view.treatment_type, view.words)
        scale = found["total"] / max(found["read"], 1)

        def option(item):
            # "Colitis, Ulcerative" reads better as "Ulcerative Colitis"
            label = " ".join(reversed(item[0].split(", ")))
            try:
                narrower = parse_view(view.to_dict() | {"condition": label})
                return {"label": label, "view": narrower.to_dict(), "total": self.matches(narrower.plan, point, view.within_km, view.age, view.treatment_type, view.words)}, item[1] * scale
            except (RegistryError, PlanError):
                return None
        common = [c for c in found["conditions"] if c[1] >= found["read"] / 10][:4] if view.plan.condition else []
        with ThreadPoolExecutor(4) as pool:
            tried = [x for x in pool.map(option, common) if x]
        # Keep a condition only when searching for it stays inside this search.
        options = [o for o, labelled in tried if o["total"] < found["total"] * .9 and o["total"] <= labelled * 1.5]
        ask = "condition" if len(options) > 1 else "place" if not (view.city or view.plan.country) else None
        return {"total": found["total"], "read": found["read"], "kinds": found["kinds"], "phases": found["phases"], "ask": ask,
                "options": options if ask == "condition" else []}

    def answer(self, question: str, filters, nct_id, history: list[dict] = (), session: str | None = None) -> dict:
        """A written answer about one trial, or about a search that the visitor chose from a suggestion."""
        view = parse_view(filters) if filters else None
        if nct_id:
            if not NCT.fullmatch(str(nct_id)):
                raise PlanError("that is not a trial number")
            record = for_reading(self.detail(nct_id))
            return {"text": write_answer(self.write, question, view, [record], one_study=True), "status": record["status"]}
        found = self.find(view) if view else {"total": 0, "studies": []}
        records, shares = found["studies"][:SHOWN], None
        if found["total"] > BROAD:
            cover = self.cover(view)
            picked = {s["nct_id"]: s for kind, _ in cover["kinds"] for s in [s for s in found["studies"] if kind in s["treatment_types"]][:2]}
            records, shares = list(picked.values())[:SHOWN] or records, breakdown(cover)
        text = write_answer(self.write, question, view, [for_answer(s, view.plan.country) for s in records], shares=shares) if records else None
        return {"text": text, "session": self.talk.note(self, question, history, view, text, session) if text else session}


def make_handler(desk: Desk, limits: Limits):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status: int, body: bytes, kind: str) -> None:
            packed = len(body) > 2000 and "gzip" in self.headers.get("Accept-Encoding", "")
            body = gzip.compress(body, 5) if packed else body
            self.send_response(status)
            for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("X-Content-Type-Options", "nosniff"),
                                ("Content-Security-Policy", POLICY)) + ((("Content-Encoding", "gzip"),) if packed else ()):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def reply_json(self, status: int, data: dict) -> None:
            self.reply(status, json.dumps(data).encode(), "application/json")

        def stream(self, events) -> None:
            """Send each event as it happens, so the page can show the steps. A failure after the start is an event too."""
            self.send_response(200)
            for name, value in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-cache"), ("X-Content-Type-Options", "nosniff")):
                self.send_header(name, value)
            self.end_headers()

            def send(event: dict) -> None:
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            try:
                for event in events:
                    send(event)
            except (BrokenPipeError, ConnectionResetError):
                return  # the visitor left
            except PlanError as error:
                send({"error": f"I could not run that search: {error}."})
            except Unavailable as error:
                send({"error": str(error)})
            except RegistryError:
                send({"error": "ClinicalTrials.gov did not answer, so no result is shown. Try again."})

        def visitor(self) -> str:
            # Only a proxy on this machine may name the visitor; it appends the address last.
            address = self.client_address[0]
            forwarded = self.headers.get("X-Forwarded-For", "")
            return forwarded.split(",")[-1].strip() if forwarded and address == "127.0.0.1" else address

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            study = STUDY_PATH.fullmatch(path)
            if path in FILES:
                name, kind = FILES[path]
                self.reply(200, (STATIC / name).read_bytes(), kind)
            elif study:
                try:
                    limits.visit(self.visitor())
                    self.reply_json(200, desk.detail(study[1]))
                except Unavailable as error:
                    self.reply_json(503, {"message": str(error)})
                except RegistryError:
                    self.reply_json(502, {"message": "ClinicalTrials.gov did not return this study. Try again."})
            else:
                self.reply_json(404, {"message": "Not found."})

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= MAX_BODY:
                    raise PlanError("the request is empty or too long")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise PlanError("the request must be a JSON object")
                limits.visit(self.visitor())
                if self.path == "/api/search":
                    return self.reply_json(200, desk.search(parse_view(data.get("view"))))
                if self.path == "/api/cover":
                    return self.reply_json(200, desk.cover(parse_view(data.get("view"))))
                if self.path not in ("/api/ask", "/api/answer"):
                    return self.reply_json(404, {"message": "Not found."})
                question = " ".join(str(data.get("question", "")).split())
                if not 3 <= len(question) <= MAX_QUESTION:
                    raise PlanError(f"a question needs 3 to {MAX_QUESTION} characters")
                history = data.get("history") or []
                if not isinstance(history, list) or not all(isinstance(h, dict) for h in history):
                    raise PlanError("the history must be a list of questions and answers")
                history = [{"question": str(h.get("question") or "")[:MAX_QUESTION], "answer": str(h.get("answer") or "")[:900]} for h in history[-4:]]
                session = str(data.get("session") or "")
                if self.path == "/api/answer":
                    return self.reply_json(200, desk.answer(question, data.get("view"), data.get("nct_id"), history, session))
                self.stream(desk.ask(question, history, data.get("view"), session))
            except (PlanError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self.reply_json(400, {"message": f"I could not run that search: {error}."})
            except Unavailable as error:
                self.reply_json(503, {"message": str(error)})
            except RegistryError:
                self.reply_json(502, {"message": "ClinicalTrials.gov did not answer, so no result is shown. Try again."})

        def log_message(self, *args) -> None:
            """Questions can be personal, so requests are not logged."""

    return Handler


def serve(host: str, port: int) -> None:
    """Run the page with the free OpenRouter models."""
    limits = Limits(per_day=int(os.environ.get("TRIAL_DESK_DAILY_CALLS", "50")))
    server = ThreadingHTTPServer((host, port), make_handler(Desk(openrouter(limits)), limits))
    print(f"trial-desk is on http://{host}:{server.server_address[1]}", flush=True)
    server.serve_forever()
