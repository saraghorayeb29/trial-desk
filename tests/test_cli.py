import subprocess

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
