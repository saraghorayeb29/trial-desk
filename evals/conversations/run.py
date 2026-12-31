"""Play the conversations through the agent as the page does, one message at a time. Finished conversations are skipped on a rerun."""
import json
from pathlib import Path
import sys
import time

from trial_desk.assistant import parse_view
from trial_desk.plan import PlanError
from trial_desk.registry import RegistryError
from trial_desk.web import Desk, Limits, Unavailable, openrouter


def play(desk, sent, turns: list[dict]) -> list[dict]:
    history, view, listed, out = [], None, [], []
    for turn in turns:
        screen, start, first = [s["nct_id"] for s in listed[:10]], time.time(), len(sent)
        for attempt in range(3):
            try:
                events = list(desk.ask(turn["user"], history[-4:], view))
                break
            except (Unavailable, RegistryError) as error:  # not the agent's fault, so the turn is asked again
                if "limit" in str(error) or attempt == 2:
                    raise
                time.sleep(20)
            except PlanError as error:
                events = [{"outcome": "error", "message": str(error)}]
                break
        final = events[-1]
        out.append({"user": turn["user"], "screen": screen, "steps": [e for e in events if "done" in e], "outcome": final["outcome"],
                    "view": final.get("view"), "total": final.get("total"), "nct_id": final.get("nct_id"), "message": final.get("message"),
                    "text": final.get("text"), "seconds": round(time.time() - start, 1), "calls": len(sent) - first,
                    "tools": [m for m in sent[-1] if m["role"] == "tool"] if len(sent) > first else []})
        history.append({"question": turn["user"], "answer": (final.get("text") or final.get("message") or "")[:900]})
        if final.get("view"):
            view, listed = final["view"], final["studies"]
    return out


def main(cases: Path, target: Path, most: int) -> None:
    done = {json.loads(line)["id"] for line in target.open()} if target.exists() else set()
    sent, model = [], openrouter(Limits(per_day=most))

    def call(messages, tools=None, last=False):
        sent.append(json.loads(json.dumps(messages)))
        return model(messages, tools, last)
    desk = Desk(call)
    for case in map(json.loads, cases.open()):
        if case["id"] in done:
            continue
        try:
            turns = play(desk, sent, case["turns"])
        except (Unavailable, RegistryError) as error:
            print(case["id"], "stopped:", error, flush=True)
            if "limit" in str(error):
                break
            continue
        with target.open("a") as file:
            file.write(json.dumps({"id": case["id"], "turns": turns}) + "\n")
        print(case["id"], [(t["outcome"], t["calls"], t["seconds"]) for t in turns], flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
