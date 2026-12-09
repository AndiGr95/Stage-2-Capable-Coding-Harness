"""Run commands (tests, lint) inside a bubblewrap ("bwrap") sandbox.

Inside the sandbox the command can only see:
- system programs in /usr and the Python installation (read-only)
- the working copy of the repository, mounted at /repo (writable)
- the acceptance tests, mounted at /acceptance (read-only), if the task has them
It has no network and cannot see your home folder or any credentials.
"""

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def shorten(text, limit):
    """Keep text below `limit` characters. Keeps the start and the end, marks the cut."""
    if len(text) <= limit:
        return text
    half = limit // 2
    removed = len(text) - 2 * half
    return text[:half] + f"\n... [output shortened: {removed} characters removed] ...\n" + text[-half:]


def sandbox_args(workdir, acceptance_dir=None):
    """Build the bwrap command line that wraps the real command."""
    args = ["bwrap", "--ro-bind", "/usr", "/usr"]
    # /bin, /lib, ... are symlinks to /usr on many Linux systems, real folders on others.
    for name in ["/bin", "/sbin", "/lib", "/lib64"]:
        if os.path.islink(name):
            args += ["--symlink", os.readlink(name), name]
        elif os.path.isdir(name):
            args += ["--ro-bind", name, name]
    # The Python that runs the harness (its venv has pytest and ruff).
    args += ["--ro-bind", sys.prefix, sys.prefix]
    python_installs = os.path.dirname(sys.base_prefix)
    args += ["--ro-bind", python_installs, python_installs]
    args += ["--bind", str(workdir), "/repo"]
    if acceptance_dir:
        args += ["--ro-bind", str(acceptance_dir), "/acceptance"]
    args += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--unshare-all",        # no network, own process list
        "--die-with-parent",    # if the harness dies, the sandbox dies too
        "--new-session",
        "--clearenv",           # no environment variables (no secrets) leak in
        "--setenv", "PATH", f"{sys.prefix}/bin:/usr/bin",
        "--setenv", "HOME", "/tmp",
        "--setenv", "PYTHONPATH", "/repo",
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--chdir", "/repo",
    ]
    return args


def run_command(command, workdir, timeout, max_output, should_cancel=lambda: False, acceptance_dir=None):
    """Run one command in the sandbox.

    Returns a dict with:
      status:    "passed", "failed", "timeout", "cancelled" or "unavailable"
      exit_code: the exit code, or None if the command did not finish
      output:    stdout + stderr, shortened to max_output characters
    """
    if shutil.which("bwrap") is None:
        return {"status": "unavailable", "exit_code": None,
                "output": "bwrap is not installed, so the command was NOT run."}

    full_command = sandbox_args(workdir, acceptance_dir) + shlex.split(command)
    status = None
    # Output goes to a temporary file, so a chatty command can never block on a full pipe.
    with tempfile.TemporaryFile() as output_file:
        # start_new_session=True puts the command in its own process group,
        # so we can kill it together with all its child processes.
        process = subprocess.Popen(full_command, stdout=output_file, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if should_cancel():
                    status = "cancelled"
                    break
                if time.monotonic() > deadline:
                    status = "timeout"
                    break
                time.sleep(0.1)
        finally:
            # Runs on cancel, timeout and Ctrl+C: kill the whole process group.
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        output_file.seek(0)
        output = output_file.read().decode(errors="replace")

    if status is None:
        status = "passed" if process.returncode == 0 else "failed"
        exit_code = process.returncode
    else:
        exit_code = None
        output += f"\n[command stopped: {status}]"
    return {"status": status, "exit_code": exit_code, "output": shorten(output, max_output)}
