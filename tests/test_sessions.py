"""Stage 2: saved sessions, cancellation, safe resume."""

import json
import subprocess
import time
import uuid

from conftest import needs_bwrap

from harness.cli import main
from harness.controller import accept_current_state, check_resume
from harness.session import load_session, repo_path


def test_session_reopens_after_restart(session, run_scripted, config, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("harness.sandbox.shutil.which", lambda name: None)  # checks "unavailable"
    replies = [{"tool": "read_file", "args": {"path": "inventory/service.py"}},
               {"tool": "read_file", "args": {"path": "missing.py"}},      # an error
               {"tool": "finish", "args": {"summary": "done"}}]
    run_scripted(session, replies, should_cancel=lambda: len(session["steps"]) >= 3)

    # "Restart": forget everything in memory and load the session from disk.
    reopened = load_session(config["sessions_dir"], session["id"])
    assert reopened["task"]["request"].startswith("Add an optional expiry")
    assert reopened["start_commit"] == session["start_commit"]
    assert [s["tool"] for s in reopened["steps"]] == ["read_file", "read_file", "finish"]
    assert "file not found" in reopened["steps"][1]["result"]
    assert reopened["check_results"]["tests"]["status"] == "unavailable"
    assert reopened["counters"]["actions"] == 3

    # The CLI shows the same saved session.
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(config))
    main(["--config", str(config_file), "show", session["id"]])
    shown = capsys.readouterr().out
    assert "file not found" in shown and "UNAVAILABLE" in shown and "Unfinished work" in shown


@needs_bwrap
def test_cancel_during_a_command_kills_it_and_stops(session, run_scripted):
    marker = uuid.uuid4().hex  # lets us find the process afterwards
    session["task"]["checks"] = {"slow": f"python -c \"import time; time.sleep(60)\" {marker}"}
    replies = [{"tool": "run_check", "args": {"name": "slow"}},
               {"tool": "write_file", "args": {"path": "inventory/after_cancel.py", "content": ""}}]
    start = time.monotonic()
    session, model = run_scripted(session, replies, should_cancel=lambda: time.monotonic() - start > 1)

    assert time.monotonic() - start < 10
    assert session["status"] == "cancelled"
    assert session["check_results"]["slow"]["status"] == "cancelled"
    assert len(model.received) == 1  # no further model calls
    assert not (repo_path(session) / "inventory/after_cancel.py").exists()  # no further writes
    leftover = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True)
    assert leftover.stdout == ""  # no child process left behind


def test_resume_continues_with_saved_limits(session, run_scripted, config):
    edit = {"tool": "replace_in_file",
            "args": {"path": "inventory/domain.py", "old": "class OutOfStock", "new": "class NoStock"}}
    run_scripted(session, [edit], should_cancel=lambda: len(session["steps"]) >= 1)
    assert session["status"] == "cancelled"

    reopened = load_session(config["sessions_dir"], session["id"])
    # The harness's own edit is part of the checkpoint, so nothing is reported.
    assert check_resume(reopened, config) == ([], [])
    run_scripted(reopened, [{"tool": "git_status", "args": {}}], should_cancel=lambda: len(reopened["steps"]) >= 2)
    assert reopened["counters"]["actions"] == 2  # counted from the saved value, not from zero


def test_resume_pauses_when_the_working_copy_changed(session, config):
    (repo_path(session) / "inventory/domain.py").write_text("changed by someone else\n")
    blocking, needs_confirm = check_resume(session, config)
    assert blocking == []
    assert needs_confirm == ["the working copy changed since the last checkpoint"]

    accept_current_state(session)  # what "resume --confirm" does
    assert check_resume(session, config) == ([], [])


def test_uncertain_step_is_marked_and_not_replayed(session, run_scripted, config):
    # Simulate a crash in the middle of a write: the step was saved as "started" but never finished.
    session["steps"].append({"n": 1, "tool": "write_file", "status": "started", "result": "",
                             "args": {"path": "inventory/half.py", "content": "x = 1\n"}})
    session["counters"]["actions"] = 1
    blocking, needs_confirm = check_resume(session, config)
    assert "step 1 (write_file) was interrupted, its effect is uncertain" in needs_confirm
    assert session["steps"][0]["status"] == "uncertain"

    accept_current_state(session)
    run_scripted(session, [{"tool": "git_status", "args": {}}], should_cancel=lambda: len(session["steps"]) >= 2)
    assert session["steps"][0]["status"] == "uncertain (accepted by user, not replayed)"
    assert session["steps"][1]["tool"] == "git_status"
    assert not (repo_path(session) / "inventory/half.py").exists()  # the write was NOT replayed


def test_resume_rechecks_permissions_and_limits(session, config):
    config["projects"] = {}  # the project is no longer allowed
    session["counters"]["actions"] = config["limits"]["max_actions"]
    blocking, _ = check_resume(session, config)
    assert "project 'inventory' is no longer allowed by the config" in blocking
    assert any("action limit used up" in problem for problem in blocking)


def test_cli_resume_refuses_without_confirm(session, config, tmp_path, capsys):
    (repo_path(session) / "inventory/domain.py").write_text("changed\n")
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps(config))
    main(["--config", str(config_file), "resume", session["id"]])
    assert "Cannot resume safely" in capsys.readouterr().out
    assert load_session(config["sessions_dir"], session["id"])["status"] == "paused"
