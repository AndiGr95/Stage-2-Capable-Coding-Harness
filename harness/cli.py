"""Command line interface. Only reads arguments and prints; all logic lives in the other modules.

  python -m harness projects                  list the allowed projects
  python -m harness start tasks/x.json        start a task (prints the session id)
  python -m harness list                      list saved sessions and their progress
  python -m harness show <id>                 steps, check results, changed files, diff
  python -m harness cancel <id>               cancel a running session (from another terminal)
  python -m harness resume <id> [--confirm]   continue a stopped session safely
"""

import argparse
import json
from pathlib import Path

from harness.controller import Controller, accept_current_state, check_resume
from harness.model import make_model
from harness.session import cancel_path, create_session, list_sessions, load_session, repo_path, save_session
from harness.tools import final_diff


def load_config(path):
    return json.loads(Path(path).read_text())


def cmd_projects(config, args):
    for name, path in config["projects"].items():
        print(f"{name}: {path}")


def cmd_start(config, args):
    task = json.loads(Path(args.task_file).read_text())
    if task.get("acceptance_dir"):
        task["acceptance_dir"] = str(Path(task["acceptance_dir"]).resolve())
    session = create_session(task, config)
    print(f"Session {session['id']} started on project {task['project']} "
          f"(starting commit {session['start_commit'][:10]})")
    print(f"Cancel from another terminal with: python -m harness cancel {session['id']}")
    Controller(session, make_model(config["model"]), config).run()
    print_summary(session)


def cmd_list(config, args):
    for s in list_sessions(config["sessions_dir"]):
        c = s["counters"]
        print(f"{s['id']}  {s['status']:<10} actions {c['actions']:>2}/{config['limits']['max_actions']}  "
              f"{s['task']['project']}: {s['task']['request'].splitlines()[0][:60]}")


def cmd_show(config, args):
    session = load_session(config["sessions_dir"], args.session_id)
    task = session["task"]
    print(f"Session {session['id']}  created {session['created']}  status: {session['status']}")
    print(f"Project: {task['project']}   starting commit: {session['start_commit']}")
    print(f"Allowed changes: {task['allowed_changes']}")
    print("Request:\n  " + task["request"].replace("\n", "\n  "))
    print("\nSteps:")
    for step in session["steps"]:
        first_line = (step["result"].splitlines() or [""])[0][:100]
        print(f"  {step['n']:>2}. {step['tool']:<16} [{step['status']}] {first_line}")
    changed, diff = final_diff(repo_path(session), session["start_commit"])
    print("\nChanged files:\n" + (changed or "  (none)"))
    print("Diff:\n" + (diff or "  (no changes)"))
    print_summary(session)


def print_summary(session):
    c = session["counters"]
    print(f"\nStatus: {session['status']}  ({session['stop_reason']})")
    print(f"Actions: {c['actions']}  denied/invalid: {c['denied']}  fix retries: {c['fix_retries']}")
    print("Checks:")
    if not session["check_results"]:
        print("  (no checks were run)")
    for name, result in session["check_results"].items():
        print(f"  {name:<12} {result['status'].upper():<12} exit code {result['exit_code']}")
    unfinished = [n for n, r in session["check_results"].items() if r["status"] != "passed"]
    uncertain = [s["n"] for s in session["steps"] if s["status"].startswith("uncertain")]
    if session["status"] != "done" or unfinished or uncertain:
        print("Unfinished work:")
        if session["status"] != "done":
            print(f"  - the task is not done ({session['status']})")
        for name in unfinished:
            print(f"  - check {name} did not pass: {session['check_results'][name]['output'][-300:]!r}")
        for n in uncertain:
            print(f"  - step {n} was interrupted; its effect is uncertain")


def cmd_cancel(config, args):
    session = load_session(config["sessions_dir"], args.session_id)
    if session["status"] != "running":
        print(f"Nothing to cancel: session {session['id']} is not running (status: {session['status']}).")
        return
    cancel_path(session).touch()
    print(f"Cancel requested for {session['id']}. The run stops before its next action.")


def cmd_resume(config, args):
    session = load_session(config["sessions_dir"], args.session_id)
    blocking, needs_confirm = check_resume(session, config)
    if blocking or (needs_confirm and not args.confirm):
        session["status"] = "paused"
        session["stop_reason"] = "; ".join(blocking + needs_confirm)
        save_session(session)
        print("Cannot resume safely:")
        for problem in blocking + needs_confirm:
            print(f"  - {problem}")
        if needs_confirm and not blocking:
            print(f"Inspect with: python -m harness show {session['id']}")
            print(f"Then continue with: python -m harness resume {session['id']} --confirm")
        return
    if needs_confirm:
        accept_current_state(session)
    cancel_path(session).unlink(missing_ok=True)
    print(f"Resuming session {session['id']} at step {len(session['steps']) + 1}")
    Controller(session, make_model(config["model"]), config).run()
    print_summary(session)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m harness", description="A small coding harness")
    parser.add_argument("--config", default="config.json")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("projects")
    sub.add_parser("start").add_argument("task_file")
    sub.add_parser("list")
    sub.add_parser("show").add_argument("session_id")
    sub.add_parser("cancel").add_argument("session_id")
    resume = sub.add_parser("resume")
    resume.add_argument("session_id")
    resume.add_argument("--confirm", action="store_true", help="accept the current working copy and continue")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    commands = {"projects": cmd_projects, "start": cmd_start, "list": cmd_list,
                "show": cmd_show, "cancel": cmd_cancel, "resume": cmd_resume}
    commands[args.command](config, args)
