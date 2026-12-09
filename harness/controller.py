"""The agent loop: ask the model, check its request, run the tool, save a checkpoint, repeat.

Stopping rule (the loop ends when one of these happens):
- the model calls finish and ALL checks pass                    -> "done"
- the model called finish, checks failed, and fix retries are used up -> "failed"
- the action limit or the denied-request limit is reached       -> "stopped"
- the user cancels (cancel command or Ctrl+C)                    -> "cancelled"
- the model cannot be reached or something unexpected breaks    -> "paused"
"""

import json

from harness.context import build_messages
from harness.sandbox import run_command, shorten
from harness.session import cancel_path, fingerprint, repo_path, save_session
from harness.tools import RepoTools, ToolError, validate_request


class Controller:
    def __init__(self, session, model, config, log=print, should_cancel=None):
        self.session = session
        self.model = model
        self.limits = config["limits"]
        self.log = log
        self.repo = repo_path(session)
        self.tools = RepoTools(self.repo, session["task"]["allowed_changes"])
        # By default, "cancel" means: the CANCEL file exists. Tests can pass their own function.
        self.should_cancel = should_cancel or (lambda: cancel_path(session).exists())

    def run(self):
        """Run until a stopping rule applies. Always saves the session before returning."""
        self.session["status"] = "running"
        save_session(self.session)
        try:
            self._loop()
        except KeyboardInterrupt:
            self._stop("cancelled", "cancelled with Ctrl+C")
        except Exception as error:
            self._stop("paused", f"unexpected error: {error}")
        # A step that started but did not finish may or may not have changed files.
        for step in self.session["steps"]:
            if step["status"] == "started":
                step["status"] = "uncertain"
        save_session(self.session)
        return self.session

    def _stop(self, status, reason):
        self.session["status"] = status
        self.session["stop_reason"] = reason
        self.log(f"== {status}: {reason}")

    def _loop(self):
        counters = self.session["counters"]
        steps = self.session["steps"]
        while True:
            if self.should_cancel():
                return self._stop("cancelled", "cancel requested")
            if counters["actions"] >= self.limits["max_actions"]:
                self._run_all_checks()  # so the final state of the checks stays visible
                return self._stop("stopped", "action limit reached")
            if counters["denied"] >= self.limits["max_denied"]:
                self._run_all_checks()
                return self._stop("stopped", "too many denied or invalid requests")

            messages = build_messages(self.session, self.repo, self.limits["max_context_chars"])
            self.log(f"-- step {len(steps) + 1}: asking the model ...")
            reply = self.model.ask(messages)
            if self.should_cancel():  # cancelled while the model was thinking: do not act
                return self._stop("cancelled", "cancel requested")
            counters["actions"] += 1

            # 1. Check the request. An invalid request is recorded but never executed.
            try:
                tool, args = validate_request(json.loads(reply))
                if steps and steps[-1]["tool"] == tool and steps[-1]["args"] == args:
                    raise ToolError("you just did exactly this action. Do something different")
            except (json.JSONDecodeError, ToolError) as error:
                counters["denied"] += 1
                steps.append({"n": len(steps) + 1, "tool": "invalid", "args": {},
                              "status": "denied", "result": f"ERROR: {error}. Your reply was: {shorten(reply, 300)}"})
                self.log(f"   invalid request: {error}")
                save_session(self.session)
                continue

            # 2. Checkpoint BEFORE acting: if we crash now, resume sees a "started" step.
            step = {"n": len(steps) + 1, "tool": tool, "args": args, "status": "started", "result": ""}
            steps.append(step)
            save_session(self.session)
            self.log(f"   {tool} {shorten(json.dumps(args), 150)}")

            # 3. Act.
            try:
                result = self._execute(tool, args)
                step["status"] = "done"
            except ToolError as error:
                result = f"ERROR: {error}"
                step["status"] = "denied"
                counters["denied"] += 1
            step["result"] = shorten(result, self.limits["max_output_chars"])
            first_line = (step["result"].splitlines() or [""])[0]
            self.log(f"   -> [{step['status']}] {shorten(first_line, 150)}")

            # 4. Checkpoint AFTER acting, with the new state of the working copy.
            self.session["fingerprint"] = fingerprint(self.repo)
            save_session(self.session)

            # 5. finish -> run all checks. Failures go back to the model (edit-test-fix loop).
            if tool == "finish" and step["status"] == "done":
                if self._run_all_checks():
                    return self._stop("done", "all checks passed")
                if self.should_cancel():
                    return self._stop("cancelled", "cancel requested")
                counters["fix_retries"] += 1
                if counters["fix_retries"] > self.limits["max_fix_retries"]:
                    return self._stop("failed", "checks still fail after the maximum number of fix retries")
                failing = [f"--- {name}: {r['status']} ---\n{r['output']}"
                           for name, r in self.session["check_results"].items() if r["status"] != "passed"]
                step["result"] = shorten("NOT DONE: these checks failed, fix them:\n" + "\n".join(failing),
                                         self.limits["max_output_chars"])
                save_session(self.session)

    def _execute(self, tool, args):
        if tool == "finish":
            return f"finish requested: {args['summary']}"
        if tool == "run_check":
            return self._format_check(args["name"], self._run_check(args["name"]))
        return self.tools.execute(tool, args)

    def _run_check(self, name):
        checks = self.session["task"]["checks"]
        if name not in checks:
            raise ToolError(f"unknown check {name!r}. Available checks: {', '.join(checks)}")
        result = run_command(
            checks[name], self.repo,
            timeout=self.limits["command_timeout_seconds"],
            max_output=self.limits["max_output_chars"],
            should_cancel=self.should_cancel,
            acceptance_dir=self.session["task"].get("acceptance_dir"),
        )
        self.session["check_results"][name] = result
        return result

    def _run_all_checks(self):
        """Run every check of the task. True only if every single one has status 'passed'."""
        all_passed = True
        for name in self.session["task"]["checks"]:
            result = self._run_check(name)
            self.log(f"   check {name}: {result['status']} (exit code {result['exit_code']})")
            all_passed = all_passed and result["status"] == "passed"
        save_session(self.session)
        return all_passed

    @staticmethod
    def _format_check(name, result):
        return f"check {name}: {result['status']} (exit code {result['exit_code']})\n{result['output']}"


def check_resume(session, config):
    """Decide whether a session may continue. Returns two lists of problems:
    - blocking:      the session can never continue (not allowed any more, limits used up, ...)
    - needs_confirm: the user must look first, then resume with --confirm
    """
    blocking, needs_confirm = [], []
    limits, counters = config["limits"], session["counters"]

    # Re-check permissions with the CURRENT config, not the saved one.
    if session["task"]["project"] not in config["projects"]:
        blocking.append(f"project {session['task']['project']!r} is no longer allowed by the config")
    if session["status"] == "done":
        blocking.append("the session is already done")
    # Limits that were already used stay used.
    if counters["actions"] >= limits["max_actions"]:
        blocking.append(f"action limit used up ({counters['actions']}/{limits['max_actions']})")
    if counters["fix_retries"] > limits["max_fix_retries"]:
        blocking.append("fix retries used up")

    # The working copy must be exactly as it was at the last checkpoint (including our own edits).
    if fingerprint(repo_path(session)) != session["fingerprint"]:
        needs_confirm.append("the working copy changed since the last checkpoint")
    # A step that was interrupted is never replayed automatically.
    for step in session["steps"]:
        if step["status"] in ("started", "uncertain"):
            step["status"] = "uncertain"
            needs_confirm.append(f"step {step['n']} ({step['tool']}) was interrupted, its effect is uncertain")
    return blocking, needs_confirm


def accept_current_state(session):
    """The user looked at the working copy and confirmed it. Continue from here."""
    for step in session["steps"]:
        if step["status"] == "uncertain":
            step["status"] = "uncertain (accepted by user, not replayed)"
    session["fingerprint"] = fingerprint(repo_path(session))
