"""Command line entry point: ask one question, or score a planner."""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .evaluate import CASES, evaluate, format_report, load_cases
from .planner import keyword_planner, model_planner
from .registry import run
from .service import ask
from .web import serve


def chat_completions(prompt: str) -> str:
    """Call any OpenAI-compatible chat completions endpoint. The key comes from the environment only."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        sys.exit("Set OPENAI_API_KEY to use the model planner.")
    body = {"model": os.environ.get("TRIAL_DESK_MODEL", "gpt-4.1-mini"), "messages": [{"role": "user", "content": prompt}]}
    request = urllib.request.Request(os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1") + "/chat/completions",
                                     data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)["choices"][0]["message"]["content"]


def hermes_codex(prompt: str) -> str:
    """Call a model through Hermes Agent and a ChatGPT Codex login, one fresh session per call with memory and rules off."""
    command = ["hermes", "chat", "-Q", "--safe-mode", "--provider", "openai-codex", "--source", "tool", "--max-turns", "1",
               "-t", "clarify", "--reasoning", os.environ.get("TRIAL_DESK_REASONING", "high"),
               "-m", os.environ.get("TRIAL_DESK_MODEL", "gpt-6.2-sol"), "--query-file", "-"]
    for attempt in (1, 2):
        done = subprocess.run(command, input=prompt, capture_output=True, text=True, timeout=300)
        if done.returncode == 0:
            break
        if attempt == 2:
            raise RuntimeError(done.stderr.strip()[-300:] or f"hermes exited {done.returncode}")
    return re.sub(r"\n*session_id: \S+\s*$", "", done.stdout.strip())


API_CALLS = {"model_calls": 0, "http_attempts": 0, "infra_retries": []}
RETRY_STATUS = {408, 429, 500, 502, 503, 504}


def _reply_text(api_type: str, body: dict) -> str:
    if api_type == "chat_completions":
        return body["choices"][0]["message"]["content"]
    parts = [c.get("text", "") for item in body.get("output", []) if item.get("type") == "message"
             for c in item.get("content", []) if c.get("type") == "output_text"]
    if not parts:
        raise RuntimeError(f"the response has no output text (status {body.get('status')})")
    return "".join(parts)


def api_call(prompt: str, urlopen=urllib.request.urlopen, sleep=time.sleep) -> str:
    """Call a Responses or chat completions endpoint configured only by environment variables.

    TRIAL_DESK_API_BASE_URL, TRIAL_DESK_API_KEY, TRIAL_DESK_API_KEY_HEADER (default Authorization, sent as a bearer
    token; any other header gets the bare key), TRIAL_DESK_API_TYPE (responses or chat_completions), TRIAL_DESK_MODEL
    and TRIAL_DESK_REASONING. Rate limits, server errors and timeouts are retried twice; nothing else is.
    """
    base, key = os.environ.get("TRIAL_DESK_API_BASE_URL"), os.environ.get("TRIAL_DESK_API_KEY")
    if not base or not key:
        sys.exit("Set TRIAL_DESK_API_BASE_URL and TRIAL_DESK_API_KEY to use --backend api.")
    api_type = os.environ.get("TRIAL_DESK_API_TYPE", "responses")
    if api_type not in ("responses", "chat_completions"):
        sys.exit("TRIAL_DESK_API_TYPE must be responses or chat_completions.")
    header = os.environ.get("TRIAL_DESK_API_KEY_HEADER", "Authorization")
    model, effort = os.environ.get("TRIAL_DESK_MODEL", "gpt-6.1-sol"), os.environ.get("TRIAL_DESK_REASONING")
    if api_type == "responses":
        body: dict = {"model": model, "input": prompt}
        if effort:
            body["reasoning"] = {"effort": effort}
        path = "/responses"
    else:
        body = {"model": model, "messages": [{"role": "user", "content": prompt}]}
        if effort:
            body["reasoning_effort"] = effort
        path = "/chat/completions"
    headers = {"Content-Type": "application/json", header: f"Bearer {key}" if header.lower() == "authorization" else key}
    API_CALLS["model_calls"] += 1
    for attempt in (1, 2, 3):
        API_CALLS["http_attempts"] += 1
        request = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode(), headers=headers)
        try:
            with urlopen(request, timeout=600) as response:
                return _reply_text(api_type, json.load(response))
        except urllib.error.HTTPError as error:
            if error.code not in RETRY_STATUS or attempt == 3:
                raise
            reason = f"HTTP {error.code}"
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == 3:
                raise
            reason = type(error).__name__
        API_CALLS["infra_retries"].append(reason)
        sleep(10 * attempt)
    raise AssertionError("unreachable")


def get_planner(name: str, backend: str = "openai"):
    if name == "keyword":
        return keyword_planner
    return model_planner({"hermes": hermes_codex, "api": api_call}.get(backend, chat_completions))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="trial-desk", description="Ask ClinicalTrials.gov a question in plain English.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("ask", "answer one question"), ("eval", "score a planner on the labelled questions"),
                       ("check-gold", "run every labelled plan against the live registry")):
        p = sub.add_parser(name, help=text)
        if name != "check-gold":
            p.add_argument("--planner", choices=("keyword", "model"), default="keyword")
            p.add_argument("--backend", choices=("openai", "hermes", "api"), default="openai",
                           help="model call for --planner model: an OpenAI-compatible API key, Hermes Agent with a Codex "
                                "login, or an endpoint set by TRIAL_DESK_API_* variables")
        if name == "ask":
            p.add_argument("question")
            p.add_argument("--show-plan", action="store_true")
        if name != "ask":
            p.add_argument("--cases", type=Path, default=CASES, help="labelled questions, JSON lines")
        if name == "eval":
            p.add_argument("--json", action="store_true", help="print the full report as JSON")
            p.add_argument("--save", type=Path, help="also write the full report as JSON to this file")
    web = sub.add_parser("serve", help="run the web page")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8080)
    web.add_argument("--backend", choices=("openrouter", "hermes"), default="openrouter",
                     help="free OpenRouter models, or Hermes Agent with a Codex login for local use")
    args = parser.parse_args(argv)
    if args.command == "serve":
        serve(args.host, args.port, hermes_codex if args.backend == "hermes" else None)
        return 0
    if args.command == "ask":
        answer = ask(args.question, get_planner(args.planner, args.backend))
        if args.show_plan and answer.plan:
            print(json.dumps(answer.plan.to_dict(), indent=2))
        print(answer.text)
        return 0 if answer.outcome != "failed" else 1
    if args.command == "eval":
        report = evaluate(get_planner(args.planner, args.backend), load_cases(args.cases))
        report["cases_file"] = args.cases.name
        if args.planner == "model" and args.backend == "api":
            report["api"] = {"model": os.environ.get("TRIAL_DESK_MODEL", "gpt-6.1-sol"),
                             "reasoning": os.environ.get("TRIAL_DESK_REASONING"),
                             "api_type": os.environ.get("TRIAL_DESK_API_TYPE", "responses"), **API_CALLS}
        if args.save:
            args.save.parent.mkdir(parents=True, exist_ok=True)
            args.save.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2) if args.json else format_report(args.planner, report))
        return 0
    failures = 0
    for case in load_cases(args.cases):
        if case["plan"].operation == "refuse":
            continue
        result = run(case["plan"])
        flag = "ok " if result.total > 0 else "EMPTY"
        failures += result.total == 0
        print(f"{flag} {case['id']:<10} {result.total:>7}  {case['question'][:70]}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
