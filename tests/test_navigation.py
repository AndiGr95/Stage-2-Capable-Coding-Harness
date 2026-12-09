"""Stage 2: find modules, symbols and dependencies; show the Git state."""

from harness.context import repo_map
from harness.session import repo_path
from harness.tools import RepoTools


def test_find_symbol(session):
    tools = RepoTools(repo_path(session), ["inventory/"])
    assert "inventory/service.py:7: class InventoryService" in tools.find_symbol("InventoryService")
    assert "inventory/repository.py" in tools.find_symbol("add_reservation")
    assert "not found" in tools.find_symbol("DoesNotExist")


def test_find_dependencies(session):
    tools = RepoTools(repo_path(session), ["inventory/"])
    service = tools.find_dependencies("inventory/service.py")
    assert "imports: inventory.domain, inventory.repository" in service

    repository = tools.find_dependencies("inventory/repository.py")
    assert "imported by: inventory/service.py, tests/test_inventory.py" in repository


def test_repo_map_lists_modules_and_symbols(session):
    rmap = repo_map(repo_path(session))
    assert "inventory/service.py: class InventoryService(__init__, add_product, restock, reserve" in rmap
    assert "imports inventory.domain, inventory.repository" in rmap


def test_git_status_shows_start_commit_and_changes(session):
    tools = RepoTools(repo_path(session), ["inventory/"])
    assert "(clean)" in tools.git_status()
    assert "starting point" in tools.git_status()

    tools.replace_in_file("inventory/domain.py", "class OutOfStock", "class NotEnoughStock")
    tools.write_file("inventory/extra.py", "")
    status = tools.git_status()
    assert " M inventory/domain.py" in status
    assert "?? inventory/extra.py" in status
