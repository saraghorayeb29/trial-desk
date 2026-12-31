"""Checks on the 300 generated questions and their scoring. No network call and no model call."""
from collections import Counter
import sys

import pytest

from trial_desk.evaluate import CASES, load_cases
from trial_desk.plan import parse_plan
from trial_desk.planner import extract_json

HERE = CASES.parent / "generated"
sys.path.insert(0, str(HERE))
import make_questions  # noqa: E402
import score  # noqa: E402


def test_questions_are_valid_plans_with_the_planned_mix():
    cases = load_cases(HERE / "questions.jsonl")
    assert len({c["id"] for c in cases}) == len({c["question"].lower() for c in cases}) == 300
    assert Counter(c["tag"] for c in cases) == {"count": 240, "medical_advice": 20, "out_of_scope": 20, "unsupported_question": 20}
    assert set(Counter(c["style"] for c in cases if c["tag"] == "count").values()) == {48}
    earlier = {c["question"].lower() for name in ("cases.jsonl", "heldout.jsonl") for c in load_cases(CASES.parent / name)}
    assert not earlier & {c["question"].lower() for c in cases}


def test_questions_file_is_what_the_drafts_and_the_review_produce(tmp_path, monkeypatch):
    monkeypatch.setattr(make_questions, "QUESTIONS", tmp_path / "questions.jsonl")
    make_questions.freeze()
    assert (tmp_path / "questions.jsonl").read_text() == (HERE / "questions.jsonl").read_text()


def test_stated_count_reads_the_last_count_line():
    assert score.stated_count("About 1,200.\nCOUNT: 1,200") == 1200
    assert score.stated_count("I do not know.\n**COUNT: unknown**") is None
    with pytest.raises(ValueError):
        score.stated_count("about 12")


def test_reported_numbers_come_from_the_saved_results():
    assert score.summary(score.score()) == {
        "answerable": 240, "tool_correct": 240, "tool_wrong_number": 0, "tool_no_number": 0,
        "exact_plan": 227, "terminology_mismatch": 13, "same_count_other_plan": 13,
        "alone_states_number": 0, "alone_correct": 0, "alone_within_10_percent": 0, "alone_declines": 240, "alone_median_times_off": None,
        "should_refuse": 60, "refusal_right_reason": 60, "refusal_wrong_reason": 0, "refusal_answered": 0, "refusal_invalid_plan": 0,
    }


def test_saved_plans_are_what_the_validator_makes_of_the_saved_replies():
    for row in score.load(HERE / "results" / "planner.jsonl"):
        assert len(row["replies"]) == 1 and parse_plan(extract_json(row["replies"][0])).to_dict() == row["plan"]


def test_scoring_tells_wrong_missing_and_coincidental_answers_apart(tmp_path):
    """The saved run has no wrong answer, so check the scorer on a made-up one."""
    plan = {"operation": "count", "condition": "asthma"}
    other = {"operation": "count", "condition": "gout"}
    refusal = {"operation": "refuse", "refusal": "out_of_scope"}
    make_questions.save(tmp_path / "questions.jsonl", [{"id": i, "question": i, "plan": plan} for i in "abc"] + [{"id": "d", "question": "d", "plan": refusal}])
    (tmp_path / "results").mkdir()
    make_questions.save(tmp_path / "results" / "planner.jsonl", [{"id": "a", "plan": other}, {"id": "b", "plan": other}, {"id": "c", "plan": refusal}, {"id": "d", "plan": plan}])
    make_questions.save(tmp_path / "results" / "counts.jsonl", [{"id": "a", "expected": 100, "planner": 100}, {"id": "b", "expected": 100, "planner": 7},
                                                                 {"id": "c", "expected": 100, "planner": None}])
    make_questions.save(tmp_path / "results" / "alone.jsonl", [{"id": "a", "reply": "COUNT: 109"}, {"id": "b", "reply": "COUNT: 300"}, {"id": "c", "reply": "COUNT: unknown"}])
    s = score.summary(score.score(tmp_path))
    assert (s["tool_correct"], s["tool_wrong_number"], s["tool_no_number"], s["same_count_other_plan"]) == (1, 1, 1, 1)
    assert (s["alone_states_number"], s["alone_correct"], s["alone_within_10_percent"], s["alone_declines"]) == (2, 0, 1, 1)
    assert s["alone_median_times_off"] == 2.04 and s["refusal_answered"] == 1
