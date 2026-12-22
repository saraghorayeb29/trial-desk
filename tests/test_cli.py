import io
import json
import subprocess
import urllib.error

import pytest

from trial_desk import cli


def test_hermes_codex_strips_session_line_and_retries_once(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            return subprocess.CompletedProcess(command, 1, "", "rate limited")
        return subprocess.CompletedProcess(command, 0, '{"operation": "count"}\n\nsession_id: local-abc\n', "")

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    assert cli.hermes_codex("question") == '{"operation": "count"}'
    assert len(calls) == 2
    assert "--safe-mode" in calls[0] and "openai-codex" in calls[0]


def test_eval_save_writes_report(tmp_path):
    out = tmp_path / "keyword.json"
    assert cli.main(["eval", "--planner", "keyword", "--save", str(out)]) == 0
    assert '"exact_plan_match": 16' in out.read_text()


class _Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


RESPONSES_BODY = {"status": "completed", "output": [
    {"type": "reasoning", "summary": []},
    {"type": "message", "content": [{"type": "output_text", "text": '{"operation": "count", "condition": "gout"}'}]}]}


def _api_env(monkeypatch, **extra):
    for name in ("TRIAL_DESK_API_KEY_HEADER", "TRIAL_DESK_API_TYPE", "TRIAL_DESK_REASONING"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TRIAL_DESK_API_BASE_URL", "https://example.test/v1/")
    monkeypatch.setenv("TRIAL_DESK_API_KEY", "test-key")
    monkeypatch.setenv("TRIAL_DESK_MODEL", "some-model")
    for name, value in extra.items():
        monkeypatch.setenv(name, value)


def test_api_call_posts_a_responses_request_with_a_custom_key_header(monkeypatch):
    _api_env(monkeypatch, TRIAL_DESK_API_KEY_HEADER="api-key", TRIAL_DESK_REASONING="high")
    seen = []

    def urlopen(request, timeout):
        seen.append(request)
        return _Reply(json.dumps(RESPONSES_BODY).encode())

    assert cli.api_call("prompt", urlopen=urlopen) == '{"operation": "count", "condition": "gout"}'
    request = seen[0]
    assert request.full_url == "https://example.test/v1/responses"
    assert request.get_header("Api-key") == "test-key" and request.get_header("Authorization") is None
    assert json.loads(request.data) == {"model": "some-model", "input": "prompt", "reasoning": {"effort": "high"}}


def test_api_call_supports_chat_completions_with_a_bearer_token(monkeypatch):
    _api_env(monkeypatch, TRIAL_DESK_API_TYPE="chat_completions")
    seen = []

    def urlopen(request, timeout):
        seen.append(request)
        return _Reply(json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())

    assert cli.api_call("prompt", urlopen=urlopen) == "{}"
    assert seen[0].full_url.endswith("/chat/completions")
    assert seen[0].get_header("Authorization") == "Bearer test-key"


def test_api_call_retries_a_rate_limit_but_not_a_bad_request(monkeypatch):
    _api_env(monkeypatch)
    codes = iter([429, None])

    def urlopen(request, timeout):
        code = next(codes)
        if code:
            raise urllib.error.HTTPError(request.full_url, code, "busy", None, None)
        return _Reply(json.dumps(RESPONSES_BODY).encode())

    waits = []
    assert "gout" in cli.api_call("prompt", urlopen=urlopen, sleep=waits.append)
    assert waits == [10]

    def bad(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 400, "bad", None, None)

    with pytest.raises(urllib.error.HTTPError):
        cli.api_call("prompt", urlopen=bad, sleep=waits.append)
    assert waits == [10]


def test_api_call_needs_its_environment(monkeypatch):
    monkeypatch.delenv("TRIAL_DESK_API_BASE_URL", raising=False)
    with pytest.raises(SystemExit):
        cli.api_call("prompt")


def test_api_backend_is_wired_to_the_model_planner(monkeypatch):
    monkeypatch.setattr(cli, "api_call", lambda prompt: '{"operation": "count", "condition": "gout"}')
    assert cli.get_planner("model", "api")("How many gout trials?").condition == "gout"


def test_eval_reads_another_cases_file(tmp_path):
    out = tmp_path / "heldout.json"
    assert cli.main(["eval", "--planner", "keyword", "--cases", str(cli.CASES.parent / "heldout.jsonl"),
                     "--save", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["cases"] == 60 and report["cases_file"] == "heldout.jsonl"
