"""Shared test fixtures. No test needs a model server or an API key: they use ScriptedModel."""

import json
import shutil
from pathlib import Path

import pytest

from harness.controller import Controller
from harness.model import ScriptedModel
from harness.session import create_session

ROOT = Path(__file__).parent.parent

# Tests that run commands need the bwrap sandbox.
needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not installed")


@pytest.fixture
def config(tmp_path):
    return {
        "model": {"name": "unused", "url": "http://localhost:1"},
        "projects": {"inventory": str(ROOT / "sample_repo")},
        "sessions_dir": str(tmp_path / "sessions"),
        "limits": {
            "max_actions": 8,
            "max_denied": 3,
            "max_fix_retries": 2,
            "max_output_chars": 2000,
            "max_context_chars": 8000,
            "command_timeout_seconds": 30,
        },
    }


def load_task(name):
    task = json.loads((ROOT / "tasks" / name).read_text())
    task["acceptance_dir"] = str(ROOT / task["acceptance_dir"])
    return task


@pytest.fixture
def task():
    return load_task("expiry_feature.json")


@pytest.fixture
def session(task, config):
    return create_session(task, config)


@pytest.fixture
def run_scripted(config):
    """Run a session with a list of scripted replies. Returns (session, model)."""

    def run(session, replies, **kwargs):
        model = ScriptedModel(replies)
        Controller(session, model, config, log=lambda message: None, **kwargs).run()
        return session, model

    return run
