"""Stage 1: file tools and request validation."""

import pytest

from harness.session import repo_path
from harness.tools import RepoTools, ToolError, validate_request


def make_tools(session):
    return RepoTools(repo_path(session), ["inventory/"])


def test_read_search_and_edit(session):
    tools = make_tools(session)
    assert "class Product" in tools.read_file("inventory/domain.py")
    assert "inventory/service.py" in tools.search("def reserve")

    tools.replace_in_file("inventory/domain.py", "class OutOfStock", "class NotEnoughStock")
    assert "class NotEnoughStock" in tools.read_file("inventory/domain.py")

    tools.write_file("inventory/new_module.py", "X = 1\n")
    assert tools.read_file("inventory/new_module.py") == "X = 1\n"


def test_path_outside_the_repository_is_rejected(session):
    tools = make_tools(session)
    for bad_path in ["../../etc/passwd", "/etc/passwd", "inventory/../../session.json"]:
        with pytest.raises(ToolError, match="outside the repository"):
            tools.read_file(bad_path)
    with pytest.raises(ToolError):
        tools.read_file(".git/config")


def test_edit_outside_allowed_changes_is_rejected(session):
    tools = make_tools(session)
    with pytest.raises(ToolError, match="not allowed"):
        tools.write_file("tests/test_inventory.py", "")
    assert "def test_reserve" in tools.read_file("tests/test_inventory.py")  # unchanged


def test_replace_needs_exactly_one_match(session):
    tools = make_tools(session)
    with pytest.raises(ToolError, match="exactly once"):
        tools.replace_in_file("inventory/domain.py", "self.stock", "x")  # appears several times


def test_invalid_requests_are_rejected():
    with pytest.raises(ToolError, match="unknown tool"):
        validate_request({"tool": "delete_everything", "args": {}})
    with pytest.raises(ToolError, match="needs exactly the arguments"):
        validate_request({"tool": "read_file", "args": {}})
    with pytest.raises(ToolError, match="must be a string"):
        validate_request({"tool": "read_file", "args": {"path": 5}})
    with pytest.raises(ToolError, match="JSON object"):
        validate_request(["read_file"])
    assert validate_request({"tool": "git_status", "args": {}}) == ("git_status", {})
