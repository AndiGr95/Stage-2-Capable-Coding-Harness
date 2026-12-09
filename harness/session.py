"""Saved sessions. Each session is a folder:

  sessions/<id>/session.json   everything about the task (saved after every step)
  sessions/<id>/repo/          the disposable working copy the agent changes
  sessions/<id>/CANCEL         exists only when the user asked to cancel
"""

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from harness.tools import git, repo_files


def fingerprint(repo):
    """A hash of all files in the working copy. Changes when any file changes."""
    digest = hashlib.sha256()
    for relative in repo_files(repo):
        digest.update(str(relative).encode())
        digest.update((Path(repo) / relative).read_bytes())
    return digest.hexdigest()


def create_session(task, config):
    """Copy the project into a new working copy and save the task. Returns the session dict."""
    if task["project"] not in config["projects"]:
        raise ValueError(f"project {task['project']!r} is not in the allowed projects of the config")
    source = Path(config["projects"][task["project"]])

    session_id = uuid.uuid4().hex[:8]
    folder = Path(config["sessions_dir"]).resolve() / session_id
    repo = folder / "repo"
    shutil.copytree(source, repo, ignore=shutil.ignore_patterns(".git", "__pycache__", ".*cache", ".venv"))
    # A fresh git repo with one commit: the exact starting point of the task. It has no remote,
    # so push is impossible.
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=harness", "-c", "user.email=harness@localhost",
        "commit", "-q", "-m", "starting point")

    session = {
        "id": session_id,
        "folder": str(folder),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "task": task,
        "start_commit": git(repo, "rev-parse", "HEAD").strip(),
        "status": "new",          # new, running, done, failed, stopped, cancelled, paused
        "stop_reason": "",
        "counters": {"actions": 0, "denied": 0, "fix_retries": 0},
        "steps": [],              # {"n", "tool", "args", "status", "result"}
        "check_results": {},      # name -> {"status", "exit_code", "output"}
        "fingerprint": fingerprint(repo),
    }
    save_session(session)
    return session


def repo_path(session):
    return Path(session["folder"]) / "repo"


def cancel_path(session):
    return Path(session["folder"]) / "CANCEL"


def save_session(session):
    """Write session.json. Write to a temp file first, then rename: a crash never leaves half a file."""
    path = Path(session["folder"]) / "session.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(session, indent=2))
    os.replace(temp, path)


def load_session(sessions_dir, session_id):
    path = Path(sessions_dir) / session_id / "session.json"
    if not path.exists():
        raise ValueError(f"no session with id {session_id}")
    return json.loads(path.read_text())


def list_sessions(sessions_dir):
    folders = sorted(Path(sessions_dir).glob("*/session.json"), key=lambda p: p.stat().st_mtime)
    return [json.loads(p.read_text()) for p in folders]
