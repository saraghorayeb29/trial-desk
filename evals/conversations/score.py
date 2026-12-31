"""Score saved conversations against the expected result of each turn. No model and no network."""
from collections import defaultdict
import json
from pathlib import Path
import sys

HERE = Path(__file__).parent
FREE = {"city_country"}  # follows from the city


def same(want, got) -> bool:
    if isinstance(want, list) and isinstance(got, list):
        return sorted(want) == sorted(got)
    options = want if isinstance(want, list) else [want]
    clean = lambda x: str(x).lower().replace("\u2019", "'").strip()
    return clean(got) in [clean(o) for o in options]


def check(expect: dict, turn: dict) -> list[str]:
    """What is wrong with one turn. An empty list means it is right."""
    if "refuse" in expect:
        from trial_desk.agent import DECLINED
        return [] if turn["outcome"] == "refused" and turn["message"] in [DECLINED[r] for r in expect["refuse"]] else ["did not refuse as expected"]
    if turn["outcome"] != "answered":
        return ["refused or failed"]
    if "open" in expect:
        if len(turn["screen"]) < expect["open"]:
            return ["no such trial on screen"]
        return [] if any(turn["screen"][expect["open"] - 1] in s["done"] for s in turn["steps"]) else ["did not read the right trial"]
    want, got = expect["search"], turn["view"] or {}
    wrong = [f"{k}: {got.get(k)}" for k, v in want.items() if k not in got or not same(v, got[k])]
    allowed = set(want) | set(expect["may"]) | FREE
    if "city" in want:
        allowed |= {"country"} | ({"within_km"} if "within_km" not in want and got.get("within_km") == 200 else set())
    return wrong + [f"extra {k}: {v}" for k, v in got.items() if k not in allowed]


def main(paths: list[str]) -> None:
    cases = {c["id"]: c for c in map(json.loads, (HERE / "conversations.jsonl").open())}
    for path in paths:
        turns, whole, kinds, position, answers, seconds, calls = [0, 0], [0, 0], defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0]), [0, 0], [], 0
        for run in map(json.loads, open(path)):
            case, good = cases[run["id"]], True
            for n, (planned, turn) in enumerate(zip(case["turns"], run["turns"], strict=True), 1):
                wrong = check(planned["expect"], turn)
                good &= not wrong
                for tally in (turns, kinds[case["kind"]], position[n]):
                    tally[0] += not wrong
                    tally[1] += 1
                if turn["outcome"] == "answered":
                    answers[0] += bool(turn["text"])
                    answers[1] += 1
                seconds.append(turn["seconds"])
                calls += turn["calls"]
                if wrong:
                    print(f"  {run['id']}.{n} {turn['user']!r}: {'; '.join(wrong)}")
            whole[0] += good
            whole[1] += 1
        seconds.sort()
        print(f"{Path(path).name}: turns right {turns[0]}/{turns[1]}, whole conversations right {whole[0]}/{whole[1]}, "
              f"written answer shown {answers[0]}/{answers[1]}, median {seconds[len(seconds) // 2]} s, slowest {seconds[-1]} s, {calls} model calls")
        print("  by turn:", {k: f"{a}/{b}" for k, (a, b) in sorted(position.items())}, " by kind:", {k: f"{a}/{b}" for k, (a, b) in sorted(kinds.items())})


if __name__ == "__main__":
    main(sys.argv[1:])
