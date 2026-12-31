"""Web page and JSON API. The model reads messages and writes short answers; the registry supplies every study and number."""
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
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
import urllib.error
import urllib.request

from .assistant import NCT, SHOWN, View, for_answer, parse_view, read_message, write_answer
from .plan import PlanError
from .registry import RegistryError, explore, locate, matches, study_detail, survey
from .service import REFUSAL_TEXT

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
MAX_QUESTION, MAX_BODY, CACHE_SECONDS, MAX_LISTED = 300, 8000, 600, 200
BROAD = 30  # above this many matches, the page shows what they cover and asks one question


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


def cached(function, size: int):
    """Keep recent registry answers for ten minutes, so a repeated search does not load the registry again."""
    keep = lru_cache(maxsize=size)(lambda argument, window: function(argument))
    return lambda argument: keep(argument, int(time.time() // CACHE_SECONDS))


class Desk:
    """The three things the page asks for: read a message, run filters, and write an answer from the records found."""

    def __init__(self, call, explore=explore, locate=locate, detail=study_detail, survey=survey, matches=matches):
        self.call, self.explore, self.locate, self.survey, self.matches = call, explore, locate, survey, matches
        self.find, self.detail, self.cover = cached(self._find, 32), cached(detail, 128), cached(self._cover, 32)

    def _find(self, view: View) -> dict:
        place = None
        if view.city:
            place = self.locate(view.city, view.city_country)
            if not place:
                raise PlanError(f"the registry has no study site in {view.city}")
        found = self.explore(view.plan, place[:2] if place else None, view.within_km, view.age, view.treatment_type)
        return found | {"place": {"lat": place[0], "lon": place[1], "city": view.city, "country": place[2]} if place else None}

    def ask(self, question: str, history: list[str], filters) -> dict:
        view = parse_view(filters) if filters else None
        listed = self.find(view)["studies"] if view else []
        try:
            action, value = read_message(self.call, question, history, view, listed)
        except PlanError:
            return {"outcome": "refused", "message": "I could not turn that into a search. Try it in other words."}
        if action == "refuse":
            return {"outcome": "refused", "message": REFUSAL_TEXT[value]}
        if action == "study":
            if value not in {s["nct_id"] for s in listed} | set(NCT.findall(question)):
                return {"outcome": "refused", "message": "I am not sure which trial you mean. Use its number in the list."}
            return {"outcome": "study", "nct_id": value}
        return self.search(value)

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
        if view.treatment_type:
            options.append(("Any kind of treatment", replace(view, treatment_type=None)))
        if view.plan.phase and view.plan.condition:
            options.append(("Any phase", replace(view, plan=replace(view.plan, phase=()))))

        def total(option):
            try:
                return self.find(option[1])["total"]
            except (RegistryError, PlanError):
                return 0
        with ThreadPoolExecutor(5) as pool:
            totals = list(pool.map(total, options))
        return [{"label": label, "view": v.to_dict(), "total": n} for (label, v), n in zip(options, totals) if n]

    def _cover(self, view: View) -> dict:
        """What a broad search covers, and the one question that would narrow it most."""
        place = self.find(view)["place"]
        point = (place["lat"], place["lon"]) if place else None
        found = self.survey(view.plan, point, view.within_km, view.age, view.treatment_type)
        scale = found["total"] / max(found["read"], 1)

        def option(item):
            # "Colitis, Ulcerative" reads better as "Ulcerative Colitis"
            label = " ".join(reversed(item[0].split(", ")))
            try:
                narrower = parse_view(view.to_dict() | {"condition": label})
                return {"label": label, "view": narrower.to_dict(), "total": self.matches(narrower.plan, point, view.within_km, view.age, view.treatment_type)}, item[1] * scale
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

    def answer(self, question: str, filters, nct_id) -> dict:
        view = parse_view(filters) if filters else None
        if nct_id:
            if not NCT.fullmatch(str(nct_id)):
                raise PlanError("that is not a trial number")
            record = self.detail(nct_id)
            record = record | {"description": record["description"][:4000], "criteria": record["criteria"][:5000],
                               "sites": [f"{x['facility']}, {x['city']}, {x['country']}" for x in record["sites"][:15]]}
            return {"text": write_answer(self.call, question, view, [record], one_study=True), "status": record["status"]}
        found = self.find(view) if view else {"total": 0, "studies": []}
        if found["total"] > BROAD:
            cover = self.cover(view)
            picked = {s["nct_id"]: s for kind, _ in cover["kinds"] for s in [s for s in found["studies"] if kind in s["treatment_types"]][:2]}
            records = list(picked.values())[:SHOWN] or found["studies"][:SHOWN]
            breakdown = {k: cover[k] for k in ("total", "kinds", "phases")} | {"conditions": [[o["label"], o["total"]] for o in cover["options"]]}
            return {"text": write_answer(self.call, question, view, [for_answer(s, view.plan.country) for s in records], breakdown=breakdown)}
        studies = found["studies"][:SHOWN]
        return {"text": write_answer(self.call, question, view, [for_answer(s, view.plan.country) for s in studies]) if studies else None}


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
                if self.path == "/api/answer":
                    return self.reply_json(200, desk.answer(question, data.get("view"), data.get("nct_id")))
                history = data.get("history") or []
                if not isinstance(history, list):
                    raise PlanError("the history must be a list")
                self.reply_json(200, desk.ask(question, [str(h)[:MAX_QUESTION] for h in history[-6:]], data.get("view")))
            except (PlanError, json.JSONDecodeError, UnicodeDecodeError) as error:
                self.reply_json(400, {"message": f"I could not run that search: {error}."})
            except Unavailable as error:
                self.reply_json(503, {"message": str(error)})
            except RegistryError:
                self.reply_json(502, {"message": "ClinicalTrials.gov did not answer, so no result is shown. Try again."})

        def log_message(self, *args) -> None:
            """Questions can be personal, so requests are not logged."""

    return Handler


def serve(host: str, port: int, call=None) -> None:
    """Run the page. Without a model call of its own, it uses the free OpenRouter models."""
    limits = Limits(per_day=int(os.environ.get("TRIAL_DESK_DAILY_CALLS", "50")))
    server = ThreadingHTTPServer((host, port), make_handler(Desk(call or openrouter(limits)), limits))
    print(f"trial-desk is on http://{host}:{server.server_address[1]}", flush=True)
    server.serve_forever()
