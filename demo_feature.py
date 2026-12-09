"""Show the expiry feature working (or not) in one copy of the inventory project.

Usage:
  uv run python demo_feature.py sample_repo                  # the original code
  uv run python demo_feature.py sessions/<id>/repo           # the code after the agent's changes
"""

import sys

sys.path.insert(0, sys.argv[1])  # import the inventory package from the given folder

from inventory.repository import InventoryRepository  # noqa: E402
from inventory.service import InventoryService  # noqa: E402

service = InventoryService(InventoryRepository())
service.add_product("apple", "Apple", stock=10)
print("Stock of apples:", service.available("apple"))

try:
    service.reserve("apple", 2, expires_at=100.0)
    service.reserve("apple", 3, expires_at=200.0)
    print("Reserved 2 apples (expire at 100) and 3 apples (expire at 200)")
    print("Available now:", service.available("apple"))

    released = service.release_expired(now=150.0)
    print("At time 150, expired reservations released:", released)
    print("Available now:", service.available("apple"))

    service.reserve("apple", 1, expires_at=-5)
except Exception as error:
    print(f"-> {type(error).__name__}: {error}")
