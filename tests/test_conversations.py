import json
from pathlib import Path

from evals.conversations.score import check
from trial_desk.assistant import parse_view

CASES = [json.loads(line) for line in (Path(__file__).parent.parent / "evals/conversations/conversations.jsonl").open()]


def test_every_expected_search_is_one_the_page_can_run():
    assert len({c["id"] for c in CASES}) == 30
    for case in CASES:
        for turn in case["turns"]:
            if "search" in turn["expect"]:
                want = {k: v[0] if isinstance(v, list) and k not in ("status", "phase") else v for k, v in turn["expect"]["search"].items()}
                assert not check(turn["expect"], {"outcome": "answered", "view": parse_view(want).to_dict()}), (case["id"], turn["user"])


def test_a_missing_or_added_filter_is_wrong():
    expect = {"search": {"condition": ["asthma"], "status": ["RECRUITING"]}, "may": []}
    turn = lambda **view: {"outcome": "answered", "view": view}
    assert check(expect, turn(condition="Asthma", status=["RECRUITING"])) == []
    assert check(expect, turn(condition="asthma")) and check(expect, turn(condition="asthma", status=["RECRUITING"], age=9))
