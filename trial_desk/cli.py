"""Command line entry point: ask one question, or score a planner."""
import argparse
import json
import os
import sys
import urllib.request

from .evaluate import evaluate, format_report, load_cases
from .planner import keyword_planner, model_planner
from .registry import run
from .service import ask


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


def get_planner(name: str):
    return keyword_planner if name == "keyword" else model_planner(chat_completions)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="trial-desk", description="Ask ClinicalTrials.gov a question in plain English.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("ask", "answer one question"), ("eval", "score a planner on the labelled questions"),
                       ("check-gold", "run every labelled plan against the live registry")):
        p = sub.add_parser(name, help=text)
        if name != "check-gold":
            p.add_argument("--planner", choices=("keyword", "model"), default="keyword")
        if name == "ask":
            p.add_argument("question")
            p.add_argument("--show-plan", action="store_true")
        if name == "eval":
            p.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)
    if args.command == "ask":
        answer = ask(args.question, get_planner(args.planner))
        if args.show_plan and answer.plan:
            print(json.dumps(answer.plan.to_dict(), indent=2))
        print(answer.text)
        return 0 if answer.outcome != "failed" else 1
    if args.command == "eval":
        report = evaluate(get_planner(args.planner), load_cases())
        print(json.dumps(report, indent=2) if args.json else format_report(args.planner, report))
        return 0
    failures = 0
    for case in load_cases():
        if case["plan"].operation == "refuse":
            continue
        result = run(case["plan"])
        flag = "ok " if result.total > 0 else "EMPTY"
        failures += result.total == 0
        print(f"{flag} {case['id']:<10} {result.total:>7}  {case['question'][:70]}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
