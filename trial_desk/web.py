"""Web page and JSON API. The model turns a question into filters; the registry supplies every number."""
from collections import defaultdict, deque
from dataclasses import asdict, replace
from datetime import date
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.request

from .plan import Plan, PlanError, parse_plan
from .planner import keyword_planner, model_planner
from .registry import RegistryError, overview, study_detail
from .service import REFUSAL_TEXT

STATIC = Path(__file__).with_name("static")
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"), "/InstrumentSans.ttf": ("InstrumentSans.ttf", "font/ttf"),
         "/icon.svg": ("icon.svg", "image/svg+xml")}
STUDY_PATH = re.compile(r"/api/study/(NCT\d{8})")
MODELS = "z-ai/glm-5.3:free,google/gemma-4-31b-it:free"
MAX_QUESTION, MAX_BODY, CACHE_SECONDS = 300, 4000, 600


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


def openrouter(limits: Limits, urlopen=urllib.request.urlopen):
    """A text-in, text-out call that tries each free model in turn."""
    def call(prompt: str) -> str:
        key = os.environ.get("TRIAL_DESK_OPENROUTER_KEY")
        if not key:
            raise Unavailable("No model is connected to this page yet.")
        for model in os.environ.get("TRIAL_DESK_MODELS", MODELS).split(","):
            limits.model_call()
            body = {"model": model.strip(), "messages": [{"role": "user", "content": prompt}]}
            request = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
                                             headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            try:
                with urlopen(request, timeout=45) as response:
                    text = json.load(response)["choices"][0]["message"]["content"]
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                continue
            if text:
                return text
        raise Unavailable("The free model is busy. Try again in a minute.")
    return call


def search(plan: Plan, execute=overview) -> dict:
    """Run a plan and return the total with the studies behind the chart and the list."""
    if plan.operation == "refuse":
        return {"outcome": "refused", "message": REFUSAL_TEXT[plan.refusal]}
    result = execute(replace(plan, operation="count", limit=5))
    return {"outcome": "answered", "plan": plan.to_dict(), "total": result.total, "source": result.request_url,
            "studies": [asdict(s) for s in result.studies]}


def cached(function, size: int):
    """Keep recent registry answers for ten minutes, so a repeated search does not load the registry again."""
    keep = lru_cache(maxsize=size)(lambda argument, window: function(argument))
    return lambda argument: keep(argument, int(time.time() // CACHE_SECONDS))


def make_handler(planner, limits: Limits, execute=overview, detail=study_detail):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("X-Content-Type-Options", "nosniff"),
                                ("Content-Security-Policy", "default-src 'self'")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def reply_json(self, status: int, data: dict) -> None:
            self.reply(status, json.dumps(data).encode(), "application/json")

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
                    self.reply_json(200, detail(study[1]))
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
                if self.path == "/api/ask":
                    question = " ".join(str(data.get("question", "")).split())
                    if not 3 <= len(question) <= MAX_QUESTION:
                        raise PlanError(f"a question needs 3 to {MAX_QUESTION} characters")
                    plan = planner(question)
                elif self.path == "/api/search":
                    plan = parse_plan(data.get("plan"))
                else:
                    return self.reply_json(404, {"message": "Not found."})
                self.reply_json(200, search(plan, execute))
            except (PlanError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self.reply_json(400, {"message": f"I could not run that search: {error}."})
            except Unavailable as error:
                self.reply_json(503, {"message": str(error)})
            except RegistryError:
                self.reply_json(502, {"message": "ClinicalTrials.gov did not answer, so no result is shown. Try again."})

        def log_message(self, *args) -> None:
            """Questions can be personal, so requests are not logged."""

    return Handler


def serve(host: str, port: int, planner_name: str) -> None:
    limits = Limits(per_day=int(os.environ.get("TRIAL_DESK_DAILY_CALLS", "50")))
    planner = keyword_planner if planner_name == "keyword" else model_planner(openrouter(limits))
    server = ThreadingHTTPServer((host, port), make_handler(planner, limits, cached(overview, 16), cached(study_detail, 128)))
    print(f"trial-desk is on http://{host}:{server.server_address[1]} (planner: {planner_name})", flush=True)
    server.serve_forever()
