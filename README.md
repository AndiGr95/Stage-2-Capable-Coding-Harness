# Coding Harness – Stage 2

A small coding agent harness in plain Python (no frameworks). A user picks an allowed project
and a task. The harness finds the relevant code, lets a local LLM edit it, runs the checks in a
sandbox, feeds failures back to the model, and saves every step so that a run can be
cancelled, reopened and resumed safely.

## Setup

Requirements: Linux, Python 3.12, [uv](https://docs.astral.sh/uv/), `git`, `bwrap`
([bubblewrap](https://github.com/containers/bubblewrap), the sandbox), and
[Ollama](https://ollama.com) for real-model runs.

```bash
uv sync                      # installs the anthropic SDK, pytest and ruff
ollama pull qwen3:8b         # only needed for a local model run
uv run pytest                # all automated tests: no model, no API key needed
```

## Usage

Run every command from this folder.

```bash
uv run python -m harness projects                       # allowed projects
uv run python -m harness start tasks/expiry_feature.json # start a task, prints the session id
uv run python -m harness list                           # all sessions with status and progress
uv run python -m harness show <id>                      # steps, checks, changed files, diff, unfinished work
uv run python -m harness cancel <id>                    # cancel a running task (from a 2nd terminal)
uv run python -m harness resume <id>                    # continue safely; pauses on problems
uv run python -m harness resume <id> --confirm          # continue after you inspected the problems
```

Ctrl+C also cancels a running task.

### Using Claude instead of Ollama

`config.claude.json` is the same config with `"provider": "claude"`. Log in once with
`ant auth login`, or set an API key (never put the key in a config file):

```bash
export ANTHROPIC_API_KEY=...        # fish: set -x ANTHROPIC_API_KEY ...
uv run python -m harness --config config.claude.json start tasks/expiry_feature.json
```

Every command (`list`, `show`, `resume`, ...) needs the same `--config`.

## Settings (`config.json`, no secrets)

| Setting | Meaning |
|---|---|
| `model.provider` | `claude` (Anthropic API, default in config.json) or `ollama` (local) |
| `model.name`, `model.url` | Ollama: model and server (`qwen3:8b`, `http://localhost:11434`) |
| `model.name`, `model.effort` | Claude: model (`claude-haiku-5-5`, or `claude-opus-5-5` / `claude-sonnet-5-5`) and effort (`low` … `max`) |
| `projects` | the **only** projects a task may use (name → folder) |
| `sessions_dir` | where sessions are saved |
| `max_actions` | model replies per session (30) |
| `max_denied` | denied or invalid requests per session (5) |
| `max_fix_retries` | how often failed checks after `finish` are sent back for fixing (3) |
| `max_output_chars` | tool and command output is shortened to this (3000) |
| `max_context_chars` | the whole prompt sent to the model stays below this (16000) |
| `command_timeout_seconds` | a command is killed after this (60) |

A task file (`tasks/*.json`) holds the request, the project, the allowed changes (path
prefixes), the check commands and the acceptance test folder.

## Structure

```mermaid
flowchart LR
    CLI["cli.py<br/>commands, printing"] --> Controller["controller.py<br/>agent loop, stopping rule, resume checks"]
    Controller --> Model["model.py<br/>OllamaModel / ClaudeModel / ScriptedModel"]
    Controller --> Context["context.py<br/>repo map, file selection, bounded history"]
    Controller --> Tools["tools.py<br/>navigation + edit tools, path checks"]
    Controller --> Sandbox["sandbox.py<br/>bwrap, timeout, cancel, output limit"]
    Controller --> Session["session.py<br/>save / load, working copy, fingerprint"]
```

`cli.py` only reads arguments and prints. All the logic lives in the other modules.

## The loop

```mermaid
flowchart TD
    A[check cancel and limits] -->|cancelled / limit| S[stop, run checks, save]
    A --> B[build prompt within max_context_chars]
    B --> C[ask model]
    C --> D{valid request?}
    D -->|no| E[record as denied, count it] --> A
    D -->|yes| F[save step as 'started'] --> G[run tool] --> H[save step as 'done' + fingerprint]
    H --> I{tool = finish?}
    I -->|no| A
    I -->|yes| J[run ALL checks in sandbox]
    J -->|all passed| K[done]
    J -->|some failed| L{fix retries left?}
    L -->|yes| M[send failing output to model] --> A
    L -->|no| N[failed]
```

**Stopping rule:** `done` only when the model called `finish` and every check has status
`passed`. Otherwise the run ends as `failed` (fix retries used up), `stopped` (action or denied
limit), `cancelled`, or `paused` (model unreachable / unexpected error). A check that failed,
timed out or could not run (`unavailable`, e.g. no bwrap) is never shown as passed.

## Design decisions

**Navigation.** `list_files`, `read_file`, `search`, `find_symbol` and `find_dependencies`
(these two use Python's `ast` module), plus `git_status`.

**Context.** The prompt is rebuilt from scratch for every model call:
- *Trusted* system message: rules, tools, task, allowed changes, acceptance criteria.
  It is never shortened.
- *Untrusted* user message, wrapped in `<<<UNTRUSTED ...>>>` markers. The model is told never to
  follow instructions inside them. `<<<` inside repository text is broken up, so the text cannot
  fake an end marker. Budget for what is left after the trusted part: history up to 1/2, repo map
  (one line per file with classes, methods, imports) up to 1/4, and the rest for the files whose
  content best matches the words of the request.
- History: the last 4 steps in full, older steps as one line each, the oldest dropped with a note.

**Sessions and checkpoints.** A session is a folder `sessions/<id>/` with `session.json` and
`repo/`, the disposable working copy. `repo/` is a fresh copy of the project with one git commit,
the *starting commit*. `session.json` holds the request, starting commit, allowed changes,
checks, counters, every step with its result, and the check results. It is saved (atomically)
**before** each action, with the step marked `started`, and **after** it, marked `done`, together
with a SHA-256 *fingerprint* of all files in the working copy.

**Safe resume** (`check_resume` in `controller.py`):
- Permissions are checked again against the *current* `config.json`, and the saved counters are
  kept. A project that is no longer allowed, or a used-up limit, blocks the resume.
- The fingerprint must match the last checkpoint. The checkpoint already includes the harness's
  own edits, so only outside changes trigger this.
- A step still `started` was interrupted, so its effect is unknown. It is marked `uncertain` and
  **never replayed**.
- On a mismatch or an uncertain step the session is `paused`. After looking at it with `show`,
  `resume --confirm` accepts the current files and continues.

**Cancellation.** `cancel` creates `sessions/<id>/CANCEL`. The loop checks it before and after
every model call, and the sandbox checks it every 0.1 s while a command runs. On cancel, timeout
or Ctrl+C the whole process group is killed, and bwrap's `--die-with-parent` /
`--unshare-pid` take every child process with it. No further action or write happens.

**Sandbox** (`sandbox.py`). The model writes code, and the checks (pytest, ruff) then *run* that
code. Code written by a model must be treated as untrusted: it could delete files, read secrets or
send data over the network. So every check command runs inside
[bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`), a small Linux tool that starts a
program in its own closed-off "room". Inside that room the command sees only what the harness
explicitly lets in:

| Inside the sandbox | Where it comes from | Access |
|---|---|---|
| `/repo` | the session's working copy (`sessions/<id>/repo`) | read + write (the only writable folder) |
| `/acceptance` | the task's acceptance tests | read-only, so the model cannot weaken them |
| `/usr`, `/bin`, `/lib` | system programs | read-only |
| the Python installation | the harness's own Python with pytest and ruff | read-only |
| `/tmp` | an empty temporary folder | thrown away after the command |

Everything else is missing. For example:
- **No network** (`--unshare-all`): the code cannot download anything or send data away.
- **No home folder**: your files, SSH keys and Git settings are invisible.
- **No environment variables** (`--clearenv`): secrets such as `ANTHROPIC_API_KEY` never reach
  the command. Only `PATH`, `HOME=/tmp` and `PYTHONPATH=/repo` are set.
- **Own process list**: the command cannot see or stop other programs on your computer.

`run_command` also adds three limits around the sandbox:
- **Timeout:** after `command_timeout_seconds` the command and all its child processes are killed
  (status `timeout`).
- **Cancel:** every 0.1 s it checks for the `CANCEL` file and kills the command if it exists
  (status `cancelled`).
- **Output limit:** the output is shortened to `max_output_chars`, keeping the start and the end.

If `bwrap` is not installed, the command is **not run at all** and the check gets status
`unavailable`. It is never run unprotected, and never counted as passed.

**Safety.**
- Tests and lint run in the sandbox described above.
- Every path is checked in `tools.py`: it must stay inside the working copy, `.git` is blocked, and
  edits are allowed only under the task's `allowed_changes`.
- The model can only run the commands named in the task file, never arbitrary shell commands.
- The working copy has no git remote and there is no push, merge or deploy tool.
- Model replies are parsed as JSON and validated before anything runs. An exact repeat of the
  previous action is rejected.

## Target project, feature and acceptance check

- **Target:** `sample_repo/`, a small inventory library with three interacting modules:
  `domain.py` (rules), `repository.py` (persistence) and `service.py` (use cases). The starting
  commit is created per session (`show` prints it).
- **Feature** (`tasks/expiry_feature.json`): optional expiry for reservations,
  `release_expired(now)` to give expired stock back, a `ValueError` for invalid expiry, and old
  calls still working. Allowed changes: `inventory/`.
- **Acceptance check:** `acceptance/expiry/`, outside the working copy and mounted read-only. It
  fails on the starting code because `expires_at` does not exist yet. The regression check is the
  project's own `tests/`, plus `ruff` as lint.
- **Stage 1 bug fix** (`tasks/fix_restock.json`, `acceptance/restock/`): `restock` accepted
  negative amounts.

## Tests (`uv run pytest`, 34 tests)

| Requirement | Test file |
|---|---|
| File tools, path outside rejected, invalid requests | `test_tools.py` |
| Controller, failed command, unavailable check, action limit, output limit | `test_controller.py` |
| Navigation: symbols, dependencies, repo map, Git state | `test_navigation.py` |
| Context: file selection, size limit, task kept, untrusted text separate | `test_context.py` |
| Session storage after restart, cancellation, safe resume | `test_sessions.py` |
| Edit-test-fix loop, bug fix, feature across modules (scripted replies) | `test_loop_and_feature.py` |
| Model switch, Claude reply handling (no real API call) | `test_model.py` |

Tests that run commands are skipped if `bwrap` is missing.

## Real-model runs and known limits

- With local 7–8B models (`qwen3:8b`, `qwen2.5-coder:7b`) the harness ran correctly: limits
  stopped the runs and failing checks stayed visible. **The models did not finish the feature on
  their own.** The best run (`qwen3:8b`) changed all three modules by itself and passed tests, lint
  and 5 of 6 acceptance tests, then ran into the action limit. The common problems were broken
  indentation inside JSON strings and lost imports when rewriting whole files. A larger model
  should do better.
- For `qwen3` the harness turns "thinking" off (`"think": false`), because with it on one step
  took several minutes.
- Linux only (bwrap). File selection is simple keyword matching, not embeddings.
- A model request cannot be interrupted while it runs. Cancel takes effect when the reply arrives,
  and that reply is then not executed.

## Credits & AI Usage

Written with AI help (Claude Code, Anthropic). No code was reused from existing coding harnesses.
Uses pytest, ruff, bubblewrap, Ollama and the Anthropic Python SDK.
