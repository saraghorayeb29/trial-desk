"""Checks on the 300 generated questions and their scoring. No network call and no model call."""
from collections import Counter
import sys

import pytest

from trial_desk.evaluate import CASES, load_cases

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
