"""Play the conversations through the agent as the page does, one message at a time. Finished conversations are skipped on a rerun."""
import asyncio
import json
from pathlib import Path
import sys
import time

from pydantic_ai.messages import ToolReturnPart

from trial_desk.plan import PlanError
from trial_desk.registry import RegistryError
from trial_desk.web import Desk, Limits, Unavailable, openrouter


def play(desk, limits, turns: list[dict]) -> list[dict]:
    history, view, listed, session, out = [], None, [], None, []
    for turn in turns:
        screen, start, first = [s["nct_id"] for s in listed[:10]], time.time(), limits.used
        for attempt in range(3):
            try:
                events = list(desk.ask(turn["user"], history[-4:], view, session))
                break
            except (Unavailable, RegistryError) as error:  # not the agent's fault, so the turn is asked again
                if "limit" in str(error) or attempt == 2:
                    raise
                time.sleep(20)
            except PlanError as error:
                events = [{"outcome": "error", "message": str(error)}]
                break
        final, session = events[-1], events[-1].get("session") or session
        out.append({"user": turn["user"], "screen": screen, "steps": [e for e in events if "done" in e], "outcome": final["outcome"],
                    "view": final.get("view"), "total": final.get("total"), "nct_id": final.get("nct_id"), "message": final.get("message"),
                    "text": final.get("text"), "seconds": round(time.time() - start, 1), "calls": limits.used - first,
                    "tools": seen_by_agent(desk, session)})
        history.append({"question": turn["user"], "answer": (final.get("text") or final.get("message") or "")[:900]})
        if final.get("view"):
            view, listed = final["view"], final["studies"]
    return out


def seen_by_agent(desk, session) -> list[dict]:
    """Every tool result in the conversation so far, which is what a claim in an answer may rest on."""
    if not session:
        return []
    stored = asyncio.run_coroutine_threadsafe(desk.talk.store.load(session), desk.talk.loop).result()
    return [{"role": "tool", "content": p.model_response_str()} for m in stored.messages for p in m.parts if isinstance(p, ToolReturnPart)]


def main(cases: Path, target: Path, most: int) -> None:
    done = {json.loads(line)["id"] for line in target.open()} if target.exists() else set()
    limits = Limits(per_day=most)
    desk = Desk(openrouter(limits))
    for case in map(json.loads, cases.open()):
        if case["id"] in done:
            continue
        try:
            turns = play(desk, limits, case["turns"])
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
