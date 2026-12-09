"""Tools the model may use: navigation (list, read, search, symbols, dependencies, git)
and editing (write, replace). Every path is checked here, in application code."""

import ast
import subprocess
from pathlib import Path


class ToolError(Exception):
    """A tool request that was rejected. The message is shown to the model."""


# Every tool and the exact arguments it needs. run_check and finish are handled by the controller.
TOOL_ARGS = {
    "list_files": ["path"],
    "read_file": ["path"],
    "search": ["text"],
    "find_symbol": ["name"],
    "find_dependencies": ["path"],
    "git_status": [],
    "write_file": ["path", "content"],
    "replace_in_file": ["path", "old", "new"],
    "run_check": ["name"],
    "finish": ["summary"],
}


def validate_request(request):
    """Check a parsed model reply like {"tool": "read_file", "args": {"path": "a.py"}}.
    Returns (tool, args) or raises ToolError. Nothing is executed here."""
    if not isinstance(request, dict):
        raise ToolError('reply must be a JSON object like {"tool": "...", "args": {...}}')
    tool = request.get("tool")
    args = request.get("args", {})
    if tool not in TOOL_ARGS:
        raise ToolError(f"unknown tool: {tool!r}. Known tools: {', '.join(TOOL_ARGS)}")
    if not isinstance(args, dict):
        raise ToolError("args must be a JSON object")
    expected = TOOL_ARGS[tool]
    if sorted(args) != sorted(expected):
        raise ToolError(f"{tool} needs exactly the arguments {expected}, got {sorted(args)}")
    for name, value in args.items():
        if not isinstance(value, str):
            raise ToolError(f"argument {name!r} must be a string")
    return tool, args


def git(repo, *args):
    """Run a git command in the working copy (on the host; git does not run repository code)."""
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=30)
    return result.stdout + result.stderr


def repo_files(root):
    """All files of the repository, as relative paths. Skips hidden folders and caches."""
    root = Path(root)
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        hidden = any(part.startswith(".") or part == "__pycache__" for part in relative.parts)
        if path.is_file() and not hidden:
            yield relative


def module_name(relative_path):
    """inventory/service.py -> inventory.service"""
    return ".".join(Path(relative_path).with_suffix("").parts)


def imports_of(root, relative_path):
    """The modules a Python file imports (relative imports are turned into full names)."""
    tree = ast.parse((Path(root) / relative_path).read_text())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import like "from .domain import X"
                package = list(Path(relative_path).parent.parts)
                package = package[: len(package) - (node.level - 1)]
                base = ".".join(package + ([node.module] if node.module else []))
            else:
                base = node.module
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


class RepoTools:
    def __init__(self, root, allowed_changes):
        self.root = Path(root).resolve()
        self.allowed_changes = allowed_changes  # path prefixes the model may edit

    # ---- permission checks ----

    def _path(self, path):
        """Turn a path from the model into a safe absolute path inside the repository."""
        full = (self.root / path).resolve()
        if full != self.root and self.root not in full.parents:
            raise ToolError(f"path is outside the repository: {path}")
        if ".git" in full.relative_to(self.root).parts:
            raise ToolError("the .git folder is not accessible")
        return full

    def _editable_path(self, path):
        full = self._path(path)
        relative = full.relative_to(self.root).as_posix()
        if not any(relative.startswith(prefix) for prefix in self.allowed_changes):
            raise ToolError(f"editing {relative} is not allowed. Allowed changes: {self.allowed_changes}")
        return full

    def execute(self, tool, args):
        """Run one validated tool and return its text result."""
        method = getattr(self, tool, None)
        if method is None:
            raise ToolError(f"{tool} is not a repository tool")
        try:
            return method(**args)
        except (OSError, UnicodeDecodeError, SyntaxError) as error:
            raise ToolError(f"{tool} failed: {error}")

    # ---- navigation tools ----

    def list_files(self, path):
        folder = self._path(path)
        files = [f.as_posix() for f in repo_files(self.root) if (self.root / f).is_relative_to(folder)]
        return "\n".join(files) or "(no files)"

    def read_file(self, path):
        full = self._path(path)
        if not full.is_file():
            raise ToolError(f"file not found: {path}")
        return full.read_text()

    def search(self, text):
        """Case-insensitive text search. Returns 'file:line: content' lines."""
        hits = []
        for relative in repo_files(self.root):
            try:
                lines = (self.root / relative).read_text().splitlines()
            except UnicodeDecodeError:
                continue  # binary file
            for number, line in enumerate(lines, start=1):
                if text.lower() in line.lower():
                    hits.append(f"{relative}:{number}: {line.strip()}")
        return "\n".join(hits) or f"no matches for {text!r}"

    def find_symbol(self, name):
        """Where a class or function is defined (uses Python's own parser)."""
        hits = []
        for relative in repo_files(self.root):
            if relative.suffix != ".py":
                continue
            tree = ast.parse((self.root / relative).read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                    kind = "class" if isinstance(node, ast.ClassDef) else "def"
                    hits.append(f"{relative}:{node.lineno}: {kind} {name}")
        return "\n".join(hits) or f"symbol {name!r} not found"

    def find_dependencies(self, path):
        """Which modules a file imports, and which files import it."""
        relative = self._path(path).relative_to(self.root)
        if relative.suffix != ".py":
            raise ToolError("find_dependencies needs a .py file")
        own_module = module_name(relative)
        local_modules = {module_name(f) for f in repo_files(self.root) if f.suffix == ".py"}
        imports = sorted(m for m in imports_of(self.root, relative) if m in local_modules)
        used_by = [
            f.as_posix() for f in repo_files(self.root)
            if f.suffix == ".py" and f != relative and own_module in imports_of(self.root, f)
        ]
        return (f"{relative} imports: {', '.join(imports) or '(no local modules)'}\n"
                f"{relative} is imported by: {', '.join(used_by) or '(nobody)'}")

    def git_status(self):
        return "git status:\n" + (git(self.root, "status", "--short") or "(clean)\n") + \
               "recent commits:\n" + git(self.root, "log", "--oneline", "-3")

    # ---- editing tools ----

    def write_file(self, path, content):
        full = self._editable_path(path)
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content)
        return f"wrote {len(content)} characters to {path}"

    def replace_in_file(self, path, old, new):
        full = self._editable_path(path)
        if not full.is_file():
            raise ToolError(f"file not found: {path}")
        text = full.read_text()
        count = text.count(old)
        if count != 1:
            raise ToolError(f"'old' must appear exactly once in {path}, found it {count} times. "
                            "Read the file and copy the exact text.")
        full.write_text(text.replace(old, new))
        return f"replaced text in {path}"


def final_diff(repo, start_commit):
    """Changed files and the full diff since the starting commit (new files included)."""
    git(repo, "add", "-A")  # only touches the index of the disposable working copy
    changed = git(repo, "diff", "--cached", "--stat", start_commit)
    diff = git(repo, "diff", "--cached", start_commit)
    return changed, diff
