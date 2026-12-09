"""Stage 1: controller, invalid requests, failed commands, action and output limits."""

from conftest import needs_bwrap

from harness.sandbox import shorten
from harness.session import repo_path


def test_scripted_reply_calls_the_tool_and_gets_the_result(session, run_scripted):
    session, model = run_scripted(session, [{"tool": "read_file", "args": {"path": "inventory/domain.py"}}],
                                  should_cancel=lambda: len(session["steps"]) >= 1)
    step = session["steps"][0]
    assert step["tool"] == "read_file" and step["status"] == "done"
    assert "class Product" in step["result"]


def test_tool_result_goes_back_to_the_model(session, run_scripted):
    replies = [{"tool": "search", "args": {"text": "def cancel"}},
               {"tool": "git_status", "args": {}}]
    session, model = run_scripted(session, replies, should_cancel=lambda: len(session["steps"]) >= 2)
    second_prompt = model.received[1][1]["content"]
    assert "inventory/service.py:22: def cancel" in second_prompt


def test_invalid_requests_are_not_executed(session, run_scripted):
    before = (repo_path(session) / "inventory/domain.py").read_text()
    replies = ["this is not json",
               {"tool": "rm_rf", "args": {"path": "."}},
               {"tool": "write_file", "args": {"path": "inventory/domain.py"}}]  # missing content
    session, _ = run_scripted(session, replies, should_cancel=lambda: len(session["steps"]) >= 3)
    assert [s["status"] for s in session["steps"]] == ["denied", "denied", "denied"]
    assert all("ERROR" in s["result"] for s in session["steps"])
    assert session["counters"]["denied"] == 3
    assert (repo_path(session) / "inventory/domain.py").read_text() == before


@needs_bwrap
def test_failed_command_stays_visible_and_never_passes(session, run_scripted):
    session["task"]["checks"] = {"tests": "python -c \"print('boom'); raise SystemExit(3)\""}
    # After run_check the script is empty, so the model keeps calling finish.
    session, _ = run_scripted(session, [{"tool": "run_check", "args": {"name": "tests"}}])
    result = session["steps"][0]["result"]
    assert "check tests: failed (exit code 3)" in result
    assert "boom" in result
    assert session["check_results"]["tests"]["status"] == "failed"
    assert session["status"] == "failed"  # finish does not make a failed check pass


def test_unavailable_check_is_never_passed(session, run_scripted, monkeypatch):
    monkeypatch.setattr("harness.sandbox.shutil.which", lambda name: None)  # pretend bwrap is missing
    session, _ = run_scripted(session, [{"tool": "finish", "args": {"summary": "I am sure it works"}}] * 5)
    assert session["status"] == "failed"
    assert {r["status"] for r in session["check_results"].values()} == {"unavailable"}


def test_action_limit_stops_a_repeating_model(session, run_scripted, config, monkeypatch):
    monkeypatch.setattr("harness.sandbox.shutil.which", lambda name: None)  # skip slow final checks
    two_actions = [{"tool": "list_files", "args": {"path": "."}}, {"tool": "list_files", "args": {"path": "tests"}}]
    session, model = run_scripted(session, two_actions * 50)
    limit = config["limits"]["max_actions"]
    assert session["status"] == "stopped"
    assert session["stop_reason"] == "action limit reached"
    assert len(session["steps"]) == limit
    assert len(model.received) == limit  # no further model calls or actions


def test_output_limit_shortens_large_output(session, run_scripted, config):
    big = "line\n" * 5000
    replies = [{"tool": "write_file", "args": {"path": "inventory/big.txt", "content": big}},
               {"tool": "read_file", "args": {"path": "inventory/big.txt"}}]
    session, _ = run_scripted(session, replies, should_cancel=lambda: len(session["steps"]) >= 2)
    result = session["steps"][1]["result"]
    assert len(result) <= config["limits"]["max_output_chars"] + 100
    assert "[output shortened:" in result
    assert shorten("short", 100) == "short"


def test_exact_repeat_is_rejected(session, run_scripted):
    same = {"tool": "read_file", "args": {"path": "inventory/domain.py"}}
    session, _ = run_scripted(session, [same, same], should_cancel=lambda: len(session["steps"]) >= 2)
    assert session["steps"][0]["status"] == "done"
    assert session["steps"][1]["status"] == "denied"
    assert "exactly this action" in session["steps"][1]["result"]
